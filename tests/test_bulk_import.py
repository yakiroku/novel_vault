import io
from contextlib import contextmanager
from datetime import datetime, timedelta

import pymupdf
import pytest

from models.chapter_history_model import ChapterHistoryModel
from models.chapter_model import ChapterModel
from models.chapter_favorite_model import ChapterFavoriteModel
from models.novel_model import NovelModel
from models.novel_tag_model import NovelTagModel
from models.paragraph_model import ParagraphModel
from models.tag_model import TagModel
from repositories.services.mhtml_import_service import MhtmlImportService
from repositories.services.novel_favorite_service import NovelFavoriteService
from repositories.services.novel_service import NovelService
from repositories.services.pdf_import_service import PdfImportService
from settings import LOCAL_TZ

BASE_TIME = LOCAL_TZ.localize(datetime(2026, 12, 1, 10, 0))


def _pdf_bytes(text, title=None):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), text, fontsize=12)
    if title:
        doc.set_metadata({"title": title})
    data = doc.tobytes()
    doc.close()
    return data


def _html_bytes(heading, body):
    html = f"<html><body><h1>{heading}</h1><p>{body}</p></body></html>"
    return html.encode("utf-8")


# --- サービス: PDF一括登録 ---


def test_pdf_work_registers_files_as_one_novel_in_filename_order(db_session):
    ep1 = _pdf_bytes("Episode one body text.", title="Episode 1")
    ep2 = _pdf_bytes("Episode two body text.", title="Episode 2")

    result = PdfImportService(db_session).import_pdf_work(
        [(ep2, "第2話.pdf"), (ep1, "第1話.pdf")],
        title="まとめ作品",
        author="著者名",
        pages_per_chapter=10,
    )
    db_session.commit()

    assert result.novel_id is not None
    novel = db_session.get(NovelModel, result.novel_id)
    assert novel.title == "まとめ作品"
    assert novel.author == "著者名"
    assert novel.site == "ローカル"
    assert novel.source_url.startswith("pdfwork:")
    assert [s.filename for s in result.successes] == ["第1話.pdf", "第2話.pdf"]
    assert result.failures == []

    chapters = (
        db_session.query(ChapterModel)
        .filter_by(novel_id=novel.id)
        .order_by(ChapterModel.id.asc())
        .all()
    )
    assert [c.title for c in chapters] == ["Episode 1", "Episode 2"]


def test_pdf_work_isolates_failed_file(db_session):
    good = _pdf_bytes("Good episode body text.", title="Episode 1")

    result = PdfImportService(db_session).import_pdf_work(
        [(b"not a pdf", "第2話.pdf"), (good, "第1話.pdf")],
        title="まとめ作品",
    )
    db_session.commit()

    assert result.novel_id is not None
    assert len(result.successes) == 1
    assert len(result.failures) == 1
    assert result.failures[0].filename == "第2話.pdf"


# --- サービス: MHTML一括登録 ---


def test_mhtml_work_registers_files_as_one_novel(db_session):
    ep1 = _html_bytes("第1話", "Episode one body.")
    ep2 = _html_bytes("第2話", "Episode two body.")

    result = MhtmlImportService(db_session).import_mhtml_work(
        [(ep2, "ep2.html"), (ep1, "ep1.html")],
        title="まとめ作品",
        author="著者名",
    )
    db_session.commit()

    assert result.novel_id is not None
    novel = db_session.get(NovelModel, result.novel_id)
    assert novel.title == "まとめ作品"
    assert novel.source_url.startswith("mhtmlwork:")
    assert [s.title for s in result.successes] == ["第1話", "第2話"]

    chapters = (
        db_session.query(ChapterModel)
        .filter_by(novel_id=novel.id)
        .order_by(ChapterModel.id.asc())
        .all()
    )
    assert [c.title for c in chapters] == ["第1話", "第2話"]


# --- サービス: ローカル小説の完全削除 ---


