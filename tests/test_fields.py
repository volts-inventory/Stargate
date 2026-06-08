from stargate import fields


def test_parse_three_part_title():
    p = fields.parse("Quarterly Report - Discusses budget overruns - 78_04")
    assert p["name"] == "Quarterly Report"
    assert p["summary"] == "Discusses budget overruns"
    assert p["date"] == "78_04"
    assert p["type"] == "Report"


def test_parse_extracts_date_anywhere():
    p = fields.parse("Misc Note 79_12 about something")
    assert p["date"] == "79_12"


def test_parse_handles_empty_and_garbage():
    assert fields.parse("")["title"] == ""
    p = fields.parse("nothing useful here")
    assert p["name"] == "nothing useful here"
    assert p["type"] == ""


def test_render_supports_placeholders():
    p = fields.parse("Memo - Discusses X - 80_01")
    assert fields.render("{date} - {name}", p) == "80_01 - Memo"


def test_render_falls_back_on_unknown_placeholder():
    p = fields.parse("Memo - foo - 80_01")
    assert fields.render("{nope}", p) == p["title"]


def test_parse_picks_four_digit_year_when_present():
    p = fields.parse("State Cable - reroute requested - 2024-05")
    assert p["date"] == "2024_05"


def test_parse_falls_back_to_two_digit_year():
    p = fields.parse("Old Memo - draft - 81-09")
    assert p["date"] == "81_09"


def test_parse_trailing_segment_date_beats_body_year():
    """QUAL-2: a date buried in the body must not override the trailing date."""
    p = fields.parse("Report covering 1999-03 election - recap - 2024-05")
    assert p["date"] == "2024_05"


def test_parse_falls_back_to_body_date_when_trailing_has_none():
    """When the trailing segment carries no date, scan the whole string."""
    p = fields.parse("Memo about 1999-03 events - some commentary text")
    assert p["date"] == "1999_03"
