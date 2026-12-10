import re
from typing import Any
from flask import Flask, jsonify, redirect, request, render_template
from markupsafe import Markup, escape
from sqlalchemy import distinct, func, or_, select, union, desc, asc
from math import ceil
from db.db_session_manager import DBSessionManager
from models import ChapterModel
from models.novel_model import NovelModel
from models.novel_tag_model import NovelTagModel
from models.paragraph_model import ParagraphModel
from models.tag_model import TagModel
from repositories.services.chapter_service import ChapterService
# from repositories.services.novel_favorite_service import NovelFavoriteService
from repositories.services.novel_service import NovelService
from repositories.services.pdf_import_service import PdfImportService

# Flask アプリケーションの初期化a
app = Flask(__name__)

# PDFアップロードの上限サイズ（50MB）
app.config["MAX_CONTENT_LENGTH"] = 50 * 1024 * 1024

# 1ページに表示する結果数
RESULTS_PER_PAGE = 50


def _pagination(current_page: int, total_pages: int, total_results: int, per_page: int):
    """ページ番号ウィンドウ（前後2件＋先頭・最終、省略はNone）と表示範囲を返す"""
    page_numbers: list[int | None] = []
    if total_pages > 1:
        window = {1, total_pages}
        window.update(
            range(
                max(1, current_page - 2),
                min(total_pages, current_page + 2) + 1,
            )
        )
        previous = None
        for number in sorted(window):
            if previous is not None and number - previous > 1:
                page_numbers.append(None)
            page_numbers.append(number)
            previous = number

    page_start = (current_page - 1) * per_page + 1 if total_results else 0
    page_end = min(current_page * per_page, total_results)
    return page_numbers, page_start, page_end


def _highlight(text: str, keyword: str) -> Markup | str:
    """検索キーワードに一致する部分を <mark> で囲む（全体をエスケープしてから囲む）"""
    if not keyword:
        return text
    pattern = re.compile(re.escape(keyword), re.IGNORECASE)
    parts: list[str] = []
    last = 0
    for match in pattern.finditer(text):
        parts.append(str(escape(text[last : match.start()])))
        parts.append(f"<mark>{escape(match.group())}</mark>")
        last = match.end()
    parts.append(str(escape(text[last:])))
    return Markup("".join(parts))


@app.route("/api/tags")
def api_tags():
    """タグ候補をJSONで返す（入力中の文字列に一致するタグを利用数順に最大20件）"""
    normalized = PdfImportService._normalize_tags(request.args.get("q", ""))
    term = normalized[0] if normalized else ""
    with DBSessionManager.session() as session:
        stmt = (
            select(TagModel.name)
            .join(NovelTagModel, NovelTagModel.tag_id == TagModel.id)
            .join(NovelModel, NovelModel.id == NovelTagModel.novel_id)
            .filter(NovelModel.excluded == False)
        )
        if term:
            stmt = stmt.filter(TagModel.name.like(f"%{term}%"))
        tags = session.execute(
            stmt.group_by(TagModel.name)
            .order_by(desc(func.count(NovelTagModel.novel_id)), asc(TagModel.name))
            .limit(20)
        ).scalars().all()
    return jsonify({"tags": tags})


