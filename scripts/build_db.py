"""
Build the agent's SQLite database from the versioned CSVs in data/raw/.

    python scripts/build_db.py            # -> data/noortrade.db
    python scripts/build_db.py --check    # also verify data/MANIFEST.json

Why SQLite and not Excel or pandas at query time:
  1. The model writes far better SQL than pandas code, and bad SQL fails
     with a readable error the agent can act on.
  2. A read-only connection is a natural security boundary.
  3. One file, no server: the same build runs on a laptop, in CI, in the
     Docker image and on the Hugging Face Space.

Data lineage: the CSVs are an export of the cleaned database originally
built from noortrade_data.xlsx (the synthetic NoorTrade generator output).
That build stripped trailing whitespace from every text column - the
'Riyadh  ' vs 'Riyadh' bug. The strip is kept below as a guard. The
customer name and e-mail columns were removed from the export: the agent
never needs personal data, so it never gets it (data minimisation at the
data layer, not a prompt rule).

Standard library only, so building the database needs no extra packages.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = ROOT / "data" / "raw"
DB_PATH = ROOT / "data" / "noortrade.db"
MANIFEST = ROOT / "data" / "MANIFEST.json"

# Column types, in file order. Mirrors the original database exactly.
SCHEMA: dict[str, list[tuple[str, str]]] = {
    "orders": [
        ("Order_ID", "TEXT"),
        ("Order_Date", "TEXT"),
        ("Customer_ID", "TEXT"),
        ("Product_ID", "TEXT"),
        ("Quantity", "INTEGER"),
        ("Unit_Price", "INTEGER"),
        ("Discount_Pct", "REAL"),
        ("Total_SAR", "REAL"),
        ("Channel", "TEXT"),
        ("City", "TEXT"),
        ("Payment_Method", "TEXT"),
    ],
    "customers": [
        ("Customer_ID", "TEXT"),
        ("Gender", "TEXT"),
        ("Age", "REAL"),
        ("City", "TEXT"),
        ("Signup_Date", "TEXT"),
    ],
    "products": [
        ("Product_ID", "TEXT"),
        ("Product_Name", "TEXT"),
        ("Category", "TEXT"),
        ("Unit_Price", "INTEGER"),
        ("Unit_Cost", "REAL"),
    ],
    "returns": [
        ("Return_ID", "TEXT"),
        ("Order_ID", "TEXT"),
        ("Return_Date", "TEXT"),
        ("Reason", "TEXT"),
        ("Refund_Amount", "REAL"),
    ],
}

INDEXES = [
    "CREATE INDEX idx_orders_date ON orders(Order_Date)",
    "CREATE INDEX idx_orders_city ON orders(City)",
    "CREATE INDEX idx_orders_channel ON orders(Channel)",
    "CREATE INDEX idx_orders_product ON orders(Product_ID)",
    "CREATE INDEX idx_orders_customer ON orders(Customer_ID)",
    "CREATE INDEX idx_returns_order ON returns(Order_ID)",
]

# One joined view so the model has fewer joins to get wrong.
V_SALES = """
CREATE VIEW v_sales AS
SELECT
    o.Order_ID, o.Order_Date, o.Customer_ID, o.Product_ID,
    p.Product_Name, p.Category,
    o.Quantity, o.Unit_Price, o.Discount_Pct, o.Total_SAR,
    p.Unit_Cost,
    ROUND(o.Total_SAR - (p.Unit_Cost * o.Quantity), 2) AS Gross_Profit_SAR,
    o.Channel, o.City, o.Payment_Method,
    CASE WHEN r.Return_ID IS NOT NULL THEN 1 ELSE 0 END AS Is_Returned,
    r.Refund_Amount, r.Reason AS Return_Reason
