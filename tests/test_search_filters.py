from contextlib import contextmanager
from datetime import datetime

from models.chapter_model import ChapterModel
from models.novel_model import NovelModel
from models.novel_tag_model import NovelTagModel
from models.paragraph_model import ParagraphModel
from models.tag_model import TagModel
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
                id=1, title="Web小説A", author="著者甲", description="", site="ノクターン",
                source_url="https://example.com/n1/", last_posted_at=BASE_TIME,
            ),
            NovelModel(
                id=2, title="Web小説B", author="著者乙", description="", site="pixiv",
                source_url="https://www.pixiv.net/novel/show.php?id=201", last_posted_at=BASE_TIME,
            ),
            NovelModel(
                id=3, title="ローカル作品XYZ", author="著者乙", description="", site="ローカル",
                source_url="pdfwork:abc123", last_posted_at=BASE_TIME,
            ),
            ChapterModel(id=1, novel_id=1, title="第1話", source_url="https://example.com/n1/1/", posted_at=BASE_TIME),
            ChapterModel(id=2, novel_id=2, title="第1話", source_url="https://www.pixiv.net/novel/show.php?id=201", posted_at=BASE_TIME),
            ChapterModel(id=3, novel_id=3, title="第1話", source_url="pdfwork:abc123#1", posted_at=BASE_TIME),
            ParagraphModel(chapter_id=1, content="銀の鍵が光った。"),
            ParagraphModel(chapter_id=2, content="銀の鍵が光った。"),
            ParagraphModel(chapter_id=3, content="銀の鍵が光った。"),
        ]
    )
    db_session.commit()


def _search(monkeypatch, db_session, **query):
    _use_synthetic_db(monkeypatch, db_session)
    from app import app

    return app.test_client().get("/search", query_string=query)


def test_origin_local_only(monkeypatch, db_session):
    _seed(db_session)
    response = _search(monkeypatch, db_session, q="銀の鍵", origin="local")
    assert response.status_code == 200
    assert "ローカル作品XYZ".encode() in response.data
    assert "Web小説A".encode() not in response.data
    assert "Web小説B".encode() not in response.data


def test_origin_web_only(monkeypatch, db_session):
    _seed(db_session)
    response = _search(monkeypatch, db_session, q="銀の鍵", origin="web")
    assert "Web小説A".encode() in response.data
    assert "Web小説B".encode() in response.data
    assert "ローカル作品XYZ".encode() not in response.data


def test_favorites_only(monkeypatch, db_session):
    _seed(db_session)
    NovelFavoriteService(db_session).toggle_chapter(2)
    db_session.commit()
    response = _search(monkeypatch, db_session, q="銀の鍵", favorites="1")
    assert "Web小説B".encode() in response.data
    assert "Web小説A".encode() not in response.data
    assert "ローカル作品XYZ".encode() not in response.data


def test_author_filter_partial_and_combined(monkeypatch, db_session):
    _seed(db_session)
    response = _search(monkeypatch, db_session, q="銀の鍵", author="著者乙")
    assert "Web小説B".encode() in response.data
    assert "ローカル作品XYZ".encode() in response.data
    assert "Web小説A".encode() not in response.data

    combined = _search(
        monkeypatch, db_session, q="銀の鍵", author="著者乙", origin="local"
    )
    assert "ローカル作品XYZ".encode() in combined.data
    assert "Web小説B".encode() not in combined.data


def test_tag_filter_is_or(monkeypatch, db_session):
    _seed(db_session)
    db_session.add_all(
        [
            TagModel(id=1, name="タグA"),
            TagModel(id=2, name="タグB"),
            NovelTagModel(novel_id=1, tag_id=1),
            NovelTagModel(novel_id=2, tag_id=2),
        ]
    )
    db_session.commit()
    response = _search(monkeypatch, db_session, q="銀の鍵", tags="タグA,タグB")
    assert "Web小説A".encode() in response.data
    assert "Web小説B".encode() in response.data
    assert "ローカル作品XYZ".encode() not in response.data