@app.route("/", methods=["GET", "POST"])
@app.route("/search", methods=["GET", "POST"])
def search():
    keyword = request.values.get("q", "").strip()
    sort_order = request.values.get("sort", "desc")
    page = int(request.values.get("page", 1))
    novel_id_filter = request.values.get("novel_id")
    tags_filter_raw = request.values.get("tags", "")
    tag_names_filter = PdfImportService._normalize_tags(tags_filter_raw)
    # 検索対象（未選択の場合は本文のみをデフォルトにする）
    selected_targets = [
        t
        for t in request.values.getlist("targets")
        if t in ("body", "novel_title", "author", "chapter_title")
    ]
    if not selected_targets:
        selected_targets = ["body"]

    search_results = []
    total_pages = 0
    total_results = 0

    with DBSessionManager.session() as session:
        # よく使うタグ（除外されていない小説での利用数が多い順）
        popular_tags = session.execute(
            select(TagModel.name)
            .join(NovelTagModel, NovelTagModel.tag_id == TagModel.id)
            .join(NovelModel, NovelModel.id == NovelTagModel.novel_id)
            .filter(NovelModel.excluded == False)
            .group_by(TagModel.name)
            .order_by(desc(func.count(NovelTagModel.novel_id)), asc(TagModel.name))
            .limit(20)
        ).scalars().all()

        if keyword:
            # キーワードが一致する章IDを集める。
            # 本文一致とタイトル・著者・章タイトル一致を1つのクエリでOR結合すると
            # 巨大なparagraphsとの結合が膨れ上がりTiDBのメモリ制限(8176)を超えるため、
            # 選択された項目ごとに別々に求めてUNIONする
            match_subqueries = []
            if "body" in selected_targets:
                match_subqueries.append(
                    select(ParagraphModel.chapter_id.label("chapter_id"))
                    .filter(ParagraphModel.content.like(f"%{keyword}%"))
                    .distinct()
                )

            title_conditions = []
            if "novel_title" in selected_targets:
                title_conditions.append(NovelModel.title.like(f"%{keyword}%"))
            if "author" in selected_targets:
                title_conditions.append(NovelModel.author.like(f"%{keyword}%"))
            if "chapter_title" in selected_targets:
                title_conditions.append(ChapterModel.title.like(f"%{keyword}%"))
            if title_conditions:
                match_subqueries.append(
                    select(ChapterModel.id.label("chapter_id"))
                    .join(NovelModel, NovelModel.id == ChapterModel.novel_id)
                    .filter(or_(*title_conditions))
                    .distinct()
                )

            if len(match_subqueries) == 1:
                matched_chapter_ids = match_subqueries[0].subquery()
            else:
                matched_chapter_ids = union(*match_subqueries).subquery()

            # タグ絞り込み（複数指定時はすべて含む小説に絞るAND条件）
            tag_novel_subquery = None
            if tag_names_filter:
                tag_novel_subquery = (
                    select(NovelModel.id)
                    .join(NovelTagModel, NovelTagModel.novel_id == NovelModel.id)
                    .join(TagModel, TagModel.id == NovelTagModel.tag_id)
                    .filter(TagModel.name.in_(tag_names_filter))
                    .group_by(NovelModel.id)
                    .having(func.count(distinct(TagModel.name)) == len(tag_names_filter))
                )
            # 1. ページネーション用の「総件数」を取得 (count)
            # 巨大なデータを取得しないので、ここは軽量です
            count_stmt = (
                select(func.count(distinct(ChapterModel.id)))
                .select_from(ChapterModel)
                .join(NovelModel, NovelModel.id == ChapterModel.novel_id)
                .join(
                    matched_chapter_ids,
                    matched_chapter_ids.c.chapter_id == ChapterModel.id,
                )
                .filter(NovelModel.excluded == False)
            )
            if novel_id_filter:
                count_stmt = count_stmt.filter(ChapterModel.novel_id == int(novel_id_filter))
            if tag_novel_subquery is not None:
                count_stmt = count_stmt.filter(NovelModel.id.in_(tag_novel_subquery))
            
            total_results = session.execute(count_stmt).scalar()
            total_pages = ceil(total_results / RESULTS_PER_PAGE) # type: ignore

            # 2. 現在のページに必要な「Chapter.id」だけを取得 (LIMIT / OFFSET)
            # ここでDB側にページネーションを任せるのが最大のポイントです
