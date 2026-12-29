"""Read the option that carries the model, rather than the listing's teaser price.

Each result stays a dated comparison. Never turn a per-listing shipping banner,
stock figure or first-order discount into a checkout quote or net profit.
"""
from datetime import date, timedelta
from html.parser import HTMLParser
import re
import time

from ali_options_discovery import ITEM, read_item, read_items, search_catalog
from sources import now


class Tables(HTMLParser):
    def __init__(self):
        super().__init__()
        self.name = ""
        self.label = ""
        self.section = ""
        self.text = None
        self.facts = {}
        self.options = []
        self.cells = []
        self.header = False
        self.invalid = False

    def handle_starttag(self, tag, attrs):
        if tag in ("h1", "h2", "td", "th"):
            self.text = []
        elif tag == "table":
            self.section = self.label
            self.header = False
        elif tag == "tr":
            self.cells = []

    def handle_data(self, data):
        if self.text is not None:
            self.text.append(data)

    def handle_endtag(self, tag):
        if tag in ("h1", "h2", "td", "th") and self.text is not None:
            value = " ".join("".join(self.text).split())
            self.text = None
            if tag == "h1":
                self.name = value
            elif tag == "h2":
                self.label = value
            else:
                self.cells.append(value)
        elif tag == "table":
            self.section = ""
        elif tag == "tr":
            if self.section == "Product facts" and len(self.cells) == 2:
                key, value = self.cells
                if self.facts.setdefault(key, value) != value:
                    self.invalid = True
            if self.section == "All options and prices":
                if self.cells == ["Option", "Price", "List price", "Stock", "Available"]:
                    self.header = True
                elif self.header and len(self.cells) == 5:
                    self.options.append(self.cells)


def _normalized_model(value):
    return re.sub("[^a-z0-9]", "", value.casefold())


def expand_series_title(title):
    """Only expand a shared model prefix in a title, never in a selected option."""
    return re.sub(r"(?<![\w-])([A-Za-z]{2,10}-?\d{2,8})([A-Za-z])\s*/\s*([A-Za-z])(?![\w/-])",
                  r"\1\2/\1\3",title)


_SELECTOR = re.compile(r"(?<![\d.])\b(?:\d+(?:\.\d+)?[\s-]*(?:tips?|w(?:atts?)?|[kmgt]b|mah|wh|ml|fl oz|oz|kg|mm|cm|l)"
                       r"|(?:US|EU|UK|AU|CN)[- ]plug)\b", re.I)
_SIZE = re.compile(r"(?<![\w'’-])(?:size\s+)?(?:xxs|xs|xl|xxl|xxxl|[2-6]xl|[sml])(?![\w-])", re.I)
_PLUG_CONFLICT = re.compile(r"\b(?:no|not|except|without)\s+(?:(?:us|eu|uk|au|cn)[ -]+)?plugs?\b|"
                            r"\b(?:us|eu|uk|au|cn)\b(?:[ -]plug)?\s*(?:[/,+|&-]|\bor\b|\band\b|\s)\s*"
                            r"(?:us|eu|uk|au|cn)\b",re.I)
_PLUG_FIELD = re.compile(r"(?:(?:power|adapter|charger|ac) )?plug(?: type| standard| style| option| region)?")
_US_PLUG_VALUE = re.compile(r"usa?(?:[ -]standard)?(?:[ -]plug)?",re.I)
_PART = re.compile(r"\b(?:replacement|spare|only|compatible|standalone|barebones|parts? only)\b", re.I)
_ACCESSORY = re.compile(
    r"\b(?:key[ -]?cap pullers?|switch (?:testers?|pullers?|openers?)|wrist rests?|"
    r"screen protectors?|cleaning brushes?|replacement (?:parts?|tips?|filters?)|"
    r"only (?:tool[ -]?boxes?|tool[ -]?box|cases?|bags?|adapters?|chargers?|cables?|tips?)|tool[ -]?box only|"
    r"(?:key[ -]?caps?|(?:storage |carrying )?cases?|(?:organizer )?bags?|lids?|"
    r"chargers?|(?:charging )?cables?|covers?|spare parts?|adapters?) only)\b",re.I)
