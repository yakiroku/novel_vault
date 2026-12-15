from contextlib import contextmanager
from datetime import datetime

import pytest

from models.chapter_model import ChapterModel
from models.novel_model import NovelModel
from models.paragraph_model import ParagraphModel
from repositories.services.novel_favorite_service import NovelFavoriteService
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


def _seed(db_session):
    db_session.add_all(
        [
            NovelModel(
                id=1, title="合成小説A", author="著者甲", description="", site="ノクターン",
                source_url="https://example.com/n1/", last_posted_at=BASE_TIME,
            ),
            NovelModel(
                id=2, title="合成小説B", author="著者乙", description="", site="ノクターン",
                source_url="https://example.com/n2/", last_posted_at=BASE_TIME,
            ),
            NovelModel(
                id=3, title="合成小説C", author="著者丙", description="", site="ノクターン",
                source_url="https://example.com/n3/", last_posted_at=BASE_TIME,
            ),
            ChapterModel(
                id=1, novel_id=1, title="第1話",
                source_url="https://example.com/n1/1/", posted_at=BASE_TIME,
            ),
            ChapterModel(
                id=2, novel_id=2, title="第1話",
                source_url="https://example.com/n2/1/", posted_at=BASE_TIME,
            ),
            ChapterModel(
                id=3, novel_id=3, title="第1話",
                source_url="https://example.com/n3/1/", posted_at=BASE_TIME,
            ),
            ChapterModel(
                id=4, novel_id=3, title="第2話",
                source_url="https://example.com/n3/2/", posted_at=BASE_TIME,
            ),
            # 小説A: 同じ章の別段落に2語が分かれて現れる（章単位ANDで引っかかる）
            ParagraphModel(chapter_id=1, content="銀の鍵が光った。本をよむのが好き。"),
            ParagraphModel(chapter_id=1, content="赤い扉が開いた。"),
            ParagraphModel(chapter_id=2, content="銀の鍵だけが光った。"),
            # 小説C: 1語目と2語目が別々の章に分かれる（章単位ANDでは引っかからない）
            ParagraphModel(chapter_id=3, content="銀の鍵が光った。"),
            ParagraphModel(chapter_id=4, content="赤い扉が開いた。"),
        ]
    )
    db_session.commit()


def test_search_and_mode_requires_all_terms(monkeypatch, db_session):
    _seed(db_session)
    _use_synthetic_db(monkeypatch, db_session)
    from app import app

    response = app.test_client().get("/search", query_string={"q": "銀の鍵 赤い扉"})

    assert response.status_code == 200
    assert "合成小説A".encode() in response.data
    # 1語しか含まない小説Bと、語が別章に分かれる小説Cは章単位ANDでは引っかからない
    assert "合成小説B".encode() not in response.data
    assert "合成小説C".encode() not in response.data
    # 別段落の両語がスニペットとしてハイライト表示される
    assert '<mark class="keyword-hit">銀の鍵</mark>'.encode() in response.data
    assert '<mark class="keyword-hit">赤い扉</mark>'.encode() in response.data


def test_search_or_mode_matches_any_term(monkeypatch, db_session):
    _seed(db_session)
    _use_synthetic_db(monkeypatch, db_session)
    from app import app

    response = app.test_client().get(
        "/search", query_string={"q": "銀の鍵 存在しない語qxz", "match": "or"}
    )

    assert response.status_code == 200
    assert "合成小説A".encode() in response.data


def test_search_matches_kana_variant(monkeypatch, db_session):
    _seed(db_session)
    _use_synthetic_db(monkeypatch, db_session)
    from app import app

    # 本文はひらがな「よむ」だが、カタカナの「ヨム」でも引っかかる
    response = app.test_client().get("/search", query_string={"q": "ヨム"})

    assert response.status_code == 200
    assert "合成小説A".encode() in response.data


def test_advanced_conditions_collapsed_by_default(monkeypatch, db_session):
    _seed(db_session)
    _use_synthetic_db(monkeypatch, db_session)
    from app import app

    response = app.test_client().get("/search", query_string={"q": "銀の鍵"})

    assert response.status_code == 200
    # 詳細条件・よく使う検索は初期状態では折りたたまれている
    assert b'<details class="advanced-search" id="advanced-search"' in response.data
    assert b'id="advanced-search" open' not in response.data
    assert b'<details class="saved-search-details" id="saved-search-details">' in response.data
    # よく使うキーワードはキーワード入力の直後、よく使う検索は詳細条件より下に置かれる
    assert response.data.index(b'id="q"') < response.data.index(
        b'id="frequent-keywords"'
    ) < response.data.index(b'id="advanced-search"') < response.data.index(
        b'id="saved-search-details"'
    )