# 2. 現在のページに必要な「Chapter.id」だけを取得 (LIMIT / OFFSET)
            match sort_order:
                case "desc": 
                    order_by = desc(ChapterModel.posted_at)
                    sort_col = ChapterModel.posted_at # SELECTに追加するため
                case "asc": 
                    order_by = asc(ChapterModel.posted_at)
                    sort_col = ChapterModel.posted_at
                case "id_asc": 
                    order_by = asc(ChapterModel.novel_id)
                    sort_col = ChapterModel.novel_id
                case "random": 
                    order_by = func.random()
                    sort_col = None
                case _:
                    order_by = desc(ChapterModel.posted_at)
                    sort_col = ChapterModel.posted_at

            offset_val = (page - 1) * RESULTS_PER_PAGE
            
            # --- 修正箇所 ---
            # select に ChapterModel.id だけでなく sort_col も含める
            columns_to_select: list[Any] = [ChapterModel.id]
            if sort_col is not None:
                columns_to_select.append(sort_col)

            id_stmt = (
                select(*columns_to_select)
                .distinct()
                .select_from(ChapterModel)
                .join(NovelModel, NovelModel.id == ChapterModel.novel_id)
                .join(
                    matched_chapter_ids,
                    matched_chapter_ids.c.chapter_id == ChapterModel.id,
                )
                .filter(NovelModel.excluded == False)
                .order_by(order_by)
                .limit(RESULTS_PER_PAGE)
                .offset(offset_val)
            )
            if novel_id_filter:
                id_stmt = id_stmt.filter(ChapterModel.novel_id == int(novel_id_filter))
            if tag_novel_subquery is not None:
                id_stmt = id_stmt.filter(NovelModel.id.in_(tag_novel_subquery))

            # 取得時は ID だけが必要なので、r[0] で ID を取り出す（変更なし）
            target_ids = [r[0] for r in session.execute(id_stmt).all()]

            if target_ids:
                # 3. 確定した50件分の詳細データ（本文含む）のみを取得
                # target_ids に絞ることで、DBから転送されるデータ量を劇的に減らせます
                detail_stmt = (
                    select(ChapterModel, ParagraphModel, NovelModel)
                    .join(NovelModel, NovelModel.id == ChapterModel.novel_id)
                    .join(ParagraphModel, ParagraphModel.chapter_id == ChapterModel.id)
                    .filter(ChapterModel.id.in_(target_ids))
                    # 検索ワードにヒットした段落だけを連れてくる
                    .filter(ParagraphModel.content.like(f"%{keyword}%"))
                    .order_by(order_by, asc(ParagraphModel.id))
                )
                
                detail_results = session.execute(detail_stmt).all()

                # 4. データのグルーピング
                grouped_results = {}
                for chapter, paragraph, novel in detail_results:
                    if chapter.id not in grouped_results:
                        grouped_results[chapter.id] = {
                            "chapter": chapter,
                            "novel": novel,
                            "tags": set(),
                            "paragraphs": [],
                        }
                    grouped_results[chapter.id]["paragraphs"].append({"content": paragraph.content})

                # タイトル・著者・章タイトルだけにヒットした章は冒頭段落を抜粋として補う
                missing_ids = [cid for cid in target_ids if cid not in grouped_results]
                if missing_ids:
                    first_paragraph_subquery = (
                        select(
                            ParagraphModel.chapter_id.label("chapter_id"),
                            func.min(ParagraphModel.id).label("min_id"),
                        )
                        .filter(ParagraphModel.chapter_id.in_(missing_ids))
                        .group_by(ParagraphModel.chapter_id)
                        .subquery()
                    )
                    supplementary_stmt = (
                        select(ChapterModel, ParagraphModel, NovelModel)
                        .join(NovelModel, NovelModel.id == ChapterModel.novel_id)
                        .join(
                            first_paragraph_subquery,
                            first_paragraph_subquery.c.chapter_id == ChapterModel.id,
                        )
                        .join(
                            ParagraphModel,
                            ParagraphModel.id == first_paragraph_subquery.c.min_id,
                        )
                        .filter(ChapterModel.id.in_(missing_ids))
                    )
                    for chapter, paragraph, novel in session.execute(
                        supplementary_stmt
                    ).all():
                        grouped_results[chapter.id] = {
                            "chapter": chapter,
                            "novel": novel,
                            "tags": set(),
                            "paragraphs": [{"content": paragraph.content}],
                        }

                # 並び順はID取得時（ソート順）のままに揃える
                grouped_results = {
                    cid: grouped_results[cid]
                    for cid in target_ids
                    if cid in grouped_results
                }

                # タグ情報の取得 (対象のNovel IDに限定)
                target_novel_ids = {res["novel"].id for res in grouped_results.values()}
                tag_stmt = (
                    select(NovelTagModel.novel_id, TagModel.name)
                    .join(TagModel, TagModel.id == NovelTagModel.tag_id)
                    .filter(NovelTagModel.novel_id.in_(target_novel_ids))
                )
                tags_by_novel = {}
                for n_id, t_name in session.execute(tag_stmt).fetchall():
                    tags_by_novel.setdefault(n_id, set()).add(t_name)
                for res in grouped_results.values():
                    res["tags"] = tags_by_novel.get(res["novel"].id, set())

                # 5. フロントエンド用データの整形 (サマリー抽出)
                for res in grouped_results.values():
                    chapter = res["chapter"]
                    novel = res["novel"]
                    
                    # 各段落からキーワード周辺を切り出し
                    for p in res["paragraphs"]:
                        content = p["content"]
                        idx = content.lower().find(keyword.lower())
                        if idx != -1:
                            start = max(idx - 30, 0)
                            end = min(idx + len(keyword) + 200, len(content))
                            p["content"] = content[start:end].replace("\n", " ").strip()
                        else:
                            p["content"] = content[:200] # 万が一見つからない場合
                        p["content"] = _highlight(p["content"], keyword)

                    search_results.append({
                        "novel_id": novel.id,
                        "title": novel.title,
                        "author": novel.author,
                        "tags": sorted(res["tags"]),
                        "chapter": chapter.title,
                        "paragraphs": res["paragraphs"],
                        "source_url": chapter.source_url,
                        "id": chapter.id,
                        "posted_at": chapter.posted_at.strftime("%Y-%m-%d %H:%M"),
                    })

    page_numbers, page_start, page_end = _pagination(
        page, total_pages, total_results, RESULTS_PER_PAGE
    )
    return render_template(
        "search.html",
        results=search_results,
        keyword=keyword,
        sort_order=sort_order,
        current_page=page,
        total_pages=total_pages,
        novel_id=novel_id_filter,
        tags=tags_filter_raw,
        tag_filter_list=tag_names_filter,
        popular_tags=popular_tags,
        selected_targets=selected_targets,
        page_numbers=page_numbers,
        page_start=page_start,
        page_end=page_end,
        total_results=total_results,
    )

