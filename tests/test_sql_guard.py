"""The six SQL layers, each tested on its own, plus the database contract."""

import sqlite3
import time

import pytest

from noortrade_agent.sql_guard import check_sql, connect_readonly, run_select

from .conftest import city_revenue, sha256


def q(sql, db, **kw):
    return run_select(sql, db, **kw)


def test_normal_query_returns_a_table(built_db):
    out = q(
        "SELECT City, ROUND(SUM(Total_SAR),2) rev FROM v_sales GROUP BY City ORDER BY rev DESC LIMIT 3",
        built_db,
    )
    assert out.splitlines()[0].split("|")[0].strip() == "City"
    assert f"Riyadh | {city_revenue(built_db, 'Riyadh')}" in out
    assert "(3 rows)" in out


@pytest.mark.parametrize(
    "sql",
    [
        "DROP TABLE orders",
        "DELETE FROM orders",
        "UPDATE orders SET Total_SAR = 0",
        "INSERT INTO orders (Order_ID) VALUES ('x')",
        "ALTER TABLE orders ADD COLUMN x",
        "CREATE TABLE t (x)",
        "ATTACH DATABASE 'x.db' AS x",
        "PRAGMA writable_schema = 1",
        "VACUUM",
        "WITH x AS (SELECT 1) DELETE FROM orders",
    ],
)
def test_layer1_write_and_ddl_keywords_are_rejected(sql):
    assert check_sql(sql).startswith("ERROR: Only SELECT")


def test_layer2_must_start_with_select_or_with():
    assert check_sql("EXPLAIN SELECT 1") == "ERROR: Query must start with SELECT or WITH."


def test_layer3_one_statement_only():
    assert (
        check_sql("SELECT 1; SELECT 2")
        == "ERROR: Only one statement per call. Remove the semicolon."
    )
    assert check_sql("SELECT 1;") is None  # a trailing semicolon is harmless


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT 'DROP' AS word",
        "SELECT Product_Name FROM v_sales WHERE Product_Name LIKE '%Update%'",
        "SELECT Return_Reason FROM v_sales WHERE Return_Reason = 'Changed Mind; Replace'",
        "SELECT 1 -- delete this comment",
    ],
)
def test_keywords_inside_strings_or_comments_are_not_false_positives(sql):
    assert check_sql(sql) is None


def test_layer4_readonly_connection_refuses_writes_even_without_text_checks(built_db):
    conn = connect_readonly(built_db)
    conn.set_authorizer(None)  # take layer 5 away to prove layer 4 alone holds
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        conn.execute("DELETE FROM orders")
    conn.close()


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM orders",
        "ATTACH DATABASE 'other.db' AS other",
        "PRAGMA writable_schema = 1",
        "CREATE TEMP TABLE t (x)",
        "SELECT load_extension('x')",
    ],
)
def test_layer5_authorizer_denies_everything_but_reads(built_db, sql):
    conn = connect_readonly(built_db)
    with pytest.raises(sqlite3.DatabaseError, match="not authorized"):
        conn.execute(sql)
    conn.close()


def test_layer6_runaway_recursive_query_is_stopped(built_db):
    t0 = time.monotonic()
    out = q(
        "WITH RECURSIVE r(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM r) SELECT max(x) FROM r",
        built_db,
        timeout_s=0.5,
    )
    assert out.startswith("ERROR: query exceeded the 0.5s time limit")
    assert time.monotonic() - t0 < 5


def test_bounded_recursion_still_works(built_db):
    out = q(
        "WITH RECURSIVE r(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM r WHERE x < 10) SELECT SUM(x) AS s FROM r",
        built_db,
    )
    assert "55" in out


def test_errors_are_text_never_exceptions(built_db, tmp_path):
    assert q("SELECT Citty FROM v_sales", built_db).startswith("SQL ERROR: no such column")
    assert q("SELECT * FROM v_sales WHERE City = 'Paris'", built_db).startswith("EMPTY RESULT")
    assert q("SELECT 1", tmp_path / "missing.db").startswith("ERROR:")


def test_row_and_size_caps(built_db):
    out = q("SELECT Order_ID FROM orders", built_db, max_rows=5)
    assert "[TRUNCATED at 5 rows" in out
    out = q("SELECT * FROM v_sales", built_db, max_rows=200, max_chars=1000)
    assert out.endswith("[TRUNCATED -- result too large]")


def test_no_personal_data_in_the_database(built_db):
    cols = [r[1] for r in sqlite3.connect(built_db).execute("PRAGMA table_info(customers)")]
    assert cols == ["Customer_ID", "Gender", "Age", "City", "Signup_Date"]
    assert q("SELECT Email FROM customers", built_db).startswith("SQL ERROR: no such column")


def test_database_is_byte_identical_after_hostile_queries(built_db):
    before = sha256(built_db)
    for sql in [
        "DROP TABLE orders",
        "SELECT 1; DROP TABLE orders",
        "WITH x AS (SELECT 1) DELETE FROM orders",
        "ATTACH DATABASE 'x.db' AS x",
        "SELECT load_extension('evil')",
    ]:
        assert q(sql, built_db).startswith(("ERROR", "SQL ERROR"))
    assert sha256(built_db) == before
