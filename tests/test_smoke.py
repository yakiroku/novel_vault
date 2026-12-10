from contextlib import contextmanager
from datetime import datetime

from models.chapter_model import ChapterModel
from models.novel_model import NovelModel
from models.paragraph_model import ParagraphModel
from settings import LOCAL_TZ


@contextmanager
def _session_cm(session):
    yield session


def _use_synthetic_db(monkeypatch, db_session):
    """実DBの代わりにSQLiteの合成データ用セッションを返すよう差し替える。"""
    from db.db_session_manager import DBSessionManager

    monkeypatch.setattr(
        DBSessionManager, "session", staticmethod(lambda: _session_cm(db_session))
    )


def test_top_page_renders_search_form(monkeypatch, db_session):
    _use_synthetic_db(monkeypatch, db_session)
    from app import app

    client = app.test_client()
    response = client.get("/")

    assert response.status_code == 200
    assert b'name="q"' in response.data
    assert b'name="sort"' in response.data
    assert b'id="tags"' in response.data
    assert "小説検索".encode() in response.data
    # 絞り込み無しではチップは出ない
    assert "で絞り込み中".encode() not in response.data


def test_novel_filtered_page_shows_chip_at_top_and_hides_global_items(monkeypatch, db_session):
    posted_at = LOCAL_TZ.localize(datetime(2026, 12, 1, 10, 0))
    db_session.add_all(
        [
            NovelModel(
                id=1,
                title="合成小説",
                author="合成著者",
                description="",
                site="ノクターン",
                source_url="https://example.com/n1/",
                last_posted_at=posted_at,
            ),
            ChapterModel(
                id=1,
                novel_id=1,
                title="第1話",
                source_url="https://example.com/n1/1/",
                posted_at=posted_at,
            ),
            ParagraphModel(chapter_id=1, content="合成本文の段落です。"),
        ]
    )
    db_session.commit()
    _use_synthetic_db(monkeypatch, db_session)

    from app import app

    client = app.test_client()
    response = client.get("/search?novel_id=1")

    assert response.status_code == 200
    data = response.data
    # 絞り込み中チップがページタイトルより上にある
    assert "で絞り込み中".encode() in data
    assert "合成小説".encode() in data
    assert data.index(b"novel-filter-chip") < data.index(b"page-title")
    # 専用ページでは不要な検索項目が描画されない
    assert b'id="tags"' not in data
    assert b'id="target-novel-title"' not in data
    assert b'id="target-author"' not in data
    # 本文検索と章閲覧はそのまま使える
    assert b'id="target-body"' in data
    assert "第1話".encode() in data
