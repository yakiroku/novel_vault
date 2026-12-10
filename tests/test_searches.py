import pytest

from exceptions.missing_data_exception import MissingDataException
from search.nocturne_author_search import NocturneAuthorSearch
from search.nocturne_ranked_search import NocturneRankedSearch
from search.nocturne_tag_search import NocturneTagSearch
from util.nocturne_helper import NocturneHelper


class FakeResponse:
    def __init__(self, text, status_code=200):
        self.text = text
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


def install_fake_request(monkeypatch, handler):
    def fake(url):
        return FakeResponse(handler(url))

    monkeypatch.setattr(NocturneHelper, "request", staticmethod(fake))


RANK_HTML = """
<html><body>
<a class="tl" href="/n111/">小説A</a>
<a class="tl" href="/n222/">小説B</a>
</body></html>
"""


def test_ranked_search_collects_from_all_ranking_urls(monkeypatch):
    for key in [
        "NOCTURNE_DAILY_RANKED_URL",
        "NOCTURNE_WEEKLY_RANKED_URL",
        "NOCTURNE_MONTHLY_RANKED_URL",
        "NOCTURNE_QUARTERLY_RANKED_URL",
        "NOCTURNE_YEARLY_RANKED_URL",
    ]:
        monkeypatch.setenv(key, "https://example.com/rank")
    install_fake_request(monkeypatch, lambda url: RANK_HTML)

    novels = NocturneRankedSearch().fetch_novel_list()

    # 5つのランキングURL × 2件
    assert len(novels) == 10
    assert novels[0].title == "小説A"
    assert novels[0].source_url == "/n111/"


def test_ranked_search_raises_on_missing_title(monkeypatch):
    for key in [
        "NOCTURNE_DAILY_RANKED_URL",
        "NOCTURNE_WEEKLY_RANKED_URL",
        "NOCTURNE_MONTHLY_RANKED_URL",
        "NOCTURNE_QUARTERLY_RANKED_URL",
        "NOCTURNE_YEARLY_RANKED_URL",
    ]:
        monkeypatch.setenv(key, "https://example.com/rank")
    install_fake_request(monkeypatch, lambda url: '<a class="tl" href="/n111/"></a>')

    with pytest.raises(MissingDataException):
        NocturneRankedSearch().fetch_novel_list()


def test_tag_search_parses_single_page(monkeypatch):
    install_fake_request(monkeypatch, lambda url: RANK_HTML)

    novels = NocturneTagSearch().fetch_novels_from_url("https://example.com/search?word=x")

    assert [n.title for n in novels] == ["小説A", "小説B"]


def test_author_search_paginates_until_no_next_link(monkeypatch):
    page1 = RANK_HTML + '<a class="nextlink" href="#">次ページ</a>'
    page2 = '<a class="tl" href="/n333/">小説C</a>'

    def handler(url):
        return page2 if "p=2" in url else page1

    install_fake_request(monkeypatch, handler)

    novels = NocturneAuthorSearch().fetch_novels_from_url("https://example.com/search?word=x&wname=1")

    assert [n.title for n in novels] == ["小説A", "小説B", "小説C"]


def test_author_search_stops_on_empty_page(monkeypatch):
    install_fake_request(monkeypatch, lambda url: "<html><body></body></html>")

    novels = NocturneAuthorSearch().fetch_novels_from_url("https://example.com/search?word=x&wname=1")

    assert novels == []
