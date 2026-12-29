"""Normalize a direct Omkar AliExpress US product response, with no network or clock reads.

Prices belong to an individual available SKU. Country freight cannot establish
ZIP delivery or tax. Duty coverage requires explicit, consistent terms.
"""
from collections import Counter
from datetime import timedelta
import re
import unicodedata

from affiliate_price_search import RESTRICTED_PRICE
from ali_variant_tables import conflicting_options, expand_series_title, option_match
from aliexpress_offers import item_url
from site_products import boundary


def _text(value, limit=280):
    if not isinstance(value, str) or len(value) > limit or re.search(r"[<>]|https?://|www\.", value, re.I):
        return ""
    return " ".join(value.split())


def _money(value):
    # A null amount, a range and a Boolean are never free shipping.
    if type(value) in (float, int) and re.fullmatch(r"[0-9]{1,8}(?:\.[0-9]{1,2})?", str(value)):
        return float(value)


def _conditional(record):
    # This public reader only requests a country. A location-specific
    # response must not be shared across ZIPs or cached as nationwide terms.
    return (any(record.get(key) for key in (
                "is_new_shopper_price", "is_new_user_only", "is_first_order_only", "is_app_only",
                "is_member_only", "requires_coupon", "coupon_code", "is_conditional",
                "min_order_value", "minimum_order_amount", "min_order_amount",
                "minimum_spend", "free_shipping_threshold", "is_deposit_only",
                "postal_code", "zip_code", "shipping_postal_code", "destination_postal_code",
                "ship_to_postal_code", "ship_to_zip"))
            or any(record.get(k, "US") != "US" for k in ("ship_to", "destination_country", "ship_to_country"))
            or any(record.get(k, 1) != 1 for k in ("min_quantity", "minimum_quantity", "min_order_quantity")))


_COUNTRIES = {
    "china": "CN", "china mainland": "CN", "mainland china": "CN", "china (mainland)": "CN",
    "hong kong": "HK", "hong kong china": "HK", "hong kong sar": "HK", "taiwan": "TW",
    "macao": "MO", "macau": "MO", "united states": "US", "usa": "US", "united kingdom": "GB",
    "south korea": "KR", "japan": "JP", "canada": "CA", "singapore": "SG",
}


def _country(value):
    label = " ".join(_text(value, 64).casefold().replace(",", " ").split())
    return label.upper() if re.fullmatch("[a-z]{2}", label) else _COUNTRIES.get(label)


def _dispatch(value):
    label = _text(value, 64)
    return {"CN": "China", "HK": "Hong Kong", "US": "United States"}.get(_country(label), label)


# Only explicit, structured fields may attest to duty coverage. In particular,
# a price, a service name and a tax estimate are never delivery terms.
_DUTY_FLAGS = (
    "duty_included", "duties_included", "import_duty_included", "import_duties_included",
    "import_charges_included", "customs_duty_included", "customs_duties_included",
    "is_duty_included", "is_import_duty_included", "is_import_charges_included",
    "duty_paid", "duties_paid", "import_duty_paid", "import_duties_paid",
    "duty_prepaid", "duties_prepaid", "import_duties_prepaid", "import_charges_prepaid",
    "import_tariffs_included", "import_tariff_included",
    "ddp", "is_ddp", "delivered_duty_paid",
)
_BUYER_DUTY_FLAGS = ("duty_excluded", "duties_excluded", "import_duties_excluded",
                     "import_charges_excluded", "buyer_pays_duty", "buyer_pays_import_duties")
_TRADE_TERMS = ("incoterm", "incoterms", "shipping_terms", "delivery_terms", "trade_term")
_DUTY_TERMS = ("import_charges", "import_charges_status", "import_charges_text", "import_duties",
               "customs_duties", "duty_status", "duty_terms", "import_terms", "import_charges_label",
               "import_tariffs", "import_tariff_label")
