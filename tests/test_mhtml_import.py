import base64
import io
from contextlib import contextmanager
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import pytest

from models.novel_model import NovelModel
from models.novel_tag_model import NovelTagModel
from models.paragraph_model import ParagraphModel
from repositories.services.mhtml_import_service import MhtmlImportService
from util.mhtml_text_extractor import MhtmlTextExtractor

MAIN_URL = "https://example.com/@author/posts/1"

MAIN_HTML = """
<html><head>
<title>投稿タイトル｜作者名｜pixivFANBOX</title>
<meta name="author" content="メタ著者">
<style>body { color: red; }</style>
<script>alert("x")</script>
</head><body>
<header>サイトナビゲーション</header>
<article>
<h1>投稿タイトル</h1>
<p>　本文の段落その1です。</p>
<p>段落その2です。</p>
</article>
<footer>フッター</footer>
</body></html>
"""


def build_mhtml(html=MAIN_HTML, *, ad_first=False):
    message = MIMEMultipart("related")
    message["From"] = '"Saved by Blink"'
    message["Subject"] = "投稿タイトル"
    message["Snapshot-Content-Location"] = MAIN_URL

    if ad_first:
        ad = MIMEText("<html><body>広告テキスト</body></html>", "html", "utf-8")
        ad["Content-Location"] = "https://example.com/ad"
        message.attach(ad)

    main = MIMEText(html, "html", "utf-8")
    main["Content-Location"] = MAIN_URL
    message.attach(main)

    image = MIMEBase("image", "png")
    image.set_payload(base64.b64encode(b"fake-png-bytes").decode("ascii"))
    image["Content-Transfer-Encoding"] = "base64"
    image["Content-Location"] = "https://example.com/image.png"
    message.attach(image)

    return message.as_bytes()


# --- 抽出器 ---


def test_extract_mime_selects_main_html_part_by_snapshot_location():
    result = MhtmlTextExtractor().extract(build_mhtml(ad_first=True))

    assert result.source_kind == "mhtml"
    assert result.title == "投稿タイトル"
    # meta author がタイトル断片より優先される
    assert result.author == "メタ著者"
    assert "本文の段落その1です" in result.text
    assert "段落その2です" in result.text
    assert "広告テキスト" not in result.text
    assert "alert" not in result.text


def test_extract_title_fallback_removes_site_suffix():
    html = """
    <html><head><title>小説タイトル｜pixivFANBOX</title></head>
    <body><article><p>本文だけのページです。</p></article></body></html>
    """

    result = MhtmlTextExtractor().extract(build_mhtml(html))

    assert result.title == "小説タイトル"
    assert result.author == ""


def test_extract_title_tag_author_segment_when_no_meta():
    html = """
    <html><head><title>題名｜作者名｜pixivFANBOX</title></head>
    <body><article><p>本文です。</p></article></body></html>
    """

    result = MhtmlTextExtractor().extract(build_mhtml(html))

    assert result.title == "題名"
    assert result.author == "作者名"


def test_extract_plain_html_bytes():
    html = "<html><body><h1>単体HTML</h1><p>単体HTMLの本文です。</p></body></html>"

    result = MhtmlTextExtractor().extract(html.encode("utf-8"))

    assert result.source_kind == "html"
    assert result.title == "単体HTML"
    assert "単体HTMLの本文です" in result.text


def test_extract_empty_text_raises():
    html = "<html><head><script>alert(1)</script></head><body></body></html>"

    with pytest.raises(ValueError):
        MhtmlTextExtractor().extract(build_mhtml(html))


def test_extract_empty_bytes_raises():
    with pytest.raises(ValueError):
        MhtmlTextExtractor().extract(b"")


# --- 登録サービス（合成DB） ---