_SUFFIX = re.compile(r"^([a-z]{1,10}-?\d{2,10}[a-z]?)-[a-z0-9-]+$",re.I)
_CHOICE = re.compile(r"\b(?:kit|set|bundle|option|type|model|style)\s*[-:]?\s*([a-z0-9])\b",re.I)


def _clean(value):
    # Removing a selector in "XY-22A-6 tips-100W / US plug" must not
    # leave a hyphen belonging to that selector in the model code.
    return " ".join(re.sub(r"(?<!\w)[-/]+|[-/]+(?!\w)"," ",value).split()).strip(" ,")


def option_search_term(term):
    """A shorter directory lead. This is never a substitute for the requested variant."""
    from product_prices import MODEL_CODE, PACK, _COLOR, _SIZE_NUMBER, numeric_pack_label
    name=_SIZE_NUMBER.sub(" ",_SELECTOR.sub(" ",PACK.sub(" ",numeric_pack_label(term))))
    name=_clean(_COLOR.sub(" ",_SIZE.sub(" ",name))) or term
    code=MODEL_CODE.search(name)
    if code and (match:=_SUFFIX.fullmatch(code[0])):
        name=name[:code.start()]+match[1]+name[code.end():]
    return name


def _values(selector, label):
    return {v.casefold().replace("grey","gray").removeprefix("size ").strip() for v in selector.findall(label)}


def conflicting_options(left, right):
    """Two names for one attribute may add information, never contradict it."""
    from product_prices import PACK, _COLOR, pack_size, numeric_pack_label
    left,right=numeric_pack_label(left),numeric_pack_label(right)
    for selector in (_COLOR, _SIZE, _SELECTOR):
        a,b = _values(selector,left),_values(selector,right)
        if a and b and {re.sub(r"[ -]","",v) for v in a}!={re.sub(r"[ -]","",v) for v in b}:
            return True
    return bool(PACK.search(left) and PACK.search(right) and pack_size(left)!=pack_size(right))


def _selected_title(title, related, target, stem):
    """Narrow an explicit choice list only to a model actually printed in it."""
    from product_prices import MODEL_CODE
    model=r"(?<![\w-])(?:"+"|".join(map(re.escape,sorted(related)))+r")(?![\w-])"
    def keep_family(match):
        choices={_normalized_model(m):m for m in MODEL_CODE.findall(match[0])}
        return choices.get(target,choices.get(stem,match[0]))
    return re.sub(model+r"(?:\s*(?:/|\bor\b)\s*"+model+r")+",
                  keep_family,title,flags=re.I)


