import re


def natural_sort_key(text: str) -> tuple:
    """ファイル名を自然順（数字部分を数値として）で並べ替えるためのキー。

    例: "第2話.pdf" < "第10話.pdf" のように、数字の桁数を数値で比較する。
    比較対象の型が混ざらないよう、各要素を (種別, 数値, 文字列) の組で返す。
    """
    parts = re.split(r"(\d+)", text)
    return tuple(
        (0, int(part), "") if part.isdigit() else (1, 0, part) for part in parts
    )
