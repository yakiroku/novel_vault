import hashlib
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sqlalchemy.orm import Session

from repositories.services.chapter_service import ChapterService
from repositories.services.novel_service import NovelService
from repositories.services.pdf_import_service import PdfImportService
from settings import LOCAL_TZ
from shared.enums.site import Site
from shared.schemas.chapter import Chapter
from shared.schemas.chapter_content import ChapterContent
from shared.schemas.novel_metadata import NovelMetadata
from shared.schemas.novel_summary import NovelSummary
from util.mhtml_text_extractor import MhtmlTextExtractor


@dataclass
class MhtmlImportResult:
    novel_id: int
    title: str
    source_url: str
    chapter_count: int
    first_chapter_id: int | None
    total_chars: int


class MhtmlImportService:
    """MHTML / HTMLファイルを1小説・1章として登録するサービス（コミットは呼び出し側の責務）"""

    def __init__(self, session: Session):
        self.session = session
        self.extractor = MhtmlTextExtractor()

    def import_mhtml(
        self,
        data: bytes,
        *,
        filename: str | None = None,
        title: str | None = None,
        author: str | None = None,
        description: str = "",
        tags: str | list[str] | None = None,
    ) -> MhtmlImportResult:
        extracted = self.extractor.extract(data)

        resolved_title = (
            (title or "").strip()
            or extracted.title
            or (Path(filename).stem if filename else "")
            or "（無題）"
        )
        resolved_author = (author or "").strip() or extracted.author
        tag_list = PdfImportService._normalize_tags(tags)

        # ファイル内容と形式のハッシュを小説の識別子にする（同一ファイルの再登録は更新になる）
        novel_source_url = (
            f"{extracted.source_kind}:{hashlib.sha256(data).hexdigest()[:16]}"
        )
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
        chapter_source_url = f"{novel_source_url}#chapter-1"
        chapter_service.upsert(
            novel_id=novel.id,
            chapter=Chapter(
                title=extracted.title or resolved_title,
                source_url=chapter_source_url,
                posted_at=now,
            ),
            chapter_content=ChapterContent(content=extracted.text),
        )
        first = chapter_service.get_chapter_by_source_url(chapter_source_url)

        return MhtmlImportResult(
            novel_id=novel.id,
            title=resolved_title,
            source_url=novel_source_url,
            chapter_count=1,
            first_chapter_id=first.id if first is not None else None,
            total_chars=extracted.total_chars,
        )
