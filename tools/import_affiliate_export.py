"""Minimize an authorized AliExpress Ad Center US/USD .xls export on stdout.

Run locally with xlrd 2 installed. The source workbook and affiliate URLs
stay on the operator's machine. Supply the real observation time with offset,
never the time of upload. Only the operator can attest to the market setting
because the workbook itself specifies currency but omits destination country.
"""
import argparse
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
from pathlib import Path
import re
import sys


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))
from affiliate_export import (MAX_BYTES, MAX_ROWS, SOURCE, distinct_records,
                              observation_time, public_image)


REQUIRED = {"ProductId", "Product Desc", "Discount Price", "Currency", "Sales180Day",
            "Positive Feedback", "Promotion Url"}


def minimize(row):
    # Read only typed text fields. Long ProductIds parsed by Excel as floating
    # point lose precision and must never be used to build an item link.
    if row.get("Currency") != "USD" or not isinstance(row.get("ProductId"), str):
        return None
    price = re.fullmatch(r"USD\s+((?:0|[1-9][0-9]{0,8})(?:\.[0-9]{1,2})?)", str(row.get("Discount Price", "")))
    if not price:
        return None
    if any(value for key, value in row.items() if key.startswith("Code ")):
        return None  # No reliable eligibility or minimum-spend evidence.
    title = row.get("Product Desc")
    if not isinstance(title, str):
        return None
    record = {"productId": row["ProductId"], "title": " ".join(title.split()),
              "discountPrice": format(Decimal(price[1]), ".2f")}
    if image := public_image(row.get("Image Url")):
        record["imageUrl"] = image
    count = row.get("Sales180Day")
    if type(count) is float and count.is_integer():
        count = int(count)
    if re.fullmatch(r"[0-9]{1,13}", str(count)):
        record["sales180Day"] = int(count)
    feedback = row.get("Positive Feedback")
    if isinstance(feedback, str) and re.fullmatch(r"(?:100(?:\.0+)?|\d{1,2}(?:\.\d+)?)%", feedback):
        record["feedback"] = feedback
    return record


def records_from_sheet(sheet):
    if not 2 <= sheet.nrows <= MAX_ROWS + 1 or not len(REQUIRED) <= sheet.ncols <= 80:
        raise ValueError("Unexpected export dimensions.")
    headers = sheet.row_values(0)
    if (not all(isinstance(name, str) for name in headers) or not REQUIRED <= set(headers)
            or len(set(headers)) != len(headers)):
        raise ValueError("Unrecognized Ad Center export columns.")
    return distinct_records(minimize(dict(zip(headers, sheet.row_values(i)))) for i in range(1, sheet.nrows))


def convert(path, checked_at, market):
    if market != "US":
        raise ValueError("Only an export for the US market is eligible.")
    checked = observation_time(checked_at)
    metadata = path.stat()
    if path.suffix.casefold() != ".xls" or not 0 < metadata.st_size <= 12_000_000:
        raise ValueError("Supply a bounded original Ad Center .xls file.")
    if checked > datetime.fromtimestamp(metadata.st_mtime, timezone.utc) + timedelta(seconds=30):
        raise ValueError("The observation cannot be later than the source workbook.")
    sys.path.insert(0, str(ROOT / ".aissistly" / "xls-reader"))
    import xlrd
    with xlrd.open_workbook(str(path), on_demand=True) as workbook:
        if workbook.nsheets != 1:
            raise ValueError("Expected one Ad Center worksheet.")
        records = records_from_sheet(workbook.sheet_by_index(0))
    if not records:
        raise ValueError("No usable USD promotional prices in this export.")
    payload = json.dumps({"source": SOURCE, "market": market, "currency": "USD",
                          "checkedAt": checked.isoformat(), "records": records}, separators=(",", ":"))
    if len(payload) + 2 > MAX_BYTES:
        raise ValueError("The minimized export exceeds the server limit.")
    return payload


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checked-at", required=True, help="Actual observation timestamp, including timezone.")
    parser.add_argument("--market", choices=["US"], required=True)
    parser.add_argument("filename", type=Path)
    args = parser.parse_args()
    try:
        output = convert(args.filename, args.checked_at, args.market)
    except ImportError:
        parser.error("Install xlrd 2 locally before importing an export.")
    except (OSError, ValueError, OverflowError) as exc:
        parser.error(str(exc))
    except Exception:
        parser.error("Could not read a valid Ad Center .xls workbook.")
    print(output)


if __name__ == "__main__":
    main()
