# Calculate a dated carrier rate

In a product report, expand **Express, air and sea quotes**, then **Calculate a carrier rate**. Select the worksheet format and paste the applicable terms from your own quote, authorized rate sheet or public carrier schedule. The resulting comparison retains the source reference, route, shipment and formula. You can also paste the worksheet directly into analyst chat.

The following controlled example uses invented numbers to demonstrate the calculation. Replace them with the carrier's actual rate, service, measurement and rounding rules before evaluating a shipment.

```text
Freight worksheet
mode: Express
service: Example carrier and service
direction: CN_US
origin: Shenzhen
destination: Chicago
source: Controlled example FR-1
date: 2026-12-01
expiry: 2026-12-31
units: 20
cartons: 2
dimensions: 40.1 x 30 x 25 cm
weight: 4.1 kg
divisor: 5000 cm3/kg
dimension rounding: up 1 cm
weight rounding: up 0.5 kg
billing: per carton
rate: USD 3.50/kg
minimum charge: 0
coverage: base only
scope: terminal-to-terminal
conditions: Line haul only. Destination handling and last mile are separate.
```

Each example carton has a dimensional weight of 6.15 kg after rounding its length. This exceeds its actual 4.1 kg weight. The carrier's stated rule bills 6.5 kg per carton, or 13 kg total. Line haul is **USD 45.50**. If this carrier instead rounds the combined shipment, the same cartons are billed at 12.5 kg for **USD 43.75**.

| Mode | Rate basis and supported inputs |
| --- | --- |
| Express, standard parcel, air, dropshipping | One homogeneous carton type with actual weight, dimensions, dimensional divisor, per-carton or shipment-level weight rounding, and a rate per kg or pound. Use cm with kg or inches with pounds. |
| LCL | Packed cm and kg, carton count, carrier's kg per cubic meter for weight/measure, its minimum and rounding in W/M units, and the rate per W/M unit. |
| FCL | Equipment type, number of containers, and a dated rate per container on the named route. |

Provide `minimum charge` in the rate currency, using zero when the record specifies no minimum. Optional `min billable` and `max billable` limit eligibility to a published tier. An optional `ship date` must fall within the quoted period. For additional documented transport charges, add lines such as `fuel surcharge: 10% of base`, `origin handling: USD 5`, `destination handling: USD 8`, `last mile: USD 12` or `transport surcharge: USD 2`. These amounts are for the shipment and must be incremental. Leave included components out of that list.

A base or partial-leg rate remains available for comparison. To transfer a calculated amount to freight in the cost calculator, the quote must explicitly cover `door-to-door`, with `coverage: all-in freight` and `included nonfreight: none`. Duties, taxes, insurance and selling fees use their own evidence. The selected scenario must match the quote currency, direction, quantity and validity. The selected quote is linked to its recorded terms. Existing freight already included in a supplier price prevents another transfer.

Carriers use different units, divisors and rounding, even within the same network. This worksheet uses the rules supplied for the actual service and rate tier. Use a dated total carrier quote for mixed carton groups, irregular shapes, multiple weight bands, per-carton minimum prices or a different surcharge calculation. [DHL weight guide](https://dct.dhl.com/help) · [UPS weight and dimensions](https://www.ups.com/us/en/support/shipping-support/shipping-dimensions-weight)