def test_popular_tag_chip_is_input_only_button(monkeypatch, db_session):
    _seed(db_session)
    db_session.add_all(
        [
            TagModel(id=1, name="タグA"),
            NovelTagModel(novel_id=1, tag_id=1),
        ]
    )
    db_session.commit()
    response = _search(monkeypatch, db_session, q="銀の鍵")
    # よく使うタグはリンクではなく入力欄へ追加するボタンで、キーワードチップも同様
    assert b"popular-tag-chip" in response.data
    assert 'data-tag="タグA"'.encode() in response.data
    assert b"appendKeywordToInput" in response.data


def test_sort_novel_id_desc_then_posted_asc(monkeypatch, db_session):
    from datetime import timedelta

    def chapter(cid, nid, title, days):
        return ChapterModel(
            id=cid, novel_id=nid, title=title,
            source_url=f"https://example.com/c{cid}/",
            posted_at=BASE_TIME + timedelta(days=days),
        )

    db_session.add_all(
        [
            NovelModel(id=1, title="小説A", author="著者甲", description="", site="ノクターン",
                       source_url="https://example.com/n1/", last_posted_at=BASE_TIME),
            NovelModel(id=2, title="小説B", author="著者乙", description="", site="ノクターン",
                       source_url="https://example.com/n2/", last_posted_at=BASE_TIME),
            chapter(11, 1, "Aの後の章", 3),
            chapter(12, 1, "Aの先の章", 1),
            chapter(21, 2, "Bの後の章", 2),
            chapter(22, 2, "Bの先の章", 0),
            ParagraphModel(chapter_id=11, content="銀の鍵"),
            ParagraphModel(chapter_id=12, content="銀の鍵"),
            ParagraphModel(chapter_id=21, content="銀の鍵"),
            ParagraphModel(chapter_id=22, content="銀の鍵"),
        ]
    )
    db_session.commit()
    response = _search(monkeypatch, db_session, q="銀の鍵", sort="id_desc")
    data = response.data
    # ノベルID降順（B→A）、同じ小説内は投稿日時の昇順
    assert data.index("Bの先の章".encode()) < data.index("Bの後の章".encode())
    assert data.index("Bの後の章".encode()) < data.index("Aの先の章".encode())
    assert data.index("Aの先の章".encode()) < data.index("Aの後の章".encode())


def test_pagination_shown_above_results(monkeypatch, db_session):
    _seed(db_session)
    from repositories.services.app_setting_service import AppSettingService

    AppSettingService(db_session).set_many({"results_per_page": "2"})
    db_session.commit()
    response = _search(monkeypatch, db_session, q="銀の鍵", sort="desc")
    data = response.data
    assert b"pagination-top" in data
    assert data.index(b"pagination-top") < data.index(b"result-list")


def test_origin_pixiv_only_and_site_shown(monkeypatch, db_session):
    _seed(db_session)
    response = _search(monkeypatch, db_session, q="銀の鍵", origin="pixiv")
    assert "Web小説B".encode() in response.data
    assert "Web小説A".encode() not in response.data
    assert "ローカル作品XYZ".encode() not in response.data
    # 検索結果にサイト名が表示される
    assert "サイト: pixiv".encode() in response.data
    # 対象範囲はラジオのトグルボタンとして描画される
    assert b'name="origin" value="pixiv" checked' in response.data
    assert b'id="origin-filter"' not in response.data
    # トグルを切り替えた時点で検索が送信される
    assert b"'.origin-toggle input[name=\"origin\"]'" in response.data
    assert b"requestSubmit" in response.data
    # 著者名は新しいウィンドウで著者の小説一覧を開くリンクになる
    assert "著者の小説一覧: 著者乙".encode() in response.data
    assert b"/author?author=%E8%91%97%E8%80%85%E4%B9%99" in response.data
    # あわせてキーワードなど他の条件を維持した絞り込み検索も選べる
    assert "著者名で絞り込む: 著者乙".encode() in response.data
    assert b"/?q=%E9%8A%80%E3%81%AE%E9%8D%B5" in response.data
    assert b"&origin=pixiv&author=" in response.data


