import hashlib
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy.orm import Session

from models.novel_model import NovelModel
from repositories.services.chapter_service import ChapterService
from repositories.services.novel_service import NovelService
from settings import LOCAL_TZ
from shared.enums.site import Site
from shared.schemas.chapter import Chapter
from shared.schemas.chapter_content import ChapterContent
from shared.schemas.novel_metadata import NovelMetadata
from shared.schemas.novel_summary import NovelSummary
from util.natural_sort import natural_sort_key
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


@dataclass
class PdfWorkFileSuccess:
    filename: str
    title: str
    chapter_count: int
    first_chapter_id: int | None
    page_count: int
    total_chars: int


@dataclass
class PdfWorkFileFailure:
    filename: str
    error: str


@dataclass
class PdfWorkImportResult:
    novel_id: int | None
    title: str
    source_url: str
    successes: list[PdfWorkFileSuccess]
    failures: list[PdfWorkFileFailure]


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
        self._validate_pages_per_chapter(pages_per_chapter)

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
        for chapter_number, start, end, content in self._chapter_chunks(
            extracted, pages_per_chapter
        ):
            chapter_source_url = f"{novel_source_url}#chapter-{chapter_number}"
            chapter_service.upsert(
                novel_id=novel.id,
                chapter=Chapter(
                    title=f"Chapter {chapter_number}（p.{start + 1}〜{end}）",
                    source_url=chapter_source_url,
                    # 全章が同じ日時にならないよう、登録順に1秒ずつずらす
                    posted_at=now + timedelta(seconds=chapter_number - 1),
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

    def import_pdf_work(
        self,
        files: list[tuple[bytes, str]],
        *,
        title: str | None = None,
        author: str | None = None,
        description: str = "",
        tags: str | list[str] | None = None,
        pages_per_chapter: int = 10,
        is_vertical: bool = False,
    ) -> PdfWorkImportResult:
        """
        複数ファイルを同一作品として登録する（1ファイル＝1話相当）。

        ファイルはファイル名の自然順に並べ替え、章はその順序で作る。
        抽出に失敗したファイルは失敗一覧に入れて処理を続ける。
        作品のタイトル・著者はフォーム指定を優先し、無ければ先頭ファイルから決める。
        """
        self._validate_pages_per_chapter(pages_per_chapter)

        sorted_files = sorted(files, key=lambda item: natural_sort_key(item[1]))
        extracted_items: list[tuple[str, bytes, PdfExtractResult]] = []
        failures: list[PdfWorkFileFailure] = []
        for pdf_bytes, filename in sorted_files:
            try:
                extracted = self.preview_pdf(pdf_bytes, is_vertical=is_vertical)
            except ValueError as e:
                failures.append(PdfWorkFileFailure(filename=filename, error=str(e)))
                continue
            extracted_items.append((filename, pdf_bytes, extracted))

        if not extracted_items:
            return PdfWorkImportResult(
                novel_id=None,
                title=(title or "").strip(),
                source_url="",
                successes=[],
                failures=failures,
            )

        first_filename, _, first_extracted = extracted_items[0]
        resolved_title = self.resolve_title(title, first_extracted.title, first_filename)
        resolved_author = (author or "").strip() or first_extracted.author
        tag_list = self._normalize_tags(tags)

        # 作品の識別子はタイトル＋著者から作る（同一作品の再登録は更新になる）
        novel_source_url = (
            f"pdfwork:{hashlib.sha256(f'{resolved_title}\n{resolved_author}'.encode()).hexdigest()[:16]}"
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
        successes: list[PdfWorkFileSuccess] = []
        chapter_sequence = 0
        for filename, pdf_bytes, extracted in extracted_items:
            file_title = extracted.title or Path(filename).stem
            file_hash = hashlib.sha256(pdf_bytes).hexdigest()[:16]
            chunks = self._chapter_chunks(extracted, pages_per_chapter)
            first_chapter_id: int | None = None
            for chunk_number, start, end, content in chunks:
                chapter_title = (
                    file_title
                    if len(chunks) == 1
                    else f"{file_title}（p.{start + 1}〜{end}）"
                )
                chapter_source_url = f"{novel_source_url}#file-{file_hash}-{chunk_number}"
                chapter_service.upsert(
                    novel_id=novel.id,
                    chapter=Chapter(
                        title=chapter_title,
                        source_url=chapter_source_url,
                        posted_at=now + timedelta(seconds=chapter_sequence),
                    ),
                    chapter_content=ChapterContent(content=content),
                )
                chapter_sequence += 1
                if first_chapter_id is None:
                    first = chapter_service.get_chapter_by_source_url(chapter_source_url)
                    first_chapter_id = first.id if first is not None else None

            successes.append(
                PdfWorkFileSuccess(
                    filename=filename,
                    title=file_title,
                    chapter_count=len(chunks),
                    first_chapter_id=first_chapter_id,
                    page_count=extracted.page_count,
                    total_chars=extracted.total_chars,
                )
            )

        return PdfWorkImportResult(
            novel_id=novel.id,
            title=resolved_title,
            source_url=novel_source_url,
            successes=successes,
            failures=failures,
        )

    def import_pdf_to_existing(
        self,
        novel_id: int,
        files: list[tuple[bytes, str]],
        *,
        description: str = "",
        tags: str | list[str] | None = None,
        pages_per_chapter: int = 10,
        is_vertical: bool = False,
    ) -> PdfWorkImportResult:
        """
        既存のローカル作品へファイルを追加する（続編の登録用）。

        タイトル・著者は既存の作品情報を維持し、説明・タグは指定値で更新する。
        ファイルはファイル名の自然順に並べ替え、章はその順序で末尾に追加する。
        抽出に失敗したファイルは失敗一覧に入れて処理を続ける。
        """
        self._validate_pages_per_chapter(pages_per_chapter)

        novel = self.session.get(NovelModel, novel_id)
        if novel is None or novel.site != Site.LOCAL.value:
            raise ValueError("追加先の作品が見つかりませんでした。")

        sorted_files = sorted(files, key=lambda item: natural_sort_key(item[1]))
        extracted_items: list[tuple[str, bytes, PdfExtractResult]] = []
        failures: list[PdfWorkFileFailure] = []
        for pdf_bytes, filename in sorted_files:
            try:
                extracted = self.preview_pdf(pdf_bytes, is_vertical=is_vertical)
            except ValueError as e:
                failures.append(PdfWorkFileFailure(filename=filename, error=str(e)))
                continue
            extracted_items.append((filename, pdf_bytes, extracted))

        if not extracted_items:
            return PdfWorkImportResult(
                novel_id=novel.id,
                title=novel.title,
                source_url=novel.source_url,
                successes=[],
                failures=failures,
            )

        now = datetime.now(LOCAL_TZ)
        NovelService(self.session).update(
            source_url=novel.source_url,
            novel_metadata=NovelMetadata(
                title=novel.title,
                author=novel.author,
                description=(description or "").strip(),
                tags=self._normalize_tags(tags),
                last_posted_at=now,
                completed=False,
            ),
        )

        chapter_service = ChapterService(self.session)
        successes: list[PdfWorkFileSuccess] = []
        chapter_sequence = 0
        for filename, pdf_bytes, extracted in extracted_items:
            file_title = extracted.title or Path(filename).stem
            file_hash = hashlib.sha256(pdf_bytes).hexdigest()[:16]
            chunks = self._chapter_chunks(extracted, pages_per_chapter)
            first_chapter_id: int | None = None
            for chunk_number, start, end, content in chunks:
                chapter_title = (
                    file_title
                    if len(chunks) == 1
                    else f"{file_title}（p.{start + 1}〜{end}）"
                )
                chapter_source_url = f"{novel.source_url}#file-{file_hash}-{chunk_number}"
                chapter_service.upsert(
                    novel_id=novel.id,
                    chapter=Chapter(
                        title=chapter_title,
                        source_url=chapter_source_url,
                        posted_at=now + timedelta(seconds=chapter_sequence),
                    ),
                    chapter_content=ChapterContent(content=content),
                )
                chapter_sequence += 1
                if first_chapter_id is None:
                    first = chapter_service.get_chapter_by_source_url(chapter_source_url)
                    first_chapter_id = first.id if first is not None else None

            successes.append(
                PdfWorkFileSuccess(
                    filename=filename,
                    title=file_title,
                    chapter_count=len(chunks),
                    first_chapter_id=first_chapter_id,
                    page_count=extracted.page_count,
                    total_chars=extracted.total_chars,
                )
            )

        return PdfWorkImportResult(
            novel_id=novel.id,
            title=novel.title,
            source_url=novel.source_url,
            successes=successes,
            failures=failures,
        )

    def _validate_pages_per_chapter(self, pages_per_chapter: int) -> None:
        if (
            not isinstance(pages_per_chapter, int)
            or isinstance(pages_per_chapter, bool)
            or not (self.MIN_PAGES_PER_CHAPTER <= pages_per_chapter <= self.MAX_PAGES_PER_CHAPTER)
        ):
            raise ValueError(
                f"1章あたりのページ数は{self.MIN_PAGES_PER_CHAPTER}〜{self.MAX_PAGES_PER_CHAPTER}で指定してください。"
            )

    def _chapter_chunks(
        self, extracted: PdfExtractResult, pages_per_chapter: int
    ) -> list[tuple[int, int, int, str]]:
        """本文のある章だけを、連番・開始・終了・本文の組で返す"""
        chunks: list[tuple[int, int, int, str]] = []
        for start, end in self.plan_chapters(extracted.pages, pages_per_chapter):
            content = self._join_pages(extracted.pages[start:end])
            if content:
                chunks.append((len(chunks) + 1, start, end, content))
        return chunks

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
