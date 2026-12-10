from util.text_similarity import (
    char_ngram_jaccard,
    is_substantial_change,
    select_minor_history_ids,
)

LONG_A = "".join(
    [
        "今日は良い天気です。",
        "明日も晴れるでしょう。",
        "散歩道の桜は満開でした。",
        "夕方には冷たい風が吹きました。",
        "帰り道では星空がとてもきれいでした。",
        "駅前の花屋で花を一輪買いました。",
        "明日の朝は早起きをして山へ登る予定です。",
        "山の上から見る景色は格別だと思います。",
        "下山したら温泉に寄って疲れを癒やしたいです。",
        "夜ご飯は温かい鍋料理にすることにしました。",
    ]
)
LONG_A_TYPO = LONG_A.replace("晴れるでしょう", "晴れるはずです")
LONG_B = "全く別の話題の文章です。こちらはもう一つの物語です。" * 3


def test_jaccard_identical_and_disjoint():
    assert char_ngram_jaccard("あいうえお", "あいうえお") == 1.0
    assert char_ngram_jaccard("あいうえお", "かきくけこ") == 0.0


def test_minor_typo_change_is_not_substantial():
    assert is_substantial_change(LONG_A, LONG_A_TYPO) is False


def test_drastic_rewrite_is_substantial():
    assert is_substantial_change(LONG_A, LONG_B) is True


def test_identical_and_empty_changes():
    assert is_substantial_change(LONG_A, LONG_A) is False
    assert is_substantial_change("", "") is False
    assert is_substantial_change("", LONG_A) is True
    assert is_substantial_change(LONG_A, "") is True


def test_select_minor_history_ids():
    # v1 -> v2 は微修正（削除候補）、v2 -> 現行は大胆な変更（保持）
    versions = [(1, LONG_A), (2, LONG_A_TYPO)]
    assert select_minor_history_ids(versions, LONG_B) == {1}

    # 全て微修正なら全件が候補
    assert select_minor_history_ids(versions, LONG_A_TYPO.replace("はず", "でしょう")) == {1, 2}

    assert select_minor_history_ids([], LONG_A) == set()
