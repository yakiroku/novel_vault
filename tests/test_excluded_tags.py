from contextlib import contextmanager
from datetime import datetime

from models.chapter_model import ChapterModel
from models.excluded_tag_model import ExcludedTagModel
from models.novel_model import NovelModel
from models.novel_tag_model import NovelTagModel
from models.tag_model import TagModel
from repositories.services.excluded_tag_service import ExcludedTagService
from repositories.services.novel_favorite_service import NovelFavoriteService
from repositories.services.novel_service import NovelService
from settings import LOCAL_TZ

BASE_TIME = LOCAL_TZ.localize(datetime(2026, 12, 1, 10, 0))


def _novel(id_, title, tags=(), excluded=True, exempt=False):
    return NovelModel(
        id=id_,
        title=title,
        author="著者",
        description="",
        site="ノクターン",
        source_url=f"https://example.com/n{id_}/",
        last_posted_at=BASE_TIME,
        excluded=excluded,
        tag_exclusion_exempt=exempt,
    )


def _add_tags(db_session, novel_id, tag_names):
    for name in tag_names:
        tag = db_session.query(TagModel).filter_by(name=name).one_or_none()
        if tag is None:
            tag = TagModel(name=name)
            db_session.add(tag)
            db_session.flush()
        db_session.add(NovelTagModel(novel_id=novel_id, tag_id=tag.id))
    db_session.commit()


# --- サービス: タグの追加・削除・一致判定 ---


def test_excluded_tag_add_dedupes_and_delete(db_session):
    service = ExcludedTagService(db_session)

    first = service.add("近親")
    again = service.add("近親")
    db_session.commit()

    assert first.id == again.id
    assert [t.name for t in service.get_all()] == ["近親"]

    assert service.delete(first.id) is True
    db_session.commit()
    assert service.get_all() == []
    # 存在しないIDの削除はエラーにならない
    assert service.delete(999) is False


def test_find_matching_tag_uses_substring_in_excluded_order(db_session):
    service = ExcludedTagService(db_session)
    service.add("近親")
    service.add("JS")
    db_session.commit()
    excluded_tags = service.get_all()

    assert service.find_matching_tag(["近親相姦", "日常"], excluded_tags) == ("近親相姦", "近親")
    assert service.find_matching_tag(["日常", "SF"], excluded_tags) is None


# --- 復元時のタグ除外免除 ---


def test_restore_sets_exempt_when_tags_match_excluded(db_session):
    db_session.add_all(
        [
            _novel(1, "タグ一致の小説"),
            _novel(2, "タグ一致なしの小説"),
            _novel(3, "免除済みの小説", exempt=True),
        ]
    )
    db_session.commit()
    _add_tags(db_session, 1, ["近親相姦"])
    _add_tags(db_session, 2, ["日常"])
    _add_tags(db_session, 3, ["近親相姦"])
    ExcludedTagService(db_session).add("近親")
    db_session.commit()

    service = NovelService(db_session)
    service.restore_novel(1)
    service.restore_novel(2)
    service.restore_novel(3)
    db_session.commit()

    novel1 = db_session.get(NovelModel, 1)
    novel2 = db_session.get(NovelModel, 2)
    novel3 = db_session.get(NovelModel, 3)
    assert novel1.excluded is False and novel1.tag_exclusion_exempt is True
    assert novel2.excluded is False and novel2.tag_exclusion_exempt is False
    # 既に免除済みの小説は、再除外→復元の後も免除が維持される
    assert novel3.excluded is False and novel3.tag_exclusion_exempt is True


# --- 画面: 除外一覧ページのタグ管理と理由表示 ---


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


def test_excluded_novels_page_shows_reasons_and_manages_tags(monkeypatch, db_session):
    db_session.add_all([_novel(1, "タグ一致の小説"), _novel(2, "手動除外の小説")])
    db_session.commit()
    _add_tags(db_session, 1, ["近親相姦"])
    _add_tags(db_session, 2, ["日常"])
    tag = ExcludedTagService(db_session).add("近親")
    db_session.commit()
    _use_synthetic_db(monkeypatch, db_session)
    from app import app

    client = app.test_client()

    response = client.get("/excluded_novels")
    assert response.status_code == 200
    # タグ管理セクションに登録済みタグが出る
    assert "除外タグ".encode() in response.data
    assert "近親".encode() in response.data
    # タイトルが元のサイトへのリンクになっている
    assert b'href="https://example.com/n1/"' in response.data
    # 理由表示：一致した小説と一致なしの小説で文言が変わる
    assert "タグ「近親」に一致".encode() in response.data
    assert "タグ一致なし".encode() in response.data

    # タグ追加（同名は重複しない）
    created = client.post("/excluded_tags/create", data={"name": "新タグ"})
    assert created.status_code == 302
    db_session.commit()
    assert db_session.query(ExcludedTagModel).filter_by(name="新タグ").count() == 1

    # タグ削除（小説自体は自動復元されない）
    deleted = client.post("/excluded_tags/delete", data={"tag_id": str(tag.id)})
    assert deleted.status_code == 302
    db_session.commit()
    assert db_session.query(ExcludedTagModel).filter_by(name="近親").count() == 0
    assert db_session.get(NovelModel, 1).excluded is True


def test_excluded_novels_page_favorite_author_chips(monkeypatch, db_session):
    first = _novel(1, "甲の除外小説")
    first.author = "著者甲"
    second = _novel(2, "乙の除外小説")
    second.author = "著者乙"
    db_session.add_all(
        [
            first,
            second,
            ChapterModel(
                id=1, novel_id=1, title="第1話",
                source_url="https://example.com/n1/1/", posted_at=BASE_TIME,
            ),
        ]
    )
    db_session.commit()
    NovelFavoriteService(db_session).toggle_chapter(1)
    db_session.commit()
    _use_synthetic_db(monkeypatch, db_session)
    from app import app

    client = app.test_client()
    response = client.get("/excluded_novels")
    assert response.status_code == 200
    # お気に入り著者のチップが出る（クリックで検索欄に入れるだけ）
    assert "お気に入り著者".encode() in response.data
    assert 'data-author="著者甲"'.encode() in response.data
    assert b"favorite-author-chip" in response.data

    filtered = client.get("/excluded_novels", query_string={"q": "著者甲"})
    assert "甲の除外小説".encode() in filtered.data
    assert "乙の除外小説".encode() not in filtered.data
    assert b"chip chip-active" in filtered.data
