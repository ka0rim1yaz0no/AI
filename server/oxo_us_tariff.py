"""Document-backed U.S. tariff references for the OXO 20081 swivel peeler."""
import hashlib
import http.client
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

from hardware_supply import eligible as exact_peeler
from marketplace_directory import record_restriction
from site_crawl import Robots
from sources import SourceError, exact_tariff_line, in_parallel, now, read_public
from us_excise import official_text


BASE = "8205.51.30"
STATISTICAL = "8205.51.30.30"
EXCLUSION = "9903.88.69"
PUBLISHER = "U.S. International Trade Commission"
ARTIFACT = "https://www.thehenryford.org/collections/explore/artifact/525783"
ANNEX = ("https://ustr.gov/sites/default/files/files/Issue_Areas/Enforcement/Section%20301/"
         "Index%20of%20Exclusions%20for%20Possible%20Extension%20Beyond%20November%2029%20FINAL.pdf")
# USTR's reviewed index p. 9 identifies Note 20(vvv)(iii)(42) and its exact product scope.
ANNEX_DIGEST = "e8503e4aea9a4cfd79c98f62f865618e60f4b3868a2d0b491002b4abcfc6f123"
EXTENSION = "https://www.govinfo.gov/content/pkg/FR-2026-11-10/html/2026-22925.htm"
CHAPTER_99 = "https://hts.usitc.gov/search?query=99038869"
VARIANT = "OXO Good Grips Swivel Peeler · model 20081"
BASE_LABEL = "U.S. base duty rate reference"
EXCLUSION_LABEL = "U.S. Section 301 product exclusion"
STANDARD_EASTERN = timezone(timedelta(hours=-5))
START = datetime(2026, 11, 10, 0, 1, tzinfo=STANDARD_EASTERN)
END = datetime(2027, 1, 9, 23, 59, tzinfo=STANDARD_EASTERN)
ENTRY_DATE = re.compile(r"\b(?:entry|declaration) date\s*[:=]?\s*(\d{4}-\d\d-\d\d)\b", re.I)
DECLARED_ORIGIN = re.compile(r"\b(?:manufactur(?:e|ed|ing) (?:origin(?: is)?|in)|(?:country of )?origin(?: is|\s*[:=])|made in)\s+([\w]+)", re.I)
CHINA = re.compile(r"(?:CN|CHN|(?:mainland )?China|中国|中国大陆)", re.I)
SOURCE_ERRORS = (SourceError, OSError, ValueError, LookupError, http.client.HTTPException)


def eligible(report):
    state = report.get("investmentContext") or {}
    name = str(report.get("description") or "").strip()
    if state.get("destination") != "USA" or state.get("chatDirection") not in (None, "CN_US"):
        return False
    if not (exact_peeler(name) or re.fullmatch(r"OXO Swivel (?:Vegetable )?Peeler (?:model )?20081", name, re.I)):
        return False
    origins = (row.get("value") for row in (report.get("productEvidence") or {}).get("facts", [])
               if row.get("priceRole") == "merchant-declared-origin" and row.get("status") == "sourced")
    if any(not CHINA.fullmatch(str(value or "").strip()) for value in origins):
        return False
    user_origins = DECLARED_ORIGIN.findall(str(report.get("query") or ""))
    return all(CHINA.fullmatch(value) for value in user_origins)


def _read_annex():
    deadline = time.monotonic()+7
    _, robots = read_public("https://ustr.gov/robots.txt", redirects=0, limit=64_000, until=deadline)
    if (not re.search(r"(?im)^\s*user-agent\s*:", robots) or "<html" in robots[:400].lower()
            or not Robots(robots).allows(ANNEX) or record_restriction(ANNEX)):
        raise SourceError("USTR's crawl policy could not authorize the product exclusion index.")
    _, body = read_public(ANNEX, redirects=0, limit=500_000, until=deadline, pdf_data=True)
    if hashlib.sha256(body).hexdigest() != ANNEX_DIGEST:
        raise SourceError("USTR's reviewed exclusion product index changed.")


def _verify_product():
    text, = official_text(ARTIFACT)
    if not re.search(r"\bSwivel Peeler\s*[-–]\s*20081\b.{0,65}\bMade in China\b", text, re.I) or not re.search(
            r"Stainless steel made in Japan, peeler made in China\b", text, re.I):
        raise SourceError("The packaging record did not confirm model, steel blade and Chinese manufacture.")


def _verify_exclusion():
    try:
        return _read_exclusion()
    except SOURCE_ERRORS as exc:
        raise SourceError(f"The U.S. product exclusion could not be confirmed. {exc}") from exc