@app.route("/exclude", methods=["POST"])
def exclude_novel():
    novel_id = request.form.get("novel_id")
    if novel_id is not None:
        with DBSessionManager.auto_commit_session() as session:
            novel_service = NovelService(session)
            novel_service.exclude_novel(int(novel_id))

        # Ajax時はJSONを返し、画面遷移なしで結果を更新できるようにする
        if request.headers.get("X-Requested-With") == "XMLHttpRequest":
            return jsonify({"ok": True, "novel_id": int(novel_id)})

    # 元の検索結果ページにリダイレクト
    return redirect(request.referrer or "/")

@app.route("/restore_novel", methods=["POST"])
def restore_novel():
    novel_id = request.form.get("novel_id")
    if novel_id is not None:
        with DBSessionManager.auto_commit_session() as session:
            novel_service = NovelService(session)
            novel_service.restore_novel(int(novel_id))

    # 除外一覧ページにリダイレクト
    return redirect(request.referrer or "/excluded_novels")

# @app.route("/novel_favorites", methods=["POST"])
# def novel_favorites():
#     novel_id = request.form.get("novel_id")
#     tags = request.form.get("tags")
#     if novel_id is not None:
#         with DBSessionManager.auto_commit_session() as session:
#             novel_favorite_service = NovelFavoriteService(session)
#             novel_favorite_service.favorite(int(novel_id), tags)

#     # 元の検索結果ページにリダイレクト
#     return redirect(request.referrer)

