"""Scope checks for self-contained scenarios. Never infer sales from order size."""
import re
from decimal import Decimal


COUNT = r"(?<![\d.,−-])(?:\d{1,3}(?:,\d{3})+|\d{1,9})(?!\d|[.,]\d)"
UNIT = r"(?:units?|pieces?|items?|pcs?)\b|[件个只台套]"
ORDERED = re.compile(
    rf"(?:\b(?:buy|bought|ordered|order|purchase[ds]?|ordering|buying|order quantity|batch of|order of)\s*"
    rf"(?:(?:is|of|to)\s*|[:=]\s*)?|(?:购入|买入|买了|采购|订购|进货|订了|进了|订货量为?)\s*)"
    rf"({COUNT})\s*(?:{UNIT})|({COUNT})\s*(?:{UNIT})\s*(?:(?:i |we )?(?:ordered|purchased|bought)\b|购入)", re.I)
SOLD = re.compile(
    rf"(?:\b(?:sell|sold|selling|sales volume|units sold)\s+(?:(?:only|just|exactly)\s+)?|"
    rf"(?:售出|卖出|卖了|销量为?)\s*)({COUNT})(?=\s*(?:{UNIT}|of\b|out of\b|[.,?!，。？]|$))"
    rf"|({COUNT})\s*(?:{UNIT})\s*(?:(?:are |were )?sold\b|售出)", re.I)
PARTIAL = re.compile(
    rf"\b(?:sell|sold|selling)\s+(?:(?:only|just)\s+)?({COUNT})\s+(?:out )?of\s+(?:the )?({COUNT})\s*(?:{UNIT})", re.I)
QUANTITY = re.compile(rf"{COUNT}\s*(?:{UNIT})", re.I)
AMBIGUOUS_UNIT = re.compile(
    r"\b(?:per|a|each|/)\s*(?:bag|carton|box|pack|case|pallet|batch|dozen|order|bundle|pair)\b"
    r"|/\s*(?:box|bag|pack|carton|case|order|dozen)\b|\d+\s*[- ](?:pack|count|piece)\b"
    r"|\b(?:per|for)\s+(?:a\s+)?(?:pack|box|pair|bundle|case|dozen|set) of\b"
    r"|\b(?:per|for)\s+\d[\d,]*\s+(?:items?|units?|pieces?|pcs?|sets?)\b"
    r"|每(?:箱|盒|单|包|袋|打)|整箱|[0-9]+\s*[件个]装", re.I)
CEILING = re.compile(
    r"\b(?:max(?:imum)?|highest|most)\b.{0,36}\b(?:cost|pay|spend|purchase price|buy price|landed price)\b"
    r"|\b(?:cost ceiling|cost cap|how much can (?:i|we) (?:pay|spend))\b|成本上限|最高(?:进价|成本|采购价)|最多(?:能|可以)?(?:支付|付|花)", re.I)
FEES_EXCLUDED = re.compile(
    r"\b(?:ignore|exclude|remove|without|leave out|no)\s+(?:any |all |the )?"
    r"(?:(?:channel|selling|platform|marketplace|sales)\s+)?(?:fees?|commissions?)\b"
    r"|(?:不计|忽略|不收|去掉|没有)(?:平台费|销售费|佣金|手续费)", re.I)


def sold_answer(q, prior):
    """Only the explicit question about sales can give a bare number a unit."""
    if prior.get("awaiting") != "sold" or "ordered" not in prior.get("counts", {}):
        return None
    text = q.strip(" .!?。？！")
    if re.fullmatch(r"(?:(?:i|we) (?:sold|sell) )?all(?: of them)?|全部(?:卖出|售出)?|都卖了", text, re.I):
        return prior["counts"]["ordered"]
    match = re.fullmatch(
        rf"(?:(?:(?:i|we) (?:expect to |will )?)?(?:sold|sell) |(?:卖了|卖出|售出)\s*)?"
        rf"({COUNT})\s*(?:{UNIT})?(?: sold)?", text, re.I)
    return int(match[1].replace(",", "")) if match else None


def unassigned_number(text, prior):
    """After removing money and rates, allow only recognized quantity expressions."""
    if sold_answer(text, prior) is not None:
        return False
    for pattern in (PARTIAL, ORDERED, SOLD):
        text = pattern.sub(" ", text)
    return bool(re.search(r"\d", text))


def order_counts(q, prior):
    """Return None on conflicting or ambiguous counts, {} for unit-only arithmetic."""
    if AMBIGUOUS_UNIT.search(q):
        return None
    # A collective amount such as "sell 12 units for $30" is not a unit price.
    if re.search(rf"{COUNT}\s*(?:{UNIT})\s+(?:for|cost|total)\s*(?:[$£€]|USD|CNY|\d)", q, re.I):
        return None
    observed = {"ordered": set(), "sold": set()}
    covered = []
    if (answer := sold_answer(q, prior)) is not None:
        observed["sold"].add(answer)
        covered.append((0, len(q)))
    for key, pattern in (("ordered", ORDERED), ("sold", SOLD)):
        for m in pattern.finditer(q):
            observed[key].add(int((m[1] or m[2]).replace(",", "")))
            covered.append(m.span())
    for m in PARTIAL.finditer(q):
        for key, count in zip(("sold", "ordered"), m.groups()):
            observed[key].add(int(count.replace(",", "")))
        covered.append(m.span())
    if any(len(values) > 1 for values in observed.values()):
        return None
    if any(not any(start <= m.start() < end for start, end in covered) for m in QUANTITY.finditer(q)):
        return None
    if re.search(r"\b(?:sell|sold|buy|ordered)\s+(?:only\s+)?(?:zero|half|a third|a quarter|some|\d+\s*%)|卖出一半", q, re.I):
        return None
    counts = {key: next(iter(values)) for key, values in observed.items() if values}
    if prior.get("counts"):
        counts = {**prior["counts"], **counts}
    if re.search(r"\b(?:sell|sold|selling) (?:them )?all\b|全部售出|全部卖出", q, re.I) and "ordered" in counts:
        if observed["sold"] and counts["sold"] != counts["ordered"]:
            return None
        counts["sold"] = counts["ordered"]
    if counts.get("ordered") == 0 or counts.get("sold", 0) > counts.get("ordered", 10**9):
        return None
    return counts