_PRICE_LABELS = ("tax_label", "tax_text", "price_tax_label", "price_tax_text", "tax_message")
DUTY_FIELDS = _DUTY_FLAGS + _BUYER_DUTY_FLAGS + _TRADE_TERMS + _DUTY_TERMS + _PRICE_LABELS + ("ship_to", "sku_id", "currency")
_CHARGES = r"(?:IMPORT (?:CHARGES|TARIFFS?)|(?:(?:IMPORT|CUSTOMS) )?DUT(?:Y|IES))"
_TERMS = re.compile(_CHARGES + r"(?: *:)? (?:(?:ARE|IS) )?"
                    r"(INCLUDED(?: IN (?:THE )?(?:ITEM )?PRICE)?|PREPAID(?: BY SELLER)?|"
                    r"NOT INCLUDED|EXCLUDED|PAYABLE BY BUYER)")


def _duty_term(name, value):
    """Only an entire, explicit statement can settle the question."""
    # The US price badge may show an unrelated estimate for other taxes.
    # Never copy that estimate into destination tax or the delivered amount.
    if re.fullmatch(r"(?:INCL\.?|INCLUDING|INCLUDES|INCLUDED) IMPORT CHARGES"
                    r"(?:[;,] EST\.? OTHER TAXES:? (?:USD ?|US)?\$[0-9]{1,7}\.[0-9]{2})?", value):
        return True
    if name in _PRICE_LABELS and "IMPORT" not in value and "DUTY" not in value and "DUTIES" not in value:
        return None
    if value in ("DDP", "DELIVERED DUTY PAID", "DELIVERED DUTY PAID (DDP)"):
        return True
    if value in ("DAP", "DDU", "DELIVERED DUTY UNPAID", "DELIVERED AT PLACE"):
        return False
    if name in _DUTY_TERMS and name != "import_terms":
        if value in ("INCLUDED", "PREPAID", "PREPAID BY SELLER"):
            return True
        if value in ("NOT INCLUDED", "EXCLUDED", "PAYABLE BY BUYER"):
            return False
    if match := _TERMS.fullmatch(value):
        return match[1].startswith(("INCLUDED", "PREPAID"))
    if re.fullmatch(r"(?:INCLUDED|PREPAID) " + _CHARGES, value):
        return True
    if re.fullmatch(r"BUYER PAYS " + _CHARGES, value):
        return False


def _coverage(sku_id, records):
    evidence = {}
    negative = None
    for scope, record in records:
        # _shipping has already validated this selected US route. Omkar
        # sometimes tags free services CNY without quoting a money amount.
        # Read their explicit duty terms, never infer duty from free freight.
        free_route = (scope == "Selected US shipping" and record.get("currency") == "CNY"
                      and record.get("is_selected") is True and record.get("is_free") is True
                      and "price" in record and record["price"] is None)
        if (record.get("ship_to", "US") != "US" or (not free_route and record.get("currency", "USD") != "USD")
                or str(record.get("sku_id", sku_id)) != sku_id or _conditional(record)):
            continue
        for name in _DUTY_FLAGS:
            value = record.get(name)
            if value is True:
                evidence.setdefault(True, f"{scope} · {name} = true")
            elif value is False:
                # A false flag may be a default. It can cast doubt on
                # inclusion but cannot prove that the buyer must pay duty.
                negative = negative or f"{scope} · {name} = false"
        for name in _BUYER_DUTY_FLAGS:
            if record.get(name) is True:
                evidence.setdefault(False, f"{scope} · {name} = true")
        for name in _TRADE_TERMS + _DUTY_TERMS + _PRICE_LABELS:
            value = _text(record.get(name), 80).upper().removesuffix(".")
            if (paid := _duty_term(name, value)) is not None:
                evidence.setdefault(paid, f"{scope} · {name} = {value}")
    if False in evidence and True not in evidence:
        return {"dutyExcluded": True, "dutyBasis": "Omkar · " + evidence[False]}
    if True not in evidence:
        return {}
    basis = "Omkar · " + evidence[True]
    if conflict := evidence.get(False, negative):
        return {"dutyConflict": True, "dutyBasis": basis + " / " + conflict}
    return {"dutyIncluded": True, "dutyBasis": basis}


