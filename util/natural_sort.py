import re

# 前編／中編／後編、上巻／中巻／下巻など、漢字の序列語を先頭の数字に置き換えて並べ替えられるようにする
_SERIES_REPLACEMENTS = (
    ("前編", "00前編"),
    ("中編", "01中編"),
    ("後編", "02後編"),
    ("前巻", "00前巻"),
    ("中巻", "01中巻"),
    ("後巻", "02後巻"),
    ("上巻", "00上巻"),
    ("下巻", "02下巻"),
    ("初編", "00初編"),
    ("終編", "02終編"),
)

_KANJI_DIGITS = {
    "〇": 0,
    "一": 1,
    "二": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}
_KANJI_SMALL_UNITS = {"十": 10, "百": 100, "千": 1000}
_KANJI_BIG_UNITS = {"万": 10000, "億": 10**8, "兆": 10**12}
_KANJI_NUMERAL_RE = re.compile(r"[〇一二三四五六七八九十百千万億兆]+")


def _parse_kanji_number(text: str) -> int:
    """漢数字の文字列（如「二十三」「千二百三十四」「二万三千」）を数値に変換する"""
    total = 0
    section = 0
    digit = 0
    for char in text:
        if char in _KANJI_DIGITS:
            digit = _KANJI_DIGITS[char]
        elif char in _KANJI_SMALL_UNITS:
            # 十・百・千の直前に数字が無い場合は1とみなす
            section += (digit or 1) * _KANJI_SMALL_UNITS[char]
            digit = 0
        elif char in _KANJI_BIG_UNITS:
            section_value = section + digit
            if section_value == 0:
                section_value = 1
            total += section_value * _KANJI_BIG_UNITS[char]
            section = 0
            digit = 0
    return total + section + digit


def _replace_kanji_numbers(text: str) -> str:
    return _KANJI_NUMERAL_RE.sub(
        lambda match: str(_parse_kanji_number(match.group())), text
    )


def natural_sort_key(text: str) -> tuple:
    """
    ファイル名を自然順（数字部分を数値として）で並べ替えるためのキー。

    例: "第2話.pdf" < "第10話.pdf" のように、数字の桁数を数値で比較する。
    前編／中編／後編などの序列語や、第一話・第十一話のような漢数字も
    数値として比較できるよう、比較前に数値表記へ寄せる。
    比較対象の型が混ざらないよう、各要素を (種別, 数値, 文字列) の組で返す。
    """
    for old, new in _SERIES_REPLACEMENTS:
        text = text.replace(old, new)
    text = _replace_kanji_numbers(text)

    parts = re.split(r"(\d+)", text)
    return tuple(
        (0, int(part), "") if part.isdigit() else (1, 0, part) for part in parts
    )
