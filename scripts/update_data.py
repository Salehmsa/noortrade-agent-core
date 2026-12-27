"""
One command to take edited CSVs in data/raw/ to a tested data version.

    python scripts/update_data.py --check    # validate only, change nothing
    python scripts/update_data.py            # validate, version, recompute, test

Steps: validate the rows -> record the new version in data/MANIFEST.json ->
rebuild the database -> recompute the expected numbers of the golden set from
their own SQL -> run the tests. If anything fails, MANIFEST.json and
golden.jsonl are put back as they were. Nothing is committed or pushed.
"""

from __future__ import annotations

import argparse
import csv
import json
import sqlite3
import subprocess
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import build_db  # noqa: E402

GOLDEN = build_db.ROOT / "evals" / "golden.jsonl"
CITIES = {"Riyadh", "Jeddah", "Dammam", "Khobar", "Mecca", "Medina", "Tabuk", "Abha"}
CHANNELS = {"App", "Online", "Store"}


def read_table(raw_dir: Path, table: str, errors: list[str]) -> list[dict]:
    path = raw_dir / f"{table}.csv"
    if path.read_bytes().startswith(b"\xef\xbb\xbf"):
        errors.append(f"{path.name}: has a BOM (saved by Excel?). Save it as plain UTF-8.")
        return []
    expected = [c for c, _ in build_db.SCHEMA[table]]
    with open(path, encoding="utf-8", newline="") as f:
        reader = csv.reader(f)
        if next(reader, None) != expected:
            errors.append(f"{path.name}: header must be {','.join(expected)}")
            return []
        rows = []
        for line, row in enumerate(reader, start=2):
            if len(row) != len(expected):
                errors.append(f"{path.name} line {line}: {len(row)} columns, not {len(expected)}")
            else:
                values = (v.strip() for v in row)
                rows.append({"_line": line, **dict(zip(expected, values, strict=True))})
    return rows


def _date(value: str) -> date | None:
    try:
        return date.fromisoformat(value) if len(value) == 10 else None
    except ValueError:
        return None


def validate(raw_dir: Path) -> tuple[list[str], list[str]]:
    """Return (errors, warnings). Errors stop the update."""
    errors: list[str] = []
    warnings: list[str] = []
    data = {t: read_table(raw_dir, t, errors) for t in build_db.SCHEMA}
    if errors:
        return errors, warnings

    ids = {}
    for table, key in (("customers", "Customer_ID"), ("products", "Product_ID")):
        ids[table] = set()
        for r in data[table]:
            if not r[key] or r[key] in ids[table]:
                errors.append(f"{table}.csv line {r['_line']}: empty or repeated {key} {r[key]!r}")
            ids[table].add(r[key])

    orders: dict[str, dict] = {}
    repeated = 0
    for r in data["orders"]:
        where = f"orders.csv line {r['_line']} ({r['Order_ID']})"
        row = {k: v for k, v in r.items() if k != "_line"}
        if r["Order_ID"] in orders:
            if orders[r["Order_ID"]] == row:
                repeated += 1
            else:
                errors.append(f"{where}: same Order_ID as another row with different values")
            continue
        orders[r["Order_ID"]] = row
        if not r["Order_ID"]:
            errors.append(f"{where}: empty Order_ID")
        if _date(r["Order_Date"]) is None:
            errors.append(f"{where}: date {r['Order_Date']!r} is not YYYY-MM-DD")
        elif _date(r["Order_Date"]) > date.today():
            errors.append(f"{where}: date is in the future")
        if r["Customer_ID"] not in ids["customers"]:
            errors.append(f"{where}: unknown customer {r['Customer_ID']}")
        if r["Product_ID"] not in ids["products"]:
            errors.append(f"{where}: unknown product {r['Product_ID']}")
        try:
            qty, price = int(r["Quantity"]), int(r["Unit_Price"])
            discount, total = float(r["Discount_Pct"]), float(r["Total_SAR"])
        except ValueError:
            errors.append(f"{where}: Quantity, Unit_Price, Discount_Pct, Total_SAR must be numbers")
            continue
        if qty <= 0 or price <= 0 or not 0 <= discount < 1:
            errors.append(f"{where}: quantity and price must be > 0, discount between 0 and 1")
        elif abs(qty * price * (1 - discount) - total) > 0.011:
            errors.append(f"{where}: Total_SAR {total} != {qty * price * (1 - discount):.2f}")
        if r["City"] not in CITIES:
            warnings.append(f"{where}: new city {r['City']!r} - check the spelling")
        if r["Channel"] not in CHANNELS:
            warnings.append(f"{where}: new channel {r['Channel']!r} - check the spelling")

    return_ids, returned = set(), set()
    for r in data["returns"]:
        where = f"returns.csv line {r['_line']} ({r['Return_ID']})"
        if r["Return_ID"] in return_ids:
            errors.append(f"{where}: repeated Return_ID")
        return_ids.add(r["Return_ID"])
        order = orders.get(r["Order_ID"])
        if order is None:
            errors.append(f"{where}: unknown order {r['Order_ID']}")
        elif r["Order_ID"] in returned:
            errors.append(f"{where}: second return for the same order (would double its revenue)")
        elif _date(r["Return_Date"]) is None:
            errors.append(f"{where}: date {r['Return_Date']!r} is not YYYY-MM-DD")
        elif r["Return_Date"] < order["Order_Date"]:
            errors.append(f"{where}: returned before it was ordered")
        returned.add(r["Order_ID"])
        try:
            if float(r["Refund_Amount"]) < 0:
                errors.append(f"{where}: negative refund")
        except ValueError:
            errors.append(f"{where}: Refund_Amount must be a number")

    if repeated:
        warnings.append(f"orders.csv: {repeated} exact repeated rows will be kept once")
    return errors, warnings


