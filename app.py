import json
import re
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any
from flask import Flask, jsonify, redirect, request, render_template
from markupsafe import Markup, escape
from sqlalchemy import and_, case, distinct, func, or_, select, union, desc, asc
from math import ceil
from db.db_session_manager import DBSessionManager
from util.text_normalize import term_variants
from models import ChapterHistoryModel, ChapterModel
from models.chapter_favorite_model import ChapterFavoriteModel
from models.novel_model import NovelModel
from models.novel_tag_model import NovelTagModel
from models.paragraph_model import ParagraphModel
from models.tag_model import TagModel
from repositories.services.chapter_service import ChapterService
from repositories.services.app_setting_service import AppSettingService
from repositories.services.excluded_tag_service import ExcludedTagService
# from repositories.services.novel_favorite_service import NovelFavoriteService
from repositories.services.novel_favorite_service import NovelFavoriteService
from repositories.services.novel_service import NovelService
from repositories.services.search_author_service import SearchAuthorService
from repositories.services.pixiv_author_service import PixivAuthorService
from repositories.services.search_tag_service import SearchTagService
from repositories.services.mhtml_import_service import (
    MhtmlImportService,
    MhtmlWorkFileFailure,
)
from repositories.services.pdf_import_service import PdfImportService, PdfWorkFileFailure
from shared.enums.site import Site

# Flask アプリケーションの初期化a
app = Flask(__name__)

# PDFアップロードの上限サイズ（50MB）
app.config["MAX_CONTENT_LENGTH"] = 50 * 1024 * 1024

def _results_per_page(session) -> int:
    """1ページに表示する結果数（設定画面で変更可能。未設定時は既定値50）"""
    return AppSettingService(session).get_int("results_per_page")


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


def _highlight(text: str, keyword: str | list[str]) -> Markup | str:
    """検索キーワードに一致する部分を <mark> で囲む（全体をエスケープしてから囲む）"""
    keywords = [keyword] if isinstance(keyword, str) else list(keyword)
    keywords = [k for k in keywords if k]
    if not keywords:
        return text
    # 長い表記から優先的に囲むよう、語は長さの降順で並べる
    keywords.sort(key=len, reverse=True)
    pattern = re.compile(
        "|".join(re.escape(k) for k in keywords), re.IGNORECASE
    )
    parts: list[str] = []
    last = 0
    for match in pattern.finditer(text):
        parts.append(str(escape(text[last : match.start()])))
        parts.append(f'<mark class="keyword-hit">{escape(match.group())}</mark>')
        last = match.end()
    parts.append(str(escape(text[last:])))
    return Markup("".join(parts))


def _local_format_label(source_url: str) -> str:
    """ローカル小説の登録形式をsource_urlのプレフィックスから表示名にする"""
    if source_url.startswith("pdfwork:"):
        return "PDF（一括）"
    if source_url.startswith("pdf:"):
        return "PDF"
    if source_url.startswith("mhtmlwork:"):
        return "MHTML（一括）"
    if source_url.startswith("mhtml:"):
        return "MHTML"
    if source_url.startswith("html:"):
        return "HTML"
    return "ローカル"


def _extra_novel_filters(origin_filter: str, author_filter: str, favorites_only: bool):
    """対象範囲・著者名・お気に入りの絞り込み条件を返す"""
    conditions = []
    _site_by_origin = {
        "nocturne": Site.NOCTURNE.value,
        "pixiv": Site.PIXIV.value,
        "kakuyomu": Site.KAKUYOMU.value,
    }
    if origin_filter in _site_by_origin:
        conditions.append(NovelModel.site == _site_by_origin[origin_filter])
    elif origin_filter == "local":
        conditions.append(NovelModel.site == Site.LOCAL.value)
    elif origin_filter == "web":
        conditions.append(NovelModel.site != Site.LOCAL.value)
    if author_filter:
        conditions.append(NovelModel.author.like(f"%{author_filter}%"))
    if favorites_only:
        conditions.append(
            ChapterModel.id.in_(select(ChapterFavoriteModel.chapter_id))
        )
    return conditions


def _like_any_variant(column, variants: list[str]):
    """カラムが候補のいずれかの表記を含むことを示す条件を作る"""
    return or_(*(column.like(f"%{variant}%") for variant in variants))


def _combine_term_conditions(conditions: list, match_mode: str):
    """語ごとの条件をAND（すべて含む）／OR（いずれかを含む）で結合する"""
    if match_mode == "or":
        return or_(*conditions)
    return and_(*conditions)


def _stale_duplicate_ids(session) -> list[int]:
    """
    重複グループ内で表示対象でない（古い側の）小説ID一覧を返す。

    グループは duplicate_of_id を持つ小説とその正（先登録の小説）で構成され、
    除外・削除されていないメンバーのうち最終更新日時が最も新しい1つ（同点時は
    IDの小さい方）だけが表示対象になる。
    """
    duplicate_rows = session.execute(
        select(NovelModel.id, NovelModel.duplicate_of_id).where(
            NovelModel.duplicate_of_id.is_not(None)
        )
    ).all()
    if not duplicate_rows:
        return []
    root_ids = {row.duplicate_of_id for row in duplicate_rows}
    member_rows = session.execute(
        select(
            NovelModel.id,
            NovelModel.duplicate_of_id,
            NovelModel.last_posted_at,
            NovelModel.excluded,
            NovelModel.deleted,
        ).where(
            or_(
                NovelModel.id.in_(root_ids),
                NovelModel.duplicate_of_id.is_not(None),
            )
        )
    ).all()
    groups: dict[int, list] = {}
    for member in member_rows:
        root_id = member.duplicate_of_id if member.duplicate_of_id is not None else member.id
        groups.setdefault(root_id, []).append(member)
    stale_ids: list[int] = []
    for members in groups.values():
        candidates = [m for m in members if not m.excluded and not m.deleted]
        if not candidates:
            continue
        visible = max(candidates, key=lambda m: (m.last_posted_at, -m.id))
        stale_ids.extend(m.id for m in members if m.id != visible.id)
    return stale_ids


