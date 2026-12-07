# Order economics

Open **Edit costs** in a product report, or **Cost calculator** in Chat tools. The calculator, report and chat data table use the same browser calculation for modeled landed cash and contribution. The server keeps the source observations and the original research calculations. Saved scenarios retain their input evidence.

## Read a scenario

| Measure | Calculation and scope |
| --- | --- |
| Purchase cost | Purchased units × supplier price × analysis-currency exchange rate. The order subtotal is rounded to the currency's minor unit. The underlying unit quote can have more decimal places. |
| Known goods and shipment charges | Adds the available purchase, acquisition, freight, insurance and fixed entry amounts. The evidence panel lists each included amount. A blank charge can still change the landed total. |
| Upfront cash | Goods, additional acquisition costs, freight, insurance and payable import charges. Select each charge already included in the supplier price. |
| Economic landed cost | Upfront cash less documented recoverable import tax. A combined entry total requires a separately documented recovery amount. |
| Revenue, gross profit and contribution | Expected units sold × unit revenue. Gross profit deducts economic landed cost allocated to those units. Contribution also deducts applicable per-sale selling expenses. Buyer shipping collected enters unit revenue. Remitted sales tax only enters the fee basis when the schedule requires it. |
| Inventory and cash | Remaining inventory is sellable units less expected units sold. Net sale proceeds deduct variable selling costs. Return on invested cash divides order contribution by upfront cash. |
| Period net profit | Contribution less the entered period overhead and income tax. Enter the period's expenses and tax explicitly for this figure. |
| Break-even and affordability | Break-even sales quantity rounds up fixed period expenses divided by positive contribution per unit. Budget calculations preserve the reserve. Maximum supplier unit price is in the supplier currency. The supplier and freight ceilings hold the active order terms and stated target margin fixed. |

Under **Acquisition and selling expense details**, the itemized acquisition fields cover sample costs, packaging and labeling, and inspection for the order. Record their legal customs valuation separately if applicable. Itemized per-sale expenses replace the single fixed selling cost. They cover fulfillment, storage allocation, advertising, packaging, delivery, expected refunds and payment costs outside the marketplace schedule. Each enabled item needs an amount, including explicit zeroes where applicable. Include subscriptions and other fixed period charges under **Sales, inventory and overhead**.

A selected supplier quote is checked against its pack increments, MOQ, price tier, currency and validity. A selected shipment quote is bound to the recorded order size, origin, route, service, carton description, coverage, cost and dates. The purchase, freight and customs fields are checked again in each scenario. **View evidence** shows the operands and current source details.

## Enter a customs or marketplace schedule

Expand **Dated customs and marketplace schedules**. Fill in the matching order fields and paste the schedule JSON. Use an exact official rule locator or a seller statement reference with its version and observation date. The examples below are synthetic and can be reproduced locally for testing.

```json
{
  "source": "Synthetic tariff fixture, row 2",
  "country": "US", "currency": "USD", "origin": "China",
  "classification": "Example line", "start": "2020-05-01",
  "end": "2029-12-31", "checked": "2020-06-01",
  "percent": 5, "perUnit": 0.5, "unit": "purchased item",
  "fixed": 1, "minimum": 10, "maximum": 20
}
```

This rule adds 5% of customs value, USD 0.50 per item and USD 1 per shipment, then applies the USD 10 floor and USD 20 cap. For a weight or volume tariff, enter the rule's exact unit and its documented quantity per purchased item. Set country to `CN` for the China destination. Match the manufacture origin, national classification, analysis currency and intended entry date. The schedule supplies base duty. Additional tariffs, other taxes and entry fees retain their own fields.

```json
{
  "source": "Synthetic seller statement, section 4",
  "country": "US", "currency": "USD", "marketplace": "Example marketplace",
  "category": "Household", "plan": "Individual", "fulfillment": "Self",
  "start": "2020-05-01", "end": "2029-12-31", "checked": "2020-06-01",
  "includeBuyerShipping": true, "includeSalesTax": true,
  "tierMode": "marginal",
  "tiers": [{"upTo": 10, "rate": 10}, {"upTo": null, "rate": 5}],
  "fixed": 0.30
}
```

With a USD 15 item, USD 3 buyer shipping and USD 2 collected tax, the fee basis is USD 20. The first USD 10 incurs USD 1 and the next USD 10 incurs USD 0.50. Adding the USD 0.30 per-item charge gives **USD 1.80**. Click **View evidence** beside **Marketplace fee per sale** for these operands. A `whole` tier applies the selected percentage to the entire basis. Optional `minimum` and `maximum` apply to the item charge. For a transaction-level fixed charge, use `fixedPerOrder` and specify items per buyer order. This calculation requires complete same-size buyer orders.

The sale date defaults to the date of analysis. The record's effective dates govern applicability. Omit `end` only for an open-ended schedule. Confirm the rule with its publisher before making a decision. A documented schedule entered here carries the **user-provided** label.

## Run the financial checks

Use the standard free project setup. The frontend dependency `decimal.js` is included in the lockfile. From the project root run the following commands.

```powershell
npm.cmd ci
node --test tests/economics.test.mjs tests/economics-rules.test.mjs
npm.cmd run build
node tests/economics-ui.mjs --isolated
```

The browser suite uses a local test database and offline research fixtures. The rule fixtures exercise both routes, dates, quantities, unit normalization, fee bases, bill rounding, cash commitments and scenario isolation. Tests of live publisher availability are separate.
