"""本文同士の変更量を比較し、大胆な変更かどうかを判定するユーティリティ。"""


def char_ngram_jaccard(a: str, b: str, n: int = 3) -> float:
    """文字n-gram集合のJaccard係数（1で同一、0で無関係）を返す。"""
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0

    def grams(text: str) -> set[str]:
        if len(text) < n:
            return {text}
        return {text[i : i + n] for i in range(len(text) - n + 1)}

    set_a = grams(a)
    set_b = grams(b)
    union = set_a | set_b
    if not union:
        return 1.0
    return len(set_a & set_b) / len(union)


def is_substantial_change(old: str, new: str, *, threshold: float = 0.85) -> bool:
    """
    旧本文から新本文への変更が大胆かどうかを判定する。

    誤字修正などの微修正では履歴を残す価値が低いため、類似度が
    閾値以上なら「大胆でない」とみなす（片方だけ空の場合は大胆とみなす）。
    """
    if old == new:
        return False
    if not old.strip() or not new.strip():
        return bool(old.strip()) != bool(new.strip())
    return char_ngram_jaccard(old, new) < threshold


def select_minor_history_ids(
    versions: list[tuple[int, str]], current_content: str
) -> set[int]:
    """
    履歴一覧（ID昇順の旧本文リスト）から、次版との差が微修正のものを選ぶ。

    各履歴は「その履歴の本文 → 次の版（または現行本文）」への変更で判定する。
    """
    minor: set[int] = set()
    for index, (history_id, content) in enumerate(versions):
        next_content = (
            versions[index + 1][1] if index + 1 < len(versions) else current_content
        )
        if not is_substantial_change(content, next_content):
            minor.add(history_id)
    return minor