def recompute_golden(db_path: Path) -> list[str]:
    """Refresh expect_numbers / expect_labels in golden.jsonl. Returns notes."""
    conn = sqlite3.connect(db_path)
    out, notes = [], []
    try:
        for line in GOLDEN.read_text(encoding="utf-8").splitlines():
            case = json.loads(line)
            if case["kind"] == "numeric":
                rows = conn.execute(case["sql"]).fetchall()
                new = [rows[r][c] for r, c in case["expect_cells"]]
                labels = [
                    rows[r][0] for r, _ in case["expect_cells"] if isinstance(rows[r][0], str)
                ]
                if new != case["expect_numbers"]:
                    notes.append(f"{case['id']}: {case['expect_numbers']} -> {new}")
                if labels != case.get("expect_labels", []):
                    notes.append(
                        f"REVIEW {case['id']}: top names changed to {labels}. "
                        "Edit its expect_text_all / expect_text_any."
                    )
                case["expect_numbers"], case["expect_labels"] = new, labels
            out.append(json.dumps(case, ensure_ascii=False))
    finally:
        conn.close()
    GOLDEN.write_text("\n".join(out) + "\n", encoding="utf-8", newline="\n")
    return notes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    parser.add_argument("--check", action="store_true", help="validate only")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(errors="replace")  # Windows consoles and Arabic values

    print("[1/5] Validating data/raw ...")
    errors, warnings = validate(build_db.RAW_DIR)
    for w in warnings[:20]:
        print(f"  WARN  {w}")
    if errors:
        for e in errors[:20]:
            print(f"  ERROR {e}")
        print(f"STOPPED: {len(errors)} error(s). Nothing was changed.")
        return 1
    print("  rows OK")
    if args.check:
        return 0

    saved = {p: p.read_bytes() for p in (build_db.MANIFEST, GOLDEN)}
    ok = False
    try:
        print("[2/5] Recording the new data version ...")
        build_db.write_manifest()
        print("[3/5] Rebuilding the database ...")
        counts = build_db.build()
        print("  " + ", ".join(f"{t} {n:,}" for t, n in counts.items()))
        print("[4/5] Recomputing the golden expected numbers ...")
        for note in recompute_golden(build_db.DB_PATH):
            print(f"  {note}")
        print("[5/5] Running the tests ...")
        ok = (
            subprocess.run([sys.executable, "-m", "pytest", "-q"], cwd=build_db.ROOT).returncode
            == 0
        )
    finally:
        if not ok:
            for path, content in saved.items():
                path.write_bytes(content)
            print("FAILED: MANIFEST.json and golden.jsonl were put back as they were.")
    if not ok:
        return 1

    cov = json.loads(build_db.MANIFEST.read_text(encoding="utf-8"))["coverage"]
    print(f"\nDONE: {cov['orders']:,} orders, {cov['first_order']} to {cov['last_order']}.")
    print("Review 'git diff', then publish:")
    print("  git add -A")
    print('  git commit -m "Data update"')
    print("  git push")
    print("README and the portfolio page show fixed figures: update them by hand if needed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
