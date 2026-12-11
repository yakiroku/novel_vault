from contextlib import contextmanager

from models.pixiv_author_model import PixivAuthorModel
from repositories.services.pixiv_author_service import PixivAuthorService
from search.pixiv_author_search import PixivAuthorSearch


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


def test_pixiv_author_add_pause_resume_and_delete(db_session):
    service = PixivAuthorService(db_session)
    author = service.add(12345, "合成pixiv著者")
    db_session.commit()
    assert author.user_id == 12345
    assert author.enabled is True

    # 同IDの再追加では重複しない
    service.add(12345)
    db_session.commit()
    assert db_session.query(PixivAuthorModel).count() == 1

    assert service.set_enabled(author.id, False) is True
    db_session.commit()
    assert service.get_active() == []

    # 停止中の同IDを再追加すると再開し、表示名も更新される
    service.add(12345, "新しい表示名")
    db_session.commit()
    active = service.get_active()
    assert [a.user_id for a in active] == [12345]
    assert active[0].name == "新しい表示名"

    # キーワードは表示名とIDの両方に一致する
    assert [a.user_id for a in service.get_all("新しい")] == [12345]
    assert [a.user_id for a in service.get_all("2345")] == [12345]

    assert service.delete(author.id) is True
    db_session.commit()
    assert service.get_all() == []


class FakeAuthorAPI:
    def __init__(self):
        self.pages = {
            None: {
                "novels": [
                    {"id": 401, "title": "単編A", "series": None, "x_restrict": 1, "tags": [{"name": "合成"}]},
                    {"id": 402, "title": "第1話", "series": {"id": 900, "title": "シリーズA"}, "x_restrict": 1, "tags": []},
                    {"id": 403, "title": "第2話", "series": {"id": 900, "title": "シリーズA"}, "x_restrict": 1, "tags": []},
                    {"id": 404, "title": "全年齢", "series": None, "x_restrict": 0, "tags": []},
                    {"id": 405, "title": "区分2", "series": None, "x_restrict": 2, "tags": []},
                    {"id": 406, "title": "中国語", "series": None, "x_restrict": 1, "tags": [{"name": "中文"}]},
                ],
                "next_url": "https://app-api.pixiv.net/v1/user/novels?offset=30",
            },
            "30": {
                "novels": [{"id": 407, "title": "単編B", "series": None, "x_restrict": 1, "tags": []}],
                "next_url": None,
            },
        }

    def user_novels(self, user_id, offset=None):
        return self.pages[offset]


def test_author_search_filters_and_dedupes_series(monkeypatch, db_session):
    service = PixivAuthorService(db_session)
    service.add(12345, "合成pixiv著者")
    paused = service.add(67890, "停止中の著者")
    service.set_enabled(paused.id, False)
    db_session.commit()
    _use_synthetic_db(monkeypatch, db_session)

    searcher = PixivAuthorSearch(api=FakeAuthorAPI())
    # 初回は全ページ（バックフィル）取得し、完了後はバックフィル済みになる
    results = searcher.fetch_novel_list()
    db_session.commit()

    assert [r.source_url for r in results] == [
        "https://www.pixiv.net/novel/show.php?id=401",
        "https://www.pixiv.net/novel/series/900",
        "https://www.pixiv.net/novel/show.php?id=407",
    ]
    assert (
        db_session.query(PixivAuthorModel).filter_by(user_id=12345).one().backfilled
        is True
    )

    # 2回目以降は最新1ページのみ取得する
    second_results = searcher.fetch_novel_list()
    assert [r.source_url for r in second_results] == [
        "https://www.pixiv.net/novel/show.php?id=401",
        "https://www.pixiv.net/novel/series/900",
    ]


def test_pixiv_author_create_from_url_fetches_name(monkeypatch, db_session):
    _use_synthetic_db(monkeypatch, db_session)
    import app as app_module

    monkeypatch.setattr(
        app_module, "_fetch_pixiv_author_name", lambda user_id: "取得した著者名"
    )
    client = app_module.app.test_client()

    created = client.post(
        "/pixiv_authors/create",
        data={"user_id": "https://www.pixiv.net/en/users/67890"},
    )
    assert created.status_code == 302
    db_session.commit()
    author = db_session.query(PixivAuthorModel).filter_by(user_id=67890).one()
    assert author.name == "取得した著者名"


def test_extract_pixiv_user_id_variants():
    from app import _extract_pixiv_user_id

    assert _extract_pixiv_user_id("12345") == 12345
    assert _extract_pixiv_user_id("https://www.pixiv.net/users/12345") == 12345
    assert _extract_pixiv_user_id("https://www.pixiv.net/en/users/12345") == 12345
    assert (
        _extract_pixiv_user_id("https://www.pixiv.net/member.php?id=12345") == 12345
    )
    assert _extract_pixiv_user_id("not-a-url") is None


def test_search_targets_page_pixiv_author_actions(monkeypatch, db_session):
    _use_synthetic_db(monkeypatch, db_session)
    from app import app

    client = app.test_client()

    response = client.get("/search_targets")
    assert response.status_code == 200
    assert "pixiv収集著者".encode() in response.data

    created = client.post(
        "/pixiv_authors/create", data={"user_id": "12345", "name": "画面の著者"}
    )
    assert created.status_code == 302
    db_session.commit()
    author = db_session.query(PixivAuthorModel).filter_by(user_id=12345).one()
    assert author.name == "画面の著者"

    page = client.get("/search_targets")
    assert "画面の著者".encode() in page.data
    assert b"ID: 12345" in page.data

    toggled = client.post(
        "/pixiv_authors/toggle", data={"id": str(author.id), "enabled": "0"}
    )
    assert toggled.status_code == 302
    db_session.commit()
    assert db_session.get(PixivAuthorModel, author.id).enabled is False

    deleted = client.post("/pixiv_authors/delete", data={"id": str(author.id)})
    assert deleted.status_code == 302
    db_session.commit()
    assert db_session.query(PixivAuthorModel).count() == 0
