from contextlib import contextmanager

from models.search_author_model import SearchAuthorModel
from repositories.services.app_setting_service import AppSettingService
from repositories.services.search_author_service import SearchAuthorService
from util.nocturne_helper import NocturneHelper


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


def test_app_setting_defaults_and_overrides(db_session):
    service = AppSettingService(db_session)

    # 未設定時は既定値が返る
    assert service.get_int("pixiv_tag_search_pages") == 3
    assert service.get_int("results_per_page") == 50
    assert service.get_allowed_x_restricts() == {1}
    assert service.get_bool("pixiv_foreign_language_filter_enabled") is True

    service.set_many(
        {
            "pixiv_tag_search_pages": "5",
            "pixiv_allowed_x_restricts": "1,2",
            "pixiv_api_interval_seconds": "0.5",
        }
    )
    db_session.commit()

    fresh = AppSettingService(db_session)
    assert fresh.get_int("pixiv_tag_search_pages") == 5
    assert fresh.get_allowed_x_restricts() == {1, 2}
    assert fresh.get_float("pixiv_api_interval_seconds") == 0.5


def test_settings_page_save(monkeypatch, db_session):
    _use_synthetic_db(monkeypatch, db_session)
    from app import app

    client = app.test_client()

    response = client.get("/settings")
    assert response.status_code == 200
    assert "タグ検索の取得ページ数".encode() in response.data
    assert b'value="3"' in response.data

    saved = client.post(
        "/settings/save",
        data={
            "pixiv_tag_search_pages": "2",
            "pixiv_author_search_pages": "1",
            "pixiv_author_backfill_max_pages": "50",
            "pixiv_api_interval_seconds": "0.5",
            "allowed_x_restrict": ["0", "1"],
            "pixiv_foreign_language_filter_enabled": "on",
            "results_per_page": "30",
            "pdf_preview_ttl_seconds": "7200",
            "nocturne_tag_search_pages": "2",
            "nocturne_author_search_pages": "3",
        },
    )
    assert saved.status_code == 302
    db_session.commit()

    service = AppSettingService(db_session)
    assert service.get_int("pixiv_tag_search_pages") == 2
    assert service.get_allowed_x_restricts() == {0, 1}
    assert service.get_int("nocturne_author_search_pages") == 3


class FakeResponse:
    def __init__(self, text):
        self.text = text

    def raise_for_status(self):
        pass


def test_nocturne_author_search_backfills_first_time_only(monkeypatch, db_session):
    author = SearchAuthorService(db_session).add("合成著者")
    db_session.commit()
    _use_synthetic_db(monkeypatch, db_session)
    monkeypatch.setenv("NOCTURNE_TAG_SEARCH_URL", "https://example.com/search?word=")
    calls: list[str] = []

    page1 = '<a class="tl" href="/n111/">小説A</a><a class="nextlink" href="#">次</a>'
    page2 = '<a class="tl" href="/n222/">小説B</a>'

    def fake_request(url):
        calls.append(url)
        return FakeResponse(page2 if "p=2" in url else page1)

    monkeypatch.setattr(NocturneHelper, "request", staticmethod(fake_request))

    from search.nocturne_author_search import NocturneAuthorSearch

    # 初回は全ページ取得し、バックフィル済みとして記録される
    first = NocturneAuthorSearch().fetch_novel_list()
    db_session.commit()
    assert [n.title for n in first] == ["小説A", "小説B"]
    assert db_session.get(SearchAuthorModel, author.id).backfilled is True

    # 2回目以降は通常時ページ数（既定1ページ）のみ
    calls.clear()
    second = NocturneAuthorSearch().fetch_novel_list()
    assert [n.title for n in second] == ["小説A"]
    assert all("p=1" in url for url in calls)