def test_delete_local_novel_cascades_and_spares_web_novels(db_session):
    local = NovelModel(
        id=1, title="ローカル小説", author="著者", description="", site="ローカル",
        source_url="pdf:abc", last_posted_at=BASE_TIME,
    )
    web = NovelModel(
        id=2, title="Web小説", author="著者", description="", site="ノクターン",
        source_url="https://example.com/n2/", last_posted_at=BASE_TIME,
    )
    db_session.add_all(
        [
            local,
            web,
            ChapterModel(id=1, novel_id=1, title="第1話", source_url="pdf:abc#chapter-1", posted_at=BASE_TIME),
            ChapterModel(id=2, novel_id=2, title="第1話", source_url="https://example.com/n2/1/", posted_at=BASE_TIME),
            ParagraphModel(chapter_id=1, content="ローカル本文です。"),
            ParagraphModel(chapter_id=2, content="Web本文です。"),
            ChapterHistoryModel(
                chapter_id=1, title="旧題", content="旧版本文です。", posted_at=BASE_TIME
            ),
            TagModel(id=1, name="タグ1"),
            NovelTagModel(novel_id=1, tag_id=1),
        ]
    )
    db_session.commit()
    NovelFavoriteService(db_session).toggle_chapter(1, ["あとで読む"])
    db_session.commit()

    service = NovelService(db_session)
    assert service.delete_local_novel(1) is True
    db_session.commit()

    assert db_session.get(NovelModel, 1) is None
    assert db_session.query(ChapterModel).filter_by(novel_id=1).count() == 0
    assert (
        db_session.query(ParagraphModel)
        .join(ChapterModel, ParagraphModel.chapter_id == ChapterModel.id)
        .filter(ChapterModel.novel_id == 1)
        .count()
        == 0
    )
    assert db_session.query(ChapterHistoryModel).count() == 0
    assert db_session.query(ChapterFavoriteModel).filter_by(chapter_id=1).count() == 0
    assert db_session.query(NovelTagModel).filter_by(novel_id=1).count() == 0

    # Web小説は削除対象外でそのまま残る
    assert service.delete_local_novel(2) is False
    assert db_session.get(NovelModel, 2) is not None
    # 存在しないIDもFalse
    assert service.delete_local_novel(999) is False


# --- 画面: 一括アップロードと削除 ---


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


def test_pdf_bulk_upload_route_registers_one_work(monkeypatch, db_session):
    _use_synthetic_db(monkeypatch, db_session)
    from app import app

    ep1 = _pdf_bytes("Episode one body text.", title="Episode 1")
    ep2 = _pdf_bytes("Episode two body text.", title="Episode 2")
    response = app.test_client().post(
        "/pdf_upload",
        data={
            "pdf_file": [(io.BytesIO(ep2), "第2話.pdf"), (io.BytesIO(ep1), "第1話.pdf")],
            "title": "まとめ作品",
            "author": "",
            "description": "",
            "tags": "",
            "pages_per_chapter": "10",
            "layout": "horizontal",
        },
        content_type="multipart/form-data",
    )

    assert response.status_code == 200
    assert "一括登録の結果".encode() in response.data
    assert "まとめ作品".encode() in response.data
    assert "成功 2件".encode() in response.data

    novels = db_session.query(NovelModel).filter_by(site="ローカル").all()
    assert len(novels) == 1
    assert novels[0].title == "まとめ作品"


def test_mhtml_bulk_upload_route_registers_one_work(monkeypatch, db_session):
    _use_synthetic_db(monkeypatch, db_session)
    from app import app

    response = app.test_client().post(
        "/mhtml_upload",
        data={
            "mhtml_file": [
                (io.BytesIO(_html_bytes("第2話", "Episode two body.")), "ep2.html"),
                (io.BytesIO(_html_bytes("第1話", "Episode one body.")), "ep1.html"),
            ],
            "title": "まとめHTML作品",
            "author": "",
            "description": "",
            "tags": "",
        },
        content_type="multipart/form-data",
    )

    assert response.status_code == 200
    assert "一括登録の結果".encode() in response.data
    assert "まとめHTML作品".encode() in response.data

    novels = db_session.query(NovelModel).filter_by(site="ローカル").all()
    assert len(novels) == 1
    assert novels[0].title == "まとめHTML作品"


def test_novel_delete_route_only_deletes_local(monkeypatch, db_session):
    db_session.add_all(
        [
            NovelModel(
                id=1, title="ローカル小説", author="著者", description="", site="ローカル",
                source_url="pdf:abc", last_posted_at=BASE_TIME,
            ),
            NovelModel(
                id=2, title="Web小説", author="著者", description="", site="ノクターン",
                source_url="https://example.com/n2/", last_posted_at=BASE_TIME,
            ),
        ]
    )
    db_session.commit()
    _use_synthetic_db(monkeypatch, db_session)
    from app import app

    client = app.test_client()
    headers = {"X-Requested-With": "XMLHttpRequest"}

    deleted = client.post(
        "/novel_delete", data={"novel_id": "1"}, headers=headers
    )
    assert deleted.get_json() == {"ok": True, "novel_id": 1, "deleted": True}
    assert db_session.get(NovelModel, 1) is None

    refused = client.post(
        "/novel_delete", data={"novel_id": "2"}, headers=headers
    )
    assert refused.get_json()["deleted"] is False
    assert db_session.get(NovelModel, 2) is not None


