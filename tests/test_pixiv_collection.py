from contextlib import contextmanager
from datetime import datetime

import pytest

from models.novel_model import NovelModel
from repositories.services.search_tag_service import SearchTagService
from scrapes.pixiv_scraper import PixivScraper
from search.pixiv_tag_search import PixivTagSearch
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


def _novel(url: str) -> NovelModel:
    return NovelModel(
        id=1,
        title="仮タイトル",
        author="",
        description="",
        site="pixiv",
        source_url=url,
        last_posted_at=BASE_TIME,
    )


class FakePixivAPI:
    """pixivpy3のAppPixivAPIのうち、使うメソッドだけを模倣する"""

    def __init__(self):
        self.detail = {
            "id": 111,
            "title": "合成小説（単編）",
            "caption": "単編の説明",
            "create_date": "2026-11-01T10:00:00+09:00",
            "user": {"id": 9, "name": "合成著者", "account": "synthetic"},
            "tags": [{"name": "区分1"}, {"name": "合成"}],
            "series": None,
            "x_restrict": 1,
        }
        self.series_novels = [
            {
                "id": 203,
                "title": "第2話",
                "create_date": "2026-11-20T10:00:00+09:00",
                "tags": [{"name": "区分1"}, {"name": "シリーズ合成"}],
                "x_restrict": 1,
            },
            {
                "id": 202,
                "title": "第1話",
                "create_date": "2026-11-10T10:00:00+09:00",
                "tags": [{"name": "区分1"}, {"name": "合成"}],
                "x_restrict": 1,
            },
        ]

    def novel_detail(self, novel_id):
        if str(novel_id) == "999999":
            return {"error": {"user_message": "Page not found", "message": ""}}
        return {"novel": self.detail}

    def novel_series(self, series_id):
        return {
            "novel_series_detail": {
                "id": int(series_id),
                "title": "合成シリーズ",
                "caption": "シリーズの説明",
                "is_concluded": True,
                "user": {"id": 9, "name": "合成著者", "account": "synthetic"},
            },
            "novels": self.series_novels,
        }

    def novel_text(self, novel_id):
        return {"novel_text": "本文です。[pixivimage:12345]続きです。", "text": "本文です。"}


def test_single_novel_metadata_and_chapters():
    api = FakePixivAPI()
    scraper = PixivScraper(
        _novel("https://www.pixiv.net/novel/show.php?id=111"), api=api
    )

    metadata = scraper.fetch_novel_metadata()
    assert metadata is not None
    assert metadata.title == "合成小説（単編）"
    assert metadata.author == "合成著者"
    assert metadata.tags == ["区分1", "合成"]
    assert metadata.completed is False
    assert metadata.last_posted_at.year == 2026

    chapters = scraper.fetch_chapter_list(metadata)
    assert [c.source_url for c in chapters] == [
        "https://www.pixiv.net/novel/show.php?id=111"
    ]

    content = scraper.fetch_chapter_content(chapters[0].source_url)
    assert content.content == "本文です。続きです。"


def test_series_novel_metadata_and_chapter_order():
    api = FakePixivAPI()
    api.detail["series"] = {"id": 777, "title": "合成シリーズ"}
    scraper = PixivScraper(
        _novel("https://www.pixiv.net/novel/show.php?id=202"), api=api
    )

    metadata = scraper.fetch_novel_metadata()
    assert metadata is not None
    assert metadata.title == "合成シリーズ"
    assert metadata.description == "シリーズの説明"
    assert metadata.completed is True
    # 全話のタグを合算する
    assert metadata.tags == ["区分1", "合成", "シリーズ合成"]
    # 最終投稿日は最新話のもの
    assert metadata.last_posted_at.day == 20

    chapters = scraper.fetch_chapter_list(metadata)
    # APIの返却順（新しい順）に依らず投稿日時の昇順に並ぶ
    assert [c.title for c in chapters] == ["第1話", "第2話"]


def test_empty_chapter_content_raises():
    from pixivpy3 import PixivError

    api = FakePixivAPI()
    api.novel_text = lambda novel_id: {"novel_text": "[pixivimage:12345]", "text": ""}
    scraper = PixivScraper(
        _novel("https://www.pixiv.net/novel/show.php?id=111"), api=api
    )
    with pytest.raises(PixivError):
        scraper.fetch_chapter_content("https://www.pixiv.net/novel/show.php?id=111")


def test_non_category1_novel_metadata_returns_none():
    api = FakePixivAPI()
    api.detail["x_restrict"] = 0
    scraper = PixivScraper(
        _novel("https://www.pixiv.net/novel/show.php?id=111"), api=api
    )
    assert scraper.fetch_novel_metadata() is None


def test_series_chapter_list_only_category1_episodes():
    api = FakePixivAPI()
    api.detail["series"] = {"id": 777, "title": "合成シリーズ"}
    api.series_novels[0]["x_restrict"] = 0
    scraper = PixivScraper(
        _novel("https://www.pixiv.net/novel/show.php?id=202"), api=api
    )
    metadata = scraper.fetch_novel_metadata()
    assert metadata is not None
    chapters = scraper.fetch_chapter_list(metadata)
    assert [c.title for c in chapters] == ["第1話"]


