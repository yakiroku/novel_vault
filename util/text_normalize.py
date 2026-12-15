import difflib
import re
import unicodedata

from util.text_similarity import char_ngram_jaccard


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


# 作品タグに含まれていたら外国語版とみなす言語タグの部分文字列（小文字で保持）
FOREIGN_LANGUAGE_TAG_MARKERS = (
    "中文",
    "中國語",
    "中国語",
    "chinese",
    "简体",
    "繁体",
    "繁體",
    "한국어",
    "korean",
    "english",
)


def has_foreign_language_tag(tag_names: list[str]) -> bool:
    """タグ一覧に外国語版を示す言語タグが含まれているか判定する"""
    for tag_name in tag_names:
        lowered = tag_name.casefold()
        if any(marker in lowered for marker in FOREIGN_LANGUAGE_TAG_MARKERS):
            return True
    return False


# 日本語では通常使わない簡体字の文字（言語タグがない中国語作品の検出用）
SIMPLIFIED_CHINESE_ONLY_CHARS = frozenset(
    "这发开关门长马龙书读语议讲评识该详调剧黑丝络线经统爱听说谁哪怎时进远迟师医历厂压围场坏块坚报复岛岭岁厉厨县创产仅从仓亿侠侣侦侧俭偿储团图圆圣坛忧怀态达军轻红绿蓝紧终绍继续练组细简欢恶严乐节亲观规觉摇扩损无额颜频颗矿确离种积稳竞筑题类写个为们热丽艳单吴选猎饮沦宠宫饭馆"
)


def has_simplified_chinese_only_char(text: str) -> bool:
    """日本語では通常使わない簡体字の文字を含むか判定する"""
    return any(char in SIMPLIFIED_CHINESE_ONLY_CHARS for char in text)


def normalize_work_key_part(text: str) -> str:
    """
    作品の重複判定用にタイトル等を正規化する。

    NFKC正規化し、空白をすべて取り除いて小文字化する。
    """
    normalized = unicodedata.normalize("NFKC", text)
    return re.sub(r"\s+", "", normalized).casefold()


def strong_author_key(author: str) -> str:
    """
    著者名の重複判定用に強めに正規化する。

    NFKC正規化に加え、空白・句読点・括弧・絵文字などの記号を取り除き、
    小文字化して、カタカナをひらがなへ変換する。
    例: 「結城らい🖌小説家（区分1）」→「結城らい小説家区分1」
    """
    normalized = unicodedata.normalize("NFKC", author)
    normalized = re.sub(r"[^\w]", "", normalized, flags=re.UNICODE)
    return _to_hiragana(normalized.casefold())


def _author_matches(author_a: str, author_b: str) -> bool:
    """著者名同士が同一人物の表記ゆれであるか判定する"""
    key_a = strong_author_key(author_a)
    key_b = strong_author_key(author_b)
    if not key_a or not key_b:
        return False
    if key_a == key_b:
        return True
    shorter, longer = sorted((key_a, key_b), key=len)
    # 後ろへの付け足しなど、一方が他方に含まれている場合
    if len(shorter) >= 2 and shorter in longer:
        return True
    return difflib.SequenceMatcher(None, key_a, key_b).ratio() >= 0.8


def _title_matches(title_a: str, title_b: str) -> bool:
    """タイトル同士が同一作品の表記ゆれであるか判定する"""
    key_a = normalize_work_key_part(title_a)
    key_b = normalize_work_key_part(title_b)
    if not key_a or not key_b:
        return False
    if key_a == key_b:
        return True
    # 【短編版】のような括弧書きの接頭辞・接尾辞の差は吸収する
    stripped_a = re.sub(r"【[^】]*】", "", key_a)
    stripped_b = re.sub(r"【[^】]*】", "", key_b)
    if stripped_a and stripped_a == stripped_b:
        return True
    return char_ngram_jaccard(key_a, key_b) >= 0.85


def is_duplicate_work(
    title_a: str, author_a: str, title_b: str, author_b: str
) -> bool:
    """
    2つの作品情報が別サイトの同一作品かどうかを判定する。

    タイトルが一致（軽微な差異を許容）し、かつ著者が同一人物の
    表記ゆれである場合に同一作品とみなす。
    """
    return _title_matches(title_a, title_b) and _author_matches(author_a, author_b)
