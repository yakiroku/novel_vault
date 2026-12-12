import os

# DB接続やスクレイピング先URLを参照するモジュールをimportする前にダミー値を入れておく。
# エンジン生成は遅延接続のため、ダミー値でもimportは成功し、実DBには接続しない。
os.environ.setdefault("TIDB_DB_USER", "ci-user")
os.environ.setdefault("TIDB_DB_PASS", "ci-password")
os.environ.setdefault("TIDB_DB_HOST", "ci.invalid")
os.environ.setdefault("TIDB_DB_PORT", "4000")
os.environ.setdefault("TIDB_DB_NAME", "ci_db")
os.environ.setdefault("TIDB_DB_CA", "/etc/ssl/cert.pem")
os.environ.setdefault("NOCTURNE_DAILY_RANKED_URL", "https://example.com/rank/daily")
os.environ.setdefault("NOCTURNE_WEEKLY_RANKED_URL", "https://example.com/rank/weekly")
os.environ.setdefault("NOCTURNE_MONTHLY_RANKED_URL", "https://example.com/rank/monthly")
os.environ.setdefault("NOCTURNE_QUARTERLY_RANKED_URL", "https://example.com/rank/quarterly")
os.environ.setdefault("NOCTURNE_YEARLY_RANKED_URL", "https://example.com/rank/yearly")
os.environ.setdefault("NOCTURNE_TAG_SEARCH_URL", "https://example.com/search?word=")
os.environ.setdefault("NOCTURNE_NOVEL_VIEW_URL", "https://example.com/infotop/")
os.environ.setdefault("KAKUYOMU_TAG_SEARCH_URL", "https://example.com/kakuyomu/search?q=dummy")

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from models import Base
from models.chapter_model import ChapterModel
from models.excluded_tag_model import ExcludedTagModel
from models.novel_favorite_model import NovelFavoriteModel
from models.novel_favorite_tag_model import NovelFavoriteTagModel
from models.novel_model import NovelModel
from models.novel_tag_model import NovelTagModel
from models.paragraph_model import ParagraphModel
from models.app_setting_model import AppSettingModel
from models.chapter_favorite_model import ChapterFavoriteModel
from models.chapter_favorite_tag_model import ChapterFavoriteTagModel
from models.pixiv_author_model import PixivAuthorModel
from models.search_author_model import SearchAuthorModel
from models.search_tag_model import SearchTagModel
from models.tag_model import TagModel

# NovelModelは同一名のIndexを二重に定義しており、MySQLでは問題ないがSQLiteでは作成に失敗するため、
# テスト用メタデータから重複分を取り除く（プロダクション定義には触らない）。
for _table in Base.metadata.tables.values():
    _seen: set[str] = set()
    for _index in list(_table.indexes):
        if _index.name in _seen:
            _table.indexes.discard(_index)
        _seen.add(_index.name)


@pytest.fixture()
def db_session():
    """SQLiteインメモリDBのセッションを1テストごとに用意する。"""
    engine = create_engine("sqlite://")
    Base.metadata.create_all(
        engine,
        tables=[
            NovelModel.__table__,
            ChapterModel.__table__,
            ParagraphModel.__table__,
            TagModel.__table__,
            NovelTagModel.__table__,
            NovelFavoriteTagModel.__table__,
            NovelFavoriteModel.__table__,
            ExcludedTagModel.__table__,
            SearchTagModel.__table__,
            SearchAuthorModel.__table__,
            PixivAuthorModel.__table__,
            AppSettingModel.__table__,
            ChapterFavoriteModel.__table__,
            ChapterFavoriteTagModel.__table__,
        ],
    )
    # chapter_histories はMySQLのLONGTEXTを含むため、SQLite用に同等カラムで手動作成する
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE chapter_histories ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "chapter_id INTEGER NOT NULL REFERENCES chapters(id), "
                "title TEXT NOT NULL, "
                "content TEXT NOT NULL, "
                "posted_at DATETIME NOT NULL, "
                "created_at DATETIME NOT NULL)"
            )
        )

    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()