def _shipping(shipping, key, sku_dispatch):
    if (not isinstance(shipping, dict) or shipping.get("ship_to") != "US"
            or shipping.get("currency", "USD") != "USD" or _conditional(shipping)):
        return {}
    routes = shipping.get("options")
    if (not isinstance(routes, list) or not 1 <= len(routes) <= 64
            or not all(isinstance(r, dict) for r in routes)):
        return {}
    eligible = routes if len(routes) == 1 else [r for r in routes if r.get("is_selected") is True]
    if len(eligible) != 1:
        return {}
    route = eligible[0]
    method = _text(route.get("name")) or _text(route.get("code"))
    price = _money(route.get("price"))
    # Omkar can return an explicit free service with a null numeric amount.
    # Only the selected, unconditional service can supply that zero.
    selected = route.get("is_selected") is True and shipping.get("is_selected", True) is True
    free_service = selected and "price" in route and route["price"] is None and route.get("is_free") is True
    if free_service:
        price=0.0
    if (not method or RESTRICTED_PRICE.search(method) or _conditional(route)
            or any(str(r.get("sku_id", key)) != key or r.get("is_available", True) is not True
                   or r.get("can_ship", True) is not True
                   for r in (route, shipping))
            or (route.get("currency") != "USD" and not (free_service and route.get("currency")=="CNY"))
            or price is None
            or route.get("is_free") is not (price == 0) or route.get("ship_to", "US") != "US"):
        return {}
    fields = {"countryShipping": price, "shippingCountry": "US", "shippingMethod": method}
    # US feeds can label an explicitly free service CNY with a null charge.
    # No currency conversion or implied duty coverage is involved.
    if free_service and route.get("currency")=="CNY":
        fields["shippingBasis"]="Selected US service marked free (CNY)"
    dispatch = _dispatch(route.get("ship_from"))
    origin = _dispatch(shipping.get("ship_from"))
    if len({d for d in (dispatch, origin, sku_dispatch) if d}) > 1:
        return {}
    if selected:
        fields["_selectedRoute"] = route
    if dispatch or origin:
        fields["shipsFrom"] = dispatch or origin
    return fields


def _properties(properties):
    result = {}
    if isinstance(properties, list):
        for prop in properties:
            if not isinstance(prop, dict) or not isinstance(prop.get("values"), list):
                continue
            for value in prop["values"]:
                if isinstance(value, dict):
                    key = f"{prop.get('id')}:{value.get('id')}"
                    entry = (_text(prop.get("name")).lower(), _text(value.get("name")))
                    if result.setdefault(key, entry) != entry:
                        result[key] = None
    return result


_PLUG = re.compile(r"\b(usa?|uk|eu|au|cn|no|without)[ -]*(?:type[ -]+)?plugs?\b"
                   r"|\bplug(?:[ -]+type)?\s*[:=-]?\s*(usa?|uk|eu|au|cn|none)\b", re.I)
_MEASURE = re.compile(r"\b\d+(?:\.\d+)?[ -]*(?:tips?|w(?:atts?)?|gb|tb|mah|ml|l|fl oz|oz|cm|mm|kg)\b")
_PACK_RANGE = re.compile(r"\b\d+\s*(?:[/~×x–—-]|to|or)\s*\d+\s*[- ]?(?:pcs?|pieces?|counts?|ct|pk|packs?)\b")
_DASHES = str.maketrans({c:"-" for c in "‐‑‒–—−"})
_VOLTAGE = re.compile(r"(?<![\w.-])(?:[1-9]\d{0,3}\s*v?\s*-\s*)?[1-9]\d{0,3}\s*v\b",re.I)
_NEGATED = re.compile(r"\b(?:no|not|except|without) (?:us|eu|uk|au|cn) plug\b",re.I)
_MIXED = re.compile(r"\b(?:usa?|uk|eu|au|cn)\b(?: plug)?\s*(?:[/,+|&-]|\bor\b|\band\b|\s)\s*"
                    r"(?:usa?|uk|eu|au|cn)\b",re.I)
_ABBREVIATION = re.compile(r"(?:(?:kit|option|model|type|set|bundle)\s*[-:]?\s*)?[a-z0-9]",re.I)


def _plug_text(value):
    def canonical(match):
        code = (match[1] or match[2]).upper()
        return {"USA":"US", "WITHOUT":"NO", "NONE":"NO"}.get(code,code)+" plug"
    return _PLUG.sub(canonical,unicodedata.normalize("NFKC",value).translate(_DASHES))


