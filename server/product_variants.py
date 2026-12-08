"""Compare published variant details before using one record to price another."""
import re


VARIANT_FIELDS = ("color", "capacity", "size", "style", "material", "fit", "region", "mount", "edition", "modelYear",
                  "sizeSystem", "sizeAudience", "width")
SIZE_FIELDS = ("size", "sizeSystem", "sizeAudience", "width")
SYSTEM = r"(?:US|UK|EU|JP|CN)"
AUDIENCE = r"(?:women(?:['’]s)?|men(?:['’]s)?|kids?(?:['’]s)?|youth)"
SIZE_WITH_SCOPE = re.compile(
    rf"\b(?:(?P<system>{SYSTEM})\s*[:=]?\s+(?:(?:shoe\s+)?size\s*[:=]?\s*)?|(?:shoe\s+)?size\s*[:=]?\s*(?:(?P<after_system>{SYSTEM})\s+)?)"
    rf"(?:(?P<audience>{AUDIENCE}|[MWY])\s+)?(?P<size>\d+(?:\.\d+)?(?:\s*[MWY])?)(?![\w.]|\s*\d|\s*mm\b)",
    re.I,
)
LETTER_AUDIENCE = {"m": "men", "w": "women", "y": "kids"}
FOOTWEAR = re.compile(r"\b(?:shoes?|sneakers?|footwear|boots?|sandals?)\b", re.I)


def normalized(value):
    return " ".join(str(value or "").strip().casefold().split())


def sizing(row):
    raw = normalized(row.get("size")).replace("½", ".5")
    title = " ".join(str(row.get(key) or "") for key in ("variant", "name", "title")).replace("½", ".5")
    raw_match = SIZE_WITH_SCOPE.search(raw)
    match = raw_match or SIZE_WITH_SCOPE.search(title)
    size, system, audience = raw, normalized(row.get("sizeSystem")), normalized(row.get("sizeAudience"))
    if match:
        size = raw if raw and not raw_match else normalized(match["size"])
        system = system or normalized(match["system"] or match["after_system"])
        audience = audience or normalized(match["audience"])
    if amount := re.fullmatch(r"([mwy])\s*(\d+(?:\.\d+)?)", size):
        size, audience = amount[2], audience or amount[1]
    if amount := re.fullmatch(r"(\d+(?:\.\d+)?)(?:\s*([mwy]))?", size):
        size = amount[1].rstrip("0").rstrip(".") if "." in amount[1] else amount[1]
        audience = audience or LETTER_AUDIENCE.get(amount[2], "")
    audience = re.sub(r"['’]s$", "", audience)
    return size, system, LETTER_AUDIENCE.get(audience, audience), normalized(row.get("width"))


def same_variant_details(left, right, *, require_sizing=False):
    """A model code alone cannot bind two differently sized or scoped products."""
    sizes = sizing(left), sizing(right)
    for first, second in zip(*sizes):
        if first and second and first != second:
            return False
    if require_sizing:
        footwear = any(FOOTWEAR.search(str(row.get(key) or "")) for row in (left, right)
                       for key in ("category", "variant", "name", "title"))
        if sizes[0] != sizes[1] and (footwear or any(size[0] for size in sizes)):
            return False
        if footwear and not all(sizes[0][:3]):
            return False
    return not any(left.get(field) and right.get(field) and normalized(left[field]) != normalized(right[field])
                   for field in VARIANT_FIELDS if field not in SIZE_FIELDS)
