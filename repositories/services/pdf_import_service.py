import hashlib
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sqlalchemy.orm import Session

from repositories.services.chapter_service import ChapterService
from repositories.services.novel_service import NovelService
from settings import LOCAL_TZ
from shared.enums.site import Site
from shared.schemas.chapter import Chapter
from shared.schemas.chapter_content import ChapterContent
from shared.schemas.novel_metadata import NovelMetadata
from shared.schemas.novel_summary import NovelSummary
from util.pdf_text_extractor import PdfTextExtractor


@dataclass
class PdfImportResult:
    novel_id: int
    title: str
    source_url: str
    chapter_count: int
    first_chapter_id: int | None
    page_count: int
    total_chars: int


class PdfImportService:
    """PDFを小説として登録するサービス（コミットは呼び出し側の責務）"""

    MIN_PAGES_PER_CHAPTER = 1
    MAX_PAGES_PER_CHAPTER = 50

    def __init__(self, session: Session):
        self.session = session
        self.extractor = PdfTextExtractor()

    def import_pdf(
        self,
        pdf_bytes: bytes,
        *,
        filename: str | None = None,
        title: str | None = None,
        author: str | None = None,
        description: str = "",
        tags: str | list[str] | None = None,
        pages_per_chapter: int = 10,
        is_vertical: bool = False,
    ) -> PdfImportResult:
        if (
            not isinstance(pages_per_chapter, int)
            or isinstance(pages_per_chapter, bool)
            or not (self.MIN_PAGES_PER_CHAPTER <= pages_per_chapter <= self.MAX_PAGES_PER_CHAPTER)
        ):
            raise ValueError(
                f"1章あたりのページ数は{self.MIN_PAGES_PER_CHAPTER}〜{self.MAX_PAGES_PER_CHAPTER}で指定してください。"
            )

        extracted = self.extractor.extract(pdf_bytes, is_vertical=is_vertical)
        if not extracted.total_chars:
            raise ValueError(
                "PDFからテキストを抽出できませんでした。"
                "スキャン画像のみのPDFなど、テキスト層がないファイルの可能性があります。"
            )

        resolved_title = (
            (title or "").strip()
            or extracted.title
            or (Path(filename).stem if filename else "")
            or "（無題）"
        )
        resolved_author = (author or "").strip() or extracted.author
        tag_list = self._normalize_tags(tags)

        # ファイル内容のハッシュを小説の識別子にする（同一ファイルの再登録は更新になる）
        novel_source_url = f"pdf:{hashlib.sha256(pdf_bytes).hexdigest()[:16]}"
        now = datetime.now(LOCAL_TZ)

        novel_service = NovelService(self.session)
        novel_service.upsert_novel_list(
            [
                NovelSummary(
                    title=resolved_title,
                    source_url=novel_source_url,
                    site=Site.LOCAL,
                )
            ]
        )
        novel = novel_service.update(
            source_url=novel_source_url,
            novel_metadata=NovelMetadata(
                title=resolved_title,
                author=resolved_author,
                description=(description or "").strip(),
                tags=tag_list,
                last_posted_at=now,
                completed=False,
            ),
        )
        if novel is None:
            raise ValueError("小説の登録に失敗しました。")

        chapter_service = ChapterService(self.session)
        chapter_count = 0
        first_chapter_id: int | None = None
        for index, start in enumerate(range(0, extracted.page_count, pages_per_chapter)):
            end = min(start + pages_per_chapter, extracted.page_count)
            content = "\n".join(
                page for page in extracted.pages[start:end] if page.strip()
            ).strip()
            if not content:
                continue

            chapter_source_url = f"{novel_source_url}#chapter-{index + 1}"
            chapter_service.upsert(
                novel_id=novel.id,
                chapter=Chapter(
                    title=f"Chapter {index + 1}（p.{start + 1}〜{end}）",
                    source_url=chapter_source_url,
                    posted_at=now,
                ),
                chapter_content=ChapterContent(content=content),
            )
            chapter_count += 1
            if first_chapter_id is None:
                first = chapter_service.get_chapter_by_source_url(chapter_source_url)
                first_chapter_id = first.id if first is not None else None

        return PdfImportResult(
            novel_id=novel.id,
            title=resolved_title,
            source_url=novel_source_url,
            chapter_count=chapter_count,
            first_chapter_id=first_chapter_id,
            page_count=extracted.page_count,
            total_chars=extracted.total_chars,
        )

    @staticmethod
    def _normalize_tags(tags: str | list[str] | None) -> list[str]:
        if tags is None:
            return []
        if isinstance(tags, str):
            raw_tags = re.split(r"[,、\s]+", tags)
        else:
            raw_tags = list(tags)

        seen: set[str] = set()
        result: list[str] = []
        for tag in raw_tags:
            tag = tag.strip()
            if tag and tag not in seen:
                seen.add(tag)
                result.append(tag)
        return result