def _find_first_variant(text: str, variants: list[str]) -> tuple[int, int]:
    """テキスト中に最初に現れる表記の位置と長さを返す（無ければ -1, 0）"""
    lowered = text.lower()
    best_idx = -1
    best_len = 0
    for variant in variants:
        idx = lowered.find(variant.lower())
        if idx != -1 and (
            best_idx == -1 or idx < best_idx or (idx == best_idx and len(variant) > best_len)
        ):
            best_idx = idx
            best_len = len(variant)
    return best_idx, best_len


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
    # 対象範囲（すべて／Web／ローカル）と著者名・お気に入りの絞り込み
    origin_filter = request.values.get("origin", "all")
    if origin_filter not in ("all", "web", "local", "nocturne", "pixiv", "kakuyomu"):
        origin_filter = "all"
    author_filter = request.values.get("author", "").strip()
    favorites_only = request.values.get("favorites") in ("1", "true", "on")
    if novel_id_filter:
        # 専用ページでは小説タイトル・著者名の対象とタグ絞り込みは使わない
        selected_targets = [
            t for t in selected_targets if t in ("body", "chapter_title")
        ] or ["body"]
        tag_names_filter = []
        origin_filter = "all"
        author_filter = ""
        favorites_only = False

    # 複数語の検索（空白区切り、最大4語）と言い回しの結合方法
    match_mode = request.values.get("match", "and")
    if match_mode not in ("and", "or"):
        match_mode = "and"
    search_terms = keyword.split()[:4]
    search_term_variants = [term_variants(term) for term in search_terms]

    search_results = []
    total_pages = 0
    total_results = 0
    novel_filter_title = None
    novel_is_local = False
    history_results = []
    history_total = 0
    history_searched = False
    stale_duplicate_ids: list[int] = []
    favorite_tag_suggestions: list[tuple[str, int]] = []
    favorite_authors: list[tuple[str, int]] = []

    with DBSessionManager.session() as session:
        results_per_page = _results_per_page(session)
        if novel_id_filter:
            try:
                _novel_row = session.execute(
                    select(NovelModel.title, NovelModel.site).where(
                        NovelModel.id == int(novel_id_filter)
                    )
                ).first()
                if _novel_row is not None:
                    novel_filter_title = _novel_row[0]
                    novel_is_local = _novel_row[1] == Site.LOCAL.value
            except ValueError:
                novel_filter_title = None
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

        if not novel_id_filter:
            favorite_authors = (
                NovelFavoriteService(session).list_chapter_favorite_authors_with_counts()
            )

        if keyword:
            # キーワードが一致する章IDを集める。
            # 本文一致とタイトル・著者・章タイトル一致を1つのクエリでOR結合すると
            # 巨大なparagraphsとの結合が膨れ上がりTiDBのメモリ制限(8176)を超えるため、
            # 選択された項目ごとに別々に求めてUNIONする
            # 絞り込み条件を先に用意し、一致検索の段階で適用して走査対象を絞る
            if not novel_id_filter:
                stale_duplicate_ids = _stale_duplicate_ids(session)
            tag_novel_subquery = None
            if tag_names_filter:
                tag_novel_subquery = (
                    select(NovelModel.id)
                    .join(NovelTagModel, NovelTagModel.novel_id == NovelModel.id)
                    .join(TagModel, TagModel.id == NovelTagModel.tag_id)
                    .filter(TagModel.name.in_(tag_names_filter))
                )

            # 絞り込みが無い場合は結合を増やさず、本文単独の走査に戻す
            _has_narrowing_filter = bool(
                novel_id_filter
                or tag_names_filter
                or author_filter
                or origin_filter != "all"
                or favorites_only
            )

            def _pushdown_filters(stmt):
                if not _has_narrowing_filter:
                    return stmt
                stmt = stmt.filter(NovelModel.excluded == False)
                if novel_id_filter:
                    stmt = stmt.filter(
                        ChapterModel.novel_id == int(novel_id_filter)
                    )
                if stale_duplicate_ids:
                    stmt = stmt.filter(NovelModel.id.notin_(stale_duplicate_ids))
                if tag_novel_subquery is not None:
                    stmt = stmt.filter(NovelModel.id.in_(tag_novel_subquery))
                for _cond in _extra_novel_filters(
                    origin_filter, author_filter, favorites_only
                ):
                    stmt = stmt.filter(_cond)
                return stmt

            match_subqueries = []
            if "body" in selected_targets:
                if match_mode == "and" and len(search_term_variants) > 1:
                    # AND検索では「同じ段落に全語」ではなく「同じ章に全語（別段落でも可）」
                    # 1回のスキャンで章ごとに各語の有無を数え、すべて含む章だけを残す
                    _having_conditions = [
                        func.sum(
                            case(
                                (
                                    _like_any_variant(
                                        ParagraphModel.content, variants
                                    ),
                                    1,
                                ),
                                else_=0,
                            )
                        )
                        > 0
                        for variants in search_term_variants
                    ]
                    _body_stmt = select(
                        ParagraphModel.chapter_id.label("chapter_id")
                    )
                    if _has_narrowing_filter:
                        _body_stmt = _body_stmt.join(
                            ChapterModel,
                            ChapterModel.id == ParagraphModel.chapter_id,
                        ).join(NovelModel, NovelModel.id == ChapterModel.novel_id)
                    _body_stmt = _body_stmt.group_by(
                        ParagraphModel.chapter_id
                    ).having(*_having_conditions)
                    match_subqueries.append(_pushdown_filters(_body_stmt))
                else:
                    _body_term_conditions = [
                        _like_any_variant(ParagraphModel.content, variants)
                        for variants in search_term_variants
                    ]
                    _body_stmt = select(
                        ParagraphModel.chapter_id.label("chapter_id")
                    )
                    if _has_narrowing_filter:
                        _body_stmt = _body_stmt.join(
                            ChapterModel,
                            ChapterModel.id == ParagraphModel.chapter_id,
                        ).join(NovelModel, NovelModel.id == ChapterModel.novel_id)
                    _body_stmt = _body_stmt.filter(
                        _combine_term_conditions(_body_term_conditions, match_mode)
                    ).distinct()
                    match_subqueries.append(_pushdown_filters(_body_stmt))

            _title_fields = []
            if "novel_title" in selected_targets:
                _title_fields.append(NovelModel.title)
            if "author" in selected_targets:
                _title_fields.append(NovelModel.author)
            if "chapter_title" in selected_targets:
                _title_fields.append(ChapterModel.title)
            if _title_fields:
                _per_term_title_conditions = [
                    or_(
                        *(
                            _like_any_variant(field, variants)
                            for field in _title_fields
                        )
                    )
                    for variants in search_term_variants
                ]
                match_subqueries.append(
                    _pushdown_filters(
                        select(ChapterModel.id.label("chapter_id"))
                        .join(NovelModel, NovelModel.id == ChapterModel.novel_id)
                        .filter(
                            _combine_term_conditions(
                                _per_term_title_conditions, match_mode
                            )
                        )
                        .distinct()
                    )
                )

            if len(match_subqueries) == 1:
                _matched_stmt = match_subqueries[0]
            else:
                _matched_stmt = union(*match_subqueries)
            matched_chapter_ids = _matched_stmt.subquery()

            # 一致する章IDを一度だけ取得し、件数とページ取得で使い回す。
            # 件数が多い場合は従来通りサブクエリ結合に切り替える。
            _matched_ids = [row[0] for row in session.execute(_matched_stmt).all()]
            use_materialized_matched = len(_matched_ids) <= 20000
            # 1. ページネーション用の「総件数」を取得 (count)
            # 巨大なデータを取得しないので、ここは軽量です
            count_stmt = (
                select(func.count(distinct(ChapterModel.id)))
                .select_from(ChapterModel)
                .join(NovelModel, NovelModel.id == ChapterModel.novel_id)
                .filter(NovelModel.excluded == False)
            )
            if use_materialized_matched:
                count_stmt = count_stmt.filter(ChapterModel.id.in_(_matched_ids))
            else:
                count_stmt = count_stmt.join(
                    matched_chapter_ids,
                    matched_chapter_ids.c.chapter_id == ChapterModel.id,
                )
            if novel_id_filter:
                count_stmt = count_stmt.filter(ChapterModel.novel_id == int(novel_id_filter))
            if stale_duplicate_ids:
                count_stmt = count_stmt.filter(NovelModel.id.notin_(stale_duplicate_ids))
            if tag_novel_subquery is not None:
                count_stmt = count_stmt.filter(NovelModel.id.in_(tag_novel_subquery))
            for _extra_condition in _extra_novel_filters(
                origin_filter, author_filter, favorites_only
            ):
                count_stmt = count_stmt.filter(_extra_condition)
            
            total_results = session.execute(count_stmt).scalar()
            total_pages = ceil(total_results / results_per_page) # type: ignore

            # 2. 現在のページに必要な「Chapter.id」だけを取得 (LIMIT / OFFSET)
            # ここでDB側にページネーションを任せるのが最大のポイントです
