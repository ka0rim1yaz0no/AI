"""Reproduce the CBP forced-labor exclusion index from the reviewed July 2026 PDF.

Run with Python 3.10+ and pypdf (reviewed with 6.14.2):
    python scripts/build_cbpexclusions.py test-results/cbp-301.pdf [--check]

Only 9903.05.86 is a classification-only list. Section .87 covers particular
articles only, .88 requires eligible civil aircraft goods under General Note 6,
and .89 requires pharmaceutical use. A match in a conditional list is a review
flag, not an automatic exemption. Never truncate a listed ten-digit code.
"""
import argparse
import hashlib
import io
import json
from pathlib import Path
import re

from pypdf import PdfReader


SOURCE = ("https://content.govdelivery.com/attachments/USDHSCBP/2026/07/23/"
          "file_attachments/3723786/Forced%20Labor%20HTS%20LIST.pdf")
SHA256 = "95ff189774f2b6a83956dfd3ac47352e496609a27446262b9f8ab64c5866ee01"
OUTPUT = Path(__file__).resolve().parents[1] / "server" / "cbp_exclusions.json"
# Counts from the printed tables and the 16 numbered descriptions on pp. 4–5.
PAGE_COUNTS = (210, 276, 276, 110, 97, 276, 215, 215, 215, 215, 15)
# Heading -> (number of entries, number of ten-digit statistical lines)
COUNTS = {
    "9903.05.86": (863, 7),
    "9903.05.87": (16, 0),
    "9903.05.88": (541, 0),
    "9903.05.89": (700, 0),
}
# Page 11 prints "9903.95.90:" then refers to heading 9903.05.90 in prose.
END = "9903.95.90:"
CODE = re.compile(r"\b(?!99)[0-9]{4}\.[0-9]{2}\.[0-9]{2}(?:[0-9]{2})?\b")


def build(pdf: bytes) -> dict:
    digest = hashlib.sha256(pdf).hexdigest()
    if digest != SHA256:
        raise ValueError("Unreviewed CBP document. Check the edition and scope before rebuilding.")
    reader = PdfReader(io.BytesIO(pdf))
    pages = [page.extract_text() for page in reader.pages[:len(PAGE_COUNTS)]]
    if len(reader.pages) != 39 or pages[-1].count(END) != 1:
        raise ValueError("Unexpected CBP page count or section boundary.")
    pages[-1] = pages[-1].split(END)[0]
    for page, (text, count) in enumerate(zip(pages, PAGE_COUNTS), 1):
        if len(CODE.findall(text)) != count:
            raise ValueError(f"Expected {count} tariff lines on page {page}.")
    sections = re.split(r"(9903\.05\.8[6-9]):\s+As provided in heading", "\n".join(pages))
    if sections[1::2] != list(COUNTS) or CODE.search(sections[0]):
        raise ValueError("Unexpected CBP exclusion headings.")
    headings = {}
    for heading, text in zip(sections[1::2], sections[2::2]):
        codes = [code.replace(".", "") for code in CODE.findall(text)]
        counts = len(codes), sum(len(code) == 10 for code in codes)
        if counts != COUNTS[heading] or codes != sorted(set(codes)):
            raise ValueError(f"Review counts, order and duplicates under {heading}.")
        headings[heading] = codes
    return {"sha256": digest, "source": SOURCE, "headings": headings}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, epilog=SOURCE)
    parser.add_argument("pdf", type=Path, help="Local copy of the CBP list linked below.")
    parser.add_argument("--check", action="store_true", help="Compare with the index without writing.")
    args = parser.parse_args()
    data = build(args.pdf.read_bytes())
    rendered = (json.dumps(data, indent=2) + "\n").encode("utf-8")
    if args.check:
        if OUTPUT.read_bytes() != rendered:
            raise SystemExit("CBP exclusion index differs from reviewed source.")
    else:
        OUTPUT.write_bytes(rendered)
    print({key: len(values) for key, values in data["headings"].items()})


if __name__ == "__main__":
    main()
