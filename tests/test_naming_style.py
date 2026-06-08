from stargate import naming


def test_default_style_is_passthrough():
    assert naming.apply_style("Quarterly Report", "default") == "Quarterly Report"


def test_kebab_style_lowercases_and_hyphenates():
    assert naming.apply_style("Quarterly Report  78_04", "kebab") == "quarterly-report-78-04"


def test_snake_style_lowercases_and_underscores():
    assert naming.apply_style("Quarterly Report  78_04", "snake") == "quarterly_report_78_04"


def test_title_style_capitalises_words():
    assert naming.apply_style("memo to file", "title") == "Memo To File"


def test_empty_name_falls_back():
    assert naming.apply_style("", "kebab") == ""
    assert naming.apply_style("###", "snake") == "Unclassifiable"