@app.route("/chapter/<int:id>", methods=["GET"])
def show_chapter(id):
    app.logger.debug("chapter")
    # Chapterのデータをデータベースから取得
    with DBSessionManager.session() as session:
        chapter_service = ChapterService(session)
        chapter = chapter_service.get_by_id(id)

    # 該当の章が見つからない場合は404エラーを返す
    # if chapter is None:
    #     abort(404)
        if chapter is not None and chapter.paragraphs is not None:
            chapter.content = break_text_by_punctuation(chapter.paragraphs)
        # app.logger.debug(chapter.content)

    # 取得した章をテンプレートに渡して表示
    return render_template("chapter.html", chapter=chapter)

@app.route("/excluded_novels")
def excluded_novels():
    """
    除外された小説一覧を表示する（キーワード検索・ページング付き）
    """
    keyword = request.values.get("q", "").strip()
    page = int(request.values.get("page", 1))
    offset_val = (page - 1) * RESULTS_PER_PAGE

    with DBSessionManager.session() as session:
        novel_service = NovelService(session)
        novels, total_results = novel_service.search_excluded_novels(
            keyword, RESULTS_PER_PAGE, offset_val
        )

    total_pages = ceil(total_results / RESULTS_PER_PAGE)
    page_numbers, page_start, page_end = _pagination(
        page, total_pages, total_results, RESULTS_PER_PAGE
    )
    return render_template(
        "excluded_novels.html",
        novels=novels,
        keyword=keyword,
        current_page=page,
        total_pages=total_pages,
        page_numbers=page_numbers,
        page_start=page_start,
        page_end=page_end,
        total_results=total_results,
    )

def _render_pdf_upload(error=None, form=None, result=None, status=200):
    if form is None:
        form = {
            "title": "",
            "author": "",
            "description": "",
            "tags": "",
            "pages_per_chapter": "10",
            "layout": "horizontal",
        }
    return (
        render_template("pdf_upload.html", error=error, form=form, result=result),
        status,
    )


@app.errorhandler(413)
def handle_pdf_too_large(error):
    return _render_pdf_upload(
        error="ファイルサイズが大きすぎます（上限50MB）。", status=413
    )


@app.route("/pdf_upload", methods=["GET", "POST"])
def pdf_upload():
    if request.method == "GET":
        return _render_pdf_upload()

    form = {
        "title": request.form.get("title", ""),
        "author": request.form.get("author", ""),
        "description": request.form.get("description", ""),
        "tags": request.form.get("tags", ""),
        "pages_per_chapter": request.form.get("pages_per_chapter", "10"),
        "layout": request.form.get("layout", "horizontal"),
    }

    try:
        pages_per_chapter = int(form["pages_per_chapter"])
    except (TypeError, ValueError):
        return _render_pdf_upload(
            error="1章あたりのページ数は数値で指定してください。", form=form, status=400
        )

    uploaded = request.files.get("pdf_file")
    if uploaded is None or not uploaded.filename:
        return _render_pdf_upload(
            error="PDFファイルを選択してください。", form=form, status=400
        )
    if not uploaded.filename.lower().endswith(".pdf"):
        return _render_pdf_upload(
            error="PDFファイル（.pdf）を選択してください。", form=form, status=400
        )

    try:
        with DBSessionManager.auto_commit_session() as session:
            result = PdfImportService(session).import_pdf(
                uploaded.read(),
                filename=uploaded.filename,
                title=form["title"],
                author=form["author"],
                description=form["description"],
                tags=form["tags"],
                pages_per_chapter=pages_per_chapter,
                is_vertical=form["layout"] == "vertical",
            )
    except ValueError as e:
        return _render_pdf_upload(error=str(e), form=form, status=400)
    except Exception:
        app.logger.exception("PDFの登録に失敗しました")
        return _render_pdf_upload(
            error="PDFの登録に失敗しました。しばらくしてからもう一度お試しください。",
            form=form,
            status=500,
        )

    return _render_pdf_upload(form=form, result=result)


def break_text_by_punctuation(paragraphs: list[ParagraphModel]) -> str:
    text = ""
    for paragraph in paragraphs:
        # 句読点（。や、）で文章を区切り、改行を挿入する
        # ここでは「。」や「,」の後に改行を挿入する
        text += re.sub(r"([。」])", r"\1\n", paragraph.content)
    return text


if __name__ == "__main__":
    app.run(debug=True)