def test_import_mhtml_registers_one_novel_one_chapter(db_session):
    service = MhtmlImportService(db_session)
    data = build_mhtml()

    result = service.import_mhtml(
        data, filename="post.mhtml", tags="タグA、タグB タグC"
    )
    db_session.commit()

    novel = db_session.get(NovelModel, result.novel_id)
    assert novel.site == "ローカル"
    assert novel.title == "投稿タイトル"
    assert novel.source_url.startswith("mhtml:")
    assert result.chapter_count == 1
    assert result.first_chapter_id is not None

    paragraphs = (
        db_session.query(ParagraphModel)
        .filter_by(chapter_id=result.first_chapter_id)
        .all()
    )
    assert paragraphs
    assert any("本文の段落その1です" in p.content for p in paragraphs)
    assert db_session.query(NovelTagModel).filter_by(novel_id=novel.id).count() == 3

    # 同一ファイルの再登録は同一小説の更新になる
    again = service.import_mhtml(data, filename="post.mhtml")
    db_session.commit()
    assert again.novel_id == result.novel_id
    assert db_session.query(NovelModel).filter_by(site="ローカル").count() == 1


def test_import_plain_html_registers_as_html_source(db_session):
    service = MhtmlImportService(db_session)
    html = "<html><body><h1>単体HTML</h1><p>単体HTMLの本文です。</p></body></html>"

    result = service.import_mhtml(html.encode("utf-8"), filename="page.html")
    db_session.commit()

    assert result.source_url.startswith("html:")
    assert result.title == "単体HTML"


# --- アップロード画面 ---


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


def test_mhtml_upload_page_renders(monkeypatch, db_session):
    _use_synthetic_db(monkeypatch, db_session)
    from app import app

    response = app.test_client().get("/mhtml_upload")

    assert response.status_code == 200
    assert b'name="mhtml_file"' in response.data


def test_mhtml_upload_rejects_wrong_extension(monkeypatch, db_session):
    _use_synthetic_db(monkeypatch, db_session)
    from app import app

    response = app.test_client().post(
        "/mhtml_upload",
        data={"mhtml_file": (io.BytesIO(b"hello"), "memo.txt")},
        content_type="multipart/form-data",
    )

    assert response.status_code == 400


def test_mhtml_upload_registers_html_file(monkeypatch, db_session):
    _use_synthetic_db(monkeypatch, db_session)
    from app import app

    html = "<html><body><h1>アップロード題</h1><p>アップロード本文です。</p></body></html>"
    response = app.test_client().post(
        "/mhtml_upload",
        data={
            "mhtml_file": (io.BytesIO(html.encode("utf-8")), "post.html"),
            "title": "",
            "author": "",
            "description": "",
            "tags": "",
        },
        content_type="multipart/form-data",
    )

    assert response.status_code == 200
    assert "登録が完了しました".encode() in response.data
    assert db_session.query(NovelModel).count() == 1


# --- インライン要素で断片化した本文の結合 ---


def test_extract_joins_inline_fragments_within_paragraph():
    html = (
        "<html><body><article>"
        "<p>「<span>フー</span>……<span>ッ」</span>です――<b>次の文</b>です。</p>"
        "</article></body></html>"
    )

    result = MhtmlTextExtractor().extract(build_mhtml(html))

    assert result.text == "「フー……ッ」です――次の文です。"


def test_extract_preserves_paragraph_boundaries_with_nested_blocks():
    html = (
        "<html><body><article>"
        "<div><p>段落1の本文です。</p><p>段落2の本文です。</p></div>"
        "<p>段落3の本文です。</p>"
        "</article></body></html>"
    )

    result = MhtmlTextExtractor().extract(build_mhtml(html))

    assert result.text.splitlines() == ["段落1の本文です。", "", "段落2の本文です。", "", "段落3の本文です。"]


def test_extract_br_becomes_space_within_paragraph():
    html = (
        "<html><body><article>"
        "<p>1行目<br>2行目</p><p>次の段落</p>"
        "</article></body></html>"
    )

    result = MhtmlTextExtractor().extract(build_mhtml(html))

    assert result.text == "1行目 2行目\n\n次の段落"