def test_origin_nocturne_and_kakuyomu_only(monkeypatch, db_session):
    _seed(db_session)
    db_session.add_all(
        [
            NovelModel(
                id=4, title="カクヨム小説C", author="著者丙", description="", site="カクヨム",
                source_url="https://kakuyomu.example.invalid/works/1", last_posted_at=BASE_TIME,
            ),
            ChapterModel(id=4, novel_id=4, title="第1話", source_url="https://kakuyomu.example.invalid/works/1/episodes/1", posted_at=BASE_TIME),
            ParagraphModel(chapter_id=4, content="銀の鍵が光った。"),
        ]
    )
    db_session.commit()
    nocturne = _search(monkeypatch, db_session, q="銀の鍵", origin="nocturne")
    assert "Web小説A".encode() in nocturne.data
    assert "Web小説B".encode() not in nocturne.data
    assert "カクヨム小説C".encode() not in nocturne.data
    kakuyomu = _search(monkeypatch, db_session, q="銀の鍵", origin="kakuyomu")
    assert "カクヨム小説C".encode() in kakuyomu.data
    assert "Web小説A".encode() not in kakuyomu.data


def test_many_tags_collapsed_after_five(monkeypatch, db_session):
    _seed(db_session)
    tag_names = [f"合成タグ{i}" for i in range(1, 8)]
    db_session.add_all(TagModel(id=i + 1, name=name) for i, name in enumerate(tag_names))
    db_session.add_all(
        NovelTagModel(novel_id=1, tag_id=i + 1) for i in range(len(tag_names))
    )
    db_session.commit()
    response = _search(monkeypatch, db_session, q="銀の鍵")
    data = response.data
    # タグは先頭5件だけを通常表示し、残りは折りたたむ（結果カード内を確認する）
    card_start = data.index(b'data-novel-id="1"')
    card = data[card_start:data.index(b"</article>", card_start)]
    assert b'class="tag-overflow"' in card
    assert "ほか2件のタグ".encode() in card
    overflow_index = card.index(b'class="tag-overflow"')
    assert "合成タグ5".encode() in card[:overflow_index]
    assert "合成タグ6".encode() not in card[:overflow_index]
    assert "合成タグ7".encode() in card[overflow_index:]
    # 章リンクにはキーワードが引き継がれる
    assert b"/chapter/1?q=" in data


def test_search_page_favorite_author_chips_and_clear_button(monkeypatch, db_session):
    _seed(db_session)
    NovelFavoriteService(db_session).toggle_chapter(2)
    db_session.commit()
    response = _search(monkeypatch, db_session, q="銀の鍵")
    data = response.data
    # お気に入り著者のチップが検索画面にも出る
    assert "お気に入り著者".encode() in data
    assert b"&author=%E8%91%97%E8%80%85%E4%B9%99&favorites=" in data
    # 検索条件をクリアするボタンがある
    assert b'id="clear-search-conditions"' in data
    assert "条件をクリア".encode() in data
    assert b"clearSearchConditions" in data

    # 絞り込み中の著者のチップは選択状態になり、再クリックで外せるリンクになる
    filtered = _search(monkeypatch, db_session, q="銀の鍵", author="著者乙")
    assert b"chip chip-active" in filtered.data
    assert b"&author=&favorites=" in filtered.data


def test_author_page_lists_novels_by_author(monkeypatch, db_session):
    _seed(db_session)
    db_session.add(
        NovelModel(
            id=9, title="除外済み小説", author="著者乙", description="", site="pixiv",
            source_url="https://example.com/excluded/", last_posted_at=BASE_TIME,
            excluded=True,
        )
    )
    db_session.commit()
    _use_synthetic_db(monkeypatch, db_session)
    from app import app

    response = app.test_client().get("/author", query_string={"author": "著者乙"})
    assert response.status_code == 200
    assert "Web小説B".encode() in response.data
    assert "ローカル作品XYZ".encode() in response.data
    assert "Web小説A".encode() not in response.data
    assert "除外済み小説".encode() not in response.data
    assert "章数: 1章".encode() in response.data
