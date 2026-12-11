from datetime import datetime

import pytest

from models.novel_model import NovelModel
from scrapes.nocturne_scraper import NocturneScraper
from scrapes.scraper_interface import NovelScraperInterface
from settings import LOCAL_TZ
from shared.schemas.novel_metadata import NovelMetadata
from util.nocturne_helper import NocturneHelper

TOP_URL = "https://novel18.syosetu.com/n1234ab/"
INFOTOP_URL = "https://example.com/infotop/n1234ab"
SITE_LAST_POSTED = LOCAL_TZ.localize(datetime(2026, 12, 1, 10, 0))

TOP_HTML = """
<html><head>
<meta property="og:description" content="タグ1 タグ2 タグ3">
<meta name="WWWC" content="2026/12/01 10:00">
</head><body>
<p class="p-novel__title">テスト小説</p>
<p class="p-novel__author">作者： テスト作者</p>
<div class="p-novel__summary">あらすじの文</div>
</body></html>
"""


class FakeResponse:
    def __init__(self, text, status_code=200):
        self.text = text
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


def install_fake_request(monkeypatch, routes):
    """routes: URL -> HTML文字列 または (status, HTML)。呼び出しURLの一覧を返す。"""
    calls: list[str] = []

    def fake(url):
        calls.append(url)
        value = routes[url]
        if isinstance(value, tuple):
            return FakeResponse(value[1], value[0])
        return FakeResponse(value)

    monkeypatch.setattr(NocturneHelper, "request", staticmethod(fake))
    return calls


def make_novel(last_posted_at, completed=False):
    return NovelModel(
        title="テスト小説",
        author="",
        description="",
        site="ノクターン",
        source_url=TOP_URL,
        last_posted_at=last_posted_at,
        completed=completed,
    )


def infotop_html(type_text):
    return f'<html><body><span class="p-infotop-type__type">{type_text}</span></body></html>'


@pytest.fixture()
def infotop_env(monkeypatch):
    monkeypatch.setenv("NOCTURNE_NOVEL_VIEW_URL", "https://example.com/infotop/")


def test_metadata_parses_top_page_and_skips_infotop_when_unchanged(monkeypatch, infotop_env):
    calls = install_fake_request(monkeypatch, {TOP_URL: TOP_HTML})
    novel = make_novel(SITE_LAST_POSTED, completed=False)

    metadata = NocturneScraper(novel).fetch_novel_metadata()

    assert metadata is not None
    assert metadata.title == "テスト小説"
    assert metadata.author == "テスト作者"
    assert metadata.description == "あらすじの文"
    assert metadata.tags == ["タグ1", "タグ2", "タグ3"]
    assert metadata.last_posted_at == SITE_LAST_POSTED
    # 未更新のためinfotopは取得せず、完了状態も維持される
    assert calls == [TOP_URL]
    assert metadata.completed is False


@pytest.mark.parametrize(
    ("type_text", "expected_completed"),
    [("連載中", False), ("完結済", True), ("短編", True)],
)
def test_metadata_fetches_infotop_when_changed(monkeypatch, infotop_env, type_text, expected_completed):
    calls = install_fake_request(
        monkeypatch,
        {TOP_URL: TOP_HTML, INFOTOP_URL: infotop_html(type_text)},
    )
    novel = make_novel(datetime(1970, 1, 1, tzinfo=LOCAL_TZ))

    metadata = NocturneScraper(novel).fetch_novel_metadata()

    assert calls == [TOP_URL, INFOTOP_URL]
    assert metadata is not None
    assert metadata.completed is expected_completed


def test_metadata_returns_none_on_404(monkeypatch, infotop_env):
    install_fake_request(monkeypatch, {TOP_URL: (404, "")})
    novel = make_novel(datetime(1970, 1, 1, tzinfo=LOCAL_TZ))

    assert NocturneScraper(novel).fetch_novel_metadata() is None


PAGE1_HTML = """
<html><body>
<div class="p-eplist__sublist">
  <a class="p-eplist__subtitle" href="/n1234ab/1/">第1話</a>
  <span class="p-eplist__update">2026/01/01 <span title="2026/02/03 10:00">（改稿）</span></span>
</div>
<div class="p-eplist__sublist">
  <a class="p-eplist__subtitle" href="/n1234ab/2/">第2話</a>
  <span class="p-eplist__update">2026/03/01</span>
</div>
<a class="c-pager__item--next" href="/n1234ab/?p=2">次</a>
</body></html>
"""

PAGE2_HTML = """
<html><body>
<div class="p-eplist__sublist">
  <a class="p-eplist__subtitle" href="/n1234ab/3/">第3話</a>
  <span class="p-eplist__update">2026/04/01</span>
</div>
</body></html>
"""

PAGE2_URL = "https://ncode.syosetu.com/n1234ab/?p=2"


def test_chapter_list_paginates_and_prefers_revised_date(monkeypatch):
    install_fake_request(monkeypatch, {TOP_URL: PAGE1_HTML, PAGE2_URL: PAGE2_HTML})
    novel = make_novel(SITE_LAST_POSTED)
    metadata = NovelMetadata(
        title="テスト小説", author="", description="", tags=[],
        last_posted_at=SITE_LAST_POSTED, completed=False,
    )

    chapters = NocturneScraper(novel).fetch_chapter_list(metadata)

    assert [c.title for c in chapters] == ["第1話", "第2話", "第3話"]
    assert chapters[0].source_url == "https://novel18.syosetu.com/n1234ab/1/"
    # 改稿日（title属性）があればそちらが投稿日時になる
    assert chapters[0].posted_at == LOCAL_TZ.localize(datetime(2026, 2, 3))
    assert chapters[1].posted_at == LOCAL_TZ.localize(datetime(2026, 3, 1))


def test_chapter_list_falls_back_to_novel_itself_when_empty(monkeypatch):
    install_fake_request(monkeypatch, {TOP_URL: "<html><body></body></html>"})
    novel = make_novel(SITE_LAST_POSTED)
    metadata = NovelMetadata(
        title="テスト小説", author="", description="", tags=[],
        last_posted_at=SITE_LAST_POSTED, completed=False,
    )

    chapters = NocturneScraper(novel).fetch_chapter_list(metadata)

    assert len(chapters) == 1
    assert chapters[0].source_url == TOP_URL
    assert chapters[0].posted_at == SITE_LAST_POSTED


def test_chapter_content_excludes_preface(monkeypatch):
    html = """
    <html><body>
    <div class="p-novel__text p-novel__text--preface">前書きテキスト</div>
    <div class="p-novel__text">本文テキスト</div>
    </body></html>
    """
    install_fake_request(monkeypatch, {"https://novel18.syosetu.com/n1234ab/1/": html})

    content = NocturneScraper(make_novel(SITE_LAST_POSTED)).fetch_chapter_content(
        "https://novel18.syosetu.com/n1234ab/1/"
    )

    assert content.content == "本文テキスト"


def test_scraper_implements_interface():
    assert issubclass(NocturneScraper, NovelScraperInterface)
