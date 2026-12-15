from datetime import datetime
import re
from langchain_text_splitters import RecursiveCharacterTextSplitter
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from models.chapter_history_model import ChapterHistoryModel
from models.chapter_model import ChapterModel
from repositories.services.paragraph_service import ParagraphService
from util.text_similarity import is_substantial_change


class ChapterQueries:
    def __init__(self, session: Session):
        self.session = session

    def upsert_chapter(
        self,
        novel_id: int,
        title: str,
        content: str,
        source_url: str,
        posted_at: datetime,
    ):

        paragragh_service = ParagraphService(session=self.session)

        chapter = self.get_chapter_by_source_url(source_url)
        is_new = False
        if chapter is None:
            try:
                # セーブポイント内で挿入し、重複エラー時は登録済みの章を更新扱いに切り替える
                with self.session.begin_nested():
                    chapter = ChapterModel(
                        novel_id=novel_id,
                        title=title,
                        source_url=source_url,
                        posted_at=posted_at,
                    )
                    self.session.add(chapter)
                    self.session.flush()
                is_new = True
            except IntegrityError:
                chapter = self.get_chapter_by_source_url(source_url)
                if chapter is None:
                    raise

        if not is_new:
            # 微修正の履歴は保存せず、大胆な変更のときだけ旧本文を履歴として残す
            old_content = paragragh_service.chapter_content(chapter_id=chapter.id)
            if is_substantial_change(old_content, content):
                history = ChapterHistoryModel(
                    chapter_id=chapter.id,
                    title=chapter.title,
                    content=old_content,
                    posted_at=chapter.posted_at,
                )

                self.session.add(history)
                self.session.flush()

            chapter.title = title
            chapter.posted_at = posted_at

            paragragh_service.delete_by_chapter_id(chapter_id=chapter.id)

        # 章のテキストを500文字ごとに分割してParagraphModelに格納する
        # 区切り文字が見つからない長文でも分割できるよう、最後に空文字を入れる
        text_splitter = RecursiveCharacterTextSplitter(
            chunk_size=500,
            chunk_overlap=0,
            separators=["。", "、", "．", "！", "？", "・", ""],
        )
        paragraphs = text_splitter.split_text(content)
        # model = SentenceTransformerSingleton.get_model()
        # embeddings = model.encode(paragraphs, show_progress_bar=False).tolist()
        # paragragh_service.batch_insert(
        #     chapter_id=chapter.id, contents=paragraphs, embeddings=embeddings
        # )
        paragragh_service.batch_insert(
            chapter_id=chapter.id, contents=paragraphs
        )

        return chapter

    def get_novel_by_id(self, novel_id: int) -> list[ChapterModel] | None:
        return self.session.query(ChapterModel).filter(ChapterModel.novel_id == novel_id).all()

    def get_chapter_by_source_url(self, source_url: str) -> ChapterModel | None:
        return (
            self.session.query(ChapterModel)
            .filter(ChapterModel.source_url == source_url)
            .one_or_none()
        )