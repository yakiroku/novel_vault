from contextlib import contextmanager
from datetime import datetime, timedelta

from models.chapter_model import ChapterModel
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


def test_favorites_page_author_filter(monkeypatch, db_session):
    db_session.add_all(
        [
            _novel(1, "甲の小説", author="著者甲"),
            _novel(2, "乙の小説", author="著者乙"),
        ]
    )
    db_session.flush()
    _chapter_with_paragraph(db_session, 1, "第1話", "本文です。")
    _chapter_with_paragraph(db_session, 2, "第1話", "本文です。")
    db_session.commit()
    service = NovelFavoriteService(db_session)
    service.toggle_chapter(10)
    service.toggle_chapter(20)
    db_session.commit()
    _use_synthetic_db(monkeypatch, db_session)

    from app import app

    client = app.test_client()
    response = client.get("/favorites?author=著者甲")
    assert response.status_code == 200
    assert "甲の小説".encode() in response.data
    assert "乙の小説".encode() not in response.data
    # お気に入り登録済みの著者がチップとして表示される
    assert 'data-author="著者甲"'.encode() in response.data
    assert 'data-author="著者乙"'.encode() in response.data

    works = client.get("/favorites?tab=works&author=著者乙")
    assert "乙の小説".encode() in works.data
    assert "甲の小説".encode() not in works.data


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