FROM orders o
LEFT JOIN products p ON o.Product_ID = p.Product_ID
LEFT JOIN returns  r ON o.Order_ID   = r.Order_ID
"""


def _convert(value: str, sql_type: str):
    value = value.strip()
    if value == "":
        return None
    if sql_type == "INTEGER":
        return int(value)
    if sql_type == "REAL":
        return float(value)
    return value


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_manifest() -> list[str]:
    """Return a list of problems (empty = the CSVs match the recorded version)."""
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    problems = []
    for name, meta in manifest["files"].items():
        path = ROOT / name
        if not path.exists():
            problems.append(f"missing {name}")
            continue
        if sha256(path) != meta["sha256"]:
            problems.append(f"sha256 mismatch for {name}")
    return problems


def write_manifest() -> None:
    files = {}
    for path in sorted(RAW_DIR.glob("*.csv")):
        with open(path, encoding="utf-8") as f:
            rows = sum(1 for _ in f) - 1
        files[path.relative_to(ROOT).as_posix()] = {"sha256": sha256(path), "rows": rows}
    previous = json.loads(MANIFEST.read_text(encoding="utf-8")) if MANIFEST.exists() else {}
    version = previous.get("version", "1.0.0")
    if previous.get("files") not in (None, files):
        major, minor, patch = version.split(".")
        version = f"{major}.{minor}.{int(patch) + 1}"
    with open(RAW_DIR / "orders.csv", encoding="utf-8", newline="") as f:
        orders = list(dict.fromkeys(tuple(r.values()) for r in csv.DictReader(f)))
    dates = [r[1].strip() for r in orders]
    coverage = {"first_order": min(dates), "last_order": max(dates), "orders": len(orders)}
    manifest = {"dataset": "noortrade", "version": version, "files": files, "coverage": coverage}
    MANIFEST.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {MANIFEST.relative_to(ROOT)}")


def build(db_path: Path = DB_PATH) -> dict[str, int]:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = db_path.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    conn = sqlite3.connect(tmp)
    counts: dict[str, int] = {}
    try:
        for table, columns in SCHEMA.items():
            cols_sql = ", ".join(f"{c} {t}" for c, t in columns)
            conn.execute(f"CREATE TABLE {table} ({cols_sql})")
            with open(RAW_DIR / f"{table}.csv", encoding="utf-8", newline="") as f:
                reader = csv.reader(f)
                header = next(reader)
                expected = [c for c, _ in columns]
                if header != expected:
                    raise ValueError(f"{table}.csv header {header} != {expected}")
                rows = [
                    tuple(_convert(v, t) for v, (_, t) in zip(row, columns, strict=True))
                    for row in reader
                ]
            if table == "orders":
                # The raw export repeats some order rows exactly (same Order_ID, every
                # column equal). Keep one of each, or revenue and profit are inflated.
                rows = list(dict.fromkeys(rows))
            marks = ", ".join("?" for _ in columns)
            conn.executemany(f"INSERT INTO {table} VALUES ({marks})", rows)
            counts[table] = len(rows)
        for stmt in INDEXES:
            conn.execute(stmt)
        conn.execute(V_SALES)
        conn.commit()
    finally:
        conn.close()
    tmp.replace(db_path)
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    parser.add_argument("--check", action="store_true", help="verify MANIFEST.json")
    parser.add_argument("--out", type=Path, default=DB_PATH)
    parser.add_argument(
        "--write-manifest",
        action="store_true",
        help="record the current CSVs as the new data version (after a deliberate data change)",
    )
    args = parser.parse_args(argv)

    if args.write_manifest:
        write_manifest()

    if args.check:
        problems = verify_manifest()
        if problems:
            print("DATA CHECK FAILED: " + "; ".join(problems), file=sys.stderr)
            return 1
        print("data check OK: CSVs match data/MANIFEST.json")

    counts = build(args.out)
    for table, n in counts.items():
        print(f"  {table:10s} {n:>6,} rows")
    print(f"built {args.out} ({args.out.stat().st_size / 1024:.0f} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