def _plug_option(value):
    """Bare regions are meaningful only in the selected plug dimension."""
    if re.fullmatch(r"USA?|EU|UK|AU|CN",value,re.I):
        value += " plug"
    plug = _plug_text(value)
    if re.fullmatch(r"(?:US|EU|UK|AU|CN|NO) plug",plug):
        return plug
    rated = re.fullmatch(r"(.+) (US|EU|UK|AU|CN) plug",plug)
    if rated and _VOLTAGE.fullmatch(rated[1]):
        return rated[1]+" "+rated[2]+" Plug"
    return ""


def _model_text(value):
    from evidence_prices import MODEL_CODE
    return MODEL_CODE.sub(lambda m:re.sub(r"^([a-z]+)-(?=\d)",r"\1",m[0]),value.casefold())


def selection_key(row):
    """Comparable selected attributes, independent of the store's own SKU ID."""
    from product_prices import PACK
    label = _plug_text(_text(row.get("variant"))).casefold()
    if (not label or re.fullmatch(r"sku \d+",label) or _PACK_RANGE.search(label)
            or _NEGATED.search(label) or _MIXED.search(label) or len(_PLUG.findall(label))>1):
        return None
    sizes = {int(a or b) for a,b in PACK.findall(label)}
    if row.get("packQuantity") is not None:
        count = row["packQuantity"]
        if type(count) is not int or count<1:
            return None
        sizes.add(count)
    if len(sizes)>1:
        return None
    basis = None
    if sizes:
        basis = row.get("countBasis") or ("pack" if re.search(r"\b\d+\s*[- ]?\s*(?:pk|packs?)\b",label)
                                          else "component" if re.search(r"\b(?:kit|bundle)\b",label) else "piece")
        if not isinstance(basis,str):
            return None
    text = _model_text(PACK.sub(" ",label))
    # Sellers can put the plug attribute before or after the model. Keep
    # every other qualifier (including voltage) in its original order.
    if plug:=_PLUG.search(text):
        text = _PLUG.sub(" ",text).strip(" /,|")+" "+plug[0]
    text = _MEASURE.sub(lambda m:re.sub("[ -]","",m[0]),text)
    text = re.sub(r"\s+/\s+|\s+"," ",re.sub(r"\bgrey\b","gray",text)).strip()
    if not text or _ABBREVIATION.fullmatch(_PLUG.sub("",text).strip(" /,")):
        return None
    return text,basis,next(iter(sizes),None)


def _label_matches(label,parts,plug,dispatch):
    """Account for the complete seller label, never a substring of another option."""
    def clean(value):
        return re.sub(r"\s*[/,|]\s*|\s+"," ",_model_text(_plug_text(value))).strip()
    seen = clean(label)
    if any(seen==clean(part) for part in parts) or plug and _plug_option(label)==plug:
        return True
    # Compound labels can include a bare plug code or warehouse only if
    # both are independently corroborated by this SKU's property IDs.
    if dispatch and re.search(r"[,/|]",label):
        head,tail = re.split(r"[,/|](?!.*[,/|])",label)
        if _dispatch(tail)==dispatch:
            seen=clean(head)
    if plug:
        def explicit(m):
            return plug.casefold() if _plug_option(m[0])==plug else m[0]
        seen = re.sub(r"\b(?:usa?|uk|eu|au|cn)\b(?! plug\b)",explicit,seen)
    if seen == clean(" ".join(parts)):
        return True
    if plug and len(parts)>1:
        # Property order can differ from the display label. Only move an
        # independently decoded plug, preserving the other dimensions.
        others = clean(" ".join(p for p in parts if p!=plug))
        return seen in (clean(plug)+" "+others,others+" "+clean(plug))
    return False


