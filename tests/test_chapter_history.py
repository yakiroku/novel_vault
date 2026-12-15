from contextlib import contextmanager
from datetime import datetime, timedelta

from models.chapter_history_model import ChapterHistoryModel
from models.chapter_model import ChapterModel
from models.novel_model import NovelModel
from models.paragraph_model import ParagraphModel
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


def _seed(db_session):
    db_session.add_all(
        [
            NovelModel(
                id=1,
                title="合成小説",
                author="合成著者",
                description="",
                site="ノクターン",
                source_url="https://example.com/n1/",
                last_posted_at=BASE_TIME,
            ),
            NovelModel(
                id=2,
                title="削除済み小説",
                author="合成著者",
                description="",
                site="ノクターン",
                source_url="https://example.com/n2/",
                last_posted_at=BASE_TIME,
                deleted=True,
            ),
            ChapterModel(
                id=1,
                novel_id=1,
                title="第1話（現在）",
                source_url="https://example.com/n1/1/",
                posted_at=BASE_TIME,
            ),
            ChapterModel(
                id=2,
                novel_id=2,
                title="消えた章",
                source_url="https://example.com/n2/1/",
                posted_at=BASE_TIME,
            ),
            ParagraphModel(chapter_id=1, content="現在の本文です。新しい場面があります。"),
            ParagraphModel(chapter_id=2, content="削除済み小説の本文です。"),
            ChapterHistoryModel(
                id=1,
                chapter_id=1,
                title="第1話（旧題）",
                content="旧版の本文です。銀の鍵が光った場面です。",
                posted_at=BASE_TIME - timedelta(days=30),
                created_at=BASE_TIME - timedelta(days=30),
            ),
        ]
    )
    db_session.commit()


def test_chapter_page_lists_histories(monkeypatch, db_session):
    _seed(db_session)
    _use_synthetic_db(monkeypatch, db_session)
    from app import app

    response = app.test_client().get("/chapter/1")

    assert response.status_code == 200
    assert "旧版の履歴".encode() in response.data
    assert "/chapter/1/history/1".encode() in response.data
    assert "第1話（旧題）".encode() in response.data
    assert "サイトから削除されています".encode() not in response.data


def test_chapter_page_shows_favorite_button(monkeypatch, db_session):
    _seed(db_session)
    from repositories.services.novel_favorite_service import NovelFavoriteService

    NovelFavoriteService(db_session).toggle_chapter(1)
    db_session.commit()
    _use_synthetic_db(monkeypatch, db_session)
    from app import app

    response = app.test_client().get("/chapter/1")

    assert response.status_code == 200
    assert b'name="chapter_id" value="1"' in response.data
    assert "★ お気に入り".encode() in response.data


def test_chapter_page_highlights_keyword_and_scrolls(monkeypatch, db_session):
    _seed(db_session)
    db_session.add_all(
        [
            ParagraphModel(chapter_id=1, content="ここに銀の鍵があります。"),
            ParagraphModel(chapter_id=1, content="後半にも銀の鍵が現れます。"),
        ]
    )
    db_session.commit()
    _use_synthetic_db(monkeypatch, db_session)
    from app import app

    without_query = app.test_client().get("/chapter/1")
    assert '<mark class="keyword-hit">'.encode() not in without_query.data

    response = app.test_client().get("/chapter/1", query_string={"q": "銀の鍵"})
    assert response.status_code == 200
    assert '<mark class="keyword-hit">銀の鍵</mark>'.encode() in response.data
    assert b"scrollIntoView" in response.data
    # 右端に一致箇所の目印（レール）を出す
    assert b"keyword-rail" in response.data
    assert b"keyword-tick" in response.data
    assert "件目の一致箇所へ移動".encode() in response.data
    assert response.data.count('<mark class="keyword-hit">'.encode()) >= 2


def test_chapter_page_shows_deleted_novel_badge(monkeypatch, db_session):
    _seed(db_session)
    _use_synthetic_db(monkeypatch, db_session)
    from app import app

    response = app.test_client().get("/chapter/2")

    assert response.status_code == 200
    assert "サイトから削除されています".encode() in response.data


def test_history_viewer_shows_old_text(monkeypatch, db_session):
    _seed(db_session)
    _use_synthetic_db(monkeypatch, db_session)
    from app import app

    client = app.test_client()
    response = client.get("/chapter/1/history/1")

    assert response.status_code == 200
    assert "旧版の本文です".encode() in response.data
    assert "銀の鍵が光った".encode() in response.data
    assert "第1話（旧題）".encode() in response.data
    assert "最新版に戻る".encode() in response.data

    # 章と履歴の組み合わせが違う場合は404
    assert client.get("/chapter/2/history/1").status_code == 404


def test_search_auto_finds_history_when_current_has_no_match(monkeypatch, db_session):
    _seed(db_session)
    _use_synthetic_db(monkeypatch, db_session)
    from app import app

    response = app.test_client().get("/search", query_string={"q": "銀の鍵"})

    assert response.status_code == 200
    assert "旧版の一致".encode() in response.data
    assert "銀の鍵".encode() in response.data
    assert "/chapter/1/history/1".encode() in response.data


def test_searchcurrent_hit_skips_history_until_requested(monkeypatch, db_session):
    _seed(db_session)
    _use_synthetic_db(monkeypatch, db_session)
    from app import app

    client = app.test_client()

    # 現在版にヒットする場合は履歴検索を自動では行わず、調べるリンクだけ出す
    response = client.get("/search", query_string={"q": "現在の"})
    assert response.status_code == 200
    assert "旧版の一致".encode() not in response.data
    assert "旧版にもキーワードが一致するか調べる".encode() in response.data

    # history=1 を付けると旧版も検索し、一致が無ければその旨を表示する
    forced = client.get("/search", query_string={"q": "現在の", "history": "1"})
    assert forced.status_code == 200
    assert "旧版の一致".encode() in forced.data
    assert "旧版にも一致する履歴はありませんでした".encode() in forced.data