def test_foreign_language_novel_metadata_returns_none():
    api = FakePixivAPI()
    api.detail["tags"] = [{"name": "区分1"}, {"name": "中文"}]
    scraper = PixivScraper(
        _novel("https://www.pixiv.net/novel/show.php?id=111"), api=api
    )
    assert scraper.fetch_novel_metadata() is None


def test_chinese_title_novel_metadata_returns_none():
    # 言語タグがなくてもタイトルが中国語（簡体字）の作品は収集対象にしない
    api = FakePixivAPI()
    api.detail["title"] = "黑丝堕落：网红妻的秘密奴役"
    api.detail["tags"] = [{"name": "合成"}]
    scraper = PixivScraper(
        _novel("https://www.pixiv.net/novel/show.php?id=111"), api=api
    )
    assert scraper.fetch_novel_metadata() is None


class ExpiringAuthAPI(FakePixivAPI):
    def __init__(self):
        super().__init__()
        self.auth_calls = 0
        self.refresh_token = "fake-refresh-token"

    def auth(self, refresh_token=None):
        self.auth_calls += 1
        self.refresh_token = "fake-rotated-refresh-token"

    def novel_detail(self, novel_id):
        if self.auth_calls == 0:
            return {
                "error": {
                    "user_message": "Error occurred at the OAuth process. invalid_grant"
                }
            }
        return super().novel_detail(novel_id)


def test_expired_token_reauths_and_retries():
    api = ExpiringAuthAPI()
    scraper = PixivScraper(
        _novel("https://www.pixiv.net/novel/show.php?id=111"), api=api
    )
    metadata = scraper.fetch_novel_metadata()
    assert metadata is not None
    assert metadata.title == "合成小説（単編）"
    assert api.auth_calls == 1


def test_deleted_series_metadata_returns_none():
    api = FakePixivAPI()
    api.novel_series = lambda series_id: {
        "error": {
            "user_message": (
                "This series no longer exists. "
                "It may have been deleted. Please check the series ID."
            )
        }
    }
    scraper = PixivScraper(
        _novel("https://www.pixiv.net/novel/series/999888"), api=api
    )
    assert scraper.fetch_novel_metadata() is None


class WebviewFallbackAPI(FakePixivAPI):
    def novel_text(self, novel_id):
        from pixivpy3 import PixivError

        raise PixivError(
            "Extract novel content error: 'NoneType' object has no attribute 'groups'"
        )

    def webview_novel(self, novel_id, raw=False):
        assert raw is True
        return (
            '<html><script>novel: {\n'
            ' "text": "フォールバック本文です。", "id": 111\n'
            "}, isOwnWork: false</script></html>"
        )


def test_webview_fallback_when_novel_text_parse_fails():
    scraper = PixivScraper(
        _novel("https://www.pixiv.net/novel/show.php?id=111"),
        api=WebviewFallbackAPI(),
    )
    content = scraper.fetch_chapter_content(
        "https://www.pixiv.net/novel/show.php?id=111"
    )
    assert content.content == "フォールバック本文です。"


def test_missing_novel_returns_none():
    api = FakePixivAPI()
    scraper = PixivScraper(
        _novel("https://www.pixiv.net/novel/show.php?id=999999"), api=api
    )
    assert scraper.fetch_novel_metadata() is None


class FakeSearchAPI:
    def __init__(self):
        self.pages = {
            None: {
                "novels": [
                    {
                        "id": 301,
                        "title": "単編A",
                        "series": None,
                        "x_restrict": 1,
                    },
                    {
                        "id": 302,
                        "title": "第1話",
                        "series": {"id": 888, "title": "シリーズA"},
                        "x_restrict": 1,
                    },
                    {
                        "id": 303,
                        "title": "第2話",
                        "series": {"id": 888, "title": "シリーズA"},
                        "x_restrict": 1,
                    },
                    {
                        "id": 305,
                        "title": "中国語の小説",
                        "series": None,
                        "x_restrict": 1,
                        "tags": [{"name": "中文/原创"}],
                    },
                    {
                        "id": 306,
                        "title": "全年齢の小説",
                        "series": None,
                        "x_restrict": 0,
                        "tags": [{"name": "合成"}],
                    },
                    {
                        "id": 307,
                        "title": "区分2の小説",
                        "series": None,
                        "x_restrict": 2,
                        "tags": [{"name": "合成"}],
                    },
                ],
                "next_url": "https://app-api.pixiv.net/v1/search/novel?offset=30",
            },
            "30": {
                "novels": [
                    {"id": 304, "title": "単編B", "series": None, "x_restrict": 1}
                ],
                "next_url": None,
            },
        }

    def search_novel(self, word, **kwargs):
        self.last_search_target = kwargs.get("search_target")
        return self.pages[kwargs.get("offset")]


