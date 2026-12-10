from datetime import datetime

from models.chapter_history_model import ChapterHistoryModel
from models.chapter_model import ChapterModel
from models.novel_model import NovelModel
from models.paragraph_model import ParagraphModel
from repositories.services.chapter_service import ChapterService
from settings import LOCAL_TZ
from shared.schemas.chapter import Chapter
from shared.schemas.chapter_content import ChapterContent

POSTED_AT = LOCAL_TZ.localize(datetime(2026, 12, 1, 10, 0))
CHAPTER_URL = "https://example.com/n1/1/"


def _setup_novel(db_session):
    db_session.add(
        NovelModel(
            id=1,
            title="小説",
            author="著者",
            description="",
            site="ノクターン",
            source_url="https://example.com/n1/",
            last_posted_at=POSTED_AT,
        )
    )
    db_session.commit()


def _paragraph_texts(db_session, chapter_id):
    return [
        p.content
        for p in db_session.query(ParagraphModel)
        .filter_by(chapter_id=chapter_id)
        .order_by(ParagraphModel.id)
        .all()
    ]


def test_upsert_inserts_new_chapter_with_paragraphs(db_session):
    _setup_novel(db_session)
    service = ChapterService(db_session)

    service.upsert(
        novel_id=1,
        chapter=Chapter(title="第1話", source_url=CHAPTER_URL, posted_at=POSTED_AT),
        chapter_content=ChapterContent(content="最初の文です。次の文です。"),
    )
    db_session.commit()

    chapter = db_session.query(ChapterModel).filter_by(source_url=CHAPTER_URL).one()
    assert chapter.title == "第1話"
    assert any("最初の文です" in text for text in _paragraph_texts(db_session, chapter.id))


def test_upsert_existing_chapter_keeps_history_and_replaces_paragraphs(db_session):
    _setup_novel(db_session)
    service = ChapterService(db_session)
    service.upsert(
        novel_id=1,
        chapter=Chapter(title="旧タイトル", source_url=CHAPTER_URL, posted_at=POSTED_AT),
        chapter_content=ChapterContent(content="旧本文の内容です。"),
    )
    db_session.commit()

    service.upsert(
        novel_id=1,
        chapter=Chapter(title="新タイトル", source_url=CHAPTER_URL, posted_at=POSTED_AT),
        chapter_content=ChapterContent(content="新本文の内容です。"),
    )
    db_session.commit()

    chapters = db_session.query(ChapterModel).filter_by(source_url=CHAPTER_URL).all()
    assert len(chapters) == 1
    assert chapters[0].title == "新タイトル"

    histories = db_session.query(ChapterHistoryModel).filter_by(chapter_id=chapters[0].id).all()
    assert len(histories) == 1
    assert histories[0].title == "旧タイトル"
    assert "旧本文" in histories[0].content

    paragraphs = _paragraph_texts(db_session, chapters[0].id)
    assert paragraphs
    assert all("旧本文" not in text for text in paragraphs)
