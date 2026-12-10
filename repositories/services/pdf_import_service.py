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
from util.pdf_text_extractor import PdfExtractResult, PdfTextExtractor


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
    # 文末で切るために、目標ページ数から最大で延長するページ数
    MAX_EXTENSION_PAGES = 2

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

        extracted = self.preview_pdf(pdf_bytes, is_vertical=is_vertical)

        resolved_title = self.resolve_title(title, extracted.title, filename)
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
        for start, end in self.plan_chapters(extracted.pages, pages_per_chapter):
            content = self._join_pages(extracted.pages[start:end])
            if not content:
                continue

            chapter_number = chapter_count + 1
            chapter_source_url = f"{novel_source_url}#chapter-{chapter_number}"
            chapter_service.upsert(
                novel_id=novel.id,
                chapter=Chapter(
                    title=f"Chapter {chapter_number}（p.{start + 1}〜{end}）",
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

    def preview_pdf(self, pdf_bytes: bytes, *, is_vertical: bool = False) -> PdfExtractResult:
        """登録前にテキスト抽出だけを行う（テキスト層が無いPDFはエラーにする）"""
        extracted = self.extractor.extract(pdf_bytes, is_vertical=is_vertical)
        if not extracted.total_chars:
            raise ValueError(
                "PDFからテキストを抽出できませんでした。"
                "スキャン画像のみのPDFなど、テキスト層がないファイルの可能性があります。"
            )
        return extracted

    @staticmethod
    def resolve_title(title: str | None, extracted_title: str, filename: str | None) -> str:
        return (
            (title or "").strip()
            or extracted_title
            or (Path(filename).stem if filename else "")
            or "（無題）"
        )

    @staticmethod
    def plan_chapters(pages: list[str], pages_per_chapter: int) -> list[tuple[int, int]]:
        """章のページ範囲（開始index, 終了index排他）の一覧。文末まで最大2ページ延長する"""
        ranges: list[tuple[int, int]] = []
        start = 0
        page_count = len(pages)
        while start < page_count:
            target_end = min(start + pages_per_chapter, page_count)
            end = target_end
            while (
                end < page_count
                and end - target_end < PdfImportService.MAX_EXTENSION_PAGES
            ):
                if PdfImportService._ends_with_sentence_end(
                    PdfImportService._join_pages(pages[start:end])
                ):
                    break
                end += 1
            ranges.append((start, end))
            start = end
        return ranges

    @staticmethod
    def _join_pages(pages: list[str]) -> str:
        return "\n".join(page for page in pages if page.strip()).strip()

    @staticmethod
    def _ends_with_sentence_end(text: str) -> bool:
        """テキスト末尾が文末（。！？等。直後の閉じ括弧・引用符は除く）で終わるか"""
        stripped = text.rstrip()
        while stripped and stripped[-1] in "」』】）〕〉》”’\"')]}":
            stripped = stripped[:-1].rstrip()
        return bool(stripped) and stripped[-1] in "。．！？!?…"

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
            # ハッシュタグ表記の「#タグ」「＃タグ」もタグ名として扱う
            tag = tag.strip().lstrip("#＃").strip()
            if tag and tag not in seen:
                seen.add(tag)
                result.append(tag)
        return result
