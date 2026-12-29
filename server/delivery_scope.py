"""Keep Portland checkout benchmarks scoped to their checked delivery area."""
import re
import unicodedata


PORTLAND_ZIP = "97201"
ZIP = re.compile(r"\b(?:zip(?:\s*code)?|postal code)\s*[:=#]?\s*(\d{5})(?:-\d{4})?\b", re.I)
US_QUOTE_DESTINATION = re.compile(r"\s+(?:(?:shipped|delivered|shipping)\s+)?to\s+"
                                  r"(?P<place>(?:[a-z][a-z., -]{0,50}\s+)?(?:zip(?: code)?\s*[:#]?\s*)?"
                                  r"\d{5}(?:-\d{4})?)\b", re.I)
ALIEXPRESS_QUOTE_DESTINATION = re.compile(r"(?<=AliExpress first)\s+for\s+"
                                         r"(?P<place>[a-z][a-z., -]{0,50}\s+\d{5}(?:-\d{4})?)\b", re.I)
LOCATION = re.compile(
    r"\b(?:ship(?:s|ped|ping|ment)?|deliver(?:s|ed|y|ing)?|import(?:s|ed|ing)?|freight|postage|landed|checkout|"
    r"arriv(?:e|al|es|ed)|send|sent)\b[^?;!\n]{0,75}?\b(?:to|into|in)\s+"
    r"|\b(?:ship to|delivery (?:address|location)|destination(?: address)?)\s*[:=#]\s*"
    r"|(?:送到|发往|寄到|运到|收货地\s*[:：]?)\s*", re.I,
)
END_LOCATION = re.compile(r"\s+(?:with|including|excluding|and|then|by|before|using|via|on|for|from|if|under|below|up to)\s+"
                           r"|[.,]?\s+AliExpress first\b"
                           r"|\s+(?:today|right now)\b|[?!;。！？；\n]|\.$", re.I)
COUNTRIES = {"us", "u s", "usa", "u s a", "united states", "united states of america", "america",
             "mainland us", "mainland usa", "mainland united states", "contiguous us", "contiguous united states", "美国", "美國"}
NOT_LOCATION = re.compile(r"^(?:a|an|the user|your report|my cart|eBay|amazon|shopify|compare|verify|calculate|"
                          r"include|make|show|see|find|check|estimate|pay|use|understand|buy|sell|import|export|ship|"
                          r"my question|know|me|this|that|it|what|when|how|which|help)\b", re.I)
PORTLAND_AREA = re.compile(r"^(?:(?:portland (?:or|oregon)(?: 97201)?)|(?:(?:portland |or |oregon )?97201))$")


def normalized_place(text):
    return " ".join(re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", str(text or "")).casefold()))


def requested_delivery(query):
    """Return the local destination stated in a request. A country alone keeps the route open."""
    query = str(query or "")
    postcodes = {match[1] for match in ZIP.finditer(query)
                 if not re.search(r"\b(?:from|origin)\s*$", query[max(0, match.start() - 20):match.start()], re.I)}
    if len(postcodes) > 1:
        return "Multiple postcodes"
    for cue in LOCATION.finditer(query):
        place = END_LOCATION.split(query[cue.end():cue.end() + 80], maxsplit=1)[0].strip(" ,.:()[]")
        place = ZIP.sub(r"\1", re.sub(r"^the\s+", "", place, flags=re.I))
        place = re.sub(r"\b(\d{5})-\d{4}$", r"\1", place)
        if re.match(r"^(?:a )?p\.?\s*o\.?\s+box\b", place, re.I):
            return "P.O. box"
        if place and not NOT_LOCATION.match(place) and normalized_place(place) not in COUNTRIES and not re.fullmatch(r"\d{4}", place):
            if re.fullmatch(r"\d{5}(?:-\d{4})?", place):
                return place[:5]
            return place[:80]
    return next(iter(postcodes), "")


def named_delivery_prompt(prompt, direction):
    """Separate a US delivery address from the catalog name while retaining order scope."""
    match = (US_QUOTE_DESTINATION.search(prompt) or ALIEXPRESS_QUOTE_DESTINATION.search(prompt)) if direction == "CN_US" else None
    destination = requested_delivery(prompt)
    if not match:
        return prompt, destination
    if not destination:
        destination = requested_delivery("Destination: " + match["place"])
    # "$10.50 delivered to Portland 97201" binds "delivered" to the
    # price ceiling. Dropping it changes the meaning to a total budget.
    prefix = prompt[:match.start()]
    if re.match(r"\s+delivered\s+to\b", match[0], re.I) and re.search(r"(?:\$|USD\s*)[\d,.]+(?:\s+each)?$", prefix, re.I):
        prefix += " delivered"
    return (prefix + prompt[match.end():]).strip(), destination


def portland_applies(destination):
    """The default is a sample checkout. Explicit locations must agree with its scope."""
    return not destination or PORTLAND_AREA.fullmatch(normalized_place(destination)) is not None


def allows_portland(query):
    return portland_applies(requested_delivery(query))


def portland_only(row):
    if str(row.get("postalCode") or "") == PORTLAND_ZIP:
        return True
    return any(PORTLAND_AREA.fullmatch(normalized_place(row.get(field))) is not None
               for field in ("destinationRegion", "destinationPostalScope"))
