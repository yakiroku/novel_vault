import unicodedata


def _to_hiragana(text: str) -> str:
    """カタカナをひらがなへ変換する（長音・中点など記号類はそのまま）。"""
    return "".join(
        chr(ord(char) - 0x60) if 0x30A1 <= ord(char) <= 0x30F6 else char for char in text
    )


def _to_katakana(text: str) -> str:
    """ひらがなをカタカナへ変換する（長音・中点など記号類はそのまま）。"""
    return "".join(
        chr(ord(char) + 0x60) if 0x3041 <= ord(char) <= 0x3096 else char for char in text
    )


def term_variants(term: str) -> list[str]:
    """
    検索語の表記ゆれ候補を返す。

    元の表記、NFKC正規化形、ひらがな形、カタカナ形を重複なく並べる。
    例: 「ヨム」→「ヨム」「よむ」、全角英数字→半角、など。
    """
    variants: list[str] = []
    for variant in (
        term,
        unicodedata.normalize("NFKC", term),
        _to_hiragana(term),
        _to_katakana(term),
    ):
        if variant and variant not in variants:
            variants.append(variant)
    return variants[:4]