def test_tag_search_dedupes_series_and_paginates(monkeypatch, db_session):
    service = SearchTagService(db_session)
    service.add("合成タグ")
    paused = service.add("停止タグ")
    service.set_enabled(paused.id, False)
    from repositories.services.app_setting_service import AppSettingService

    AppSettingService(db_session).set_many({"pixiv_tag_search_pages": "2"})
    db_session.commit()
    _use_synthetic_db(monkeypatch, db_session)

    searcher = PixivTagSearch(api=FakeSearchAPI())
    results = searcher.fetch_novel_list()

    assert searcher._api_override.last_search_target == "exact_match_for_tags"
    urls = [r.source_url for r in results]
    assert urls == [
        "https://www.pixiv.net/novel/show.php?id=301",
        "https://www.pixiv.net/novel/series/888",
        "https://www.pixiv.net/novel/show.php?id=304",
    ]
    assert all(r.site.value == "pixiv" for r in results)
    series = next(r for r in results if "series" in r.source_url)
    assert series.title == "シリーズA"


@pytest.mark.parametrize("url", ["https://www.pixiv.net/novel/show.php?id=111"])
def test_scraper_factory_creates_pixiv_scraper(url):
    from scrapes.scraper_factory import ScraperFactory

    scraper = ScraperFactory.create_scraper(_novel(url))
    assert isinstance(scraper, PixivScraper)


def _db_novel(id_, title, author, site, url, last_posted_at, duplicate_of_id=None):
    return NovelModel(
        id=id_,
        title=title,
        author=author,
        description="",
        site=site,
        source_url=url,
        last_posted_at=last_posted_at,
        duplicate_of_id=duplicate_of_id,
    )


def test_refresh_duplicate_relation_marks_later_novel(db_session):
    from repositories.services.novel_service import NovelService

    db_session.add_all(
        [
            _db_novel(1, "合成作品", "合成著者", "ノクターン", "https://example.com/n1/", BASE_TIME),
            _db_novel(
                2, "合成作品", "合成著者🖌小説家（区分1）", "pixiv",
                "https://www.pixiv.net/novel/show.php?id=201", BASE_TIME,
            ),
            _db_novel(3, "合成作品", "別人", "pixiv", "https://www.pixiv.net/novel/show.php?id=202", BASE_TIME),
            _db_novel(4, "別の作品", "合成著者", "pixiv", "https://www.pixiv.net/novel/show.php?id=203", BASE_TIME),
        ]
    )
    db_session.commit()
    service = NovelService(db_session)

    # 先登録の側は正のままで、重複としては扱わない
    assert service.refresh_duplicate_relation(1, "合成作品", "合成著者") is None
    # 著者の装飾違いでも同一作品として検出され、正のIDが返る
    assert service.refresh_duplicate_relation(2, "合成作品", "合成著者🖌小説家（区分1）") == 1
    # 著者が別人なら重複としない
    assert service.refresh_duplicate_relation(3, "合成作品", "別人") is None
    # 著者が同じでも別作品なら重複としない
    assert service.refresh_duplicate_relation(4, "別の作品", "合成著者") is None
    db_session.commit()

    assert db_session.get(NovelModel, 1).duplicate_of_id is None
    assert db_session.get(NovelModel, 2).duplicate_of_id == 1
    assert db_session.get(NovelModel, 3).duplicate_of_id is None


def test_search_shows_only_newer_duplicate(monkeypatch, db_session):
    from datetime import timedelta

    from models.chapter_model import ChapterModel
    from models.paragraph_model import ParagraphModel

    newer = BASE_TIME + timedelta(days=1)
    db_session.add_all(
        [
            _db_novel(1, "共通作品", "甲著者", "ノクターン", "https://example.com/n1/", BASE_TIME),
            _db_novel(
                2, "共通作品", "乙著者", "pixiv",
                "https://www.pixiv.net/novel/show.php?id=201", newer, duplicate_of_id=1,
            ),
            ChapterModel(id=1, novel_id=1, title="第1話", source_url="https://example.com/n1/1/", posted_at=BASE_TIME),
            ChapterModel(id=2, novel_id=2, title="第1話", source_url="https://www.pixiv.net/novel/show.php?id=201", posted_at=newer),
            ParagraphModel(chapter_id=1, content="銀の鍵が光った。"),
            ParagraphModel(chapter_id=2, content="銀の鍵が光った。"),
        ]
    )
    db_session.commit()
    _use_synthetic_db(monkeypatch, db_session)
    from app import app

    client = app.test_client()
    response = client.get("/search", query_string={"q": "銀の鍵"})
    assert response.status_code == 200
    # 新しい側（pixiv版）だけが検索結果に出る
    assert "乙著者".encode() in response.data
    assert "甲著者".encode() not in response.data

    # 小説IDを指定した表示では、古い側も直接開ける
    direct = client.get("/search", query_string={"novel_id": 1})
    assert "甲著者".encode() in direct.data or "共通作品".encode() in direct.data
