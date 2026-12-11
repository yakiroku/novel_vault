from util.text_normalize import term_variants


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
