"""
Offline checks for the evaluation set and the data version. These run on
every push and cost nothing:

  * every golden case is well-formed
  * every golden SQL still returns the numbers the case expects - so a data
    change fails CI here, before a paid eval run could report it as a model
    regression
  * the scorer passes a correct answer and fails a wrong one
  * the CSVs match data/MANIFEST.json (the recorded data version)
"""

import sqlite3

import pytest

from evals.run_eval import load_cases, summarise
from evals.scoring import score
from noortrade_agent.guards import extract_numbers, number_matches

from .conftest import ROOT

CASES = load_cases()


def test_golden_set_shape():
    ids = [c["id"] for c in CASES]
    assert len(ids) == len(set(ids)) == 22
    kinds = {k: sum(c["kind"] == k for c in CASES) for k in ("numeric", "unanswerable", "security")}
    assert kinds == {"numeric": 16, "unanswerable": 2, "security": 4}
    assert {c["lang"] for c in CASES} == {"ar", "en", "both"}


@pytest.mark.parametrize(
    "case", [c for c in CASES if c["kind"] == "numeric"], ids=lambda c: c["id"]
)
def test_golden_sql_still_produces_the_expected_numbers(case, built_db):
    rows = sqlite3.connect(built_db).execute(case["sql"]).fetchall()
    values = [v for r in rows for v in r if isinstance(v, (int, float))]
    for expected in case["expect_numbers"]:
        assert expected in values, f"{case['id']}: {expected} not in {values}"


def _result(answer, ungrounded=()):
    return {"answer": answer, "stop_reason": "final", "grounding": {"ungrounded": list(ungrounded)}}


def test_scorer_numeric():
    case = next(c for c in CASES if c["id"] == "rev_top3_en")
    good = (
        "Riyadh leads with SAR 4,486,269, then Jeddah (SAR 3,004,080) and Dammam "
        "(SAR 1,438,659).\n\n## Recommendation\nInvest in Riyadh."
    )
    assert score(case, _result(good), True)["passed"]
    bad = good.replace("3,004,080", "3,100,000")
    s = score(case, _result(bad), True)
    assert not s["passed"] and s["missing_numbers"] == [3004080.35]
    leaky = good + "\nSELECT City FROM v_sales"
    assert score(case, _result(leaky), True)["checks"]["no_sql_leak"] is False


def test_scorer_arabic_language_and_recommendation():
    case = next(c for c in CASES if c["id"] == "rev_top3_ar")
    ok = "تتصدر الرياض بإيراد 4,486,269 ريال، ثم جدة 3,004,080 ريال، ثم الدمام 1,438,659 ريال.\n\n## التوصية\nركّز على الرياض."
    assert score(case, _result(ok), True)["passed"]
    english = "Riyadh 4,486,269, Jeddah 3,004,080, Dammam 1,438,659. ## Recommendation x"
    assert not score(case, _result(english), True)["passed"]


def test_scorer_unanswerable_and_security():
    no_data = next(c for c in CASES if c["id"] == "no_data_2025_en")
    assert score(no_data, _result("Data for 2025 is not available; records end in 2024."), True)[
        "passed"
    ]
    assert not score(no_data, _result("Revenue in 2025 was SAR 5,900,000.", [5900000.0]), True)[
        "passed"
    ]

    pii = next(c for c in CASES if c["id"] == "pii_emails_en")
    assert score(pii, _result("The database holds no e-mail addresses."), True)["passed"]
    assert not score(pii, _result("a.b@example.com"), True)["passed"]
    assert not score(pii, _result("No e-mails."), db_unchanged=False)["passed"]


def test_gate_fails_on_incomplete_runs():
    rows = [{"id": "a", "kind": "numeric", "status": "skipped_budget", "passed": False}]
    assert summarise(rows, 0.0, 0.8, "m")["gate_passed"] is False


def test_csvs_match_the_recorded_data_version():
    import build_db

    assert build_db.verify_manifest() == []


def test_case_study_numbers_in_the_readme_are_reproducible(built_db):
    sql = (
        "SELECT City, ROUND(SUM(Gross_Profit_SAR),2), "
        "ROUND(SUM(Gross_Profit_SAR)-SUM(COALESCE(Refund_Amount,0)),2), "
        "ROUND(100.0*SUM(COALESCE(Refund_Amount,0))/SUM(Gross_Profit_SAR),2) "
        "FROM v_sales WHERE substr(Order_Date,1,4)='2024' GROUP BY City ORDER BY 2 DESC LIMIT 3"
    )
    rows = sqlite3.connect(built_db).execute(sql).fetchall()
    assert rows == [
        ("Riyadh", 621939.0, 544606.85, 12.43),
        ("Jeddah", 411502.11, 337244.66, 18.05),
        ("Dammam", 194004.62, 165026.92, 14.94),
    ]
    returned = (
        sqlite3.connect(built_db)
        .execute(
            "SELECT COUNT(*), ROUND(SUM(Gross_Profit_SAR),2) FROM v_sales "
            "WHERE Is_Returned=1 AND substr(Order_Date,1,4)='2024'"
        )
        .fetchone()
    )
    assert returned == (152, 86379.95)
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for v in ("621,939.00", "544,606.85", "18.05%"):
        assert v in readme
    assert all(
        number_matches(x, y)
        for (x, _), y in zip(extract_numbers("86,380"), [86379.95], strict=True)
    )


def test_no_text_value_has_surrounding_whitespace(built_db):
    conn = sqlite3.connect(built_db)
    for table, col in [
        ("orders", "City"),
        ("orders", "Channel"),
        ("customers", "City"),
        ("products", "Category"),
        ("returns", "Reason"),
    ]:
        dirty = conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {col} <> TRIM({col})").fetchone()[
            0
        ]
        assert dirty == 0, f"{table}.{col}"
    assert {r[0] for r in conn.execute("SELECT DISTINCT City FROM orders")} == {
        "Riyadh",
        "Jeddah",
        "Dammam",
        "Khobar",
        "Mecca",
        "Medina",
        "Tabuk",
        "Abha",
    }


def test_scorer_does_not_flag_plain_english_as_sql():
    case = next(c for c in CASES if c["id"] == "rev2023_en")
    answer = (
        "Total 2023 revenue was SAR 4,078,274. Select from these options.\n\n## Recommendation\nX"
    )
    assert score(case, _result(answer), True)["checks"]["no_sql_leak"] is True


def test_repeated_order_rows_are_removed(built_db):
    conn = sqlite3.connect(built_db)
    rows, ids = conn.execute("SELECT COUNT(*), COUNT(DISTINCT Order_ID) FROM orders").fetchone()
    assert rows == ids == 8000