# 2. 現在のページに必要な「Chapter.id」だけを取得 (LIMIT / OFFSET)
            match sort_order:
                case "desc":
                    order_by = (desc(ChapterModel.posted_at),)
                    sort_col = ChapterModel.posted_at # SELECTに追加するため
                case "asc":
                    order_by = (asc(ChapterModel.posted_at),)
                    sort_col = ChapterModel.posted_at
                case "id_asc":
                    order_by = (
                        asc(ChapterModel.novel_id),
                        asc(ChapterModel.posted_at),
                    )
                    sort_col = ChapterModel.novel_id
                case "id_desc":
                    order_by = (
                        desc(ChapterModel.novel_id),
                        asc(ChapterModel.posted_at),
                    )
                    sort_col = ChapterModel.novel_id
                case "random":
                    order_by = (func.random(),)
                    sort_col = None
                case _:
                    order_by = (desc(ChapterModel.posted_at),)
                    sort_col = ChapterModel.posted_at

            offset_val = (page - 1) * results_per_page

            # --- 修正箇所 ---
            # select に ChapterModel.id だけでなく sort_col も含める
            columns_to_select: list[Any] = [ChapterModel.id]
            if sort_col is not None:
                columns_to_select.append(sort_col)
            if sort_order in ("id_asc", "id_desc"):
                # 第二キーの投稿日時も選択リストに含め、DISTINCTと両立させる
                columns_to_select.append(ChapterModel.posted_at)

            id_stmt = (
                select(*columns_to_select)
                .distinct()
                .select_from(ChapterModel)
                .join(NovelModel, NovelModel.id == ChapterModel.novel_id)
                .filter(NovelModel.excluded == False)
                .order_by(*order_by)
                .limit(results_per_page)
                .offset(offset_val)
            )
            if use_materialized_matched:
                id_stmt = id_stmt.filter(ChapterModel.id.in_(_matched_ids))
            else:
                id_stmt = id_stmt.join(
                    matched_chapter_ids,
                    matched_chapter_ids.c.chapter_id == ChapterModel.id,
                )
            if novel_id_filter:
                id_stmt = id_stmt.filter(ChapterModel.novel_id == int(novel_id_filter))
            if stale_duplicate_ids:
                id_stmt = id_stmt.filter(NovelModel.id.notin_(stale_duplicate_ids))
            for _extra_condition in _extra_novel_filters(
                origin_filter, author_filter, favorites_only
            ):
                id_stmt = id_stmt.filter(_extra_condition)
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
                    # いずれかの検索語（表記ゆれ含む）にヒットした段落だけを連れてくる
                    .filter(
                        or_(
                            *(
                                _like_any_variant(
                                    ParagraphModel.content, variants
                                )
                                for variants in search_term_variants
                            )
                        )
                    )
                    .order_by(*order_by, asc(ParagraphModel.id))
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
                    grouped_results[chapter.id]["paragraphs"].append(
                        {"content": paragraph.content}
                    )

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
                    _flat_variants = [
                        v for variants in search_term_variants for v in variants
                    ]
                    for p in res["paragraphs"]:
                        content = p["content"]
                        idx, match_len = _find_first_variant(content, _flat_variants)
                        if idx != -1:
                            start = max(idx - 30, 0)
                            end = min(idx + match_len + 200, len(content))
                            p["content"] = content[start:end].replace("\n", " ").strip()
                        else:
                            p["content"] = content[:200] # 万が一見つからない場合
                        p["content"] = _highlight(p["content"], _flat_variants)

                    search_results.append({
                        "novel_id": novel.id,
                        "title": novel.title,
                        "author": novel.author,
                        "site": novel.site,
                        "tags": sorted(res["tags"]),
                        "chapter": chapter.title,
                        "paragraphs": res["paragraphs"],
                        "paragraph_overflow_count": max(
                            0, len(res["paragraphs"]) - 3
                        ),
                        "source_url": chapter.source_url,
                        "id": chapter.id,
                        "posted_at": chapter.posted_at.strftime("%Y-%m-%d %H:%M"),
                    })

        elif novel_id_filter:
            # 小説で絞り込み中はキーワードが無くてもその小説の全章を閲覧できる
            try:
                browse_novel_id = int(novel_id_filter)
            except ValueError:
                browse_novel_id = None

            if browse_novel_id is not None:
                total_results = session.execute(
                    select(func.count(distinct(ChapterModel.id)))
                    .select_from(ChapterModel)
                    .join(NovelModel, NovelModel.id == ChapterModel.novel_id)
                    .filter(
                        NovelModel.excluded == False,
                        ChapterModel.novel_id == browse_novel_id,
                    )
                ).scalar() or 0
                total_pages = ceil(total_results / results_per_page)

                if sort_order == "asc":
                    browse_order = asc(ChapterModel.posted_at)
                elif sort_order == "random":
                    browse_order = func.random()
                elif sort_order == "id_asc":
                    browse_order = asc(ChapterModel.id)
                else:
                    browse_order = desc(ChapterModel.posted_at)

                chapters = session.execute(
                    select(ChapterModel)
                    .join(NovelModel, NovelModel.id == ChapterModel.novel_id)
                    .filter(
                        NovelModel.excluded == False,
                        ChapterModel.novel_id == browse_novel_id,
                    )
                    .order_by(browse_order)
                    .limit(results_per_page)
                    .offset((page - 1) * results_per_page)
                ).scalars().all()

                if chapters:
                    browse_novel = chapters[0].novel
                    browse_tag_names = sorted(
                        session.execute(
                            select(TagModel.name)
                            .join(NovelTagModel, NovelTagModel.tag_id == TagModel.id)
                            .filter(NovelTagModel.novel_id == browse_novel_id)
                        ).scalars().all()
                    )
                    chapter_ids = [chapter.id for chapter in chapters]
                    first_paragraph_subquery = (
                        select(
                            ParagraphModel.chapter_id.label("chapter_id"),
                            func.min(ParagraphModel.id).label("min_id"),
                        )
                        .filter(ParagraphModel.chapter_id.in_(chapter_ids))
                        .group_by(ParagraphModel.chapter_id)
                        .subquery()
                    )
                    first_paragraphs = {
                        chapter_id: content
                        for chapter_id, content in session.execute(
                            select(ParagraphModel.chapter_id, ParagraphModel.content)
                            .join(
                                first_paragraph_subquery,
                                ParagraphModel.id == first_paragraph_subquery.c.min_id,
                            )
                        ).all()
                    }
                    for chapter in chapters:
                        snippet = (
                            first_paragraphs.get(chapter.id, "")[:200]
                            .replace("\n", " ")
                            .strip()
                        )
                        search_results.append(
                            {
                                "novel_id": browse_novel.id,
                                "title": browse_novel.title,
                                "author": browse_novel.author,
                                "site": browse_novel.site,
                                "tags": browse_tag_names,
                                "chapter": chapter.title,
                                "paragraphs": [{"content": snippet}] if snippet else [],
                                "paragraph_overflow_count": 0,
                                "source_url": chapter.source_url,
                                "id": chapter.id,
                                "posted_at": chapter.posted_at.strftime("%Y-%m-%d %H:%M"),
                            }
                        )
                    _browse_favorite_tags = NovelFavoriteService(
                        session
                    ).get_tags_by_chapter_ids(chapter_ids)
                    for _result in search_results:
                        _result["favorite_tags"] = sorted(
                            _browse_favorite_tags.get(_result["id"], [])
                        )
                        _result["is_favorite"] = _result["id"] in _browse_favorite_tags

        # 旧版（履歴）の検索。現在版で0件のときは自動で、そうでないときは history=1 のときだけ実行する
        history_searched = bool(
            keyword
            and (
                request.values.get("history") in ("1", "true")
                or total_results == 0
            )
        )
        if history_searched:
            _history_per_term_conditions = [
                or_(
                    _like_any_variant(ChapterHistoryModel.content, variants),
                    _like_any_variant(ChapterHistoryModel.title, variants),
                )
                for variants in search_term_variants
            ]
            _history_conditions = [
                NovelModel.excluded == False,
                _combine_term_conditions(_history_per_term_conditions, match_mode),
            ]
            if stale_duplicate_ids:
                _history_conditions.append(NovelModel.id.notin_(stale_duplicate_ids))
            _history_conditions.extend(
                _extra_novel_filters(origin_filter, author_filter, favorites_only)
            )
            if novel_id_filter:
                _history_conditions.append(
                    ChapterModel.novel_id == int(novel_id_filter)
                )
            history_total = (
                session.execute(
                    select(func.count(ChapterHistoryModel.id))
                    .select_from(ChapterHistoryModel)
                    .join(
                        ChapterModel,
                        ChapterModel.id == ChapterHistoryModel.chapter_id,
                    )
                    .join(NovelModel, NovelModel.id == ChapterModel.novel_id)
                    .filter(*_history_conditions)
                ).scalar()
                or 0
            )
            _history_rows = session.execute(
                select(ChapterHistoryModel, ChapterModel, NovelModel)
                .join(ChapterModel, ChapterModel.id == ChapterHistoryModel.chapter_id)
                .join(NovelModel, NovelModel.id == ChapterModel.novel_id)
                .filter(*_history_conditions)
                .order_by(desc(ChapterHistoryModel.id))
                .limit(50)
            ).all()
            _flat_variants = [
                v for variants in search_term_variants for v in variants
            ]
            for _history, _chapter, _novel in _history_rows:
                _content = _history.content or ""
                _idx, _match_len = _find_first_variant(_content, _flat_variants)
                if _idx != -1:
                    _start = max(_idx - 30, 0)
                    _snippet = _content[_start : _idx + _match_len + 200]
                else:
                    _snippet = _content[:200]
                history_results.append(
                    {
                        "novel_id": _novel.id,
                        "novel_title": _novel.title,
                        "chapter_id": _chapter.id,
                        "chapter_title": _history.title,
                        "history_id": _history.id,
                        "saved_at": _history.created_at,
                        "snippet": _highlight(
                            _snippet.replace("\n", " ").strip(), _flat_variants
                        ),
                    }
                )

        if search_results:
            _favorite_service = NovelFavoriteService(session)
            _favorite_tags_by_chapter = _favorite_service.get_tags_by_chapter_ids(
                {r["id"] for r in search_results}
            )
            favorite_tag_suggestions = [
                (name, count)
                for name, count in _favorite_service.list_chapter_tags_with_counts()
                if name != _favorite_service.query.DEFAULT_TAG_NAME
            ][:12]
            for _result in search_results:
                _result["favorite_tags"] = sorted(
                    _favorite_tags_by_chapter.get(_result["id"], [])
                )
                _result["is_favorite"] = _result["id"] in _favorite_tags_by_chapter

    page_numbers, page_start, page_end = _pagination(
        page, total_pages, int(total_results or 0), results_per_page
    )
    return render_template(
        "search.html",
        results=search_results,
        keyword=keyword,
        sort_order=sort_order,
        current_page=page,
        total_pages=total_pages,
        novel_id=novel_id_filter,
        novel_filter_title=novel_filter_title,
        tags=tags_filter_raw,
        tag_filter_list=tag_names_filter,
        popular_tags=popular_tags,
        selected_targets=selected_targets,
        page_numbers=page_numbers,
        page_start=page_start,
        page_end=page_end,
        total_results=total_results,
        history_results=history_results,
        history_total=history_total,
        history_searched=history_searched,
        novel_is_local=novel_is_local,
        match_mode=match_mode,
        favorite_tag_suggestions=favorite_tag_suggestions,
        favorite_authors=favorite_authors,
        origin_filter=origin_filter,
        author_filter=author_filter,
        favorites_only=favorites_only,
    )

