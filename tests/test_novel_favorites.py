from contextlib import contextmanager
from datetime import datetime, timedelta

from models.chapter_model import ChapterModel
from models.novel_favorite_model import NovelFavoriteModel
from models.novel_favorite_tag_model import NovelFavoriteTagModel
from models.novel_model import NovelModel
from models.paragraph_model import ParagraphModel
from repositories.services.novel_favorite_service import NovelFavoriteService
from settings import LOCAL_TZ

BASE_TIME = LOCAL_TZ.localize(datetime(2026, 12, 1, 10, 0))


def _novel(id_, title, author="著者"):
    return NovelModel(
        id=id_,
        title=title,
        author=author,
        description="",
        site="ノクターン",
        source_url=f"https://example.com/n{id_}/",
        last_posted_at=BASE_TIME,
    )


def _chapter_with_paragraph(db_session, novel_id, title, content):
    db_session.add_all(
        [
            ChapterModel(
                id=novel_id * 10,
                novel_id=novel_id,
                title=title,
                source_url=f"https://example.com/n{novel_id}/1/",
                posted_at=BASE_TIME,
            ),
            ParagraphModel(chapter_id=novel_id * 10, content=content),
        ]
    )
    db_session.flush()


# --- サービス ---


def test_toggle_adds_default_tag_and_removes(db_session):
    db_session.add(_novel(1, "小説1"))
    db_session.commit()
    service = NovelFavoriteService(db_session)

    assert service.toggle(1) is True
    assert service.get_tags_by_novel_ids([1]) == {1: {"お気に入り"}}

    assert service.toggle(1) is False
    assert service.get_tags_by_novel_ids([1]) == {}


def test_toggle_with_tags_adds_default_and_given_tags(db_session):
    db_session.add(_novel(1, "小説1"))
    db_session.commit()
    service = NovelFavoriteService(db_session)

    assert service.toggle(1, ["銀の鍵", "お気に入り", ""]) is True
    db_session.commit()
    assert service.get_tags_by_novel_ids([1]) == {1: {"お気に入り", "銀の鍵"}}

    # 解除時はタグ指定を無視する
    assert service.toggle(1, ["銀の鍵"]) is False
    db_session.commit()
    assert service.get_tags_by_novel_ids([1]) == {}


def test_toggle_chapter_and_derived_novel_list(db_session):
    db_session.add_all([_novel(1, "小説1"), _novel(2, "小説2")])
    db_session.flush()
    _chapter_with_paragraph(db_session, 1, "第1話", "本文1")
    db_session.add(
        ChapterModel(
            id=11, novel_id=1, title="第2話",
            source_url="https://example.com/n1/2/", posted_at=BASE_TIME,
        )
    )
    _chapter_with_paragraph(db_session, 2, "第1話", "本文2")
    db_session.commit()
    service = NovelFavoriteService(db_session)

    assert service.toggle_chapter(10, ["銀の鍵"]) is True
    assert service.toggle_chapter(11, ["赤い扉"]) is True
    assert service.toggle_chapter(20) is True
    db_session.commit()
    assert service.get_tags_by_chapter_ids([10]) == {10: {"お気に入り", "銀の鍵"}}

    chapters, total = service.list_chapter_favorites([], "and", [], "fav_desc", 1, 20)
    assert total == 3
    assert {c["chapter_id"] for c in chapters} == {10, 11, 20}

    novels, total_novels = service.list_novels_from_chapter_favorites(
        [], "and", [], "fav_desc", 1, 20
    )
    assert total_novels == 2
    by_id = {n["novel_id"]: n for n in novels}
    assert by_id[1]["favorited_chapter_count"] == 2
    assert by_id[1]["favorite_tags"] == ["お気に入り", "赤い扉", "銀の鍵"]

    service.remove_chapter_favorites_for_novel(1)
    db_session.commit()
    _, total_after = service.list_chapter_favorites([], "and", [], "fav_desc", 1, 20)
    assert total_after == 1


def test_set_tags_replaces_and_dedupes_tags(db_session):
    db_session.add_all([_novel(1, "小説1"), _novel(2, "小説2")])
    db_session.commit()
    service = NovelFavoriteService(db_session)

    service.set_tags(1, ["A", "B"])
    service.set_tags(1, ["B", "C"])
    db_session.commit()
    assert service.get_tags_by_novel_ids([1]) == {1: {"B", "C"}}

    service.set_tags(2, ["C"])
    db_session.commit()
    assert db_session.query(NovelFavoriteTagModel).filter_by(name="C").count() == 1
    assert dict(service.list_tags_with_counts())["C"] == 2

    service.set_tags(1, [])
    db_session.commit()
    assert service.get_tags_by_novel_ids([1]) == {}


