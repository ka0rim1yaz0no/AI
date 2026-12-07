"""Persist the most recent public county sales snapshot per exact product."""

from calendar import monthrange
from contextlib import closing
from datetime import date, datetime, timezone
import json
from pathlib import Path
import re
import sqlite3


_cache_path = None
_locator = re.compile(r"Item (\d{3,10}) · (row-[A-Za-z0-9_.~-]{12,45}) · (rtl_sales|whs_sales) for (\d{4}-\d{2})")
_table = """CREATE TABLE IF NOT EXISTS county_public_sales_cache (
    product TEXT PRIMARY KEY,
    period_end TEXT NOT NULL,
    checked REAL NOT NULL,
    records TEXT NOT NULL
)"""


def enable_public_cache(path):
    """Use an existing server state directory for the public-record cache."""
    global _cache_path
    _cache_path = Path(path) if path else None


def _product_key(product):
    name, (unit, size) = product
    return json.dumps([name, unit, format(size.normalize(), "f")])


def _timestamp(stamp):
    try:
        parsed = datetime.fromisoformat(stamp)
        return parsed.astimezone(timezone.utc) if parsed.tzinfo is not None else None
    except (TypeError, ValueError, OverflowError):
        return None


def _published_record(product, row, checked_at):
    from county_sales import PUBLISHER, SALES_VIEWS, amount, exact_inventory, sales_rows

    if not isinstance(row, dict) or row.get("priceRole") != "county-reported-sold-units":
        return None
    source = row.get("recordUrl")
    if (row.get("sourceName") != PUBLISHER or row.get("status") != "sourced"
            or row.get("country") != "US" or row.get("destinationRegion") != "MD"
            or row.get("useForCost") is not False or row.get("displayOnly") is not True
            or row.get("salesEvidenceMode") == "saved-publisher-record"
            or not isinstance(source, str) or source != row.get("source") or len(source) > 1200
            or "#" in source or any(ord(c) < 32 for c in source)
            or source.partition("?")[0] not in SALES_VIEWS or not source.partition("?")[2]):
        return None

    published_at = _timestamp(row.get("checkedAt"))
    locator = _locator.fullmatch(str(row.get("recordLocator") or ""))
    quantity = amount(row.get("quantity"))
    if not locator or quantity is None or not published_at or published_at > checked_at:
        return None
    try:
        first = date.fromisoformat(row.get("periodStart"))
        last = date.fromisoformat(row.get("periodEnd"))
    except (TypeError, ValueError):
        return None
    if first.day != 1 or last != first.replace(day=monthrange(first.year, first.month)[1]):
        return None
    if row.get("observationDate") != last.isoformat() or not 0 <= (checked_at.date() - last).days <= 65:
        return None
    if not 0 <= (published_at.date() - last).days <= 65:
        return None

    sku, row_id, column, period = locator.groups()
    item = {"code": sku, "description": row.get("variant"), "size": row.get("packSize")}
    if row.get("sku") != sku or period != first.isoformat()[:7] or not exact_inventory(product, item):
        return None
    record, = sales_rows(item, source, ((first, last), row_id, {column: str(quantity)}), row["checkedAt"])
    return record


def save_records(product, records):
    """Save just the canonical county counts and retain newer snapshots on races."""
    path = _cache_path
    if path is None:
        return
    rows = [row for row in records if isinstance(row, dict) and row.get("priceRole") == "county-reported-sold-units"]
    if not 1 <= len(rows) <= 2:
        return
    checked = _timestamp(rows[0].get("checkedAt"))
    if checked is None:
        return
    clean = [_published_record(product, row, checked) for row in rows]
    if any(row is None for row in clean):
        return
    for row in clean[1:]:
        if (row["label"] == clean[0]["label"] or any(row[field] != clean[0][field] for field in
                ("sku", "variant", "recordUrl", "periodEnd", "checkedAt"))):
            return
    try:
        with closing(sqlite3.connect(path, timeout=0.5)) as db, db:
            db.execute(_table)
            db.execute("""INSERT INTO county_public_sales_cache VALUES (?, ?, ?, ?)
                ON CONFLICT(product) DO UPDATE SET period_end = excluded.period_end,
                    checked = excluded.checked, records = excluded.records
                WHERE excluded.period_end > county_public_sales_cache.period_end
                    OR (excluded.period_end = county_public_sales_cache.period_end
                        AND excluded.checked > county_public_sales_cache.checked)""",
                       (_product_key(product), clean[0]["periodEnd"], checked.timestamp(), json.dumps(clean)))
    except (OSError, sqlite3.Error):
        return


def cached_records(product, checked_at):
    """Read a bounded fallback and keep the publisher's original check date."""
    path = _cache_path
    checked = _timestamp(checked_at)
    if path is None or checked is None:
        return []
    try:
        if not path.is_file():
            return []
        with closing(sqlite3.connect(path, timeout=0.5)) as db:
            snapshot = db.execute("SELECT records FROM county_public_sales_cache WHERE product = ?",
                                  (_product_key(product),)).fetchone()
        rows = json.loads(snapshot[0]) if snapshot else []
    except (OSError, sqlite3.Error, ValueError):
        return []
    if not isinstance(rows, list) or not 1 <= len(rows) <= 2:
        return []
    records = [_published_record(product, row, checked) for row in rows]
    if any(row is None for row in records):
        return []
    for row in records:
        row["salesEvidenceMode"] = "saved-publisher-record"
        row["conditions"] += " Previously opened from the county publisher. The original check date is shown."
    return records