def _variant(sku, properties):
    """Decode hidden size/plug/warehouse choices, retaining the seller's SKU label."""
    from product_prices import MODEL_CODE
    label = _text(sku.get("label"))
    if sku.get("label") and not label:
        return "", ""
    parts, dispatch, plug = [], "", ""
    attributes = sku.get("attributes")
    if not attributes:
        return _plug_text(label), dispatch
    dimensions = set()
    for attribute in _text(attributes, 1200).split(";"):
        key, _, named = attribute.partition("#")
        dimension = key.partition(":")[0]
        if not re.fullmatch(r"\d+:\d+", key) or dimension in dimensions:
            return "", ""
        dimensions.add(dimension)
        if key in properties and properties[key] is None:
            return "", ""
        group, option = properties.get(key, ("", ""))
        value = named or option
        if not value:
            return "", ""
        if group in ("ship from", "ships from", "warehouse"):
            if dispatch or (named and option and _dispatch(named) != _dispatch(option)):
                return "", ""
            dispatch = _dispatch(value)
            continue
        if re.fullmatch(r"(?:(?:power|ac) )?plug(?: type| standard)?|type of plug",group):
            choice = _plug_option(value)
            if not choice or plug:
                return "", ""
            if named and option:
                other = _plug_option(option)
                if not other or _PLUG.findall(choice)!=_PLUG.findall(other):
                    return "", ""
                if _VOLTAGE.search(choice) and _VOLTAGE.search(other) and choice.casefold()!=other.casefold():
                    return "", ""
                if _VOLTAGE.search(other):
                    choice=other
            plug=choice
            parts.append(plug)
            continue
        if named and option and named.casefold() != option.casefold():
            # An attribute may have both a seller label and a generic color
            # name. Two explicit, contradictory models are a different case.
            codes = [{m.casefold().replace("-", "") for m in MODEL_CODE.findall(text)}
                     for text in (named, option)]
            if (all(codes) and codes[0] != codes[1]) or conflicting_options(named,option):
                return "", ""
            if re.search(r"\b(?:only|accessory|replacement|spare|case|tips?|charger|adapter|cable)\b",option,re.I):
                return "", ""
        parts.append(_plug_text(value))
    if label and not _label_matches(label,parts,plug,dispatch):
        return "", ""
    return _text(" / ".join(parts)), dispatch


def _selected_match(term,title,variant):
    from evidence_prices import MODEL_CODE
    if not variant or RESTRICTED_PRICE.search(variant) or _NEGATED.search(variant) or _MIXED.search(variant):
        return False
    selected = _PLUG.findall(variant)
    requested = _PLUG.findall(term)
    if len(selected)>1 or len(requested)>1 or _NEGATED.search(term) or _MIXED.search(term):
        return False
    if requested and selected!=requested:
        return False
    if selected and not requested and selected!=[("US","")]:
        return False
    # Preserve a selected voltage as its own qualifier. Never infer it from
    # another SKU, the plug region, the generic title or a compatible range.
    voltage = _VOLTAGE.findall(term.casefold())
    options = _VOLTAGE.findall(variant.casefold())
    if len(options)>1 or len(voltage)>1 or voltage and voltage!=options:
        return False
    if voltage:
        term = " ".join(_VOLTAGE.sub(" ",term).split())
    variant = " ".join(_VOLTAGE.sub(" ",variant).split())
    if MODEL_CODE.search(term) and _ABBREVIATION.fullmatch(_PLUG.sub("",variant).strip(" /,")):
        return False
    if option_match(term,title,variant):
        return True
    # A shorthand family label can lead to a selected SKU only if the
    # requested model is explicitly present on that SKU as well.
    expanded = expand_series_title(title)
    codes = MODEL_CODE.findall(term)
    return (expanded != title and len(codes)==1 and
            _model_text(codes[0]) in {_model_text(c) for c in MODEL_CODE.findall(variant)} and
            option_match(term,expanded,variant))


def _price(sku):
    if (sku.get("is_available") is not True or _conditional(sku)
            or type(sku.get("stock")) is not int or sku["stock"] < 1
            or type(sku.get("max_per_buyer")) is not int or sku["max_per_buyer"] <= 1):
        return
    pricing = sku.get("pricing")
    if (not isinstance(pricing, dict) or pricing.get("currency") != "USD"
            or pricing.get("is_new_shopper_price") is not False or _conditional(pricing)):
        return
    price = _money(pricing.get("sale_price"))
    original = _money(pricing.get("original_price", price))
    percent = pricing.get("discount_percent", 0)
    if (not price or not original or original < price or type(percent) not in (int, float)
            or not 0 <= percent < 100 or (percent and "original_price" in pricing and original == price)):
        return
    return {"price": price, "priceBasis": "standard-sale" if original > price or percent else "regular"}


