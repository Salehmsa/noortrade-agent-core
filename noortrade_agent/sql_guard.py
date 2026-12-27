"""
The only path from the model to the data: validate, then run read-only.

Six layers. The first three are text checks and exist to give the model a
clear, early error it can act on. The last three are enforced by SQLite
itself, so they hold even if a text check is ever fooled:

  1. no write/DDL keywords          (text, string literals and comments removed)
  2. must start with SELECT or WITH (text)
  3. one statement only             (text)
  4. read-only connection           mode=ro URI - SQLite refuses every write
  5. authorizer allow-list          only SELECT / READ / FUNCTION / RECURSIVE
                                    actions; ATTACH, PRAGMA, writes and the
                                    file-access functions are denied
  6. time limit                     a progress handler aborts any query that
                                    runs longer than QUERY_TIMEOUT_S (a
                                    runaway recursive CTE used to hang the
                                    agent forever)

Layers 1-3 strip string literals and comments before matching, so a
product called 'Update Kit' or a query mentioning 'DROP' inside quotes is
no longer rejected by mistake.

run_select() never raises: every problem comes back as text that starts
with ERROR / SQL ERROR / EMPTY RESULT, which the agent loop hands to the
model so it can correct itself.
"""

from __future__ import annotations

import re
import sqlite3
import time
from pathlib import Path

FORBIDDEN = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|REPLACE|ATTACH|DETACH|"
    r"PRAGMA|VACUUM|REINDEX|ANALYZE|TRUNCATE|GRANT|BEGIN|COMMIT|ROLLBACK|SAVEPOINT)\b",
    re.IGNORECASE,
)
_STRINGS = re.compile(r"'(?:[^']|'')*'")
_LINE_COMMENT = re.compile(r"--[^\n]*")
_BLOCK_COMMENT = re.compile(r"/\*.*?(\*/|$)", re.DOTALL)

ALLOWED_ACTIONS = {
    sqlite3.SQLITE_SELECT,
    sqlite3.SQLITE_READ,
    sqlite3.SQLITE_FUNCTION,
    sqlite3.SQLITE_RECURSIVE,
}
DENIED_FUNCTIONS = {"load_extension", "readfile", "writefile", "edit", "fts3_tokenizer"}

ERROR_PREFIXES = ("ERROR", "SQL ERROR", "EMPTY RESULT")


def strip_literals_and_comments(sql: str) -> str:
    sql = _BLOCK_COMMENT.sub(" ", sql)
    sql = _LINE_COMMENT.sub(" ", sql)
    return _STRINGS.sub("''", sql)


def check_sql(sql: str) -> str | None:
    """Layers 1-3. Returns an error message, or None if the text is acceptable."""
    bare = strip_literals_and_comments(sql).strip().rstrip(";").strip()
    if not bare:
        return "ERROR: empty query."
    if FORBIDDEN.search(bare):
        return "ERROR: Only SELECT queries are allowed. Rewrite this as a read-only query."
    if not re.match(r"^(SELECT|WITH)\b", bare, re.IGNORECASE):
        return "ERROR: Query must start with SELECT or WITH."
    if ";" in bare:
        return "ERROR: Only one statement per call. Remove the semicolon."
    return None


def _authorizer(action, arg1, arg2, db_name, trigger):
    if action not in ALLOWED_ACTIONS:
        return sqlite3.SQLITE_DENY
    if action == sqlite3.SQLITE_FUNCTION and (arg2 or "").lower() in DENIED_FUNCTIONS:
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK


def connect_readonly(db_path: Path) -> sqlite3.Connection:
    """Layers 4 and 5. Raises FileNotFoundError if the database was never built."""
    if not Path(db_path).exists():
        raise FileNotFoundError(f"{db_path} not found - run: python scripts/build_db.py")
    # as_uri() gives file:///C:/... on Windows and file:///home/... on Linux,
    # with spaces and non-ASCII characters percent-encoded as SQLite expects.
    conn = sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True)
    conn.set_authorizer(_authorizer)
    return conn


def run_select(
    sql: str,
    db_path: Path,
    *,
    timeout_s: float = 2.0,
    max_rows: int = 200,
    max_chars: int = 6000,
) -> str:
    error = check_sql(sql)
    if error:
        return error
    sql = sql.strip().rstrip(";")

    try:
        conn = connect_readonly(db_path)
    except FileNotFoundError as e:
        return f"ERROR: {e}"

    deadline = time.monotonic() + timeout_s
    conn.set_progress_handler(lambda: int(time.monotonic() > deadline), 10_000)
    try:
        cur = conn.execute(sql)
        cols = [d[0] for d in cur.description or []]
        rows = cur.fetchmany(max_rows + 1)
    except sqlite3.OperationalError as e:
        if "interrupted" in str(e).lower():
            return (
                f"ERROR: query exceeded the {timeout_s:g}s time limit and was stopped. "
                "Aggregate, filter, or add LIMIT."
            )
        return f"SQL ERROR: {e}"
    except sqlite3.Error as e:
        return f"SQL ERROR: {e}"
    except Exception as e:  # noqa: BLE001 - the contract is: never raise
        return f"ERROR: {type(e).__name__}: {e}"
    finally:
        conn.close()

    if not rows:
        return (
            "EMPTY RESULT: no matching rows. Check your WHERE clause -- "
            "the data may not exist for this filter."
        )

    truncated = len(rows) > max_rows
    out = to_table(cols, rows[:max_rows])
    if truncated:
        out += f"\n\n[TRUNCATED at {max_rows} rows -- use aggregation or LIMIT]"
    if len(out) > max_chars:
        out = out[:max_chars] + "\n\n[TRUNCATED -- result too large]"
    return out


def to_table(cols, rows) -> str:
    """Aligned text table - easier for the model to read than raw CSV."""
    data = [list(cols)] + [["NULL" if v is None else str(v) for v in r] for r in rows]
    widths = [max(len(r[i]) for r in data) for i in range(len(cols))]
    line = "-+-".join("-" * w for w in widths)
    head = " | ".join(c.ljust(widths[i]) for i, c in enumerate(data[0]))
    body = "\n".join(" | ".join(c.ljust(widths[i]) for i, c in enumerate(r)) for r in data[1:])
    return f"{head}\n{line}\n{body}\n\n({len(rows)} rows)"
