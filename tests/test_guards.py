import pytest

from noortrade_agent.guards import (
    QuestionRejected,
    extract_numbers,
    grounding_report,
    number_matches,
    validate_question,
)


def test_validate_question():
    assert validate_question("  hello\x00 ", 10) == "hello"
    with pytest.raises(QuestionRejected):
        validate_question("   ", 10)
    with pytest.raises(QuestionRejected):
        validate_question("x" * 11, 10)


@pytest.mark.parametrize(
    "written,measured,abbr",
    [
        ("SAR 4,486,269", 4486268.95, False),
        ("4,486,268.95", 4486268.95, False),
        ("4.49 million", 4486268.95, True),
        ("٤٬٤٨٦٬٢٦٩ ريال", 4486268.95, False),
        ("12.43%", 12.35, False),
        ("12%", 12.35, False),
        ("18.1%", 18.05, False),
        ("4.99%", 4.99, False),
        ("15%", 0.15, False),
    ],
)
def test_faithful_renderings_match(written, measured, abbr):
    (value, ab), *_ = extract_numbers(written)
    assert ab is abbr
    assert number_matches(value, measured, ab)


@pytest.mark.parametrize(
    "written,measured", [("4,600,000", 4486268.95), ("13%", 12.35), ("5.5%", 4.99)]
)
def test_wrong_numbers_do_not_match(written, measured):
    (value, ab), *_ = extract_numbers(written)
    assert not number_matches(value, measured, ab)


def test_grounding_report_ignores_small_ranks_and_flags_invented_numbers():
    sources = ["City | rev\nRiyadh | 4486268.95\nJeddah | 3004080.35"]
    r = grounding_report("Top 3: Riyadh SAR 4,486,269 and Jeddah 3,004,080; 2nd place.", sources)
    assert r == {"numbers_checked": 2, "ungrounded": []}
    r = grounding_report("Riyadh grew 22.4% to 4,486,269.", sources)
    assert r["ungrounded"] == [22.4]


def test_coverage_years_are_not_treated_as_measurements():
    r = grounding_report("Between 2022 and 2024, in ٢٠٢٣.", [])
    assert r == {"numbers_checked": 0, "ungrounded": []}
    r = grounding_report("There were 2,023 orders.", [])
    assert r["ungrounded"] == [2023.0]