def _new_shopper_price(sku):
    """Read a one-off offer for comparison only, never as a regular price."""
    pricing = sku.get("pricing")
    if (not isinstance(pricing, dict) or pricing.get("is_new_shopper_price") is not True
            or sku.get("is_available") is not True or type(sku.get("stock")) is not int or sku["stock"] < 1
            or type(sku.get("max_per_buyer")) is not int or sku["max_per_buyer"] < 1
            or _conditional(sku) or pricing.get("currency") != "USD"
            or _conditional({**pricing, "is_new_shopper_price": False})):
        return
    value = _money(pricing.get("sale_price"))
    original = _money(pricing.get("original_price", value))
    if value and original and original >= value:
        return {"price": value, "priceBasis": "new-shopper", "newShopper": True,
                "comparisonOnly": True, "onePerShopper": sku["max_per_buyer"] == 1}


def _shared_duty_records(data, sku, key, amount, route):
    """Bind shared terms to the displayed price, SKU and selected US service."""
    if not route:
        return []
    welcome = amount.get("newShopper") is True
    shipment = data["shipping"]
    shown = data.get("pricing")
    if any(str(record.get("sku_id", key)) != key or record.get("currency", "USD") != "USD"
           or record.get("is_selected", True) is not True
           for record in (data, sku, sku["pricing"])):
        return []
    # Omkar identifies the displayed option with pricing.sku_id. Neither
    # equal-priced siblings nor offers for different buyer groups qualify.
    displayed = isinstance(shown, dict) and "sku_id" in shown
    if displayed:
        if (str(shown["sku_id"]) != key or shown.get("is_selected", True) is not True
                or shown.get("is_available", True) is not True):
            return []
        read_price = _new_shopper_price if welcome else _price
        price = read_price({**sku, "pricing": shown})
        if not price or price["price"] != amount["price"]:
            return []

    records = []
    single = len(data["skus"]) == 1
    if single or displayed or any(str(r.get("sku_id")) == key for r in (route, shipment)):
        records.extend([("Selected US shipping", route), ("US shipment", shipment)])
    elif welcome:
        return []
    if single or displayed or str(data.get("sku_id")) == key:
        records.append(("Listing", data))
    if welcome:
        # Only the exact new-shopper price itself can establish its duty
        # treatment. Shared terms may contradict it, never supply it.
        # Each price passed _new_shopper_price, including all other
        # eligibility checks. Keep the original offer comparison-only.
        if sku["pricing"].get("is_available", True) is not True:
            return []
        prices = [("New-shopper SKU pricing", sku["pricing"])]
        if displayed:
            prices.append(("Matched new-shopper listing price", shown))
        promo = [(scope, {**record, "is_new_shopper_price": False}) for scope, record in prices]
        if not _coverage(key, promo):
            return []
        return [*promo, *records, ("Selected SKU", sku)]
    if displayed:
        records.append(("Matched listing price", shown))
    return records


def _us_spec_terms(specs):
    """Only an explicit US duty statement for every option on this listing.

    Scope is in the specification name. A bare 'tax included', SEO title,
    unspecified country or conditional text cannot establish import duty.
    """
    if not isinstance(specs, list):
        return []
    terms = []
    for spec in specs:
        if not isinstance(spec, dict):
            continue
        name = _text(spec.get("name"), 100).upper()
        if not re.fullmatch(r"(?:US|USA|UNITED STATES) (?:IMPORT DUT(?:Y|IES)|IMPORT CHARGES)"
                            r" (?:\(ALL (?:VARIANTS|OPTIONS|SKUS)\)|[-–·] ALL (?:VARIANTS|OPTIONS|SKUS))", name):
            continue
        label = _text(spec.get("value"), 80)
        if (set(spec) != {"name","value"} or not label
                or _duty_term("import_charges", label.upper().removesuffix(".")) is None):
            return []
        terms.append(("US specification (all options)", {"import_charges": label}))
    return terms