def test_local_novels_page_lists_and_deletes(monkeypatch, db_session):
    db_session.add_all(
        [
            NovelModel(
                id=1, title="ローカル小説A", author="著者甲", description="", site="ローカル",
                source_url="pdf:abc", last_posted_at=BASE_TIME, created_at=BASE_TIME,
            ),
            NovelModel(
                id=2, title="ローカル小説B", author="著者乙", description="", site="ローカル",
                source_url="mhtmlwork:xyz", last_posted_at=BASE_TIME,
                created_at=BASE_TIME + timedelta(days=1),
            ),
            NovelModel(
                id=3, title="Web小説タイトル", author="著者丙", description="", site="ノクターン",
                source_url="https://example.com/n3/", last_posted_at=BASE_TIME,
                created_at=BASE_TIME,
            ),
            ChapterModel(id=11, novel_id=1, title="第1話", source_url="pdf:abc#chapter-1", posted_at=BASE_TIME),
            ChapterModel(id=12, novel_id=2, title="第1話", source_url="mhtmlwork:xyz#file-a", posted_at=BASE_TIME),
            ChapterModel(id=13, novel_id=2, title="第2話", source_url="mhtmlwork:xyz#file-b", posted_at=BASE_TIME),
        ]
    )
    db_session.commit()
    _use_synthetic_db(monkeypatch, db_session)
    from app import app

    client = app.test_client()

    # 一覧にはローカル小説だけが登録形式・章数つきで並ぶ
    response = client.get("/local_novels")
    assert response.status_code == 200
    assert "ローカル小説A".encode() in response.data
    assert "ローカル小説B".encode() in response.data
    assert "Web小説タイトル".encode() not in response.data
    assert "PDF".encode() in response.data
    assert "MHTML（一括）".encode() in response.data
    assert "2章".encode() in response.data

    # キーワードで絞り込める
    filtered = client.get("/local_novels", query_string={"q": "ローカル小説A"})
    assert "ローカル小説A".encode() in filtered.data
    assert "ローカル小説B".encode() not in filtered.data

    # 管理画面からの通常POST削除では同じ画面へ戻る
    deleted = client.post(
        "/novel_delete",
        data={"novel_id": "1"},
        headers={"Referer": "http://localhost/local_novels"},
    )
    assert deleted.status_code == 302
    assert "/local_novels" in deleted.headers["Location"]
    assert db_session.get(NovelModel, 1) is None


# --- 既存作品への追加（続編登録） ---


def test_pdf_append_to_existing_work(db_session):
    service = PdfImportService(db_session)
    ep1 = _pdf_bytes("Episode one body text.", title="Episode 1")
    first = service.import_pdf(
        ep1, filename="第1話.pdf", title="まとめ作品", author="著者名"
    )
    db_session.commit()

    ep2 = _pdf_bytes("Episode two body text.", title="Episode 2")
    appended = service.import_pdf_to_existing(
        first.novel_id,
        [(ep2, "第2話.pdf")],
        description="続編の説明です",
        tags="新タグ",
        pages_per_chapter=10,
    )
    db_session.commit()

    assert appended.novel_id == first.novel_id
    assert appended.title == "まとめ作品"
    assert len(appended.successes) == 1
    assert appended.failures == []

    novel = db_session.get(NovelModel, first.novel_id)
    assert novel.description == "続編の説明です"
    chapters = (
        db_session.query(ChapterModel)
        .filter_by(novel_id=novel.id)
        .order_by(ChapterModel.id.asc())
        .all()
    )
    assert [c.title for c in chapters] == ["Chapter 1（p.1〜1）", "Episode 2"]


def test_mhtml_append_to_existing_work(db_session):
    service = MhtmlImportService(db_session)
    first = service.import_mhtml(
        _html_bytes("第1話", "Episode one body."), filename="ep1.html", title="まとめ作品"
    )
    db_session.commit()

    appended = service.import_mhtml_to_existing(
        first.novel_id,
        [(_html_bytes("第2話", "Episode two body."), "ep2.html")],
        tags="新タグ",
    )
    db_session.commit()

    assert appended.novel_id == first.novel_id
    assert len(appended.successes) == 1
    chapters = (
        db_session.query(ChapterModel)
        .filter_by(novel_id=first.novel_id)
        .order_by(ChapterModel.id.asc())
        .all()
    )
    assert [c.title for c in chapters] == ["第1話", "第2話"]


