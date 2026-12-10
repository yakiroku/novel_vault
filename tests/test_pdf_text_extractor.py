import pymupdf

from util.pdf_text_extractor import PdfTextExtractor


class FakePage:
    """get_text("dict") の戻り値を模したスタブページ（縦書きブロック用）。"""

    def __init__(self, blocks):
        self._blocks = blocks

    def get_text(self, kind):
        assert kind == "dict"
        return {"blocks": self._blocks}


def _block(x, y, chars):
    lines = [
        {
            "bbox": [x, y + i * 10, x + 10, y + i * 10 + 10],
            "spans": [{"text": ch}],
        }
        for i, ch in enumerate(chars)
    ]
    return {
        "type": 0,
        "bbox": [x, y, x + 10, y + len(chars) * 10],
        "lines": lines,
    }


def test_extract_vertical_joins_chars_within_column_blocks():
    # 右の列（x=300）から左の列（x=200）へ進む縦書き。
    # 空白だけのブロックは読み飛ばす。
    page = FakePage(
        [
            _block(200, 0, ["う", "え"]),
            _block(250, 0, [" "]),
            _block(300, 0, ["「", "あ", "い"]),
        ]
    )

    text = PdfTextExtractor()._extract_vertical(page)

    assert text == "「あい\nうえ"


def test_extract_vertical_orders_lines_top_to_bottom_within_block():
    block = _block(300, 0, ["あ", "い", "う"])
    block["lines"] = list(reversed(block["lines"]))  # 入力順を逆転させておく
    page = FakePage([block])

    assert PdfTextExtractor()._extract_vertical(page) == "あいう"


def test_normalize_collapses_run_of_single_char_lines():
    text = "「\n普\n通\n杖\nと\nか"

    assert PdfTextExtractor._normalize(text) == "「普通杖とか"


def test_normalize_keeps_isolated_single_char_line():
    text = "9\n\n本文の行です。\n次の行です。"

    assert PdfTextExtractor._normalize(text) == "9\n\n本文の行です。\n次の行です。"


def test_normalize_leaves_normal_lines_untouched():
    text = "これは通常の行です。\n次の行も通常です。\n\n段落の区切りです。"

    assert PdfTextExtractor._normalize(text) == text


def test_extract_reads_generated_pdf_metadata_and_text():
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Hello\nWorld", fontsize=12)
    doc.set_metadata({"title": "テストタイトル", "author": "テスト著者"})
    pdf_bytes = doc.tobytes()
    doc.close()

    result = PdfTextExtractor().extract(pdf_bytes)

    assert result.page_count == 1
    assert result.title == "テストタイトル"
    assert result.author == "テスト著者"
    assert "Hello" in result.pages[0]
    assert "World" in result.pages[0]