def _quoted_routes(data, key, selected, dispatch, rates):
    """Join other orderable US services to independently published DDP rows.

    A national courier option alone has no postal quote. Never change the
    default route until bind_delivery has verified an alternative ZIP total.
    """
    primary = selected["shippingMethod"].casefold()
    result = []
    shipment = data["shipping"]
    options = shipment["options"]
    for rate in rates:
        if rate["sku"] != key:
            continue
        service = rate["service"].casefold()
        if service == primary:
            result.append(rate)
            continue
        matches = [r for r in options if _text(r.get("name")).casefold() == service]
        if len(matches) != 1 or matches[0].get("is_selected") is not False:
            continue
        other = matches[0]
        if (other.get("is_available", True) is not True or other.get("can_ship", True) is not True
                or _dispatch(other.get("ship_from")) != "China" or not _text(other.get("code"),80)
                or any(other.get(k) is False for k in _DUTY_FLAGS)):
            continue
        charge = _shipping({**shipment,"options":[other]}, key, dispatch)
        terms = _coverage(key, [("Alternative service",other)])
        if (charge.get("countryShipping") != rate["shipping"] or charge.get("shipsFrom") != "China"
                or terms.get("dutyConflict") or terms.get("dutyExcluded")):
            continue
        result.append({**rate,"alternativeCode":_text(other["code"],80)})
    return result


def _unavailable(sku,shipment,option_id):
    if type(sku.get("stock")) is int and sku["stock"]==0:
        return "out-of-stock"
    if sku.get("is_available") is False:
        return "not-orderable"
    if (isinstance(shipment,dict) and shipment.get("ship_to")=="US" and not _conditional(shipment)
            and str(shipment.get("sku_id",option_id))==option_id):
        if shipment.get("is_available") is False or shipment.get("can_ship") is False:
            return "no-us-shipping"
        routes=shipment.get("options")
        if (isinstance(routes,list) and routes and all(isinstance(r,dict) and
                r.get("ship_to","US")=="US" and not _conditional(r) and
                str(r.get("sku_id",option_id))==option_id and
                (r.get("is_available") is False or r.get("can_ship") is False) for r in routes)):
            return "no-us-shipping"