def test_append_to_missing_or_web_novel_raises(db_session):
    db_session.add(
        NovelModel(
            id=9, title="Web小説", author="著者", description="", site="ノクターン",
            source_url="https://example.com/n9/", last_posted_at=BASE_TIME,
        )
    )
    db_session.commit()

    with pytest.raises(ValueError):
        PdfImportService(db_session).import_pdf_to_existing(
            9, [(_pdf_bytes("Body text."), "第1話.pdf")]
        )
    with pytest.raises(ValueError):
        MhtmlImportService(db_session).import_mhtml_to_existing(
            999, [(_html_bytes("第1話", "Body."), "ep1.html")]
        )


def test_pdf_upload_existing_mode_appends_chapter(monkeypatch, db_session):
    first = PdfImportService(db_session).import_pdf(
        _pdf_bytes("Episode one body text.", title="Episode 1"),
        filename="第1話.pdf",
        title="まとめ作品",
        author="著者名",
    )
    db_session.commit()
    _use_synthetic_db(monkeypatch, db_session)
    from app import app

    ep2 = _pdf_bytes("Episode two body text.", title="Episode 2")
    response = app.test_client().post(
        "/pdf_upload",
        data={
            "pdf_file": (io.BytesIO(ep2), "第2話.pdf"),
            "register_target": "existing",
            "existing_novel_id": str(first.novel_id),
            "title": "",
            "author": "",
            "description": "",
            "tags": "",
            "pages_per_chapter": "10",
            "layout": "horizontal",
        },
        content_type="multipart/form-data",
    )

    assert response.status_code == 200
    assert "一括登録の結果".encode() in response.data
    assert "まとめ作品".encode() in response.data
    chapters = db_session.query(ChapterModel).filter_by(novel_id=first.novel_id).all()
    assert len(chapters) == 2


def test_upload_pages_render_suggestions(monkeypatch, db_session):
    db_session.add_all(
        [
            NovelModel(
                id=1, title="既存作品", author="既存著者", description="", site="ローカル",
                source_url="pdf:abc", last_posted_at=BASE_TIME, created_at=BASE_TIME,
            ),
            TagModel(id=1, name="既存タグ"),
            NovelTagModel(novel_id=1, tag_id=1),
            ChapterModel(id=1, novel_id=1, title="第1話", source_url="pdf:abc#chapter-1", posted_at=BASE_TIME),
        ]
    )
    db_session.commit()
    _use_synthetic_db(monkeypatch, db_session)
    from app import app

    client = app.test_client()
    for path in ("/pdf_upload", "/mhtml_upload"):
        response = client.get(path)
        assert response.status_code == 200, path
        # 既存作品の選択肢と著者候補・タグチップが描画される
        assert "既存作品".encode() in response.data
        assert "既存著者".encode() in response.data
        assert "既存タグ".encode() in response.data
        assert "追加先の作品".encode() in response.data


def test_pdf_work_chapters_have_increasing_posted_at(db_session):
    ep1 = _pdf_bytes("Episode one body text.", title="Episode 1")
    ep2 = _pdf_bytes("Episode two body text.", title="Episode 2")

    result = PdfImportService(db_session).import_pdf_work(
        [(ep1, "第1話.pdf"), (ep2, "第2話.pdf")],
        title="まとめ作品",
        pages_per_chapter=10,
    )
    db_session.commit()

    chapters = (
        db_session.query(ChapterModel)
        .filter_by(novel_id=result.novel_id)
        .order_by(ChapterModel.id.asc())
        .all()
    )
    assert len(chapters) == 2
    assert chapters[0].posted_at < chapters[1].posted_at


def test_mhtml_work_chapters_have_increasing_posted_at(db_session):
    result = MhtmlImportService(db_session).import_mhtml_work(
        [
            (_html_bytes("第1話", "Episode one body."), "ep1.html"),
            (_html_bytes("第2話", "Episode two body."), "ep2.html"),
        ],
        title="まとめ作品",
    )
    db_session.commit()

    chapters = (
        db_session.query(ChapterModel)
        .filter_by(novel_id=result.novel_id)
        .order_by(ChapterModel.id.asc())
        .all()
    )
    assert len(chapters) == 2
    assert chapters[0].posted_at < chapters[1].posted_at