def _read_exclusion():
    with ThreadPoolExecutor(max_workers=3) as pool:
        schedule = pool.submit(exact_tariff_line, EXCLUSION)
        extension = pool.submit(official_text, EXTENSION)
        annex = pool.submit(_read_annex)
        line = schedule.result()
        text, = extension.result()
        annex.result()
    if (not re.search(r"through January 9, 2027, articles the product of China, as provided for in U\.S\. note 20\(vvv\)",
                      line["description"], re.I)
            or line["generalRate"].casefold() != "the duty provided in the applicable subheading"
            or not re.search(r"Annex A\s+The Trade Representative has determined to extend all exclusions under heading 9903\.88\.69 "
                             r"and U\.S\. notes [^.]{0,125}20\(vvv\)\(iii\)", text)
            or not re.search(r"12:01 a\.m\. eastern time on November 10, 2026, and before 11:59 p\.m\. eastern time on January 9, 2027", text)):
        raise SourceError("The posted U.S. HTS heading and exclusion extension did not corroborate the reviewed dates and scope.")
    return line


def _entry_in_window(report, current):
    if not START <= current < END:
        return False
    prompt = str(report.get("query") or "")
    dates = set(ENTRY_DATE.findall(prompt))
    if not dates:
        return True
    try:
        return len(dates) == 1 and START.date() < date.fromisoformat(dates.pop()) < END.date()
    except ValueError:
        return False


def references(report):
    if not eligible(report):
        return []
    checked = now()
    use_exclusion = _entry_in_window(report, datetime.fromisoformat(checked))
    jobs = [("base",exact_tariff_line,(BASE,)), ("classification",exact_tariff_line,(STATISTICAL,)), ("product",_verify_product,())]
    if use_exclusion:
        jobs.append(("exclusion",_verify_exclusion,()))
    records = {}
    for name, record, error in in_parallel(jobs, workers=len(jobs)):
        if error:
            if name != "exclusion":
                raise SourceError(f"Could not verify the U.S. peeler tariff {name} record. {error}")
            continue
        records[name] = record
    base, classification = records["base"], records["classification"]
    rate = str(base.get("generalRate") or "")
    if (classification.get("description", "").casefold() != "kitchen and table implements"
            or base.get("description", "").casefold() != "other (including parts)"
            or not re.fullmatch(r"\d{1,2}(?:\.\d{1,3})?%", rate)):
        raise SourceError("USITC did not return the expected peeler classification and parent General column.")
    quantity = (report.get("economicInputs") or {}).get("quantity")
    common = {"variant": VARIANT, "country": "USA", "status": "sourced", "checkedAt": checked,
              "observationDate": checked[:10], "sourceName": PUBLISHER, "displayOnly": True,
              "actionablePrice": False, "useForCost": False, "conditional": True}
    if type(quantity) is int and quantity > 0:
        common["quantity"] = quantity
    artifact_input = {"recordUrl": ARTIFACT, "label": "OXO model 20081 packaging", "value": "Stainless steel blade, China-made peeler",
                      "recordLocator": "The Henry Ford · object 2022.101.1 · Inscriptions and Creator Notes", "checkedAt": checked}
    classification_input = {"recordUrl": classification["url"], "label": "U.S. statistical line",
                            "value": f"{STATISTICAL} · Kitchen and table implements",
                            "recordLocator": f"USITC exact statistical line {STATISTICAL}", "checkedAt": checked}
    rows = [{**common, "label": BASE_LABEL, "priceRole": "us-base-duty-reference", "value": rate,
             "unit": "percent of customs dutiable value", "source": base["url"], "recordUrl": base["url"],
             "recordLocator": f"USITC HTS {BASE} · General column", "tariffLine": BASE,
             "conditions": "General-column reference if CBP accepts the classification for the exact non-electric stainless steel peeler. "
                           "Customs value, other tariffs and entry charges remain separate.",
             "calculationInputs": [classification_input, artifact_input]}]
    if exclusion := records.get("exclusion"):
        rows.append({**common, "label": EXCLUSION_LABEL, "priceRole": "us-section-301-product-exclusion",
                     "value": "Listed through January 9, 2027", "unit": "Chapter 99 exclusion reference",
                     "source": ANNEX+"#page=9", "recordUrl": ANNEX+"#page=9", "sourceName": "U.S. Trade Representative",
                     "recordLocator": "USTR index p. 9 · U.S. note 20(vvv)(iii)(42) · Non-electric steel peelers",
                     "tariffLine": EXCLUSION, "effectiveDate": START.isoformat(), "expiresAt": END.isoformat(),
                     "conditions": "If CBP accepts China origin, the cited classification and exact non-electric steel peeler, "
                                   "use the applicable exclusion only for eligible entries before 11:59 p.m. Eastern on January 9, 2027. "
                                   "This concerns the China technology-transfer Section 301 action. Other tariffs, including any "
                                   "separate forced-labor measure, and customs fees remain separate.",
                     "calculationInputs": [artifact_input, {"recordUrl": exclusion["url"], "label": "USITC Chapter 99 heading",
                                             "value": EXCLUSION, "recordLocator": f"USITC exact heading {EXCLUSION}", "checkedAt": checked},
                                           {"recordUrl": EXTENSION, "label": "USTR exclusion extension",
                                            "value": "Annex A through January 9, 2027", "recordLocator": "91 FR 72610–72611 · Annex A", "checkedAt": checked}]})
    return rows