def parse_product(term, item_id, data, checked_at, *, variant_checks=None, unavailable=None):
    """Parse only the detail response to the requested ID, never a search result."""
    if not isinstance(data, dict) or not _text(term) or _conditional(data):
        return []
    term = _plug_text(term)
    requested, canonical = str(item_id), str(data.get("canonical_id"))
    if (not all(re.fullmatch(r"[1-9][0-9]{7,21}", v) for v in (requested, canonical))
            or str(data.get("id")) != canonical
            or (requested != canonical and not (requested.startswith("3256") and canonical.startswith("1005")))):
        return []
    if "link" in data:
        link = item_url(data["link"])
        if not link or link.rsplit("/", 1)[-1] not in {f"{requested}.html", f"{canonical}.html"}:
            return []
    stamp = boundary(checked_at)
    store, skus = data.get("store"), data.get("skus")
    title = _text(data.get("title"), 600)
    if (not stamp or len(str(checked_at)) <= 10 or stamp.year == 9999 or not title
            or RESTRICTED_PRICE.search(title) or not isinstance(store, dict) or not _text(store.get("name"))
            or not isinstance(skus, list) or not 1 <= len(skus) <= 5000):
        return []
    host = "us" if requested.startswith("3256") else "com"
    common = {"url": f"https://www.aliexpress.{host}/item/{requested}.html",
              "globalUrl": f"https://www.aliexpress.com/item/{canonical}.html",
              "title": title, "store": _text(store["name"]), "currency": "USD", "newShopper": False,
              "checkedAt": stamp.isoformat(), "expiresAt": (stamp + timedelta(hours=1)).isoformat(),
              "sourceMethod": "Omkar"}
    country = _country(store.get("country"))
    province = _country(store.get("province"))
    if country == "CN" and province in ("HK", "MO", "TW"):
        country = province
    if country:
        common["sellerCountry"] = country
    specs = data.get("specifications")
    if isinstance(specs, list):
        origins = {_country(f.get("value")) for f in specs if isinstance(f, dict)
                   and _text(f.get("name")).casefold() in ("origin", "country of origin")}
        if len(origins) == 1 and None not in origins:
            common["originCountry"] = origins.pop()

    properties = _properties(data.get("sku_properties"))
    spec_terms = _us_spec_terms(specs)
    counts = Counter(str(s.get("id")) for s in skus if isinstance(s, dict))
    rows = []
    for sku in skus:
        if not isinstance(sku, dict):
            continue
        key = str(sku.get("id"))
        if not re.fullmatch(r"[1-9][0-9]{10,20}", key) or counts[key] != 1:
            continue
        variant, dispatch = _variant(sku, properties)
        if not _selected_match(term,title,variant):
            continue
        reason=_unavailable(sku,data.get("shipping"),key)
        if reason:
            if unavailable is not None and not _conditional(sku):
                # A disabled variant can retain a visible item price, but
                # never supplies an order total, freight or a purchase cost.
                entry={**common,"sku":key,"variant":variant,"availabilityReason":reason,
                       "comparisonOnly":True,"available":False}
                if dispatch:
                    entry["shipsFrom"]=dispatch
                pricing=sku.get("pricing")
                if (isinstance(pricing,dict) and pricing.get("currency")=="USD"
                        and pricing.get("is_new_shopper_price") is False and not _conditional(pricing)
                        and (price:=_money(pricing.get("sale_price")))):
                    entry["price"]=price
                unavailable.append(entry)
            continue
        amount = _price(sku)
        if not amount and variant_checks is not None:
            amount = _new_shopper_price(sku)
        if not amount:
            continue
        row = {**common, **amount, "variant": variant, "sku": key}
        shipping = _shipping(data.get("shipping"), key, dispatch)
        route=shipping.pop("_selectedRoute", None)
        coverage = _shared_duty_records(data, sku, key, amount, route)
        if not amount.get("newShopper"):
            coverage.extend([("Selected SKU", sku), ("Selected SKU pricing", sku["pricing"])])
            if route and any(record is route for _, record in coverage):
                code = _text(route.get("code"), 80)
                if code and re.fullmatch(r"[A-Z][A-Z0-9_]+", code):
                    row["shippingCode"] = code
                coverage.extend(spec_terms)
        row.update(shipping)
        row.update(_coverage(key, coverage))
        seller_text=data.get("_sellerTerms") or {}
        if seller_text.get("publicCheck"):
            row["publicCheck"]=seller_text["publicCheck"]
        if seller_text.get("desktopCheck"):
            row["desktopCheck"]=seller_text["desktopCheck"]
        if route and not amount.get("newShopper"):
            if seller_text.get("rates") and seller_text.get("publicCheck")!="Duty mentioned without exact terms":
                if any(record is route for _,record in coverage):
                    rates=_quoted_routes(data,key,row,dispatch,seller_text["rates"])
                else:
                    rates=[r for r in seller_text["rates"] if r["sku"]==key and
                           r["service"].casefold()==row["shippingMethod"].casefold()]
                if rates:
                    row["_postedRates"]=rates
            # Never carry a listing-wide claim over to a different SKU,
            # service, buyer group or price. Conflicts have no winner.
            for proof in seller_text.get("terms",()):
                if (proof.get("sku")!=key or proof.get("price")!=amount["price"]
                        or proof.get("service",row["shippingMethod"])!=row["shippingMethod"]
                        or not proof.get("dutyBasis") or row.get("dutyConflict")):
                    continue
                paid=proof.get("dutyIncluded") is True
                if paid==(proof.get("dutyExcluded") is True):
                    continue
                if row.get("dutyExcluded" if paid else "dutyIncluded"):
                    row.pop("dutyIncluded",None)
                    row.pop("dutyExcluded",None)
                    row["dutyConflict"]=True
                    row["dutyBasis"]+=" / "+proof["dutyBasis"]
                else:
                    row["dutyIncluded" if paid else "dutyExcluded"]=True
                    row["dutyBasis"]=proof["dutyBasis"]
        if dispatch:
            row["shipsFrom"] = dispatch
        if row.get("comparisonOnly"):
            variant_checks.append(row)
        else:
            rows.append(row)
    return sorted(rows, key=lambda r: (r["price"], r["sku"]))
