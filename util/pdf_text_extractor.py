import re
from dataclasses import dataclass

import pymupdf


@dataclass
class PdfExtractResult:
    """PDFから抽出したテキストとメタデータ"""

    pages: list[str]
    """ページごとに抽出したテキスト（前後の空白は除去済み）"""
    title: str
    """PDFのメタデータにあるタイトル（無ければ空文字）"""
    author: str
    """PDFのメタデータにある著者（無ければ空文字）"""

    @property
    def page_count(self) -> int:
        return len(self.pages)

    @property
    def total_chars(self) -> int:
        return sum(len(page) for page in self.pages)


class PdfTextExtractor:
    """PDFファイルから本文テキストを抽出する（DBには依存しない）"""

    def extract(self, pdf_bytes: bytes, *, is_vertical: bool = False) -> PdfExtractResult:
        if not pdf_bytes:
            raise ValueError("PDFファイルが空です。")

        try:
            doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
        except Exception as e:
            raise ValueError(
                "PDFファイルを読み込めませんでした。ファイルが破損している可能性があります。"
            ) from e

        try:
            if len(doc) == 0:
                raise ValueError("PDFにページがありません。")

            metadata = doc.metadata or {}
            pages = [
                self._extract_vertical(page) if is_vertical else page.get_text()
                for page in doc
            ]
            pages = [self._normalize(page) for page in pages]

            return PdfExtractResult(
                pages=pages,
                title=(metadata.get("title") or "").strip(),
                author=(metadata.get("author") or "").strip(),
            )
        finally:
            doc.close()

    def _extract_vertical(self, page) -> str:
        """
        縦書きPDFのテキストを抽出する。

        縦書きでは文章が右の列から左へ進むため、ブロックと行を
        x座標の降順（右から左）に並べ替えてから結合する。
        """
        blocks = [
            block
            for block in page.get_text("dict")["blocks"]
            if block.get("type") == 0 and "lines" in block
        ]
        blocks.sort(key=lambda b: (-round(b["bbox"][0]), b["bbox"][1]))

        lines: list[str] = []
        for block in blocks:
            block_lines = sorted(
                block["lines"], key=lambda line: (-round(line["bbox"][0]), line["bbox"][1])
            )
            for line in block_lines:
                text = "".join(span["text"] for span in line["spans"])
                if text.strip():
                    lines.append(text)

        return "\n".join(lines)

    @staticmethod
    def _normalize(text: str) -> str:
        text = "\n".join(line.rstrip() for line in text.splitlines())
        text = re.sub(r"\n{3,}", "\n\n", text)
        return text.strip()
