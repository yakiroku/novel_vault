import re
from dataclasses import dataclass
from email import policy
from email.parser import BytesParser
from typing import cast

from bs4 import BeautifulSoup
from bs4.element import Comment, NavigableString, Tag


@dataclass
class MhtmlExtractResult:
    """MHTML / HTMLファイルから抽出したテキストとメタデータ"""

    text: str
    """本文テキスト（改行区切り）"""
    title: str
    """見出し（h1）優先で決めたタイトル。無ければ<title>からサフィックスを除いたもの"""
    author: str
    """著者（meta author、無ければ<title>の2番目の断片、どちらも無ければ空文字）"""
    source_kind: str
    """判定した形式（"mhtml" / "html"）"""

    @property
    def total_chars(self) -> int:
        return len(self.text)


class MhtmlTextExtractor:
    """MHTMLアーカイブまたは単体HTMLから本文テキストを抽出する（DBには依存しない）"""

    def extract(self, data: bytes) -> MhtmlExtractResult:
        if not data:
            raise ValueError("ファイルが空です。")

        html_bytes, source_kind = self._extract_html_bytes(data)
        soup = BeautifulSoup(html_bytes, "html.parser")

        for tag in soup(["script", "style", "noscript", "template"]):
            tag.decompose()

        root = cast(Tag, soup.find("article") or soup.find("main") or soup.body or soup)

        heading = root.find("h1") or soup.find("h1")
        heading_title = heading.get_text(" ", strip=True) if heading else ""
        title_tag_title, title_tag_author = self._split_title_tag(
            soup.title.get_text(" ", strip=True) if soup.title else ""
        )

        meta_author = ""
        author_meta = cast("Tag | None", soup.find("meta", attrs={"name": "author"}))
        if author_meta is not None:
            content_value = author_meta.get("content")
            if isinstance(content_value, str):
                meta_author = content_value.strip()

        text = self._html_to_text(root)
        if not text:
            raise ValueError(
                "HTMLから本文テキストを抽出できませんでした。"
                "本文を含まないページの保存ファイルかもしれません。"
            )

        return MhtmlExtractResult(
            text=text,
            title=heading_title or title_tag_title,
            author=meta_author or title_tag_author,
            source_kind=source_kind,
        )

    @staticmethod
    def _extract_html_bytes(data: bytes) -> tuple[bytes, str]:
        """MIMEアーカイブなら本文HTMLパートを、単体HTMLならそのまま返す。"""
        try:
            message = BytesParser(policy=policy.default).parsebytes(data)
            html_parts = [
                part for part in message.walk() if part.get_content_type() == "text/html"
            ]
        except Exception:
            return data, "html"

        if not html_parts:
            return data, "html"

        snapshot_location = message.get("Snapshot-Content-Location")
        main_part = None
        if snapshot_location:
            main_part = next(
                (
                    part
                    for part in html_parts
                    if part.get("Content-Location") == snapshot_location
                ),
                None,
            )
        if main_part is None:
            main_part = max(html_parts, key=lambda p: len(p.get_payload(decode=True) or b""))

        payload = main_part.get_payload(decode=True)
        if isinstance(payload, str):
            return payload.encode("utf-8"), "mhtml"
        if payload is None:
            content = main_part.get_content()
            if isinstance(content, str):
                return content.encode("utf-8"), "mhtml"
            return content, "mhtml"
        return bytes(payload), "mhtml"

    @staticmethod
    def _split_title_tag(title_tag_text: str) -> tuple[str, str]:
        """
        「投稿タイトル｜作者名｜pixivFANBOX」のような<title>から
        サイト名サフィックスを除いたタイトルと、作者名の断片を取り出す。
        """
        parts = [part.strip() for part in title_tag_text.split("｜") if part.strip()]
        if len(parts) >= 3:
            return parts[0], parts[1]
        if len(parts) == 2:
            return parts[0], ""
        return (parts[0] if parts else ""), ""

    # 段落や見出しなど、区切りとして扱うブロック要素
    _BLOCK_TAGS = {
        "address",
        "article",
        "aside",
        "blockquote",
        "details",
        "div",
        "dl",
        "dd",
        "dt",
        "fieldset",
        "figcaption",
        "figure",
        "footer",
        "form",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "header",
        "hr",
        "li",
        "main",
        "nav",
        "ol",
        "p",
        "pre",
        "section",
        "table",
        "ul",
    }

    @classmethod
    def _collect_block_text(cls, node) -> str:
        """
        インライン要素はそのまま連結し、ブロック要素だけを段落境界として集める。

        get_textに区切りを入れると、強調やspanで分かれた文字列断片ごとに
        改行が入ってしまうため（例: 「フー」「……」「ッ」が別行になる）、
        インライン要素の中身は区切りなしでつなげる。
        """
        parts: list[str] = []
        for child in node.children:
            if isinstance(child, Comment):
                continue
            if isinstance(child, NavigableString):
                parts.append(str(child))
            elif isinstance(child, Tag):
                if child.name == "br":
                    parts.append("\n")
                elif child.name in cls._BLOCK_TAGS:
                    inner = cls._collect_block_text(child).strip()
                    if inner:
                        parts.append(f"\n\n{inner}\n\n")
                else:
                    parts.append(cls._collect_block_text(child))
        return "".join(parts)

    @classmethod
    def _html_to_text(cls, root) -> str:
        raw = cls._collect_block_text(root)
        paragraphs: list[str] = []
        for chunk in re.split(r"\n\s*\n", raw):
            # 段落内の改行や空白の並びは空白1つに寄せ、行頭字下げも取り除く
            paragraph = re.sub(r"\s+", " ", chunk).strip()
            if paragraph:
                paragraphs.append(paragraph)

        return "\n\n".join(paragraphs)
