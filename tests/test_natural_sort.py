from util.natural_sort import natural_sort_key


def test_natural_sort_orders_digit_parts_numerically():
    names = ["第10話.pdf", "第2話.pdf", "第1話.pdf"]

    assert sorted(names, key=natural_sort_key) == ["第1話.pdf", "第2話.pdf", "第10話.pdf"]


def test_natural_sort_orders_series_words():
    pre_mid_post = ["まほよば　後編.pdf", "まほよば　前編.pdf", "まほよば　中編.pdf"]
    assert sorted(pre_mid_post, key=natural_sort_key) == [
        "まほよば　前編.pdf",
        "まほよば　中編.pdf",
        "まほよば　後編.pdf",
    ]

    volumes = ["下巻.pdf", "上巻.pdf", "中巻.pdf"]
    assert sorted(volumes, key=natural_sort_key) == ["上巻.pdf", "中巻.pdf", "下巻.pdf"]


def test_natural_sort_orders_kanji_numerals():
    names = ["第十話.pdf", "第二話.pdf", "第十一話.pdf", "第一話.pdf"]

    assert sorted(names, key=natural_sort_key) == [
        "第一話.pdf",
        "第二話.pdf",
        "第十話.pdf",
        "第十一話.pdf",
    ]


def test_natural_sort_orders_compound_kanji_numerals():
    names = [
        "第二千三百四十六話.pdf",
        "第一千九百九十九話.pdf",
        "第二千三百四十五話.pdf",
        "第二十一話.pdf",
        "二十話.pdf",
    ]

    assert sorted(names, key=natural_sort_key) == [
        "二十話.pdf",
        "第二十一話.pdf",
        "第一千九百九十九話.pdf",
        "第二千三百四十五話.pdf",
        "第二千三百四十六話.pdf",
    ]


def test_natural_sort_mixed_digit_and_kanji():
    names = ["第10話.pdf", "第二話.pdf", "第1話.pdf", "第十一話.pdf"]

    assert sorted(names, key=natural_sort_key) == [
        "第1話.pdf",
        "第二話.pdf",
        "第10話.pdf",
        "第十一話.pdf",
    ]