def test_list_favorites_keyword_body_tag_filter_and_sort(db_session):
    db_session.add_all([_novel(1, "小説A"), _novel(2, "小説B")])
    db_session.flush()
    _chapter_with_paragraph(db_session, 1, "第1話", "本文に秘密の言葉XYZがある。")
    _chapter_with_paragraph(db_session, 2, "第1話", "普通の本文しかない。")
    db_session.commit()

    service = NovelFavoriteService(db_session)
    service.set_tags(1, ["あとで読む"])
    service.set_tags(2, ["お気に入り"])
    db_session.commit()

    # 本文キーワードで1件だけ引ける
    results, total = service.list_favorites(["秘密の言葉XYZ"], "and", [], "fav_desc", 1, 20)
    assert total == 1
    assert [r["novel_id"] for r in results] == [1]

    # お気に入りタグで絞り込める
    results, total = service.list_favorites([], "and", ["あとで読む"], "fav_desc", 1, 20)
    assert [r["novel_id"] for r in results] == [1]

    # 登録日時をずらしてソート順を確認する
    rows = (
        db_session.query(NovelFavoriteModel)
        .order_by(NovelFavoriteModel.id.asc())
        .all()
    )
    rows[0].created_at = BASE_TIME
    rows[1].created_at = BASE_TIME + timedelta(days=1)
    db_session.commit()

    asc_results, _ = service.list_favorites([], "and", [], "fav_asc", 1, 20)
    desc_results, _ = service.list_favorites([], "and", [], "fav_desc", 1, 20)
    assert [r["novel_id"] for r in asc_results] == [1, 2]
    assert [r["novel_id"] for r in desc_results] == [2, 1]


# --- 画面 ---


@contextmanager
def _session_cm(session):
    yield session


def _use_synthetic_db(monkeypatch, db_session):
    from db.db_session_manager import DBSessionManager

    monkeypatch.setattr(
        DBSessionManager, "session", staticmethod(lambda: _session_cm(db_session))
    )
    monkeypatch.setattr(
        DBSessionManager,
        "auto_commit_session",
        staticmethod(lambda: _session_cm(db_session)),
    )


def test_favorites_page_and_toggle_route(monkeypatch, db_session):
    db_session.add_all([_novel(1, "お気に入り小説"), _novel(2, "対象外の小説")])
    db_session.flush()
    _chapter_with_paragraph(db_session, 1, "第1話", "本文に秘密の言葉XYZがある。")
    _chapter_with_paragraph(db_session, 2, "第1話", "普通の本文しかない。")
    db_session.commit()
    NovelFavoriteService(db_session).toggle_chapter(10, ["あとで読む"])
    db_session.commit()
    _use_synthetic_db(monkeypatch, db_session)

    from app import app

    client = app.test_client()

    # キーワード（本文）で絞り込める（章単位のお気に入りが初期表示）
    response = client.get("/favorites?q=秘密の言葉XYZ")
    assert response.status_code == 200
    assert "お気に入り小説".encode() in response.data
    assert "対象外の小説".encode() not in response.data

    # 作品タブでは、章をお気に入り登録した小説が導出される
    works = client.get("/favorites?tab=works&q=秘密の言葉XYZ")
    assert "お気に入り小説".encode() in works.data
    assert "対象外の小説".encode() not in works.data

    # トグルで登録状態が切り替わる（AjaxでJSONが返る）
    added = client.post(
        "/novel_favorites/toggle",
        data={"chapter_id": "20"},
        headers={"X-Requested-With": "XMLHttpRequest"},
    )
    assert added.get_json() == {"ok": True, "chapter_id": 20, "favorited": True}

    removed = client.post(
        "/novel_favorites/toggle",
        data={"chapter_id": "20"},
        headers={"X-Requested-With": "XMLHttpRequest"},
    )
    assert removed.get_json()["favorited"] is False


def test_search_results_show_favorite_star_state(monkeypatch, db_session):
    db_session.add(_novel(1, "検索対象小説"))
    db_session.flush()
    _chapter_with_paragraph(db_session, 1, "第1話", "本文に秘密の言葉XYZがある。")
    db_session.commit()
    NovelFavoriteService(db_session).toggle_chapter(10, ["あとで読む"])
    db_session.commit()
    _use_synthetic_db(monkeypatch, db_session)

    from app import app

    response = app.test_client().get("/search?q=秘密の言葉XYZ")

    assert response.status_code == 200
    assert b"favorite-active" in response.data
    assert "★ お気に入り".encode() in response.data