def option_match(query, title, variant):
    """Match model tokens only on one selected row or on the original product title."""
    from product_prices import (MODEL_CODE, PACK, _COLOR, _COLOR_SUBJECT, _SIZE_NUMBER,
                                _specifications_match, count_basis, matches, pack_size, product_tokens, numeric_pack_label)
    query,title,variant=map(numeric_pack_label,(query,title,variant))
    # A "Color" option can actually be a separately sold accessory on a
    # full-product listing. Check it before the shared title can satisfy a
    # generic query. Keep explicit accessory searches subject to normal matching.
    for accessory in _ACCESSORY.findall(variant):
        if not (product_tokens(accessory) - {"only"}) <= product_tokens(query):
            return False
    if _PLUG_CONFLICT.search(variant):
        return False
    # "Green" on its own can be a package color. It cannot turn a
    # different product (such as black tea) into the requested subject.
    for phrase in _values(_COLOR_SUBJECT,query):
        if not any(phrase in _values(_COLOR_SUBJECT,text) for text in (title,variant)):
            return False
    # Some "Color" options are the accessory on its own. Keep a complete
    # item that includes an accessory (e.g. a mug with lid) eligible.
    for part in re.split(r"\s*[/|,]\s*",variant):
        label = _clean(_COLOR.sub(" ",_SELECTOR.sub(" ",PACK.sub(" ",part))))
        if re.fullmatch(r"(?:(?:usb|charging|replacement|carrying|storage|protective) )?"
                        r"(?:cables?|chargers?|lids?|filters?|covers?|cases?|adapters?|key[ -]?caps?)",label,re.I):
            if not product_tokens(label.split()[-1]) <= product_tokens(query):
                return False
    # A shared listing title can advertise the highest wattage or largest
    # bundle. Require variant-specific constraints on the option itself.
    def constraints(m):
        return re.sub(r"[\s-]", "",m.casefold()).rstrip("s").replace("watt","w")
    selected = {constraints(m) for m in _SELECTOR.findall(variant)}
    requested_selectors={constraints(m) for m in _SELECTOR.findall(query)}
    if not requested_selectors<=selected or not _specifications_match(" ".join(_SELECTOR.findall(query)),variant):
        return False
    # These tables cover US-bound orders. A non-US plug must be explicitly
    # requested. A row naming multiple plug choices is not one selection.
    plugs = {p for p in selected if p.endswith("plug")}
    if len(plugs)>1 or plugs - requested_selectors - {"usplug"}:
        return False
    query = _clean(_SELECTOR.sub(" ",query))
    if _SIZE_NUMBER.search(query):
        sizes=" ".join(m[0] for m in _SIZE_NUMBER.finditer(query))
        # A bare “9” cannot be assumed to use the US or UK scale printed
        # on a shared title. Also reject ranges such as “US 8 / 9”.
        selection=variant if re.search(r"\d",variant) else title
        if not _specifications_match(sizes,selection):
            return False
        query=_clean(_SIZE_NUMBER.sub(" ",query))
    # A shared listing title can contain several colors, sizes or counts.
    # Where a row specifies one, only that particular value can qualify.
    for selector in (_COLOR,_SIZE):
        requested=_values(selector,query)
        if requested:
            chosen=_values(selector,variant)
            if (chosen or _values(selector,title)) != requested:
                return False
            query=_clean(selector.sub(" ",query))
    if PACK.search(query) and PACK.search(variant):
        count=pack_size(query,query=query)
        if (not count or count!=pack_size(variant,query=query)
                or count_basis(query,count)!=count_basis(variant,count)):
            return False
        query=_clean(PACK.sub(" ",query))
    elif MODEL_CODE.search(query) and not PACK.search(query):
        # A model query defaults to one device. Do not rank multipacks or a
        # row offering several pack sizes against a single selected device.
        pack_label = variant if PACK.search(variant) else title
        if PACK.search(pack_label) and pack_size(pack_label,query=query) != 1:
            return False
    if not query:
        return False
    codes = MODEL_CODE.findall(query)
    if len(codes) > 1:
        return False
    if not codes:
        return matches(query, title + " " + variant)
    code = codes[0]
    clean_variant=_clean(_SELECTOR.sub(" ",variant))
    if suffix:=_SUFFIX.fullmatch(code):
        # Preserve exact bundle codes. A cheaper sibling, or an option with
        # an additional unrequested suffix, cannot answer the selected SKU.
        # Some sellers omit the family hyphen (XY22A-B vs XY-22A-B).
        # Retain both the model letter and the full selected bundle suffix.
        label=re.sub(r"^([a-z]+)-?(\d)",r"\1-\2",code,flags=re.I)
        label=re.escape(label).replace(r"\-",r"[- ]?")
        requested_code=re.compile(r"(?<![\w-])"+label+r"(?![\w-])",re.I)
        in_title=requested_code.search(title)
        in_option=requested_code.search(clean_variant)
        remaining=_clean(requested_code.sub(" ", clean_variant))
        if in_option and MODEL_CODE.search(remaining):
            return False
        if (not in_option and (not in_title or MODEL_CODE.search(clean_variant))
                or any(not value.endswith("plug") for value in selected-requested_selectors)):
            return False
        # A title shared by several bundles cannot disambiguate a color or
        # abbreviated option. A selected model can resolve a seller's explicit
        # "XY-22A-B / XY-22A-C" title without dropping other product words.
        stem=re.sub(r"[a-z]$", "", _normalized_model(suffix[1]))
        related={m for m in MODEL_CODE.findall(title)
                 if re.match(re.escape(stem)+r"(?!\d)", _normalized_model(m))}
        if not in_option and any(_normalized_model(m)!=_normalized_model(code) for m in related):
            return False
        choices=_CHOICE.findall(remaining)
        if re.fullmatch(r"[a-z0-9]",remaining,re.I):
            choices.append(remaining)
        if any(choice.casefold()!=code.rsplit("-",1)[1].casefold() for choice in choices):
            return False
        if in_option and len(related)>1:
            target=_normalized_model(code if in_title else suffix[1])
            title=_selected_title(title,related,target,stem)
        if not in_title:
            query=query.replace(code,suffix[1],1)
            code=suffix[1]
    token = _normalized_model(code)
    exact = re.compile(r"(?<![a-z0-9])" + r"[- ]?".join(map(re.escape, token)) + r"(?![a-z0-9])", re.I)
    family = re.sub(r"(?<=\d)[a-z]$", "", token)
    if not suffix:
        # An unsuffixed model is also a selection. The title alone cannot
        # override another model in the row, even on a different product line.
        selected_codes=MODEL_CODE.findall(clean_variant)
        # A general request for a kit intentionally admits its individual
        # bundle choices. Do not admit a mixed list in one priced row.
        wants_kit=re.search(r"\b(?:kit|set|bundle)\b",query,re.I)
        if len({_normalized_model(m) for m in selected_codes})>1:
            return False
        if any(_normalized_model(m)!=token and not
               (wants_kit and (bundle:=_SUFFIX.fullmatch(m)) and _normalized_model(bundle[1])==token)
               for m in selected_codes):
            return False
        related={m for m in MODEL_CODE.findall(title)
                 if re.match(re.escape(family)+r"(?!\d)",_normalized_model(m))}
        if len(related)>1:
            if not exact.search(clean_variant):
                return False
            title=_selected_title(title,related,token,family)
    family_codes = [s for s in MODEL_CODE.findall(title) if _normalized_model(s) in (family,token)]
    if not family_codes:
        return False
    if not exact.search(variant):
        if not exact.search(title) or any(_normalized_model(s).startswith(family) for s in MODEL_CODE.findall(variant)):
            return False
    if (_PART.search(variant) or re.search(r"\bfor\s+"+re.escape(code)+r"\b",variant,re.I)):
        return False
    # Re-check the actual device, including brand, requested pack and model.
    # A bundle with unspecified contents is shown only as an option to inspect.
    name = title.replace(family_codes[0],code,1)
    kit = re.search(r"\s+(?:kit|bundle|set)$",query,re.I)
    if kit and not re.search(r"\b(?:kit|bundle|set)\b",name,re.I):
        if not exact.search(variant) or _normalized_model(re.sub(r"\b(?:US|EU|UK|AU)[- ]plug\b","",variant,flags=re.I))==token:
            return False
        query = query[:kit.start()]
    return matches(query,name,{"selectedOption":variant}) and not ({"case","replacement","tip","accessory","cover","cable"}
                                        & (product_tokens(title) - product_tokens(query)))