def test_save_search_button_near_search_field(monkeypatch, db_session):
    _seed(db_session)
    _use_synthetic_db(monkeypatch, db_session)
    from app import app

    response = app.test_client().get("/search", query_string={"q": "銀の鍵"})

    assert response.status_code == 200
    # 保存ボタンは検索欄の近くにあり、保存結果の通知欄がある
    assert response.data.index(b'id="save-current-search"') < response.data.index(
        b'id="advanced-search"'
    )
    assert b'id="save-search-feedback"' in response.data
    assert b"showSavedSearchFeedback" in response.data
    assert "すでに保存されています。".encode() in response.data
    # よく使うキーワードは既存値を置き換えて入れる（タグ側の追加方式はそのまま）
    assert b"input.value = keyword;" in response.data
    assert b"${prefix}${tag}" in response.data


@pytest.mark.parametrize(
    "query_string",
    [
        {"q": "銀の鍵", "targets": "author"},
        {"q": "銀の鍵", "tags": "何かのタグ"},
    ],
)
def test_advanced_conditions_open_when_active(monkeypatch, db_session, query_string):
    _seed(db_session)
    _use_synthetic_db(monkeypatch, db_session)
    from app import app

    response = app.test_client().get("/search", query_string=query_string)

    assert response.status_code == 200
    # 検索対象やタグが指定されているときは詳細条件が開いた状態で表示される
    assert b'<details class="advanced-search" id="advanced-search" open>' in response.data


def test_search_page_has_favorite_add_dialog(monkeypatch, db_session):
    _seed(db_session)
    service = NovelFavoriteService(db_session)
    service.toggle_chapter(2, ["よく使うタグX"])
    db_session.commit()
    _use_synthetic_db(monkeypatch, db_session)
    from app import app

    response = app.test_client().get("/search", query_string={"q": "銀の鍵"})

    assert response.status_code == 200
    assert b'id="favorite-add-dialog"' in response.data
    assert "よく使うお気に入りタグ".encode() in response.data
    assert "よく使うタグX".encode() in response.data
    # 新規タグの入力欄があり、よく使うタグがよく使うキーワードより上にある
    assert b'id="favorite-add-new-tag"' in response.data
    assert response.data.index(b'id="favorite-add-tags-label"') < response.data.index(
        b'id="favorite-add-frequent-label"'
    )
    # サーバー描画チップも含めて切り替えられることと、選択中の表示があること
    assert b'closest(".fav-tag-pick")' in response.data
    assert b'id="favorite-add-selected"' in response.data


def test_toggle_route_with_tags(monkeypatch, db_session):
    _seed(db_session)
    _use_synthetic_db(monkeypatch, db_session)
    from app import app

    client = app.test_client()
    response = client.post(
        "/novel_favorites/toggle",
        data={"chapter_id": "1", "tags": "銀の鍵"},
        headers={"X-Requested-With": "XMLHttpRequest"},
    )
    assert response.status_code == 200
    db_session.commit()
    service = NovelFavoriteService(db_session)
    assert service.get_tags_by_chapter_ids([1]) == {1: {"お気に入り", "銀の鍵"}}


def test_favorites_search_and_mode(monkeypatch, db_session):
    _seed(db_session)
    service = NovelFavoriteService(db_session)
    service.toggle_chapter(1)
    service.toggle_chapter(2)
    db_session.commit()
    _use_synthetic_db(monkeypatch, db_session)
    from app import app

    response = app.test_client().get(
        "/favorites", query_string={"q": "銀の鍵 赤い扉"}
    )

    assert response.status_code == 200
    assert "合成小説A".encode() in response.data
    assert "合成小説B".encode() not in response.data


def test_search_snippets_overflow_is_collapsible(monkeypatch, db_session):
    db_session.add_all(
        [
            NovelModel(
                id=1, title="合成小説A", author="著者甲", description="", site="ノクターン",
                source_url="https://example.com/n1/", last_posted_at=BASE_TIME,
            ),
            ChapterModel(
                id=1, novel_id=1, title="第1話",
                source_url="https://example.com/n1/1/", posted_at=BASE_TIME,
            ),
        ]
    )
    for index in range(1, 6):
        db_session.add(
            ParagraphModel(
                chapter_id=1, content=f"銀の鍵・一致箇所{index}番目です。"
            )
        )
    db_session.commit()
    _use_synthetic_db(monkeypatch, db_session)
    from app import app

    response = app.test_client().get("/search", query_string={"q": "銀の鍵"})

    assert response.status_code == 200
    # 先頭3件は通常表示され、残りは折りたたみ内にその場で確認できる
    assert "一致箇所3番目".encode() in response.data
    assert "一致箇所4番目".encode() in response.data
    assert "一致箇所5番目".encode() in response.data
    assert "ほか2段落にも一致があります".encode() in response.data
    assert b'class="snippet-overflow"' in response.data
    assert "本文で確認する".encode() not in response.data


def test_favorite_button_shown_in_novel_browse(monkeypatch, db_session):
    _seed(db_session)
    NovelFavoriteService(db_session).toggle_chapter(1)
    db_session.commit()
    _use_synthetic_db(monkeypatch, db_session)
    from app import app

    response = app.test_client().get("/search", query_string={"novel_id": "1"})

    assert response.status_code == 200
    # 小説で絞り込んだ表示でも章ごとの星ボタンが出て、登録済みの章は★になる
    assert b'name="chapter_id" value="1"' in response.data
    assert "★ お気に入り".encode() in response.data
