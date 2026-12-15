from util.text_normalize import (
    has_foreign_language_tag,
    has_simplified_chinese_only_char,
    is_duplicate_work,
    term_variants,
)


def test_term_variants_include_kana_conversions():
    assert "よむ" in term_variants("ヨム")
    assert "ヨム" in term_variants("よむ")
    assert "銀の鍵" in term_variants("銀の鍵")


def test_term_variants_include_nfkc():
    assert "ABC123" in term_variants("ＡＢＣ１２３")


def test_term_variants_dedupes_and_keeps_original_first():
    variants = term_variants("よむ")
    assert variants[0] == "よむ"
    assert len(variants) == len(set(variants))
    assert term_variants("abc") == ["abc"]


def test_is_duplicate_work_exact_match():
    assert is_duplicate_work("銀の鍵", "合成著者", "銀の鍵", "合成著者")


def test_is_duplicate_work_author_kana_and_suffix_variants():
    # カタカナ→ひらがなの差
    assert is_duplicate_work("銀の鍵", "ゴウセイ", "銀の鍵", "ごうせい")
    # 著者名の後ろへの付け足し（絵文字・接尾辞・括弧）
    assert is_duplicate_work("銀の鍵", "合成著者", "銀の鍵", "合成著者🖌小説家（区分1）")


def test_is_duplicate_work_title_minor_difference():
    assert is_duplicate_work("【短編版】銀の鍵の物語", "合成著者", "銀の鍵の物語", "合成著者")


def test_has_foreign_language_tag():
    assert has_foreign_language_tag(["中文/原创", "区分1"])
    assert has_foreign_language_tag(["Chinese"])
    assert has_foreign_language_tag(["한국어"])
    assert not has_foreign_language_tag(["区分1", "巨乳"])
    assert not has_foreign_language_tag([])


def test_has_simplified_chinese_only_char():
    # 言語タグがなくても簡体字の文字があれば中国語作品として判定する
    assert has_simplified_chinese_only_char("黑丝堕落：网红妻的秘密奴役")
    assert has_simplified_chinese_only_char("纹章与产品")
    # 日本語の漢字だけのタイトルは判定しない
    assert not has_simplified_chinese_only_char("黄金魔狼")
    assert not has_simplified_chinese_only_char("調教の記録")
    assert not has_simplified_chinese_only_char("銀の鍵の物語")
    # 日本語でも使う文字（争い・候補者・専属）は判定しない
    assert not has_simplified_chinese_only_char("候補者争いと専属契約")


def test_is_duplicate_work_rejects_different_author_or_title():
    # タイトル一致でも著者が全く違う場合は同一作品としない
    assert not is_duplicate_work("銀の鍵", "合成著者", "銀の鍵", "別人")
    # 著者一致でもタイトルが違う場合は同一作品としない
    assert not is_duplicate_work("銀の鍵", "合成著者", "赤い扉", "合成著者")
    # 著者不明同士は一致としない
    assert not is_duplicate_work("銀の鍵", "", "銀の鍵", "")