def _usd(label):
    if re.fullmatch(r"\$(?:\d{1,7}|\d{1,3}(?:,\d{3}){1,2})\.\d{2}", label):
        amount=float(label[1:].replace(",",""))
        if 0<amount<1e9:
            return amount
    return None


def parse_options(term, url, html, checked):
    link = ITEM.fullmatch(url)
    if not link or not html or len(html)>450_000:
        return []
    page = Tables()
    page.feed(html)
    page.close()
    facts = page.facts
    if (page.invalid or facts.get("Product ID") != link[3] or not 2<=len(page.name)<=360
            or not 2<=len(facts.get("Seller",""))<=100):
        return []
    try:
        day, month, year = facts["Data collected"].split()
        recorded = date(int(year),"Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split().index(month)+1,int(day))
        age = date.fromisoformat(checked[:10])-recorded
        if not timedelta() <= age <= timedelta(days=90):
            return []
    except (KeyError, ValueError, OverflowError):
        return []
    prices = {}
    for option, price, list_price, stock, available in page.options:
        if not 3<=len(option)<=280:
            continue
        parts = [field.partition(": ") for field in option.split(" / ")]
        fields = {k.casefold():v for k,sep,v in parts if k and sep and v}
        if len(fields)!=len(parts) or len(fields)>15:
            continue
        key=tuple(sorted((k,v.casefold()) for k,v in fields.items()))
        amount=_usd(price)
        if (available!="Yes" or not amount
                or not re.fullmatch(r"[1-9]\d{0,8}|[1-9]\d{0,2}(?:,\d{3}){1,2}",stock)):
            continue
        # The optional crossed-out amount is a dated list price and cannot
        # determine the regular price after a new-shopper offer ends.
        reference=_usd(list_price)
        if reference and reference<amount:
            reference=None
        origin = fields.pop("ships from", facts.get("Ships from",""))
        if origin.casefold() not in {"china","china mainland","mainland china","cn"}:
            continue
        # A region alone identifies a plug only in its own explicit selector.
        # Preserve the seller's original labels in the evidence below.
        plugs = [k for k in fields if "plug" in k]
        if plugs:
            if (len(plugs)!=1 or not _PLUG_FIELD.fullmatch(plugs[0])
                    or not _US_PLUG_VALUE.fullmatch(fields[plugs[0]])):
                continue
            fields[plugs[0]] = "US plug"
        variant = " ".join(fields.values())
        if not option_match(term,page.name,variant):
            continue
        row={"variant":option,"price":amount,"optionValues":{k:v for k,_,v in parts}}
        if reference is not None:
            row["listPrice"]=reference
        if prices.setdefault(key,row) != row:
            prices[key]=None
    eligibility=facts.get("New-shopper deal","").casefold()
    welcome=bool(re.match(r"yes\b",eligibility))
    basis="new-shopper" if welcome else "published" if re.match(r"no\b",eligibility) else "unspecified"
    return [{**row,"url":f"https://www.aliexpress.us/item/{link[3]}.html","title":page.name,
             "listingId":link[3],"store":facts["Seller"],"currency":"USD",
             "priceBasis":basis,
             "sourceMethod":"Melovo","referenceUrl":url,"priceDate":recorded.isoformat(),
             "checkedAt":checked,"newShopper":welcome,
             "shippingScope":"listing","shippingBanner":facts.get("Shipping cost","")[:48],
             "shippingMethod":facts.get("Shipping method","")[:90],
             "sellerCountry":facts.get("Seller country","")[:70],"shipsFrom":"China","comparisonOnly":True}
            for row in prices.values() if row]


def lookup(term, deadline, refresh=False, *, preferred=(), only_preferred=False):
    until = min(deadline, time.monotonic()+8.0)
    rows = []
    urls=search_catalog(term,until,refresh,preferred=preferred,limit=8)
    hint=option_search_term(term)
    if only_preferred:
        urls=[url for url in urls if ITEM.fullmatch(url) and ITEM.fullmatch(url)[3] in preferred]
    elif (not urls or preferred) and hint and hint!=term and time.monotonic()+.5<until:
        # An anchored listing can be the sole hit on a long model suffix.
        # Give unrelated shops with a shorter family title a chance to match.
        more=search_catalog(hint,until,refresh)
        urls=list(dict.fromkeys([*urls,*more]))[:8]
    if not urls or time.monotonic()>=until:
        return []
    pages = ({urls[0]: read_item(urls[0],until,refresh)} if len(urls)==1
             else read_items(urls,until,refresh))
    for url,body in pages.items():
        rows.extend(parse_options(term,url,body,now()))
    # Keep each listing's least expensive matching option before filling the
    # remaining space with other colors and sizes. Otherwise a single teaser
    # listing can hide all the alternatives, even from the same store.
    rows.sort(key=lambda r:(r["price"],r["url"],r["variant"]))
    first={}
    for i,row in enumerate(rows):
        first.setdefault(row["listingId"],i)
    chosen=set(first.values())
    for i in range(min(10,len(rows))):
        if len(chosen)>=10:
            break
        chosen.add(i)
    return [rows[i] for i in sorted(chosen)]