def order_summary(counts, price, cost, selling_charges, fmt, add, zh):
    """Show both realized contribution and cash tied up in unsold inventory."""
    bought, sold = counts.get("ordered"), counts.get("sold")
    if bought is not None:
        add("整批进货成本" if zh else "Inventory cost for the order", fmt(cost*bought),
            f"{bought:,} × {fmt(cost)}", "order")
    if sold is None:
        return ("还没有提供预计销量。预计能卖出多少件？" if zh else
                "How many units do you expect to sell? The purchase quantity alone gives no sales forecast.")
    revenue = sold * price
    contribution = sold * (price - selling_charges - cost)
    add("销售收入" if zh else "Revenue from units sold", fmt(revenue), f"{sold:,} × {fmt(price)}", "order")
    add("已售部分的贡献" if zh else "Contribution on units sold", fmt(contribution),
        f"{sold:,} × {fmt(price - selling_charges - cost)}", "order")
    if bought is None:
        return (f"卖出 {sold:,} 件的贡献为 {fmt(contribution)}。" if zh else
                f"Selling {sold:,} units contributes {fmt(contribution)} before other expenses.")
    unsold = bought - sold
    tied_up = unsold * cost
    balance = contribution - tied_up
    add("未售库存成本" if zh else "Cost tied up in unsold inventory", fmt(tied_up),
        f"({bought:,} − {sold:,}) × {fmt(cost)}", "order")
    add("扣除整批成本后的现金余额" if zh else "Cash balance after funding the full order", fmt(balance),
        f"{fmt(contribution)} − {fmt(tied_up)}", "order")
    return (f"卖出 {sold:,} 件的贡献为 {fmt(contribution)}，剩余 {unsold:,} 件库存占用 {fmt(tied_up)}。"
            f"按整批货款已付且销售款已收计算，现金余额为 {fmt(balance)}。" if zh else
            f"Selling {sold:,} units contributes {fmt(contribution)}. The remaining {unsold:,} units tie up {fmt(tied_up)}. "
            f"After paying for the batch and collecting sales proceeds, the cash balance is {fmt(balance)}.")


def conversion(q, zh, stamp, percent):
    if not re.search(r"\bconversion(?: rate)?\b|转化率", q, re.I):
        return None
    traffic = re.findall(rf"({COUNT})\s*(?:unique\s+)?(visitors?|sessions?|visits?|(?:名|个|次)?(?:访客|访问|会话))", q, re.I)
    outcomes = re.findall(rf"({COUNT})\s*(?:unique\s+)?((?:paid |completed )?orders?|buyers?|purchasers?|"
                          r"(?:个|笔|名|位)?(?:付款订单|订单|买家|付款人数|付款买家)|单)", q, re.I)
    if not (traffic or outcomes):
        return None
    if (len(traffic) != 1 or len(outcomes) != 1 or len(re.findall(COUNT, q)) != 2 or
            re.search(r"\b(?:different|unrelated|refunds?|cancelled|canceled|separate|another|previous|last month|this month)\b"
                      r"|%|不同|上月|本月|取消|退款", q, re.I)):
        return ("请提供同一渠道和时段的访问量及对应的付款订单或买家人数。" if zh else
                "Give one matched traffic count and its paid orders or unique buyers for the same channel and dates."), []
    denominator, numerator = (Decimal(group[0][0].replace(",", "")) for group in (traffic, outcomes))
    buyers = bool(re.search(r"buyer|purchaser|买家|人数", outcomes[0][1], re.I))
    if not denominator or (buyers and numerator > denominator):
        return ("请核对访客数和买家数。分母必须大于零，买家数不能超过对应访客数。" if zh else
                "Check the counts. Traffic must be positive and matched unique buyers cannot exceed visitors."), []
    result = percent(numerator / denominator * 100)
    basis = ("买家" if buyers else "订单") if zh else ("buyers" if buyers else "orders")
    traffic_label = traffic[0][1].lower().lstrip("名个次")
    formula = f"{numerator:,} ÷ {denominator:,} × 100"
    limit = ("" if buyers else ("同一买家可能下多单。" if zh else " One buyer can place multiple orders."))
    answer = (f"按同一渠道和时段的统计，{basis}与{traffic_label}之比为 {result}。{formula} = {result}。{limit}" if zh else
              f"Your {basis} divided by {traffic_label} give a rate of {result}, assuming the same channel and period. "
              f"{formula} = {result}.{limit}")
    return answer, [{"label": f"{basis} / {traffic_label}", "value": result, "unit": "%", "status": "calculated",
                     "conditions": formula, "checkedAt": stamp, "source": q}]