@app.route("/novel_delete", methods=["POST"])
def delete_local_novel():
    """ローカル小説（PDF/MHTML登録分）を関連データごと削除する。"""
    novel_id = request.form.get("novel_id")
    deleted = False
    if novel_id is not None:
        try:
            novel_id_int = int(novel_id)
        except ValueError:
            return redirect(request.referrer or "/")
        with DBSessionManager.auto_commit_session() as session:
            deleted = NovelService(session).delete_local_novel(novel_id_int)

        if request.headers.get("X-Requested-With") == "XMLHttpRequest":
            return jsonify({"ok": True, "novel_id": novel_id_int, "deleted": deleted})

    # 管理画面からの削除後はその画面へ戻し、それ以外（小説専用ページ）はトップへ戻る
    referrer = request.referrer or "/"
    return redirect(referrer if "/local_novels" in referrer else "/")


@app.route("/local_novels")
def local_novels():
    """ローカル小説（PDF/MHTML登録分）の一覧・検索・削除を行う管理画面。"""
    keyword = request.values.get("q", "").strip()
    sort_order = request.values.get("sort", "created_desc")
    if sort_order not in ("created_desc", "created_asc", "title_asc", "updated_desc"):
        sort_order = "created_desc"
    page = int(request.values.get("page", 1))

    with DBSessionManager.session() as session:
        per_page = _results_per_page(session)
        stmt = (
            select(NovelModel)
            .where(NovelModel.site == Site.LOCAL.value)
        )
        if keyword:
            like = f"%{keyword}%"
            stmt = stmt.where(
                or_(NovelModel.title.like(like), NovelModel.author.like(like))
            )

        total_results = (
            session.execute(select(func.count()).select_from(stmt.subquery())).scalar()
            or 0
        )

        if sort_order == "created_asc":
            order_by = (NovelModel.created_at.asc(), NovelModel.id.asc())
        elif sort_order == "title_asc":
            order_by = (NovelModel.title.asc(), NovelModel.id.asc())
        elif sort_order == "updated_desc":
            order_by = (NovelModel.updated_at.desc(), NovelModel.id.desc())
        else:
            order_by = (NovelModel.created_at.desc(), NovelModel.id.desc())

        novels = (
            session.execute(
                stmt.order_by(*order_by).limit(per_page).offset((page - 1) * per_page)
            )
            .scalars()
            .all()
        )

        results = []
        if novels:
            novel_ids = [novel.id for novel in novels]
            chapter_counts = {
                novel_id: count
                for novel_id, count in session.execute(
                    select(ChapterModel.novel_id, func.count(ChapterModel.id))
                    .filter(ChapterModel.novel_id.in_(novel_ids))
                    .group_by(ChapterModel.novel_id)
                ).all()
            }
            first_chapter_ids = {
                novel_id: chapter_id
                for novel_id, chapter_id in session.execute(
                    select(ChapterModel.novel_id, func.min(ChapterModel.id))
                    .filter(ChapterModel.novel_id.in_(novel_ids))
                    .group_by(ChapterModel.novel_id)
                ).all()
            }
            for novel in novels:
                results.append(
                    {
                        "novel_id": novel.id,
                        "title": novel.title,
                        "author": novel.author,
                        "format_label": _local_format_label(novel.source_url),
                        "created_at": novel.created_at,
                        "updated_at": novel.updated_at,
                        "chapter_count": chapter_counts.get(novel.id, 0),
                        "first_chapter_id": first_chapter_ids.get(novel.id),
                    }
                )

    total_pages = ceil(total_results / per_page) if total_results else 0
    page_numbers, page_start, page_end = _pagination(
        page, total_pages, total_results, per_page
    )
    return render_template(
        "local_novels.html",
        results=results,
        keyword=keyword,
        sort_order=sort_order,
        current_page=page,
        total_pages=total_pages,
        total_results=total_results,
        page_numbers=page_numbers,
        page_start=page_start,
        page_end=page_end,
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

@app.route("/novel_favorites/toggle", methods=["POST"])
def toggle_novel_favorite():
    chapter_id = request.form.get("chapter_id")
    if chapter_id is not None:
        try:
            chapter_id_int = int(chapter_id)
        except ValueError:
            return redirect(request.referrer or "/")
        with DBSessionManager.auto_commit_session() as session:
            favorited = NovelFavoriteService(session).toggle_chapter(
                chapter_id_int,
                PdfImportService._normalize_tags(request.form.get("tags", "")),
            )
        if request.headers.get("X-Requested-With") == "XMLHttpRequest":
            return jsonify(
                {"ok": True, "chapter_id": chapter_id_int, "favorited": favorited}
            )
        return redirect(request.referrer or "/")
    return redirect(request.referrer or "/")


@app.route("/chapter_favorites/tags", methods=["POST"])
def set_chapter_favorite_tags():
    chapter_id = request.form.get("chapter_id")
    if chapter_id is not None:
        try:
            chapter_id_int = int(chapter_id)
        except ValueError:
            return redirect(request.referrer or "/favorites")
        with DBSessionManager.auto_commit_session() as session:
            NovelFavoriteService(session).set_chapter_tags(
                chapter_id_int,
                PdfImportService._normalize_tags(request.form.get("tags", "")),
            )
    return redirect(request.referrer or "/favorites")


@app.route("/chapter_favorites/remove_novel", methods=["POST"])
def remove_chapter_favorites_for_novel():
    novel_id = request.form.get("novel_id")
    if novel_id is not None:
        try:
            novel_id_int = int(novel_id)
        except ValueError:
            return redirect(request.referrer or "/favorites")
        with DBSessionManager.auto_commit_session() as session:
            NovelFavoriteService(session).remove_chapter_favorites_for_novel(
                novel_id_int
            )
    return redirect(request.referrer or "/favorites")


@app.route("/favorites")
def favorites():
    keyword = request.values.get("q", "").strip()
    match_mode = request.values.get("match", "and")
    if match_mode not in ("and", "or"):
        match_mode = "and"
    search_terms = keyword.split()[:4]
    sort_order = request.values.get("sort", "fav_desc")
    if sort_order not in ("fav_desc", "fav_asc", "posted_desc", "title_asc"):
        sort_order = "fav_desc"
    page = int(request.values.get("page", 1))
    author_filter = request.values.get("author", "").strip()
    tab = request.values.get("tab", "chapters")
    if tab not in ("chapters", "works"):
        tab = "chapters"
    novel_id_filter = None
    if tab == "chapters":
        try:
            novel_id_filter = int(request.values.get("novel_id", ""))
        except ValueError:
            novel_id_filter = None

    favorite_tags_filter: list[str] = []
    for value in request.values.getlist("favorite_tags"):
        for tag_name in PdfImportService._normalize_tags(value):
            if tag_name not in favorite_tags_filter:
                favorite_tags_filter.append(tag_name)

    with DBSessionManager.session() as session:
        per_page = _results_per_page(session)
        service = NovelFavoriteService(session)
        if tab == "works":
            results, total_results = service.list_novels_from_chapter_favorites(
                search_terms, match_mode, favorite_tags_filter, sort_order, page, per_page, author_filter
            )
            all_favorite_tags = service.list_chapter_tags_with_novel_counts()
            favorite_authors = service.list_novel_favorite_authors_with_counts()
        else:
            results, total_results = service.list_chapter_favorites(
                search_terms,
                match_mode,
                favorite_tags_filter,
                sort_order,
                page,
                per_page,
                novel_id_filter,
                author_filter,
            )
            all_favorite_tags = service.list_chapter_tags_with_counts()
            favorite_authors = service.list_chapter_favorite_authors_with_counts()

    total_pages = ceil(total_results / per_page) if total_results else 0
    page_numbers, page_start, page_end = _pagination(
        page, total_pages, total_results, per_page
    )
    return render_template(
        "favorites.html",
        results=results,
        keyword=keyword,
        sort_order=sort_order,
        match_mode=match_mode,
        favorite_tags_filter=favorite_tags_filter,
        all_favorite_tags=all_favorite_tags,
        current_page=page,
        total_pages=total_pages,
        total_results=total_results,
        page_numbers=page_numbers,
        page_start=page_start,
        page_end=page_end,
        tab=tab,
        novel_id_filter=novel_id_filter,
        author_filter=author_filter,
        favorite_authors=favorite_authors,
    )

def _split_display_paragraphs(text: str) -> list[str]:
    """
    保存時の分割（500字チャンク）を戻し、元の改行で表示用の段落に分ける。

    元のHTML抽出テキストでは意味的な段落が改行や全角スペースの連続で
    区切られているため、改行と2文字以上の空白の連続で分割する。
    行頭・行末の空白は取り除く（字下げはCSSで行う）。
    """
    paragraphs: list[str] = []
    for line in text.splitlines():
        for segment in re.split(r"[ \t　]{2,}", line):
            segment = segment.strip()
            if segment:
                paragraphs.append(segment)
    return paragraphs


@app.route("/chapter/<int:id>", methods=["GET"])
def show_chapter(id):
    app.logger.debug("chapter")
    # Chapterのデータをデータベースから取得
    with DBSessionManager.session() as session:
        chapter_service = ChapterService(session)
        chapter = chapter_service.get_by_id(id)

        paragraphs = (
            _split_display_paragraphs(
                "".join(paragraph.content for paragraph in chapter.paragraphs)
            )
            if chapter is not None and chapter.paragraphs is not None
            else []
        )
        # 検索結果から開いた場合はキーワードに一致した箇所を目立たせる
        keyword_query = request.values.get("q", "").strip()
        if keyword_query and paragraphs:
            keyword_variants = [
                variant
                for term in keyword_query.split()[:4]
                for variant in term_variants(term)
            ]
            if keyword_variants:
                paragraphs = [_highlight(p, keyword_variants) for p in paragraphs]

        histories = []
        novel_deleted = False
        novel_excluded = False
        is_favorite = False
        if chapter is not None:
            is_favorite = bool(
                NovelFavoriteService(session)
                .get_tags_by_chapter_ids([chapter.id])
                .get(chapter.id)
            )
            if chapter.novel is not None:
                novel_deleted = bool(chapter.novel.deleted)
                novel_excluded = bool(chapter.novel.excluded)
            histories = [
                {
                    "id": history.id,
                    "title": history.title,
                    "created_at": history.created_at,
                    "posted_at": history.posted_at,
                    "chars": len(history.content or ""),
                }
                for history in session.query(ChapterHistoryModel)
                .filter(ChapterHistoryModel.chapter_id == chapter.id)
                .order_by(ChapterHistoryModel.id.asc())
                .all()
            ]

    # 取得した章をテンプレートに渡して表示
    return render_template(
        "chapter.html",
        chapter=chapter,
        paragraphs=paragraphs,
        histories=histories,
        novel_deleted=novel_deleted,
        novel_excluded=novel_excluded,
        is_favorite=is_favorite,
    )


@app.route("/chapter/<int:id>/history/<int:history_id>", methods=["GET"])
def show_chapter_history(id, history_id):
    with DBSessionManager.session() as session:
        history = session.get(ChapterHistoryModel, history_id)
        if history is None or history.chapter_id != id:
            return render_template(
                "chapter_history.html", history=None, chapter=None, paragraphs=[]
            ), 404

        chapter = session.get(ChapterModel, id)
        novel_title = chapter.novel.title if chapter is not None and chapter.novel else None
        novel_deleted = bool(chapter.novel.deleted) if chapter is not None and chapter.novel else False
        novel_excluded = bool(chapter.novel.excluded) if chapter is not None and chapter.novel else False
        paragraphs = _split_display_paragraphs(history.content or "")

        prev_history_id = (
            session.query(ChapterHistoryModel.id)
            .filter(
                ChapterHistoryModel.chapter_id == id,
                ChapterHistoryModel.id < history_id,
            )
            .order_by(ChapterHistoryModel.id.desc())
            .first()
        )
        next_history_id = (
            session.query(ChapterHistoryModel.id)
            .filter(
                ChapterHistoryModel.chapter_id == id,
                ChapterHistoryModel.id > history_id,
            )
            .order_by(ChapterHistoryModel.id.asc())
            .first()
        )

    return render_template(
        "chapter_history.html",
        history=history,
        chapter=chapter,
        novel_title=novel_title,
        novel_deleted=novel_deleted,
        novel_excluded=novel_excluded,
        paragraphs=paragraphs,
        prev_history_id=prev_history_id[0] if prev_history_id else None,
        next_history_id=next_history_id[0] if next_history_id else None,
    )

@app.route("/author")
def author_novels():
    """著者名に一致する小説の一覧を表示する"""
    author_name = request.values.get("author", "").strip()
    try:
        page = int(request.values.get("page", 1))
    except ValueError:
        page = 1
    if page < 1:
        page = 1

    results = []
    total_results = 0
    total_pages = 0
    with DBSessionManager.session() as session:
        per_page = _results_per_page(session)
        if author_name:
            stale_ids = _stale_duplicate_ids(session)
            filters = [
                NovelModel.author == author_name,
                NovelModel.excluded == False,
                NovelModel.deleted == False,
            ]
            if stale_ids:
                filters.append(NovelModel.id.notin_(stale_ids))
            total_results = (
                session.execute(
                    select(func.count(NovelModel.id)).where(*filters)
                ).scalar()
                or 0
            )
            total_pages = ceil(total_results / per_page) if total_results else 0
            novels = (
                session.execute(
                    select(NovelModel)
                    .where(*filters)
                    .order_by(desc(NovelModel.last_posted_at), desc(NovelModel.id))
                    .limit(per_page)
                    .offset((page - 1) * per_page)
                )
                .scalars()
                .all()
            )
            novel_ids = [novel.id for novel in novels]
            chapter_counts: dict[int, int] = {}
            tags_by_novel: dict[int, list[str]] = {}
            if novel_ids:
                chapter_counts = {
                    novel_id: count
                    for novel_id, count in session.execute(
                        select(ChapterModel.novel_id, func.count(ChapterModel.id))
                        .where(ChapterModel.novel_id.in_(novel_ids))
                        .group_by(ChapterModel.novel_id)
                    ).all()
                }
                for novel_id, tag_name in session.execute(
                    select(NovelTagModel.novel_id, TagModel.name)
                    .join(TagModel, TagModel.id == NovelTagModel.tag_id)
                    .where(NovelTagModel.novel_id.in_(novel_ids))
                ).all():
                    tags_by_novel.setdefault(novel_id, []).append(tag_name)
            results = [
                {
                    "novel": novel,
                    "chapter_count": chapter_counts.get(novel.id, 0),
                    "tags": sorted(tags_by_novel.get(novel.id, [])),
                    "last_posted_at": novel.last_posted_at.strftime("%Y-%m-%d %H:%M")
                    if novel.last_posted_at
                    else "",
                }
                for novel in novels
            ]
        page_numbers, page_start, page_end = _pagination(
            page, total_pages, total_results, per_page
        )

    return render_template(
        "author.html",
        author_name=author_name,
        results=results,
        total_results=total_results,
        total_pages=total_pages,
        current_page=page,
        page_numbers=page_numbers,
        page_start=page_start,
        page_end=page_end,
    )


@app.route("/excluded_novels")
def excluded_novels():
    """
    除外された小説一覧を表示する（キーワード検索・ページング付き）
    """
    keyword = request.values.get("q", "").strip()
    page = int(request.values.get("page", 1))

    with DBSessionManager.session() as session:
        results_per_page = _results_per_page(session)
        offset_val = (page - 1) * results_per_page
        novel_service = NovelService(session)
        novels, total_results = novel_service.search_excluded_novels(
            keyword, results_per_page, offset_val
        )
        excluded_tag_service = ExcludedTagService(session)
        excluded_tags = excluded_tag_service.get_all()
        favorite_authors = (
            NovelFavoriteService(session).list_chapter_favorite_authors_with_counts()
        )
        # 各小説について、現在の除外タグに一致する理由（あれば）を求める
        excluded_reasons: dict[int, str | None] = {}
        for novel in novels:
            novel_tag_names = [novel_tag.tag.name for novel_tag in novel.novel_tags]
            matched = excluded_tag_service.find_matching_tag(
                novel_tag_names, excluded_tags
            )
            excluded_reasons[novel.id] = matched[1] if matched else None

    total_pages = ceil(total_results / results_per_page)
    page_numbers, page_start, page_end = _pagination(
        page, total_pages, total_results, results_per_page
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
        excluded_tags=excluded_tags,
        excluded_reasons=excluded_reasons,
        favorite_authors=favorite_authors,
    )


@app.route("/excluded_tags/create", methods=["POST"])
def create_excluded_tag():
    name = request.form.get("name", "").strip()
    if name:
        with DBSessionManager.auto_commit_session() as session:
            ExcludedTagService(session).add(name)
    return redirect(request.referrer or "/excluded_novels")


@app.route("/excluded_tags/delete", methods=["POST"])
def delete_excluded_tag():
    tag_id = request.form.get("tag_id")
    if tag_id is not None:
        try:
            tag_id_int = int(tag_id)
        except ValueError:
            return redirect(request.referrer or "/excluded_novels")
        with DBSessionManager.auto_commit_session() as session:
            ExcludedTagService(session).delete(tag_id_int)
    return redirect(request.referrer or "/excluded_novels")


@app.route("/search_targets")
def search_targets():
    """収集対象（検索タグ・検索著者・pixiv著者）の管理画面"""
    keyword = request.values.get("q", "").strip()
    with DBSessionManager.session() as session:
        tags = SearchTagService(session).get_all(keyword)
        authors = SearchAuthorService(session).get_all(keyword)
        pixiv_authors = PixivAuthorService(session).get_all(keyword)
    return render_template(
        "search_targets.html",
        keyword=keyword,
        search_tags=tags,
        search_authors=authors,
        pixiv_authors=pixiv_authors,
    )


def _search_target_form_id() -> int | None:
    try:
        return int(request.form.get("id", ""))
    except ValueError:
        return None


def _add_search_target(service):
    name = request.form.get("name", "").strip()
    if name:
        service.add(name)
    return redirect(request.referrer or "/search_targets")


def _toggle_search_target(service):
    target_id = _search_target_form_id()
    if target_id is not None:
        enabled = request.form.get("enabled") == "1"
        service.set_enabled(target_id, enabled)
    return redirect(request.referrer or "/search_targets")


def _delete_search_target(service):
    target_id = _search_target_form_id()
    if target_id is not None:
        service.delete(target_id)
    return redirect(request.referrer or "/search_targets")


@app.route("/search_tags/create", methods=["POST"])
def create_search_tag():
    with DBSessionManager.auto_commit_session() as session:
        return _add_search_target(SearchTagService(session))


@app.route("/search_tags/toggle", methods=["POST"])
def toggle_search_tag():
    with DBSessionManager.auto_commit_session() as session:
        return _toggle_search_target(SearchTagService(session))


@app.route("/search_tags/delete", methods=["POST"])
def delete_search_tag():
    with DBSessionManager.auto_commit_session() as session:
        return _delete_search_target(SearchTagService(session))


@app.route("/search_authors/create", methods=["POST"])
def create_search_author():
    with DBSessionManager.auto_commit_session() as session:
        return _add_search_target(SearchAuthorService(session))


@app.route("/search_authors/toggle", methods=["POST"])
def toggle_search_author():
    with DBSessionManager.auto_commit_session() as session:
        return _toggle_search_target(SearchAuthorService(session))


@app.route("/search_authors/delete", methods=["POST"])
def delete_search_author():
    with DBSessionManager.auto_commit_session() as session:
        return _delete_search_target(SearchAuthorService(session))


def _extract_pixiv_user_id(text: str) -> int | None:
    """ユーザーIDとして入力された文字列（URLでも可）から数値IDを取り出す"""
    text = text.strip()
    if text.isdigit():
        return int(text)
    match = re.search(r"(?:users/|member\.php\?id=|id=)(\d+)", text)
    return int(match.group(1)) if match else None


def _fetch_pixiv_author_name(user_id: int) -> str:
    """pixiv APIから著者名を取得する（失敗時は空文字を返し、登録自体は継続する）"""
    try:
        from pixivpy3 import AppPixivAPI

        from util.env_config_loader import EnvConfigLoader

        api = AppPixivAPI()
        api.auth(refresh_token=EnvConfigLoader.get_variable("PIXIV_REFRESH_TOKEN"))
        detail = api.user_detail(user_id)
        user = detail.get("user") if isinstance(detail, dict) else None
        return (user or {}).get("name") or ""
    except Exception:
        return ""


@app.route("/pixiv_authors/create", methods=["POST"])
def create_pixiv_author():
    user_id = _extract_pixiv_user_id(request.form.get("user_id", ""))
    if user_id is None or user_id <= 0:
        return redirect(request.referrer or "/search_targets")
    name = request.form.get("name", "").strip()
    if not name:
        name = _fetch_pixiv_author_name(user_id)
    with DBSessionManager.auto_commit_session() as session:
        PixivAuthorService(session).add(user_id, name)
    return redirect(request.referrer or "/search_targets")


@app.route("/pixiv_authors/toggle", methods=["POST"])
def toggle_pixiv_author():
    with DBSessionManager.auto_commit_session() as session:
        return _toggle_search_target(PixivAuthorService(session))


@app.route("/pixiv_authors/delete", methods=["POST"])
def delete_pixiv_author():
    with DBSessionManager.auto_commit_session() as session:
        return _delete_search_target(PixivAuthorService(session))


@app.route("/settings")
def settings_page():
    """アプリケーション設定の画面（DBで管理する設定値を編集する）"""
    with DBSessionManager.session() as session:
        service = AppSettingService(session)
        values = service.get_all()
        allowed_x_restricts = service.get_allowed_x_restricts()
        foreign_filter_enabled = service.get_bool(
            "pixiv_foreign_language_filter_enabled"
        )
    return render_template(
        "settings.html",
        values=values,
        allowed_x_restricts=allowed_x_restricts,
        foreign_filter_enabled=foreign_filter_enabled,
    )


def _bounded_int(form, key: str, default: int, minimum: int, maximum: int) -> str:
    try:
        value = int(form.get(key, ""))
    except ValueError:
        value = default
    return str(max(minimum, min(maximum, value)))


@app.route("/settings/save", methods=["POST"])
def save_settings():
    allowed = [
        value
        for value in request.form.getlist("allowed_x_restrict")
        if value in ("0", "1", "2")
    ]
    if not allowed:
        allowed = ["1"]
    values = {
        "pixiv_tag_search_pages": _bounded_int(
            request.form, "pixiv_tag_search_pages", 3, 1, 20
        ),
        "pixiv_author_search_pages": _bounded_int(
            request.form, "pixiv_author_search_pages", 1, 1, 20
        ),
        "pixiv_author_backfill_max_pages": _bounded_int(
            request.form, "pixiv_author_backfill_max_pages", 100, 1, 500
        ),
        "pixiv_api_interval_seconds": str(
            min(10.0, max(0.0, _bounded_float_value()))
        ),
        "pixiv_allowed_x_restricts": ",".join(allowed),
        "pixiv_foreign_language_filter_enabled": (
            "true" if request.form.get("pixiv_foreign_language_filter_enabled") else "false"
        ),
        "results_per_page": _bounded_int(
            request.form, "results_per_page", 50, 1, 200
        ),
        "pdf_preview_ttl_seconds": _bounded_int(
            request.form, "pdf_preview_ttl_seconds", 3600, 60, 86400
        ),
        "nocturne_tag_search_pages": _bounded_int(
            request.form, "nocturne_tag_search_pages", 1, 1, 20
        ),
        "nocturne_author_search_pages": _bounded_int(
            request.form, "nocturne_author_search_pages", 1, 0, 100
        ),
    }
    with DBSessionManager.auto_commit_session() as session:
        AppSettingService(session).set_many(values)
    return redirect("/settings")


def _bounded_float_value() -> float:
    try:
        return float(request.form.get("pixiv_api_interval_seconds", ""))
    except ValueError:
        return 1.0


# PDFプレビュー用の一時保存（アップロードされたPDFを登録確定まで保持する）
_PREVIEW_DIR = Path(tempfile.gettempdir()) / "novel_vault_pdf_previews"
_PREVIEW_TOKEN_RE = re.compile(r"^[0-9a-f]{32}$")


def _pdf_preview_ttl_seconds() -> int:
    """PDFプレビューの保持時間（設定画面で変更可能。取得できない場合は既定値3600）"""
    try:
        with DBSessionManager.session() as session:
            return AppSettingService(session).get_int("pdf_preview_ttl_seconds")
    except Exception:
        return 3600


def _sweep_old_previews() -> None:
    now = time.time()
    ttl_seconds = _pdf_preview_ttl_seconds()
    try:
        files = list(_PREVIEW_DIR.glob("*"))
    except OSError:
        return
    for path in files:
        try:
            if now - path.stat().st_mtime > ttl_seconds:
                path.unlink(missing_ok=True)
        except OSError:
            continue


def _save_pdf_preview(pdf_bytes: bytes, filename: str) -> str:
    _PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
    _sweep_old_previews()
    token = uuid.uuid4().hex
    (_PREVIEW_DIR / f"{token}.pdf").write_bytes(pdf_bytes)
    (_PREVIEW_DIR / f"{token}.json").write_text(
        json.dumps({"filename": filename}), encoding="utf-8"
    )
    return token


def _delete_pdf_preview(token: str) -> None:
    if not _PREVIEW_TOKEN_RE.match(token):
        return
    for suffix in (".pdf", ".json"):
        (_PREVIEW_DIR / f"{token}{suffix}").unlink(missing_ok=True)


def _load_pdf_preview(token: str) -> tuple[bytes, str] | None:
    if not _PREVIEW_TOKEN_RE.match(token):
        return None
    pdf_path = _PREVIEW_DIR / f"{token}.pdf"
    meta_path = _PREVIEW_DIR / f"{token}.json"
    if not pdf_path.exists() or not meta_path.exists():
        return None
    try:
        filename = json.loads(meta_path.read_text(encoding="utf-8")).get("filename", "")
        return pdf_path.read_bytes(), filename
    except (OSError, ValueError):
        return None


def _upload_page_data():
    """アップロード画面用の既存ローカル小説・著者候補・人気タグをまとめて取得する"""
    with DBSessionManager.session() as session:
        local_rows = (
            session.query(NovelModel)
            .filter(NovelModel.site == Site.LOCAL.value)
            .order_by(NovelModel.created_at.desc())
            .all()
        )

        local_novels = []
        if local_rows:
            local_ids = [novel.id for novel in local_rows]
            chapter_counts = {
                novel_id: count
                for novel_id, count in session.execute(
                    select(ChapterModel.novel_id, func.count(ChapterModel.id))
                    .filter(ChapterModel.novel_id.in_(local_ids))
                    .group_by(ChapterModel.novel_id)
                ).all()
            }
            tags_by_novel: dict[int, set[str]] = {}
            for novel_id, tag_name in session.execute(
                select(NovelTagModel.novel_id, TagModel.name)
                .join(TagModel, TagModel.id == NovelTagModel.tag_id)
                .filter(NovelTagModel.novel_id.in_(local_ids))
            ).fetchall():
                tags_by_novel.setdefault(novel_id, set()).add(tag_name)

            for novel in local_rows:
                local_novels.append(
                    {
                        "novel_id": novel.id,
                        "title": novel.title,
                        "author": novel.author,
                        "description": novel.description,
                        "tags": sorted(tags_by_novel.get(novel.id, [])),
                        "chapter_count": chapter_counts.get(novel.id, 0),
                        "format_label": _local_format_label(novel.source_url),
                    }
                )

        author_suggestions = (
            session.execute(
                select(NovelModel.author)
                .where(NovelModel.author != "")
                .group_by(NovelModel.author)
                .order_by(desc(func.count(NovelModel.id)), asc(NovelModel.author))
                .limit(50)
            )
            .scalars()
            .all()
        )
        tag_suggestions = (
            session.execute(
                select(TagModel.name)
                .join(NovelTagModel, NovelTagModel.tag_id == TagModel.id)
                .join(NovelModel, NovelModel.id == NovelTagModel.novel_id)
                .filter(NovelModel.excluded == False)
                .group_by(TagModel.name)
                .order_by(desc(func.count(NovelTagModel.novel_id)), asc(TagModel.name))
                .limit(20)
            )
            .scalars()
            .all()
        )
        return local_novels, author_suggestions, tag_suggestions


def _render_pdf_upload(
    error=None,
    form=None,
    result=None,
    preview=None,
    work_result=None,
    local_novels=None,
    author_suggestions=None,
    tag_suggestions=None,
    status=200,
):
    if form is None:
        form = {
            "title": "",
            "author": "",
            "description": "",
            "tags": "",
            "pages_per_chapter": "10",
            "layout": "horizontal",
        }
    if local_novels is None or author_suggestions is None or tag_suggestions is None:
        _local_novels, _authors, _tags = _upload_page_data()
        local_novels = _local_novels if local_novels is None else local_novels
        author_suggestions = _authors if author_suggestions is None else author_suggestions
        tag_suggestions = _tags if tag_suggestions is None else tag_suggestions
    return (
        render_template(
            "pdf_upload.html",
            error=error,
            form=form,
            result=result,
            preview=preview,
            work_result=work_result,
            local_novels=local_novels,
            author_suggestions=author_suggestions,
            tag_suggestions=tag_suggestions,
        ),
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

    # 登録確定（プレビューで一時保存したPDFから登録する）
    if request.form.get("action") == "confirm":
        token = request.form.get("preview_token", "")
        loaded = _load_pdf_preview(token)
        if loaded is None:
            return _render_pdf_upload(
                error="プレビューの有効期限が切れました。もう一度PDFをアップロードしてください。",
                form=form,
                status=400,
            )
        pdf_bytes, stored_filename = loaded
        try:
            with DBSessionManager.auto_commit_session() as session:
                result = PdfImportService(session).import_pdf(
                    pdf_bytes,
                    filename=stored_filename,
                    title=form["title"],
                    author=form["author"],
                    description=form["description"],
                    tags=form["tags"],
                    pages_per_chapter=pages_per_chapter,
                    is_vertical=form["layout"] == "vertical",
                )
        except ValueError as e:
            _delete_pdf_preview(token)
            return _render_pdf_upload(error=str(e), form=form, status=400)
        except Exception:
            _delete_pdf_preview(token)
            app.logger.exception("PDFの登録に失敗しました")
            return _render_pdf_upload(
                error="PDFの登録に失敗しました。しばらくしてからもう一度お試しください。",
                form=form,
                status=500,
            )

        _delete_pdf_preview(token)
        return _render_pdf_upload(form=form, result=result)

    # プレビュー（テキスト抽出と章分割プランだけ見せて、まだ登録しない）
    uploaded_files = [
        f for f in request.files.getlist("pdf_file") if f is not None and f.filename
    ]
    if not uploaded_files:
        return _render_pdf_upload(
            error="PDFファイルを選択してください。", form=form, status=400
        )

    # 既存作品への追加（続編など）はプレビューを経由せず、そのまま登録する
    if request.form.get("register_target") == "existing":
        try:
            existing_novel_id = int(request.form.get("existing_novel_id", ""))
        except ValueError:
            return _render_pdf_upload(
                error="追加先の作品を選択してください。", form=form, status=400
            )

        accepted_existing: list[tuple[bytes, str]] = []
        existing_failures: list[PdfWorkFileFailure] = []
        for uploaded_file in uploaded_files:
            filename = uploaded_file.filename or ""
            if filename.lower().endswith(".pdf"):
                accepted_existing.append((uploaded_file.read(), filename))
            else:
                existing_failures.append(
                    PdfWorkFileFailure(
                        filename=filename,
                        error="PDFファイル（.pdf）を選択してください。",
                    )
                )
        try:
            with DBSessionManager.auto_commit_session() as session:
                existing_work_result = PdfImportService(session).import_pdf_to_existing(
                    existing_novel_id,
                    accepted_existing,
                    description=form["description"],
                    tags=form["tags"],
                    pages_per_chapter=pages_per_chapter,
                    is_vertical=form["layout"] == "vertical",
                )
        except ValueError as e:
            return _render_pdf_upload(error=str(e), form=form, status=400)
        except Exception:
            app.logger.exception("PDFの追加登録に失敗しました")
            return _render_pdf_upload(
                error="PDFの追加登録に失敗しました。しばらくしてからもう一度お試しください。",
                form=form,
                status=500,
            )

        existing_work_result.failures = existing_failures + existing_work_result.failures
        return _render_pdf_upload(form=form, work_result=existing_work_result)

    # 複数ファイルは同一作品としてまとめて登録する（プレビューは経由しない）
    if len(uploaded_files) > 1:
        accepted: list[tuple[bytes, str]] = []
        failures: list[PdfWorkFileFailure] = []
        for uploaded_file in uploaded_files:
            filename = uploaded_file.filename or ""
            if filename.lower().endswith(".pdf"):
                accepted.append((uploaded_file.read(), filename))
            else:
                failures.append(
                    PdfWorkFileFailure(
                        filename=filename,
                        error="PDFファイル（.pdf）を選択してください。",
                    )
                )
        try:
            with DBSessionManager.auto_commit_session() as session:
                work_result = PdfImportService(session).import_pdf_work(
                    accepted,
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
            app.logger.exception("PDFの一括登録に失敗しました")
            return _render_pdf_upload(
                error="PDFの一括登録に失敗しました。しばらくしてからもう一度お試しください。",
                form=form,
                status=500,
            )

        work_result.failures = failures + work_result.failures
        return _render_pdf_upload(form=form, work_result=work_result)

    uploaded = uploaded_files[0]
    uploaded_filename = uploaded.filename or ""
    if not uploaded_filename.lower().endswith(".pdf"):
        return _render_pdf_upload(
            error="PDFファイル（.pdf）を選択してください。", form=form, status=400
        )

    pdf_bytes = uploaded.read()
    is_vertical = form["layout"] == "vertical"
    try:
        with DBSessionManager.session() as session:
            extracted = PdfImportService(session).preview_pdf(
                pdf_bytes, is_vertical=is_vertical
            )
    except ValueError as e:
        return _render_pdf_upload(error=str(e), form=form, status=400)
    except Exception:
        app.logger.exception("PDFのプレビュー作成に失敗しました")
        return _render_pdf_upload(
            error="PDFのプレビュー作成に失敗しました。しばらくしてからもう一度お試しください。",
            form=form,
            status=500,
        )

    token = _save_pdf_preview(pdf_bytes, uploaded_filename)
    plans = []
    for start, end in PdfImportService.plan_chapters(
        extracted.pages, pages_per_chapter
    ):
        if not any(page.strip() for page in extracted.pages[start:end]):
            continue
        plans.append({"number": len(plans) + 1, "start": start + 1, "end": end})

    first_page = next((page for page in extracted.pages if page.strip()), "")
    preview = {
        "token": token,
        "filename": uploaded_filename,
        "title": PdfImportService.resolve_title(
            form["title"], extracted.title, uploaded_filename
        ),
        "author": (form["author"] or "").strip() or extracted.author,
        "is_vertical": is_vertical,
        "page_count": extracted.page_count,
        "total_chars": extracted.total_chars,
        "plans": plans,
        "sample_text": first_page[:1000],
        "sample_truncated": len(first_page) > 1000,
    }
    return _render_pdf_upload(form=form, preview=preview)


def _render_mhtml_upload(
    error=None,
    form=None,
    result=None,
    work_result=None,
    local_novels=None,
    author_suggestions=None,
    tag_suggestions=None,
    status=200,
):
    if form is None:
        form = {"title": "", "author": "", "description": "", "tags": ""}
    if local_novels is None or author_suggestions is None or tag_suggestions is None:
        _local_novels, _authors, _tags = _upload_page_data()
        local_novels = _local_novels if local_novels is None else local_novels
        author_suggestions = _authors if author_suggestions is None else author_suggestions
        tag_suggestions = _tags if tag_suggestions is None else tag_suggestions
    return (
        render_template(
            "mhtml_upload.html",
            error=error,
            form=form,
            result=result,
            work_result=work_result,
            local_novels=local_novels,
            author_suggestions=author_suggestions,
            tag_suggestions=tag_suggestions,
        ),
        status,
    )


@app.route("/mhtml_upload", methods=["GET", "POST"])
def mhtml_upload():
    if request.method == "GET":
        return _render_mhtml_upload()

    form = {
        "title": request.form.get("title", ""),
        "author": request.form.get("author", ""),
        "description": request.form.get("description", ""),
        "tags": request.form.get("tags", ""),
    }

    uploaded_files = [
        f for f in request.files.getlist("mhtml_file") if f is not None and f.filename
    ]
    if not uploaded_files:
        return _render_mhtml_upload(
            error="MHTML / HTMLファイルを選択してください。", form=form, status=400
        )

    # 既存作品への追加（続編など）はそのまま登録する
    if request.form.get("register_target") == "existing":
        try:
            existing_novel_id = int(request.form.get("existing_novel_id", ""))
        except ValueError:
            return _render_mhtml_upload(
                error="追加先の作品を選択してください。", form=form, status=400
            )

        accepted_existing_mhtml: list[tuple[bytes, str]] = []
        existing_mhtml_failures: list[MhtmlWorkFileFailure] = []
        for uploaded_file in uploaded_files:
            filename = uploaded_file.filename or ""
            if filename.lower().endswith((".mhtml", ".mht", ".html", ".htm")):
                accepted_existing_mhtml.append((uploaded_file.read(), filename))
            else:
                existing_mhtml_failures.append(
                    MhtmlWorkFileFailure(
                        filename=filename,
                        error="MHTMLファイル（.mhtml / .mht）またはHTMLファイル（.html / .htm）を選択してください。",
                    )
                )
        try:
            with DBSessionManager.auto_commit_session() as session:
                existing_mhtml_work_result = MhtmlImportService(
                    session
                ).import_mhtml_to_existing(
                    existing_novel_id,
                    accepted_existing_mhtml,
                    description=form["description"],
                    tags=form["tags"],
                )
        except ValueError as e:
            return _render_mhtml_upload(error=str(e), form=form, status=400)
        except Exception:
            app.logger.exception("MHTMLの追加登録に失敗しました")
            return _render_mhtml_upload(
                error="MHTMLの追加登録に失敗しました。しばらくしてからもう一度お試しください。",
                form=form,
                status=500,
            )

        existing_mhtml_work_result.failures = (
            existing_mhtml_failures + existing_mhtml_work_result.failures
        )
        return _render_mhtml_upload(form=form, work_result=existing_mhtml_work_result)

    # 複数ファイルは同一作品としてまとめて登録する
    if len(uploaded_files) > 1:
        accepted_mhtml: list[tuple[bytes, str]] = []
        mhtml_failures: list[MhtmlWorkFileFailure] = []
        for uploaded_file in uploaded_files:
            filename = uploaded_file.filename or ""
            if filename.lower().endswith((".mhtml", ".mht", ".html", ".htm")):
                accepted_mhtml.append((uploaded_file.read(), filename))
            else:
                mhtml_failures.append(
                    MhtmlWorkFileFailure(
                        filename=filename,
                        error="MHTMLファイル（.mhtml / .mht）またはHTMLファイル（.html / .htm）を選択してください。",
                    )
                )
        try:
            with DBSessionManager.auto_commit_session() as session:
                mhtml_work_result = MhtmlImportService(session).import_mhtml_work(
                    accepted_mhtml,
                    title=form["title"],
                    author=form["author"],
                    description=form["description"],
                    tags=form["tags"],
                )
        except ValueError as e:
            return _render_mhtml_upload(error=str(e), form=form, status=400)
        except Exception:
            app.logger.exception("MHTMLの一括登録に失敗しました")
            return _render_mhtml_upload(
                error="MHTMLの一括登録に失敗しました。しばらくしてからもう一度お試しください。",
                form=form,
                status=500,
            )

        mhtml_work_result.failures = mhtml_failures + mhtml_work_result.failures
        return _render_mhtml_upload(form=form, work_result=mhtml_work_result)

    uploaded = uploaded_files[0]
    uploaded_filename = uploaded.filename or ""
    if not uploaded_filename.lower().endswith((".mhtml", ".mht", ".html", ".htm")):
        return _render_mhtml_upload(
            error="MHTMLファイル（.mhtml / .mht）またはHTMLファイル（.html / .htm）を選択してください。",
            form=form,
            status=400,
        )

    try:
        with DBSessionManager.auto_commit_session() as session:
            result = MhtmlImportService(session).import_mhtml(
                uploaded.read(),
                filename=uploaded_filename,
                title=form["title"],
                author=form["author"],
                description=form["description"],
                tags=form["tags"],
            )
    except ValueError as e:
        return _render_mhtml_upload(error=str(e), form=form, status=400)
    except Exception:
        app.logger.exception("MHTMLの登録に失敗しました")
        return _render_mhtml_upload(
            error="MHTMLの登録に失敗しました。しばらくしてからもう一度お試しください。",
            form=form,
            status=500,
        )

    return _render_mhtml_upload(form=form, result=result)


if __name__ == "__main__":
    app.run(debug=True)
