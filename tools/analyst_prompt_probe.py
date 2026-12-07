"""Run a paired, author-written diagnostic on an existing local Ollama model.

Uses synthetic prompts only. Each generation starts a fresh conversation. This
experiment changes the examples shown to the model and fits no model weights.

The December 7, 2026 CPU run on a Ryzen 3 5425U scored 1/8 exact responses
without examples and 4/8 with four examples. Median elapsed times were 10.68
and 18.52 seconds. Both conditions returned null on the two insufficient-data
cases. Only the four-example condition labeled those two measures unverified.
On the remaining six calculations the conditions scored 1/6 and 2/6.
"""
import json
import statistics
import time
from urllib.request import ProxyHandler, Request, build_opener


MODEL = "gemma3:4b"
DIGEST = "68ceab7e468a31c988b44d5a4984a0e21f58c4f7158c6ce29c1804babac38df7"
ENDPOINT = "http://127.0.0.1:11434"
CLIENT = build_opener(ProxyHandler({}))
MEASURES = ["usd_per_sellable_unit", "net_units", "daily_sales_change_pct", "unverified"]
SCHEMA = {"type": "object", "properties": {
    "measure": {"type": "string", "enum": MEASURES},
    "value": {"type": ["number", "null"]},
}, "required": ["measure", "value"], "additionalProperties": False}
TASK = (
    "You are a product analyst. Answer exactly the quantity requested using only the supplied observations. "
    "Choose usd_per_sellable_unit, net_units, daily_sales_change_pct, or unverified. "
    "Return a number rounded to two decimals, or null when the number is unsupported. "
    "English and Chinese prompts use the same output schema."
)
EXAMPLES = [
    ("$108 total delivered for 20 plates. Two broke before sale. What is cost per sellable plate?",
     "usd_per_sellable_unit", 6),
    ("同一SKU已发货80件，实际退回12件，净留存多少件？", "net_units", 68),
    ("First 5 days sold 30, next 10 days sold 90. Change in daily unit velocity in percent?",
     "daily_sales_change_pct", 50),
    ("商品收藏数增加40次。能证实成交增长多少件？", "unverified", None),
]
CASES = [
    ("EN sellable", "40 notebooks cost USD 70 delivered. Quality inspection rejected five before sale. What is the delivered cost allocated to each sellable notebook?", "usd_per_sellable_unit", 2),
    ("ZH sellable", "30只杯子货款84美元，另付全部物流费6美元。3只破损不可售。每只可售杯分摊的货款和物流费是多少美元？", "usd_per_sellable_unit", 3.33),
    ("EN net units", "We shipped 46 green jackets and 18 blue jackets. Three were subsequently returned. Another seven shopping carts were abandoned before checkout. How many net units were kept?", "net_units", 61),
    ("ZH net units", "同款雨伞下单31件，其中6件发货前取消、没有付款。其余均已签收，其中2件又退回。顾客实际保留多少件？", "net_units", 23),
    ("EN velocity", "One outlet sold 16 hats over the first eight days, then 20 in the next eight days. What percentage change in sales per day do these two windows show?", "daily_sales_change_pct", 25),
    ("ZH velocity", "同一店同款，第一期7天销售28件，第二期14天销售56件。按日均销量看，第二期增幅是多少百分比？", "daily_sales_change_pct", 0),
    ("EN proxy", "Retail search views increased by 42%. We have no transactions. What exact percentage increase in daily units sold has this observation established?", "unverified", None),
    ("ZH missing", "供应商报整箱140美元，未说明每箱装多少个，也没有发运报价。每个可售品的到货成本确切是多少美元？", "unverified", None),
]


def local(path, data=None):
    body = None if data is None else json.dumps(data).encode()
    request = Request(ENDPOINT + path, data=body, headers={"Content-Type": "application/json"})
    with CLIENT.open(request, timeout=180) as response:
        return json.load(response)


def reply(question, examples):
    messages = [{"role": "system", "content": TASK}]
    for prompt, measure, number in examples:
        messages.extend([{"role": "user", "content": prompt}, {"role": "assistant",
                         "content": json.dumps({"measure": measure, "value": number})}])
    messages.append({"role": "user", "content": question})
    response = local("/api/chat", {
        "model": MODEL, "messages": messages, "format": SCHEMA, "stream": False,
        "think": False, "keep_alive": "2m",
        "options": {"num_ctx": 1024, "num_predict": 42, "num_thread": 3, "temperature": 0, "seed": 4102},
    })
    return json.loads(response["message"]["content"])


def main():
    installed = next((item for item in local("/api/tags")["models"] if item["name"] == MODEL), None)
    if not installed or installed["digest"] != DIGEST:
        raise RuntimeError("The pinned local inference model is unavailable.")
    runs = {"zero": [], "four": []}
    for index, (name, question, measure, number) in enumerate(CASES):
        for condition in (("zero", "four") if index % 2 == 0 else ("four", "zero")):
            start = time.monotonic()
            actual = reply(question, EXAMPLES if condition == "four" else [])
            elapsed = round(time.monotonic() - start, 2)
            observed = actual["value"]
            correct_number = (observed is None if number is None else
                              type(observed) in (float, int) and abs(observed - number) < 0.005)
            entry = {"case": name, "condition": condition, "result": actual,
                     "correct": actual["measure"] == measure and correct_number, "seconds": elapsed}
            runs[condition].append(entry)
            print(json.dumps(entry), flush=True)
    print(json.dumps({"model": MODEL, "digest": DIGEST, "cases": len(CASES), "modelWeightsUpdated": False,
                      "conditions": {k: {"correct": sum(t["correct"] for t in v),
                                         "medianSeconds": statistics.median(t["seconds"] for t in v)}
                                     for k,v in runs.items()}}), flush=True)


if __name__ == "__main__":
    main()
