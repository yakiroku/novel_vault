import logging
from datetime import datetime

from dotenv import load_dotenv

from db.db_session_manager import DBSessionManager
from repositories.services.chapter_service import ChapterService
from repositories.services.excluded_tag_service import ExcludedTagService
from repositories.services.novel_service import NovelService
from scrapes.scraper_factory import ScraperFactory
from search.novel_search_factory import NovelSearchFactory
from settings import LOCAL_TZ
from shared.enums.search_target import SearchTarget

# ログの設定
logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)


def main():
    logger.info("小説の検索を開始します。")
    # ノクターンランク検索
    nocturne_ranked_search = NovelSearchFactory.create_searcher(SearchTarget.NOCTURNE_RANKED)
    logger.info("ノクターンランク検索を実行中...")
    nocturne_ranked_search_list = nocturne_ranked_search.fetch_novel_list()
    logger.info(
        f"ノクターンランク検索で {len(nocturne_ranked_search_list)} 件の小説を取得しました。"
    )

    # ノクターンタグ検索
    nocturne_tag_search = NovelSearchFactory.create_searcher(SearchTarget.NOCTURNE_TAG)
    logger.info("ノクターンタグ検索を実行中...")
    nocturne_tag_search_list = nocturne_tag_search.fetch_novel_list()
    logger.info(f"ノクターンタグ検索で {len(nocturne_tag_search_list)} 件の小説を取得しました。")

    # ノクターンWEEKタグ検索
    nocturne_weekly_tag_search = NovelSearchFactory.create_searcher(
        SearchTarget.NOCTURNE_WEEKLY_TAG
    )
    logger.info("ノクターンタグWEEK検索を実行中...")
    nocturne_weekly_tag_search_list = nocturne_weekly_tag_search.fetch_novel_list()
    logger.info(
        f"ノクターンタグWEEK検索で {len(nocturne_weekly_tag_search_list)} 件の小説を取得しました。"
    )

    # ノクターン作者検索
    nocturne_author_search = NovelSearchFactory.create_searcher(
        SearchTarget.NOCTURNE_AUTHOR
    )
    logger.info("ノクターン作者検索を実行中...")
    nocturne_author_search_list = nocturne_author_search.fetch_novel_list()
    logger.info(
        f"ノクターン作者検索で {len(nocturne_author_search_list)} 件の小説を取得しました。"
    )
    # pixivタグ検索（収集タグを共用する）
    # 認証エラー等が起きてもノクターン側の収集を止めないよう、失敗時はスキップする
    try:
        pixiv_tag_search = NovelSearchFactory.create_searcher(SearchTarget.PIXIV_TAG)
        logger.info("pixivタグ検索を実行中...")
        pixiv_tag_search_list = pixiv_tag_search.fetch_novel_list()
        logger.info(f"pixivタグ検索で {len(pixiv_tag_search_list)} 件の小説を取得しました。")
    except Exception:
        logger.exception("pixivタグ検索に失敗したためスキップします。")
        pixiv_tag_search_list = []

    # pixiv著者検索（ユーザーIDで登録した著者の小説を集める）
    try:
        pixiv_author_search = NovelSearchFactory.create_searcher(SearchTarget.PIXIV_AUTHOR)
        logger.info("pixiv著者検索を実行中...")
        pixiv_author_search_list = pixiv_author_search.fetch_novel_list()
        logger.info(f"pixiv著者検索で {len(pixiv_author_search_list)} 件の小説を取得しました。")
    except Exception:
        logger.exception("pixiv著者検索に失敗したためスキップします。")
        pixiv_author_search_list = []

    # # カクヨム検索（取得候補から除外中）
    # kakuyomu_tag_search = NovelSearchFactory.create_searcher(
    #     SearchTarget.KAKUYOMU_TAG
    # )
    # logger.info("カクヨム検索を実行中...")
    # kakuyomu_tag_search_list = kakuyomu_tag_search.fetch_novel_list()
    # logger.info(
    #     f"カクヨム検索で {len(kakuyomu_tag_search_list)} 件の小説を取得しました。"
    # )
    all_novels = []
    all_novels.extend(nocturne_ranked_search_list)
    all_novels.extend(nocturne_tag_search_list)
    all_novels.extend(nocturne_weekly_tag_search_list)
    all_novels.extend(nocturne_author_search_list)
    all_novels.extend(pixiv_tag_search_list)
    all_novels.extend(pixiv_author_search_list)
    # all_novels.extend(kakuyomu_tag_search_list)

    # ノベルリストのアップサート
    with DBSessionManager.auto_commit_session() as session:
        novel_service = NovelService(session)
        novel_service.upsert_novel_list(all_novels)
        logger.info("ノベルリストをデータベースにアップサートしました。")

    # 小説の詳細を更新し、章を処理
    with DBSessionManager.auto_commit_session() as session:
        novel_service = NovelService(session)
        chapter_service = ChapterService(session)
        excluded_tag_service = ExcludedTagService(session)
        novel_list = novel_service.get_check_novel_list()
        logger.info(f"{len(novel_list)} 件の小説がデータベースにあります。")

        excluded_tags = excluded_tag_service.get_all()

        for novel_index, novel in enumerate(novel_list, start=1):
            # 小説単位で例外を隔離する
            try:
                scraper = ScraperFactory.create_scraper(novel)
                novel_metadata = scraper.fetch_novel_metadata()
                if novel_metadata is None:
                    novel_service.delete_novel(novel.id)
                    logger.info(f"({novel_index}/{len(novel_list)}) 小説 {novel.title} を除外します。")
                    continue
                # 別サイトの同一作品との重複関係を更新する（表示は新しい側のみ）。
                # 後続の処理でスキップされても関係が保存されるよう、ここでコミットする
                duplicate_of_id = novel_service.refresh_duplicate_relation(
                    novel.id, novel_metadata.title, novel_metadata.author
                )
                session.commit()
                if duplicate_of_id is not None:
                    logger.info(
                        f"({novel_index}/{len(novel_list)}) 小説 {novel_metadata.title} は別サイトの同一作品（ID: {duplicate_of_id}）の重複として扱います。"
                    )
                # タグ除外の免除が付いた小説は、タグが一致しても自動では除外しない
                if excluded_tags and not novel.tag_exclusion_exempt:
                    matched = excluded_tag_service.find_matching_tag(
                        novel_metadata.tags, excluded_tags
                    )
                    if matched is not None:
                        matched_tag, excluded_tag_name = matched
                        # 除外されても著者名やタグが残るよう、メタデータを先に保存する
                        novel_service.update(novel.source_url, novel_metadata)
                        novel_service.exclude_novel(novel.id)
                        session.commit()
                        logger.info(
                            f"({novel_index}/{len(novel_list)}) 小説 {novel.title} のタグ '{matched_tag}' が除外タグ '{excluded_tag_name}' と部分一致しました。"
                        )
                        # 小説の処理をスキップして次の小説に進む
                        continue

                if novel.completed != novel_metadata.completed:
                    novel_service.update_completed(novel.source_url, novel_metadata.completed)
                    logger.info(
                        f"({novel_index}/{len(novel_list)}) 小説 {novel.title} の完了状態を{novel_metadata.completed}に更新しました。"
                    )

                if novel.last_posted_at.astimezone(LOCAL_TZ) >= novel_metadata.last_posted_at:
                    # 章がまだ無い小説（除外後に復元されたものなど）は未更新でも本文取得に進む
                    if chapter_service.get_novel_by_id(novel.id):
                        # 更新なしを確認できた時点でチェック済みとして記録する
                        novel.last_checked_at = datetime.now(LOCAL_TZ)
                        session.commit()
                        logger.info(
                            f"({novel_index}/{len(novel_list)}) {novel.title}は未更新のためスキップします。"
                        )
                        continue
                novel_service.update(novel.source_url, novel_metadata)
                logger.info(
                    f"({novel_index}/{len(novel_list)}) 小説 {novel.title} のメタデータを更新しました。"
                )

                logger.info(f"小説 {novel.title} の章を処理中...")
                chapter_list = scraper.fetch_chapter_list(novel_metadata)
                # 章リストに同じURLが重複して含まれることがあるため、初出だけを残す
                seen_chapter_urls: set[str] = set()
                unique_chapter_list = []
                for chapter in chapter_list:
                    if chapter.source_url not in seen_chapter_urls:
                        seen_chapter_urls.add(chapter.source_url)
                        unique_chapter_list.append(chapter)
                if len(unique_chapter_list) != len(chapter_list):
                    logger.info(
                        f"小説 {novel.title} の章リストから重複したURL {len(chapter_list) - len(unique_chapter_list)} 件を除去しました。"
                    )
                chapter_list = unique_chapter_list
                logger.info(f"小説 {novel.title} で {len(chapter_list)} 件の章が見つかりました。")
                chapter_model_list = chapter_service.get_novel_by_id(novel.id)
                if chapter_model_list is None:
                    chapter_model_list = []

                for chapter_index, chapter in enumerate(chapter_list, start=1):
                    # logger.info(f"  ({chapter_index}/{len(chapter_list)}) 章 {chapter.title} を処理中...")
                    # chapter_model_listからchapter_ref_idが一致するものを探す
                    chapter_model = next(
                        (
                            chapter_model
                            for chapter_model in chapter_model_list
                            if chapter_model.source_url == chapter.source_url
                        ),
                        None,
                    )
                    if (
                        chapter_model
                        and chapter_model.posted_at.astimezone(LOCAL_TZ) >= chapter.posted_at
                    ):
                        # logger.info(f"未更新のためスキップします。")
                        continue
                    chapter_content = scraper.fetch_chapter_content(chapter.source_url)
                    chapter_service.upsert(
                        novel_id=novel.id, chapter=chapter, chapter_content=chapter_content
                    )
                    logger.info(
                        f"({novel_index}/{len(novel_list)}):({chapter_index}/{len(chapter_list)}) {chapter.title} をデータベースにアップサートしました。"
                    )
                novel.last_checked_at = datetime.now(LOCAL_TZ)
                session.commit()
            except Exception:
                session.rollback()
                logger.exception(
                    f"({novel_index}/{len(novel_list)}) 小説 {novel.title} の処理でエラーが発生したためスキップします。"
                )
                continue

    logger.info("すべての処理が完了しました。")


if __name__ == "__main__":
    # 環境変数の読み込み
    # os.environ.clear()
    load_dotenv(".env", override=True)

    logger.info("処理を開始します。")
    main()
