from contextlib import contextmanager

from models.search_author_model import SearchAuthorModel
from models.search_tag_model import SearchTagModel
from repositories.services.search_author_service import SearchAuthorService
from repositories.services.search_tag_service import SearchTagService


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


def test_search_tag_add_pause_resume_and_delete(db_session):
    service = SearchTagService(db_session)
    tag = service.add(" 合成タグ ")
    db_session.commit()
    assert tag.name == "合成タグ"
    assert tag.enabled is True

    # 同名の再追加では重複しない
    service.add("合成タグ")
    db_session.commit()
    assert db_session.query(SearchTagModel).count() == 1

    # 一時停止すると収集対象（有効分）から外れる
    assert service.set_enabled(tag.id, False) is True
    db_session.commit()
    assert service.get_active() == []
    assert [t.name for t in service.get_all()] == ["合成タグ"]

    # 停止中の同名を再追加すると再開する
    service.add("合成タグ")
    db_session.commit()
    assert [t.name for t in service.get_active()] == ["合成タグ"]

    assert service.delete(tag.id) is True
    db_session.commit()
    assert service.get_all() == []


def test_search_author_keyword_filter_and_active(db_session):
    service = SearchAuthorService(db_session)
    service.add("合成著者甲")
    author = service.add("合成著者乙")
    service.set_enabled(author.id, False)
    db_session.commit()

    assert [a.name for a in service.get_all("甲")] == ["合成著者甲"]
    assert [a.name for a in service.get_active()] == ["合成著者甲"]
    assert db_session.query(SearchAuthorModel).count() == 2


def test_discovery_uses_only_active_targets(monkeypatch, db_session):
    tag_service = SearchTagService(db_session)
    tag_service.add("有効タグ")
    paused_tag = tag_service.add("停止タグ")
    tag_service.set_enabled(paused_tag.id, False)
    author_service = SearchAuthorService(db_session)
    author_service.add("有効著者")
    paused_author = author_service.add("停止著者")
    author_service.set_enabled(paused_author.id, False)
    db_session.commit()
    _use_synthetic_db(monkeypatch, db_session)

    from search.nocturne_author_search import NocturneAuthorSearch
    from search.nocturne_tag_search import NocturneTagSearch

    assert [t.name for t in NocturneTagSearch().get_all_search_tags()] == ["有効タグ"]
    assert [a.name for a in NocturneAuthorSearch().get_all_search_authors()] == [
        "有効著者"
    ]


def test_search_targets_page_and_actions(monkeypatch, db_session):
    tag = SearchTagService(db_session).add("画面タグ")
    author = SearchAuthorService(db_session).add("画面著者")
    db_session.commit()
    _use_synthetic_db(monkeypatch, db_session)
    from app import app

    client = app.test_client()

    response = client.get("/search_targets")
    assert response.status_code == 200
    # タブUI（収集タグが初期選択で、他パネルは隠れている）
    assert b'role="tablist"' in response.data
    assert b'id="tab-search_tags"' in response.data
    assert b'aria-selected="true"' in response.data
    assert (
        b'id="panel-search_authors" aria-labelledby="tab-search_authors" hidden'
        in response.data
    )
    assert "収集タグ（1件）".encode() in response.data
    assert "収集著者（1件）".encode() in response.data
    assert "画面タグ".encode() in response.data
    assert "画面著者".encode() in response.data
    # ヘッダーは登録・管理のドロップダウンにまとまっている
    assert "登録</summary>".encode() in response.data
    assert "管理</summary>".encode() in response.data
    assert b"/search_targets" in response.data

    # キーワードで絞り込まれる
    filtered = client.get("/search_targets", query_string={"q": "画面著者"})
    assert "画面タグ".encode() not in filtered.data
    assert "画面著者".encode() in filtered.data

    # 追加
    created = client.post("/search_tags/create", data={"name": "追加タグ"})
    assert created.status_code == 302
    db_session.commit()
    assert db_session.query(SearchTagModel).filter_by(name="追加タグ").count() == 1

    # 一時停止
    toggled = client.post(
        "/search_authors/toggle", data={"id": str(author.id), "enabled": "0"}
    )
    assert toggled.status_code == 302
    db_session.commit()
    assert db_session.get(SearchAuthorModel, author.id).enabled is False

    # 削除
    deleted = client.post("/search_tags/delete", data={"id": str(tag.id)})
    assert deleted.status_code == 302
    db_session.commit()
    assert db_session.query(SearchTagModel).filter_by(name="画面タグ").count() == 0
