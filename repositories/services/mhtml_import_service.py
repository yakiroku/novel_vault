import hashlib
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy.orm import Session

from models.novel_model import NovelModel
from repositories.services.chapter_service import ChapterService
from repositories.services.novel_service import NovelService
from repositories.services.pdf_import_service import PdfImportService
from settings import LOCAL_TZ
from shared.enums.site import Site
from shared.schemas.chapter import Chapter
from shared.schemas.chapter_content import ChapterContent
from shared.schemas.novel_metadata import NovelMetadata
from shared.schemas.novel_summary import NovelSummary
from util.mhtml_text_extractor import MhtmlExtractResult, MhtmlTextExtractor
from util.natural_sort import natural_sort_key


@dataclass
class MhtmlImportResult:
    novel_id: int
    title: str
    source_url: str
    chapter_count: int
    first_chapter_id: int | None
    total_chars: int


@dataclass
class MhtmlWorkFileSuccess:
    filename: str
    title: str
    first_chapter_id: int | None
    total_chars: int


@dataclass
class MhtmlWorkFileFailure:
    filename: str
    error: str


@dataclass
class MhtmlWorkImportResult:
    novel_id: int | None
    title: str
    source_url: str
    successes: list[MhtmlWorkFileSuccess]
    failures: list[MhtmlWorkFileFailure]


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

    def import_mhtml_work(
        self,
        files: list[tuple[bytes, str]],
        *,
        title: str | None = None,
        author: str | None = None,
        description: str = "",
        tags: str | list[str] | None = None,
    ) -> MhtmlWorkImportResult:
        """
        複数ファイルを同一作品として登録する（1ファイル＝1章）。

        ファイルはファイル名の自然順に並べ替え、章はその順序で作る。
        抽出に失敗したファイルは失敗一覧に入れて処理を続ける。
        作品のタイトル・著者はフォーム指定を優先し、無ければ先頭ファイルから決める。
        """
        sorted_files = sorted(files, key=lambda item: natural_sort_key(item[1]))
        extracted_items: list[tuple[str, bytes, MhtmlExtractResult]] = []
        failures: list[MhtmlWorkFileFailure] = []
        for data, filename in sorted_files:
            try:
                extracted = self.extractor.extract(data)
            except ValueError as e:
                failures.append(MhtmlWorkFileFailure(filename=filename, error=str(e)))
                continue
            extracted_items.append((filename, data, extracted))

        if not extracted_items:
            return MhtmlWorkImportResult(
                novel_id=None,
                title=(title or "").strip(),
                source_url="",
                successes=[],
                failures=failures,
            )

        first_filename, _, first_extracted = extracted_items[0]
        resolved_title = (
            (title or "").strip()
            or first_extracted.title
            or Path(first_filename).stem
            or "（無題）"
        )
        resolved_author = (author or "").strip() or first_extracted.author
        tag_list = PdfImportService._normalize_tags(tags)

        # 作品の識別子はタイトル＋著者から作る（同一作品の再登録は更新になる）
        novel_source_url = (
            f"mhtmlwork:{hashlib.sha256(f'{resolved_title}\n{resolved_author}'.encode()).hexdigest()[:16]}"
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
        successes: list[MhtmlWorkFileSuccess] = []
        for file_index, (filename, data, extracted) in enumerate(extracted_items):
            file_hash = hashlib.sha256(data).hexdigest()[:16]
            chapter_source_url = f"{novel_source_url}#file-{file_hash}"
            chapter_service.upsert(
                novel_id=novel.id,
                chapter=Chapter(
                    title=extracted.title or Path(filename).stem,
                    source_url=chapter_source_url,
                    posted_at=now + timedelta(seconds=file_index),
                ),
                chapter_content=ChapterContent(content=extracted.text),
            )
            first = chapter_service.get_chapter_by_source_url(chapter_source_url)
            successes.append(
                MhtmlWorkFileSuccess(
                    filename=filename,
                    title=extracted.title or Path(filename).stem,
                    first_chapter_id=first.id if first is not None else None,
                    total_chars=extracted.total_chars,
                )
            )

        return MhtmlWorkImportResult(
            novel_id=novel.id,
            title=resolved_title,
            source_url=novel_source_url,
            successes=successes,
            failures=failures,
        )

    def import_mhtml_to_existing(
        self,
        novel_id: int,
        files: list[tuple[bytes, str]],
        *,
        description: str = "",
        tags: str | list[str] | None = None,
    ) -> MhtmlWorkImportResult:
        """
        既存のローカル作品へファイルを追加する（続編の登録用）。

        タイトル・著者は既存の作品情報を維持し、説明・タグは指定値で更新する。
        ファイルはファイル名の自然順に並べ替え、1ファイル＝1章として末尾に追加する。
        抽出に失敗したファイルは失敗一覧に入れて処理を続ける。
        """
        novel = self.session.get(NovelModel, novel_id)
        if novel is None or novel.site != Site.LOCAL.value:
            raise ValueError("追加先の作品が見つかりませんでした。")

        sorted_files = sorted(files, key=lambda item: natural_sort_key(item[1]))
        extracted_items: list[tuple[str, bytes, MhtmlExtractResult]] = []
        failures: list[MhtmlWorkFileFailure] = []
        for data, filename in sorted_files:
            try:
                extracted = self.extractor.extract(data)
            except ValueError as e:
                failures.append(MhtmlWorkFileFailure(filename=filename, error=str(e)))
                continue
            extracted_items.append((filename, data, extracted))

        if not extracted_items:
            return MhtmlWorkImportResult(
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
                tags=PdfImportService._normalize_tags(tags),
                last_posted_at=now,
                completed=False,
            ),
        )

        chapter_service = ChapterService(self.session)
        successes: list[MhtmlWorkFileSuccess] = []
        for file_index, (filename, data, extracted) in enumerate(extracted_items):
            file_hash = hashlib.sha256(data).hexdigest()[:16]
            chapter_source_url = f"{novel.source_url}#file-{file_hash}"
            chapter_service.upsert(
                novel_id=novel.id,
                chapter=Chapter(
                    title=extracted.title or Path(filename).stem,
                    source_url=chapter_source_url,
                    posted_at=now + timedelta(seconds=file_index),
                ),
                chapter_content=ChapterContent(content=extracted.text),
            )
            first = chapter_service.get_chapter_by_source_url(chapter_source_url)
            successes.append(
                MhtmlWorkFileSuccess(
                    filename=filename,
                    title=extracted.title or Path(filename).stem,
                    first_chapter_id=first.id if first is not None else None,
                    total_chars=extracted.total_chars,
                )
            )

        return MhtmlWorkImportResult(
            novel_id=novel.id,
            title=novel.title,
            source_url=novel.source_url,
            successes=successes,
            failures=failures,
        )
