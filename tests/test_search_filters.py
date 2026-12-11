from contextlib import contextmanager
from datetime import datetime

from models.chapter_model import ChapterModel
from models.novel_model import NovelModel
from models.novel_tag_model import NovelTagModel
from models.paragraph_model import ParagraphModel
from models.tag_model import TagModel
from repositories.services.novel_favorite_service import NovelFavoriteService
from settings import LOCAL_TZ

BASE_TIME = LOCAL_TZ.localize(datetime(2026, 12, 1, 10, 0))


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


def _seed(db_session):
    db_session.add_all(
        [
            NovelModel(
                id=1, title="Web小説A", author="著者甲", description="", site="ノクターン",
                source_url="https://example.com/n1/", last_posted_at=BASE_TIME,
            ),
            NovelModel(
                id=2, title="Web小説B", author="著者乙", description="", site="pixiv",
                source_url="https://www.pixiv.net/novel/show.php?id=201", last_posted_at=BASE_TIME,
            ),
            NovelModel(
                id=3, title="ローカル作品XYZ", author="著者乙", description="", site="ローカル",
                source_url="pdfwork:abc123", last_posted_at=BASE_TIME,
            ),
            ChapterModel(id=1, novel_id=1, title="第1話", source_url="https://example.com/n1/1/", posted_at=BASE_TIME),
            ChapterModel(id=2, novel_id=2, title="第1話", source_url="https://www.pixiv.net/novel/show.php?id=201", posted_at=BASE_TIME),
            ChapterModel(id=3, novel_id=3, title="第1話", source_url="pdfwork:abc123#1", posted_at=BASE_TIME),
            ParagraphModel(chapter_id=1, content="銀の鍵が光った。"),
            ParagraphModel(chapter_id=2, content="銀の鍵が光った。"),
            ParagraphModel(chapter_id=3, content="銀の鍵が光った。"),
        ]
    )
    db_session.commit()


def _search(monkeypatch, db_session, **query):
    _use_synthetic_db(monkeypatch, db_session)
    from app import app

    return app.test_client().get("/search", query_string=query)


def test_origin_local_only(monkeypatch, db_session):
    _seed(db_session)
    response = _search(monkeypatch, db_session, q="銀の鍵", origin="local")
    assert response.status_code == 200
    assert "ローカル作品XYZ".encode() in response.data
    assert "Web小説A".encode() not in response.data
    assert "Web小説B".encode() not in response.data


def test_origin_web_only(monkeypatch, db_session):
    _seed(db_session)
    response = _search(monkeypatch, db_session, q="銀の鍵", origin="web")
    assert "Web小説A".encode() in response.data
    assert "Web小説B".encode() in response.data
    assert "ローカル作品XYZ".encode() not in response.data


def test_favorites_only(monkeypatch, db_session):
    _seed(db_session)
    NovelFavoriteService(db_session).set_tags(2, ["お気に入り"])
    db_session.commit()
    response = _search(monkeypatch, db_session, q="銀の鍵", favorites="1")
    assert "Web小説B".encode() in response.data
    assert "Web小説A".encode() not in response.data
    assert "ローカル作品XYZ".encode() not in response.data


def test_author_filter_partial_and_combined(monkeypatch, db_session):
    _seed(db_session)
    response = _search(monkeypatch, db_session, q="銀の鍵", author="著者乙")
    assert "Web小説B".encode() in response.data
    assert "ローカル作品XYZ".encode() in response.data
    assert "Web小説A".encode() not in response.data

    combined = _search(
        monkeypatch, db_session, q="銀の鍵", author="著者乙", origin="local"
    )
    assert "ローカル作品XYZ".encode() in combined.data
    assert "Web小説B".encode() not in combined.data


def test_tag_filter_is_or(monkeypatch, db_session):
    _seed(db_session)
    db_session.add_all(
        [
            TagModel(id=1, name="タグA"),
            TagModel(id=2, name="タグB"),
            NovelTagModel(novel_id=1, tag_id=1),
            NovelTagModel(novel_id=2, tag_id=2),
        ]
    )
    db_session.commit()
    response = _search(monkeypatch, db_session, q="銀の鍵", tags="タグA,タグB")
    assert "Web小説A".encode() in response.data
    assert "Web小説B".encode() in response.data
    assert "ローカル作品XYZ".encode() not in response.data


def test_popular_tag_chip_is_input_only_button(monkeypatch, db_session):
    _seed(db_session)
    db_session.add_all(
        [
            TagModel(id=1, name="タグA"),
            NovelTagModel(novel_id=1, tag_id=1),
        ]
    )
    db_session.commit()
    response = _search(monkeypatch, db_session, q="銀の鍵")
    # よく使うタグはリンクではなく入力欄へ追加するボタンで、キーワードチップも同様
    assert b"popular-tag-chip" in response.data
    assert 'data-tag="タグA"'.encode() in response.data
    assert b"appendKeywordToInput" in response.data
