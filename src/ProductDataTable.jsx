import {activeInputs,calculate} from './economics'
import {FigureEvidence} from './FigureEvidence'
import { EvidencePanel, verifiedURL } from './EvidencePanel'
import {compactProductFigures, productMetricRows} from './productMetricSummary.js'
import {currentRetailEvidence,savedPriceDisplay} from './retailSample.js'
import {RecordLink,recordDate} from './RecordLink.jsx'
import ResaleEvidenceRows from './ResaleEvidence.jsx'
import {FactoryRow} from './FactoryAlternatives.jsx'
import {competitorSource,deliveryChecks,mainlandBoard,regularItem,shoppingBoard,supplierBoard} from './priceBoard.js'
import {aliExpressItem, AliMinimum, ShopifyProductLink, unavailableReason, ListingUnits, ShippingEstimate, supplierLabel, AdvertisedPrices,
  ManufacturerMatches, ListingLinkStatus, linkAvailable, RetailLinkNote, CatalogReferences, LowestPrices, AliReferences, aliReferences, AliStorefront} from './MarketplacePrices.jsx'
import {useMarketplacePrices} from './marketplacePriceState.js'
import {storeName, storeOffers} from './storeOffers.js'
import AliExpressListingNotes from './AliExpressListingNotes.jsx'
import AliCheckout from './AliCheckout.jsx'
import AliItemPicker from './AliItemPicker.jsx'
import AlibabaWholesale from './AlibabaWholesale.jsx'
import {aliPriceHighlights} from './aliPriceHighlights.js'
import {eligibleOption,matchesVariant} from './aliVariant.js'
import './productDataTable.css'

const metricLabels = {
  origin: 'Manufacturing origin', chinaPrice: 'Mainland China sellers', usPrice: 'US retail offers', price: 'Price',
  orderMinimum: 'Seller’s order minimum', itemSpecs: 'Product specifications', alternateSellers: 'Other international sellers',
  completed: 'Completed sale price', auction: 'Auction hammer price', auctionReference: 'Auction price references',
  cameraArchive: 'Camera resale records',
  sales: 'Sold count', wholesaleDeliveries: 'Wholesale deliveries',
  delivery: 'Buyer shipping', retailDelivered: 'Retail price after shipping and sales tax', freight: 'Import freight', outbound: 'US resale postage',
  tax: 'Import duty and tax', purchaseTax: 'Purchase sales tax', landed: 'Landed cost', sellingFees: 'Selling fees',
  profit: 'Projected profit', resaleCostFloor: 'Resale price to cover purchase cost',
}

const priceRoles = new Map([
  ['merchant-retail-ask', 'price'], ['shop-catalog-price-reference', 'price'],
  ['shortlist-seller-ask', 'price'], ['county-retail-ask', 'price'], ['county-catalog-price', 'price'],
  ['iowa-wholesale-bottle-price', 'price'], ['iowa-wholesale-delivered-bottles', 'wholesaleDeliveries'],
  ['municipal-completed-sale', 'completed'], ['marketplace-completed-sale', 'completed'],
  ['auction-archive-hammer', 'auction'], ['auction-archive-price-reference', 'auctionReference'],
  ['camera-archive-completed-sale', 'cameraArchive'],
  ['marketplace-comparable-sale', 'completed'],
  ['merchant-declared-origin', 'origin'],
  ['merchant-order-minimum', 'orderMinimum'], ['merchant-minimum-order', 'orderMinimum'],
  ['merchant-packaging-spec', 'itemSpecs'], ['merchant-packaged-weight', 'itemSpecs'], ['merchant-dispatch-terms', 'freight'],
  ['alternate-seller-availability', 'alternateSellers'], ['alternate-listing-gross-weight', 'alternateSellers'],
  ['alternate-seller-delivery-policy', 'alternateSellers'], ['alternate-seller-shipping-rate', 'delivery'],
  ['merchant-comparable-ask', 'price'], ['merchant-photo-candidate-ask', 'price'], ['merchant-photo-candidate-shipping', 'delivery'],
  ['china-seller-ask', 'chinaPrice'], ['china-price-reference', 'chinaPrice'], ['china-wholesale-listing', 'chinaPrice'],
  ['us-source-retail-ask', 'usPrice'],
  ['china-domestic-shipping', 'delivery'], ['china-goods-scenario', 'landed'],
  ['open-prices-receipt', 'completed'], ['open-prices-shelf-tag', 'price'], ['captured-ebay-ask', 'price'],
  ['historical-manufacturer-rrp', 'price'], ['previous-merchant-observation', 'price'],
  ['merchant-reported-sold-units', 'sales'], ['county-reported-sold-units', 'sales'], ['municipal-sold-lots', 'sales'],
  ['captured-ebay-listed-sold', 'sales'], ['documented-completed-sales', 'sales'],
  ['documented-comparable-sales', 'sales'], ['marketplace-comparable-listing-sold', 'sales'],
  ['merchant-buyer-shipping', 'delivery'], ['captured-ebay-buyer-shipping', 'delivery'],
  ['marketplace-sale-buyer-shipping', 'delivery'], ['marketplace-sale-fulfillment', 'outbound'],
  ['merchant-checkout-delivered-price', 'retailDelivered'], ['alternate-domestic-delivered-price', 'retailDelivered'],
  ['published-cost-subtotal', 'landed'], ['published-cost-resale-floor', 'resaleCostFloor'],
  ['us-distilled-spirits-excise', 'tax'], ['us-beer-excise', 'tax'], ['market-break-even', 'profit'],
  ['exact-international-freight', 'freight'], ['seller-prepaid-import-charges', 'tax'], ['merchant-purchase-local-tax', 'purchaseTax'],
  ['buycn-freight-estimate', 'freight'],
  ['merchant-delivered-landed-cost', 'landed'], ['merchant-delivered-gross-spread', 'profit'],
  ['completed-resale-item-spread', 'profit'], ['completed-resale-projected-net', 'profit'],
  ['marketplace-fee-schedule', 'sellingFees'], ['marketplace-withdrawal-fee-reference', 'sellingFees'],
  ['marketplace-completed-sale-fee', 'sellingFees'], ['benchmark-marketplace-fee', 'sellingFees'],
  ['benchmark-domestic-fulfillment', 'outbound'], ['benchmark-landed-cost-ceiling', 'landed'],
  ['benchmark-one-unit-net', 'profit'], ['benchmark-resale-floor-after-fees', 'profit'],
  ['benchmark-price-parity-net', 'profit'],
  ['alternate-marketplace-net-proceeds', 'profit'],
  ['merchant-price-and-international-delivery', 'landed'],
  ['published-freight-shortfall', 'profit'],
  ['china-us-origin-surcharge-reference', 'tax'], ['china-us-origin-surcharge-scenario', 'tax'],
  ['us-base-duty-reference', 'tax'], ['us-section-301-product-exclusion', 'tax'], ['merchant-us-tariff-code', 'tax'],
])

const figureLabels = new Map([
  ['Supplier cost per purchased unit', 'price'], ['Expected US-dollar selling price per sale', 'price'],
  ['International freight per order', 'freight'], ['USPS published base postage', 'freight'],
  ['USPS published small-parcel postage benchmark', 'freight'],
  ['Base duty per order', 'tax'], ['Additional tariffs per order', 'tax'], ['Import tax per order', 'tax'],
  ['Base duty rate', 'tax'], ['Additional tariff rate', 'tax'], ['Import tax rate', 'tax'], ['Other entry fees per order', 'tax'],
  ['Combined duties, taxes and entry fees per order', 'tax'], ['Combined entry charges for this order quantity', 'tax'],
  ['Order cash for base duty', 'tax'], ['Order cash for additional tariffs', 'tax'], ['Order cash for import tax', 'tax'],
  ['USITC published General column', 'tax'], ['General-column duty scenario', 'tax'], ['Import VAT valuation provision', 'tax'],
  ['China standard goods VAT rate', 'tax'],
  ['Projected landed cash cost', 'landed'], ['Landed cost per purchased unit', 'landed'], ['Goods cost', 'landed'],
  ['Known upfront subtotal', 'landed'], ['Known upfront cost per purchased unit', 'landed'], ['Goods plus published USPS base postage', 'landed'],
  ['Selling fee on gross sales', 'sellingFees'], ['Flat selling fee per sale', 'sellingFees'],
  ['Fixed selling and fulfillment cost per sale', 'sellingFees'], ['Projected selling and fulfillment charges', 'sellingFees'],
  ['Projected order contribution', 'profit'], ['Room for remaining costs before break-even', 'profit'],
  ['Break-even selling price per sale', 'profit'], ['Per-unit room for uncounted costs', 'profit'],
  ['Break-even ceiling at the observed price', 'profit'], ['Remaining cost allowance at the observed price', 'profit'],
])

const referenceTax = new Set(['USITC published General column', 'General-column duty scenario', 'Import VAT valuation provision', 'China standard goods VAT rate'])
const conditionalFigures = new Set(['Break-even ceiling at the observed price', 'Remaining cost allowance at the observed price',
  'Room for remaining costs before break-even', 'Per-unit room for uncounted costs'])
const excludedQuality = new Set(['expired', 'future', 'directory'])
const scenarioFields = new Map([
  ['Supplier cost per purchased unit', 'unitPrice'], ['Expected US-dollar selling price per sale', 'sellingPrice'],
  ['International freight per order', 'freight'],
])
const customsFields = new Set(['dutyRate', 'additionalRate', 'taxRate', 'customsValue', 'taxBase', 'fees', 'entryChargeTotal', 'entryChargeQuantity'])
const landedFields = new Set(['quantity', 'unitPrice', 'supplierCurrency', 'fx', 'freight', 'insurance', 'fees', 'dutyRate',
  'additionalRate', 'taxRate', 'customsValue', 'taxBase', 'entryChargeTotal', 'entryChargeQuantity'])
const sellingFields = new Set(['sellable', 'sellingPrice', 'sellingFee', 'fulfillment', 'flatFee'])

const missingFigures = {
  chinaPrice: ['Mainland China dispatch unconfirmed', 'The checked offers did not establish mainland China dispatch for this exact variant.'],
  usPrice: ['No US retail offer verified', 'The public records checked did not establish an active US offer for this exact item.'],
  price: ['No current resale price verified', 'The destination records did not establish a current asking price for this exact product.'],
  completed: ['No completed sale verified', 'The sources checked did not show a dated transaction for this product.'],
  sales: ['No dated sales count verified', 'This report has no dated count for the exact product.'],
  delivery: ['No buyer shipping rate found', 'This report has no listing rate for the buyer’s destination.'],
  freight: ['Shipment-specific freight unavailable', 'The total depends on the packed parcel, service and destination.'],
  tax: ['Shipment charges unavailable', 'The available records do not establish total duty, tax and entry fees for this shipment.'],
  landed: ['Full landed cost unavailable', 'The full total depends on supplier cost, freight and entry charges.'],
  sellingFees: ['Actual fees unavailable', 'The fee depends on the selling venue, seller plan and transaction.'],
  profit: ['Profit not calculated', 'Net profit needs a matched resale, landed cost, selling fees and fulfillment charges.'],
}

const partialGaps = {
  delivery: 'A current buyer rate needs a matching destination and shipment.',
  freight: 'A rate for the packed parcel and delivery address is still needed.',
  tax: 'The total still needs any duties, taxes and entry fees outside these records.',
  landed: 'Uncovered freight, insurance and import charges can still change the full landed total.',
  sellingFees: 'The fee total still depends on the transaction and the applicable selling terms.',
}

const evidenceStates = {
  historical: 'Historical', cached: 'Earlier check', 'date-unknown': 'Date unconfirmed', stale: 'Recheck required',
  expired: 'Expired', future: 'Future-dated', unverified: 'Unconfirmed record', directory: 'Research reference',
}

function metricFor(row) {
  if (row.priceRole === 'merchant-retail-ask' && row.crossBorderOffer && row.shipsFromCountry === 'CN') return 'chinaPrice'
  if (['carrier-fuel-surcharge', 'carrier-base-tariff', 'carrier-shipping-benchmark'].includes(row.shippingRole)) return 'freight'
  if (row.priceRole === 'ebay-browse-observation') {
    if (/asking price|刊登标价/i.test(row.label)) return 'price'
    if (/buyer shipping|配送至/i.test(row.label)) return 'delivery'
    if (/estimated sold|conflicting sold estimate|预估销量/i.test(row.label)) return 'sales'
  }
  return priceRoles.get(row.priceRole) || figureLabels.get(row.label)
}

function appliedDeliveryPolicy(row, report) {
  if (!['exact-international-freight', 'seller-prepaid-import-charges'].includes(row.priceRole) ||
    row.status !== 'sourced' || !row.variant || !row.postalCode) return false
  const checked = Date.parse(report.checkedAt)
  return report.sourcingComparison?.offers?.some(offer=>offer.variant===row.variant &&
    offer.postalCode===row.postalCode && offer.seller===row.seller && offer.components?.some(part=>
      part.evidenceKind==='applied-shipping-policy' && part.status==='sourced' && part.recordUrl===row.recordUrl &&
      part.recordLocator===row.recordLocator && part.value===row.value &&
      Math.abs(checked-Date.parse(part.checkedAt))<=3_600_000))
}

function stateFor(row, report) {
  const quality = row.quality || row.evidence?.quality
  if (row.status === 'conflicting' || /conflicting sold estimate|销量冲突/i.test(row.label)) return 'Conflicting reports'
  if (row.status === 'unverified') return 'Unconfirmed record'
  if (row.priceRole === 'previous-merchant-observation') return 'Earlier check'
  if (row.priceRole === 'shop-catalog-price-reference' && row.status === 'sourced') return 'Catalog reference'
  if (row.priceRole === 'merchant-retail-ask' && row.status === 'sourced' && row.sourcingMethod === 'shop-catalog') return 'Observed listing price'
  if (row.priceRole === 'historical-manufacturer-rrp') return 'Historical'
  if (row.priceRole === 'county-catalog-price' && row.status === 'sourced') return 'Catalog reference'
  if (row.priceRole === 'merchant-comparable-ask' && row.status === 'sourced') return 'Category example'
  if (row.priceRole === 'marketplace-comparable-sale' && row.status === 'sourced') return 'Different kit'
  if (row.priceRole === 'marketplace-comparable-listing-sold' && row.status === 'sourced' &&
    row.comparisonOnly && row.checkedAtBasis) return 'Listing snapshot'
  if (row.priceRole === 'auction-archive-price-reference' && row.status === 'sourced') return 'Final price unconfirmed'
  if (['merchant-photo-candidate-ask', 'merchant-photo-candidate-shipping'].includes(row.priceRole) &&
    row.status === 'sourced') return 'Possible photo match'
  if (row.salesEvidenceMode === 'saved-publisher-record') return 'Saved publisher record'
  if (report && appliedDeliveryPolicy(row,report)) return 'Verified record'
  if (evidenceStates[quality?.status]) return evidenceStates[quality.status]
  if (row.status === 'user-provided') return 'User-provided'
  if (row.status === 'calculated') return row.conditional || conditionalFigures.has(row.label) ||
    ['china-goods-scenario', 'us-distilled-spirits-excise', 'us-beer-excise', 'market-break-even'].includes(row.priceRole) ?
    'Conditional calculation' : 'Calculated'
  if (['marketplace-fee-schedule', 'marketplace-withdrawal-fee-reference'].includes(row.priceRole)) return 'Published schedule'
  if (row.priceRole === 'buycn-freight-estimate' && row.status === 'sourced') return 'Published freight estimate'
  if (row.label === 'USPS published small-parcel postage benchmark' || row.shippingRole === 'carrier-shipping-benchmark') return 'Published benchmark'
  if (['china-us-origin-surcharge-reference', 'us-base-duty-reference', 'us-section-301-product-exclusion'].includes(row.priceRole)) return 'Official reference'
  if (row.status === 'estimated' || /estimated sold|预估销量/i.test(row.label)) return 'Estimated'
  if (referenceTax.has(row.label)) return 'Official reference'
  const evidence = row.evidence || {}
  if (row.status === 'sourced' && (row.recordLocator || evidence.recordLocator) &&
    verifiedURL(evidence.recordUrl || row.recordUrl || row.source)) return 'Verified record'
  return 'Unconfirmed record'
}

const uncertainStates = new Set(['Unconfirmed record', 'Conflicting reports', 'Date unconfirmed',
  'Expired', 'Future-dated', 'Recheck required', 'Research reference', 'Earlier check', 'Historical'])
const netProfitRoles = new Set(['completed-resale-projected-net', 'benchmark-one-unit-net'])

const dateFormatter = new Intl.DateTimeFormat('en', { month: 'short', day: 'numeric', year: 'numeric', timeZone: 'UTC' })
const moneyFormatter = new Intl.NumberFormat('en', { minimumFractionDigits: 2, maximumFractionDigits: 8 })

function dateLabel(value) {
  const day = typeof value === 'string' ? value.slice(0, 10) : ''
  if (!/^\d{4}-\d{2}-\d{2}$/.test(day) || !Number.isFinite(Date.parse(day))) return ''
  const date = new Date(day)
  return date.toISOString().slice(0, 10) === day ? dateFormatter.format(date) : ''
}

function scopeFor(row, compact) {
  const quality = row.quality || row.evidence?.quality
  const start = dateLabel(row.periodStart || quality?.periodStart)
  const end = dateLabel(row.periodEnd || quality?.periodEnd)
  const observed = dateLabel(row.observationDate || quality?.observationDate)
  const effective = dateLabel(row.effectiveDate || quality?.effectiveDate)
  const when = start && end ? (start === end ? start : `${start} to ${end}`) : observed || (effective && `Effective ${effective}`)
  const scope = [when]
  if (['completed', 'auction', 'auctionReference', 'cameraArchive'].includes(metricFor(row))) {
    if (row.priceRole === 'marketplace-completed-sale' && row.variant) scope.unshift(row.variant)
    scope.push(row.market || row.country)
    if (!row.variant?.toLowerCase().includes(row.condition?.toLowerCase())) scope.push(row.condition)
  }
  if (['merchant-comparable-ask', 'merchant-photo-candidate-ask', 'merchant-photo-candidate-shipping'].includes(row.priceRole) ||
    row.priceRole === 'marketplace-comparable-sale' || row.comparableExample) scope.unshift(row.variant)
  if (['documented-completed-sales','documented-comparable-sales','marketplace-comparable-listing-sold'].includes(row.priceRole)) {
    scope.unshift(row.variant)
    scope.push(row.market || row.country, row.condition)
  }
  if (row.priceRole === 'alternate-seller-shipping-rate') scope.unshift(row.variant)
  if (['marketplace-sale-buyer-shipping', 'marketplace-sale-fulfillment'].includes(row.priceRole)) {
    scope.unshift(row.variant)
    scope.push(row.marketplace || row.market)
  }
  if (row.marketBasis) scope.unshift(row.marketBasis)
  if (row.marketplaceName) scope.unshift(row.marketplaceName)
  if (row.priceRole === 'merchant-photo-candidate-ask') {
    if (row.availabilityStatus === 'reported-unavailable') scope.push('Sold out')
    else if (row.availabilityStatus === 'reported-available') scope.push('Seller reports in stock')
    else scope.push('Stock unconfirmed')
  }
  if (['china-seller-ask', 'china-price-reference', 'us-source-retail-ask', 'shop-catalog-price-reference'].includes(row.priceRole)) scope.unshift(row.variant)
  if (row.priceRole === 'china-wholesale-listing') scope.unshift(row.variant,
    row.minOrderQuantity && `Minimum ${row.minOrderQuantity} ${row.minOrderQuantity === 1 ? 'pack' : 'packs'}`, row.seller)
  if (row.priceRole === 'shop-catalog-price-reference') {
    scope.push(row.seller, row.priceConflict ? 'Seller amount differs' : 'Seller page unconfirmed')
  }
  if (!compact && row.sourcingMethod === 'shop-catalog' && !row.shipsFromCountry) scope.push('Dispatch warehouse unconfirmed')
  if (metricFor(row) === 'retailDelivered') {
    scope.unshift(row.variant)
    scope.push(row.destinationRegion || [row.country, row.postalCode].filter(Boolean).join(' '))
    if (Number(row.quantity) > 0) scope.push(row.quantity + (Number(row.quantity) === 1 ? ' unit' : ' units'))
  }
  if (row.priceRole === 'merchant-retail-ask' && row.crossBorderOffer && row.shipsFromCountry === 'CN') {
    scope.unshift(row.variant)
    if (row.availabilityStatus === 'reported-available') scope.push('Seller reports in stock')
  }
  if (['exact-international-freight', 'seller-prepaid-import-charges', 'merchant-delivered-landed-cost', 'merchant-purchase-local-tax'].includes(row.priceRole)) {
    const region = row.destinationRegion || row.destinationPostalScope
    const destination = [region, !region?.includes(row.postalCode) && row.postalCode, row.country].filter(Boolean).join(' ')
    if (destination) scope.push(row.shippingOrigin ? `${row.shippingOrigin} → ${destination}` : destination)
  }
  if (row.salesEvidenceMode === 'saved-publisher-record') {
    const checked = dateLabel(row.checkedAt)
    if (checked) scope.push(`Last verified ${checked}`)
    scope.push('Current recheck unavailable')
  } else if (row.salesEvidenceMode === 'alternate-publisher-record') {
    scope.push('Alternate county record')
  } else if (row.priceRole === 'merchant-reported-sold-units') {
    scope.push(row.market || (row.country ? `Buyer market ${row.country}` : 'Buyer market undisclosed'))
  } else if (row.priceRole === 'county-catalog-price') {
    const availability = row.availabilityStatus || quality?.availabilityStatus
    if (availability === 'reported-available') scope.push('County inventory reported at observation')
    else if (availability === 'reported-unavailable') scope.push('No county stock reported')
    else scope.push('Availability unconfirmed')
  } else if (metricFor(row) === 'delivery') {
    scope.push([row.country, row.destinationRegion, row.postalCode].filter(Boolean).join(' '))
    if (Number(row.quantity) > 0) scope.push(`${row.quantity} ${Number(row.quantity) === 1 ? 'unit' : 'units'}`)
  } else if (row.priceRole === 'open-prices-receipt' || row.priceRole === 'open-prices-shelf-tag') {
    scope.push(row.packSize)
  }
  const publisher = row.sourceName || quality?.publisher
  if (publisher && row.status === 'sourced' && !row.label.toLowerCase().includes(publisher.toLowerCase())) scope.push(publisher)
  if (compact) scope.unshift(row.variant)
  return (compact ? [...new Set(scope.filter(Boolean))] : scope.filter(Boolean)).join(' · ')
}

function displayValue(row, report) {
  const field = scenarioFields.get(row.label)
  const binding = field && report.inputSources?.[field]
  const value = field && report.economicInputs?.[field]
  const currency = row.currency || binding?.currency
  if (row.status === 'user-provided' && binding?.recordLocator === row.recordLocator && binding?.value === row.value &&
    Number.isFinite(value) && /^(USD|CNY)$/.test(currency)) return `${currency} ${moneyFormatter.format(value)}`
  return String(row.value)
}

function productFigures(report, inputs, result, rows) {
  const salesTax = rows.filter(row=>['merchant-delivered-landed-cost','merchant-checkout-delivered-price','alternate-domestic-delivered-price']
    .includes(row.priceRole) && row.status==='calculated' && Number(row.quantity)===Number(inputs.quantity))
    .flatMap(row=>(row.calculationInputs || []).filter(part=>part.status==='sourced' && !/import|customs/i.test(part.label || '') &&
      /\b(?:sales tax|local tax|purchase tax)\b/i.test(part.label || '') && part.recordLocator && verifiedURL(part.recordUrl))
      .map(part=>({...part,priceRole:'merchant-purchase-local-tax',variant:row.variant,quantity:row.quantity,
        destinationRegion:row.destinationRegion,postalCode:row.postalCode,country:row.country,
        quoteContext:row.priceRole==='merchant-delivered-landed-cost' ? 'International order' : 'Destination retail order'})))
  const feeMarkets = new Set(rows.filter(row => ['marketplace-completed-sale', 'marketplace-completed-sale-fee',
    'benchmark-marketplace-fee'].includes(row.priceRole) && row.marketplace && ['sourced', 'calculated'].includes(row.status) &&
    !excludedQuality.has((row.quality || row.evidence?.quality)?.status)).map(row => row.marketplace))
  const blocked = [
    ...inputs.blockedFields.map(field=>({field})),
    ...(report.sourceQuality?.excludedInputs || []),
    ...(report.evidenceConflicts || []).filter(conflict => conflict.material !== false),
  ]
  const landedBlocked = blocked.some(({field}) => landedFields.has(field))
  const goodsBlocked = blocked.some(({field}) => ['quantity', 'unitPrice', 'supplierCurrency', 'fx'].includes(field))
  const sellingBlocked = blocked.some(({field}) => sellingFields.has(field))
  const profitBlocked = landedBlocked || sellingBlocked
  const ceilingBlocked = blocked.some(({field}) => field === 'quantity' || field === 'sellable' || field === 'sellingPrice')
  const taxBlocked = blocked.some(({field}) => customsFields.has(field))
  const figures = new Map()
  const seen = new Set()
  const scenarioMetrics=new Map([['Projected landed cash cost',['landed','Upfront cash',result.upfront]],['Projected order contribution',['profit','Order profit',result.orderProfit]]]);
  for (const row of [...rows,...salesTax]) {
    if (scenarioMetrics.has(row.label) || excludedQuality.has((row.quality || row.evidence?.quality)?.status)) continue
    if (feeMarkets.size && row.priceRole === 'marketplace-fee-schedule' && !feeMarkets.has(row.marketplace)) continue
    if (Number(inputs.quantity) !== 1 && ['exact-international-freight', 'seller-prepaid-import-charges',
      'merchant-delivered-landed-cost', 'merchant-price-and-international-delivery', 'merchant-delivered-gross-spread',
      'completed-resale-item-spread', 'completed-resale-projected-net'].includes(row.priceRole)) continue;
    const metric = metricFor(row)
    if (!metric || row.value == null || row.value === '') continue
    if (row.source === 'Scenario calculation') {
      if (report.economics) continue
      if (metric === 'landed' && (row.label === 'Goods cost' ? goodsBlocked : landedBlocked)) continue
      if (metric === 'profit' && profitBlocked) continue
      if (metric === 'tax' && taxBlocked) continue
      if (metric === 'sellingFees' && sellingBlocked) continue
    }
    if (row.label === 'Break-even ceiling at the observed price' && ceilingBlocked) continue
    if (row.label === 'Remaining cost allowance at the observed price' && profitBlocked && !row.calculationInputs?.length) continue
    const key = JSON.stringify([metric, row.label, row.value, row.recordUrl || row.source, row.recordLocator])
    if (seen.has(key)) continue
    const status = stateFor(row, report)
    if (['Future-dated', 'Expired', 'Research reference'].includes(status)) continue
    seen.add(key)
    if (!figures.has(metric)) figures.set(metric, [])
    figures.get(metric).push({row, key, status, value:displayValue(row, report)})
  }
  for (const [label,[metric,proof,amount]] of scenarioMetrics) {
    if (amount==null || (metric==='profit'?profitBlocked:landedBlocked)) continue;
    if (!report.economics && !rows.some(row=>row.label===label && row.status==='calculated')) continue;
    const value=new Intl.NumberFormat('en',{style:'currency',currency:inputs.currency,currencyDisplay:'code'}).format(amount);
    const row={label,proof,variant:report.title,unit:inputs.currency};
    const record={key:label,row,status:report.economics?.testData?'Test calculation':'Calculated',value};
    figures.set(metric,[record,...(figures.get(metric)||[])]);
  }
  const isNet = ({row}) => row.label === 'Projected order contribution' || netProfitRoles.has(row.priceRole)
  figures.get('profit')?.sort((a, b) => Number(isNet(b)) - Number(isNet(a)))
  return figures
}

function completeFigure(metric, figure) {
  if (uncertainStates.has(figure.status)) return false
  if (metric === 'chinaPrice') return figure.row.priceRole === 'china-seller-ask' ||
    (figure.row.priceRole === 'merchant-retail-ask' && figure.row.crossBorderOffer && figure.row.shipsFromCountry === 'CN')
  if (metric === 'price') return !['county-catalog-price', 'merchant-comparable-ask', 'merchant-photo-candidate-ask'].includes(figure.row.priceRole)
  if (metric === 'completed') return figure.row.priceRole !== 'marketplace-comparable-sale' && !figure.row.comparisonOnly
  if (metric === 'sales') return !['documented-completed-sales','documented-comparable-sales','marketplace-comparable-listing-sold'].includes(figure.row.priceRole) &&
    figure.status !== 'Estimated' && Boolean(figure.row.periodStart && figure.row.periodEnd)
  if (metric === 'delivery') return !['china-domestic-shipping', 'merchant-photo-candidate-shipping',
    'marketplace-sale-buyer-shipping', 'alternate-seller-shipping-rate'].includes(figure.row.priceRole)
  if (metric === 'freight') return figure.row.label === 'International freight per order' || figure.row.priceRole === 'exact-international-freight'
  if (metric === 'tax') return figure.row.label === 'Combined entry charges for this order quantity' || figure.row.priceRole === 'seller-prepaid-import-charges'
  if (metric === 'landed') return ['Projected landed cash cost', 'Landed cost per purchased unit'].includes(figure.row.label) ||
    figure.row.priceRole === 'merchant-delivered-landed-cost'
  if (metric === 'sellingFees') return ['marketplace-completed-sale-fee', 'benchmark-marketplace-fee'].includes(figure.row.priceRole) ||
    figure.row.label === 'Projected selling and fulfillment charges'
  if (metric === 'profit') return figure.row.label === 'Projected order contribution' || netProfitRoles.has(figure.row.priceRole)
  return true
}

function missingFigure(report, metric, figures, rows) {
  const attempts = report.productEvidence?.attempts || []
  if (metric === 'completed' && rows.some(row => row.priceRole === 'marketplace-comparable-sale')) {
    return ['No exact-kit sale verified', 'The completed sale shown has a different set of accessories.']
  }
  if (metric === 'profit' && rows.some(row => row.priceRole === 'benchmark-resale-floor-after-fees' && row.postageZone)) {
    return ['Net profit still needs a matched sale', 'The break-even prices show what the product would need to sell for after eBay fees and US postage.']
  }
  if (metric === 'profit' && rows.some(row => row.priceRole === 'alternate-marketplace-net-proceeds')) {
    return ['Import net needs a matched landed cost', 'Subtract the full landed cost of the same edition, condition and pack from these proceeds.']
  }
  const dispatch = report.productEvidence?.facts?.find(row => row.priceRole === 'merchant-dispatch-terms')
  if (dispatch && metric === 'price') {
    return ['No destination resale price verified', 'The mainland seller’s price is for sourcing. The destination resale lookup did not establish a matching current price.']
  }
  if (dispatch && metric === 'freight') {
    return ['No destination-specific freight published', 'The seller prices freight for the delivery address and the packed parcel.']
  }
  if (dispatch && metric === 'tax') {
    return ['Buyer pays import charges', 'The seller’s terms leave duty, tax and clearance charges to the buyer. The total also depends on customs classification and manufacturing origin.']
  }
  if (metric === 'price' && report.direction === 'US_CN' && attempts.some(check => check.sourceName === 'US retail source-market search')) {
    return ['No destination resale price verified', 'The available records do not establish a Chinese resale price for this exact item.']
  }
  if (metric === 'sales') {
    if (figures.some(({row}) => ['documented-comparable-sales','marketplace-comparable-listing-sold'].includes(row.priceRole))) {
      return ['Exact sold count unverified', 'The records shown apply to a comparable kit.']
    }
    if (figures.some(({row}) => row.priceRole === 'documented-completed-sales')) {
      return ['Total volume unpublished', 'These records show documented sales. Total marketplace volume was not published.']
    }
    const lookup = attempts.find(check => check.sourceName === 'Public product-page discovery')
    if (lookup?.status === 'unavailable') return ['Sales lookup interrupted', 'The automatic check could not finish.']
    if (lookup?.status === 'confirmed' || lookup?.status === 'opened-no-match') {
      return [missingFigures.sales[0], 'The public records checked did not show a dated count for this exact product.']
    }
    if (attempts.some(check => check.status === 'unavailable' && /county|seattle|ebay/i.test(check.sourceName))) {
      return [missingFigures.sales[0], 'A sales source was unavailable during the automatic check.']
    }
  }
  if (metric === 'price' && attempts.some(check => check.status === 'unavailable' &&
    /timeout|timed out|interrupted/i.test(check.reason || ''))) return [missingFigures.price[0], 'A source timed out during the automatic check.']
  return missingFigures[metric]
}

function Figure({figure,report,compact}) {
  const {row,status,value,referenceNote} = figure
  const scope = scopeFor(row,compact)
  const narrative = row.label === 'Import VAT valuation provision'
  const offer = row.priceRole==='merchant-delivered-landed-cost' && report?.sourcingComparison?.offers?.find(item=>
    item.recordLocator===row.recordLocator && item.recordUrl===row.recordUrl && item.value===value)
  return <div className="product-data-figure">
    <div className="product-data-measure">
      <div className="product-data-value-line">
        <strong className={narrative ? 'product-data-explanation' : undefined}>{value}</strong>
        <span className="product-data-state" data-state={uncertainStates.has(status) ? 'pending' : status === 'Verified record' ? 'verified' : 'context'}>{status}</span>
      </div>
      {!narrative && <p>{row.label}</p>}
      {scope && <small>{scope}</small>}
      {row.quoteContext && <small>{row.quoteContext}</small>}
      {referenceNote && <small>{referenceNote}</small>}
      {row.merchantLocation?.label && <small><RecordLink url={row.merchantLocation.recordUrl}>
        Seller based in {row.merchantLocation.label}
      </RecordLink></small>}
      {offer?.deliveredPriceRank===1 && <small>{offer.tiedForLowest ? 'Tied for lowest' : 'Lowest delivered price'} among {offer.comparableSellerCount} comparable sellers</small>}
    </div>
    {row.proof?<FigureEvidence name={row.proof} report={report} direction={report.direction}/>:<EvidencePanel item={row}
      ariaLabel={'View evidence for ' + row.label}/>}
  </div>
}

const compactLabels = {
  ...metricLabels, supplierPrice: 'Supplier item price', price: 'Destination retail asking price',
  enteredSellingPrice: 'Your resale price', sales: 'Documented sales or reported volume',
  retailDelivered: 'Destination retail total', delivery: 'Destination buyer shipping',
  landed: 'Full landed cost', costSubtotal: 'Known cost subtotal', profit: 'Projected net profit',
  landedCeiling: 'Maximum landed cost at break-even', breakEvenPrice: 'Break-even selling price',
}
const compactRequired = new Set(['supplierPrice','completed','sales','freight','tax','landed','sellingFees','profit'])
const visibleExactGaps = new Set(['completed','sales','sellingFees','profit'])

function OtherRecords({items,report}) {
  if (!items.length) return null
  return <details className="product-data-other">
    <summary>Other records ({items.length})</summary>
    {items.map(figure=><Figure key={figure.key} figure={figure} report={report} compact/>)}
  </details>
}

function CompactRows({figures,report,calculatorInputs,rows}) {
  const {buying}=useMarketplacePrices()
  const selected = compactProductFigures(figures,report,calculatorInputs)
  return [...selected].map(([metric,{main,visible=[],other,conflict}])=>{
    if(!main && !visible.length && !other.length && !conflict && coveredByLookup(metric,buying))return null
    if (!main && !visible.length && !other.length && !compactRequired.has(metric)) return null
    const expectedGap = !main && (!visible.length || visibleExactGaps.has(metric))
    const gap = expectedGap && (metric === 'profit' && visible.length
      ? ['Net for the selected purchase is unconfirmed', 'The displayed figures apply to their linked offers and price assumptions.']
      : missingFigure(report,metric === 'supplierPrice' ? report.direction === 'CN_US' ? 'chinaPrice' : 'usPrice' : metric,[...visible,...other],rows))
    const label = metric === 'sales' && main?.row.priceRole === 'documented-completed-sales' ? 'Documented sales' : compactLabels[metric]
    const reportsConflict = conflict || other.some(figure=>figure.status === 'Conflicting reports')
    return <tr key={metric}><th scope="row">{label}</th><td>
      {main && <Figure figure={main} report={report} compact/>}
      {metric === 'sales' && main?.row.priceRole === 'documented-completed-sales' &&
        <p className="product-data-note">This sample counts documented transactions. Total marketplace volume was unpublished.</p>}
      {visible.map(figure=><Figure key={figure.key} figure={figure} report={report} compact/>)}
      {gap && <div className="product-data-pending"><strong>{gap[0]}</strong><p className="product-data-note">{gap[1]}</p></div>}
      {reportsConflict && <p className="product-data-note">A source reports conflicting figures. View the other records for details.</p>}
      <OtherRecords items={other} report={report}/>
    </td></tr>
  })
}

const aliMetrics = [
  ['Item price','The selected variant’s item subtotal must be shown at checkout.', ['item']],
  ['Shipping','A charge for this delivery destination must be shown at checkout.', ['shipping']],
  ['Tax','Use the amount shown for this destination and order.', ['tax','sales-tax','import-tax']],
  ['Import duty','Look for a duty amount or an explicit statement that it is included.', ['duty']],
  ['Other checkout fees','Use charges separately stated by AliExpress.', ['fees']],
  ['Checkout total','The item and charge breakdown must reconcile with the stated total.', ['total']],
]

const listingDollars = new Intl.NumberFormat('en-US', {style:'currency',currency:'USD'})
const listingTime = new Intl.DateTimeFormat('en', {dateStyle:'medium',timeStyle:'short',timeZone:'UTC'})

function ListingChecked({at}) {
  const time = Date.parse(at)
  return Number.isFinite(time) && <time dateTime={at}>Checked {listingTime.format(time)} UTC</time>
}

function ListingStore({offer,platform}) {
  const store=storeName(offer,platform)
  return <small className="product-data-note">{store && <strong>{store}</strong>}
    {store && offer.packQuantity>0 && ' · '}<ListingUnits offer={offer}/></small>
}

function currentAliQuote(q) {
  return q?.platform==='AliExpress' && aliExpressItem(q.url) && Date.parse(q.expiresAt)>Date.now() ? q : null
}

function offerBasis(row) {
  if(row.role==='tracker')return 'Returning-buyer comparison'
  if(row.priceBasis==='standard-sale')return 'Public discount · Returning buyers eligible'
  return row.priceBasis==='public-sale'?'Public sale':'Regular price'
}

function MainlandSuppliers({board,source,photoBasis,compare=true,customs}) {
  const {offers,cheapest,postalCode,quantity}=board
  const selected=customs?.quote
  const observed=!cheapest && !board.multipleVariants && currentAliQuote(selected) &&
    matchesVariant(source,{...selected,variant:selected.option}) && selected
  const direct=!cheapest && !board.multipleVariants && !observed && quantity===1 &&
    (source?.liveOptions||[]).filter(r=>eligibleOption(source,r)&&r.sellerCountry==='CN'&&r.shipsFrom==='China'&&
      r.newShopper===false&&r.price>0&&Date.parse(r.expiresAt)>Date.now()).sort((a,b)=>a.price-b.price)[0]
  const regular=compare && !cheapest && !board.multipleVariants && !observed && !direct && quantity===1 && regularItem(source)
  const asks=supplierBoard(source)
  const checks=deliveryChecks(source,board)
  const count=asks.length+(checks?.additional.length||0)
  const search=checks?.search
  return <section aria-label="AliExpress mainland China suppliers" className="mp-references price-board">
    <div className="price-board-heading"><span>{regular?'AliExpress':'Mainland China'}{postalCode?' → '+postalCode:''}</span>
      {cheapest && <strong>{listingDollars.format(cheapest.total)} delivered</strong>}</div>
    {observed && <div>
      <b>{listingDollars.format(observed.price)} · {offerBasis(observed)}</b>
      {' · '}<RecordLink url={observed.url}>{observed.seller}</RecordLink>
      <small>{observed.option || observed.title} · {observed.role==='store-location-only'?'China store · Dispatch warehouse unconfirmed':'Ships from China'}
        {observed.promotionEndsAt && observed.priceBasis==='public-sale' && <> · Sale ends {listingTime.format(Date.parse(observed.promotionEndsAt))} UTC</>}</small>
      <small><ListingChecked at={observed.checkedAt}/>{observed.scope==='city' && ' · Portland city rate only'}
        {observed.sourceMethod==='Omkar' && ' · AliExpress via Omkar'}</small>
    </div>}
    {direct && <div>
      <b>{listingDollars.format(direct.price)} · {offerBasis(direct)}</b>{' · '}<RecordLink url={direct.url}>{direct.store}</RecordLink>
      <small>{direct.variant} · Ships from China{direct.countryShipping!=null && ' · US shipping '+listingDollars.format(direct.countryShipping)}</small>
      <small>AliExpress via Omkar · <ListingChecked at={direct.checkedAt}/></small>
    </div>}
    {regular && <div>
      <b>{listingDollars.format(regular.price)} · {regular.variant?'Lowest regular item price found':'Related listing · Option unknown'}</b>
      {' · '}<RecordLink url={regular.url}>{regular.store}</RecordLink>
      <small>{regular.variant || regular.title} · <RecordLink url={regular.referenceUrl}>ChartBuy · {recordDate(regular.trackedAt)}</RecordLink></small>
      <small>{regular.variant ? 'Returning-buyer price before shipping, tax and duty.' :
        'The record omits the selected option. This regular price is excluded from cost and profit.'}
        {regular.sellerCountry==='HK'?' Hong Kong seller.':regular.sellerCountry==='CN'?' Mainland China seller.':' Seller location unconfirmed.'}
      </small>
    </div>}
    {photoBasis && <small>Possible photo match · {photoBasis}</small>}
    {cheapest && <p>Lowest delivered cost · <RecordLink url={cheapest.url}>{cheapest.seller}</RecordLink>
      {' · '}{quantity} {quantity===1?'unit':'units'} including shipping, tax and duty.</p>}
    {offers.length>0 && <ol>{offers.map(r=><li key={r.url+(r.sku||r.variant||'')+(r.shippingService||'')}>
      <div><b>{r.role==='manufacturer'?'China manufacturer':'China store'}</b>{' · '}
        <RecordLink url={r.url}>{r.seller}</RecordLink><small>{r.title}{r.variant?' · '+r.variant:''}</small>
        {r.total!=null && <small>{r.quantity>1?r.quantity+' × ':'Item '}{listingDollars.format(r.price)}
          {' · Shipping '}{r.shippingIncluded?'included':listingDollars.format(r.shippingEstimate)}
          {' · Tax '}{r.taxIncluded?'included':listingDollars.format(r.salesTax)}
          {r.taxBasis==='state-rule' && ' (Oregon general tax rule)'}
          {' · Duty '}{r.dutyIncluded?'included':listingDollars.format(r.duty)}
          {r.shippingService && ' · '+r.shippingService}</small>}
        <small><ListingChecked at={r.checkedAt}/></small>
        <details><summary>View evidence</summary>{[r.manufacturerEvidence,r.storeLocation,r.dispatchEvidence,r.taxEvidence,
          r.goodsEvidence,r.freightEvidence,r.publishedDelivery && r.dutyEvidence,r.totalEvidence]
          .map((e,i)=>e && <small key={i}><RecordLink url={e.recordUrl}>{['Manufacturer','Seller location','Dispatch',r.publishedDelivery?'Tax':'Checkout','Item','Freight','Duty','Total'][i]}</RecordLink>
            {' · '}{e.recordLocator} · <ListingChecked at={e.checkedAt}/></small>)}</details>
      </div>
      <div className="mp-sku-price"><strong>{listingDollars.format(r.total??r.price)}</strong>
        <small>{r.total!=null?'Delivered':'Item only'}</small></div>
    </li>)}</ol>}
    {search && <div className="mp-delivery-scan" aria-label="Additional delivery checks">
      <b>{!search.matchedSellers&&search.discoverySellers>0
        ? <>{search.discoverySellers} AliExpress {search.discoverySellers===1?'seller':'sellers'} identified by listing ID</>
        : <>{search.matchedSellers||0} AliExpress {search.matchedSellers===1?'seller':'sellers'} in comparison</>}</b>
      {search.extraSellers>0 && <span> · {search.extraSellers} beyond the first results</span>}
      <small>{search.itemIdsSearched>0 && <>{search.itemIdsSearched} listing IDs searched · </>}
        {search.tablesRead>0 && <>{search.tablesRead} additional option tables · </>}
        {(search.catalogPagesAttempted||0)+(search.linkedPagesAttempted||0)} additional seller pages attempted</small>
      {!cheapest && checks.state && <small><RecordLink url={checks.state.recordUrl}>Oregon general sales tax · $0.00</RecordLink>
        {' · '}<ListingChecked at={checks.state.checkedAt}/></small>}
      <small><ListingChecked at={search.checkedAt}/>{search.optionSearchInterrupted && ' · Option search interrupted'}
        {search.catalogInterrupted && ' · Catalog search interrupted'}</small>
    </div>}
    {!cheapest && !observed && !direct && !regular && <p>{board.multipleVariants?'These totals cover different options. Compare each option separately.':
      offers.length?'The seller and dispatch matched. No complete delivery quote covered this order.':
      'No offer confirmed a mainland seller, mainland dispatch and all delivery charges together.'}</p>}
    {compare && count>0 && <button type="button" className="mp-compare-jump" onClick={event=>{
      const target=event.currentTarget.closest('table')?.querySelector('.ali-comparison')
      target?.focus({preventScroll:true})
      target?.scrollIntoView({block:'start'})
    }}>Compare {count} AliExpress {count===1?'listing':'listings'} ↓</button>}
  </section>
}

function SellerLocationNotes({board,source}) {
  const {leads}=board
  const asks=supplierBoard(source)
  const extra=deliveryChecks(source,board)?.additional||[]
  const foreign=(source.optionRecords||[]).find(r=>r.sellerCountry && r.shipsFrom==='China' &&
    /hong[ -]?kong|maca[ou]|taiwan|香港|台湾/i.test(r.sellerCountry))
  if(!leads.length && !foreign && !extra.length)return null
  return <div className="mp-references price-board">
    {extra.length>0 && <details className="mp-expanded-ads">
      <summary>Additional AliExpress stores ({extra.length})</summary>
      <small>OneFindMe · Advertised prices only. The exact option and delivery charges can vary.</small>
      <ol>{extra.map(r=><li key={r.url}><div><RecordLink url={r.url}>{r.seller}</RecordLink>
        <small>{r.title}</small><small>{r.matchScope==='title' && 'Title match only · This price may be for an accessory. '}
          <ListingChecked at={r.checkedAt}/></small></div>
        <strong>{listingDollars.format(r.price)}</strong></li>)}</ol>
    </details>}
    {leads.length>0 && <><b>China stores in dated catalogs</b>
      {leads.map(r=><p key={r.url}><RecordLink url={r.url}>{r.seller}</RecordLink>
        {' · '}<RecordLink url={r.referenceUrl}>{recordDate(r.priceDate)} · China seller and dispatch</RecordLink>
        <small>{r.variant} · Current shipping, tax and duty unconfirmed</small>
        {r.shippingBanner && <small>Listing advertised {r.shippingBanner.toLowerCase()==='free'?'free shipping':r.shippingBanner+' shipping'}
          {r.shippingMethod && ' via '+r.shippingMethod}. No ZIP-specific rate.</small>}
        {asks.some(a=>a.url===r.url && a.price===r.askingPrice) && <small>Current listing from {listingDollars.format(r.askingPrice)} ·
          {' '}<ListingChecked at={r.askingCheckedAt}/> · Selected option price may differ</small>}</p>)}</>}
    {foreign && <small><RecordLink url={foreign.referenceUrl}>{foreign.store}</RecordLink> · Seller listed in {foreign.sellerCountry} on {recordDate(foreign.priceDate)}. Mainland dispatch alone does not qualify.
      {foreign.shippingBanner && <> Shipping shown in that catalog · {foreign.shippingBanner}{foreign.shippingMethod && ' via '+foreign.shippingMethod}. No ZIP-specific duty confirmation.</>}</small>}
  </div>
}

function CustomsRow({data,compact}) {
  if (!data) return null
  const tracked=currentAliQuote(data.tracked)
  const primary=currentAliQuote(data.quote)
  const q=primary||tracked
  const expired=data.quote && !primary
  const usd=value=>listingDollars.format(value)
  const entry=q?.informalTotal!=null
  const price=q?.withDuty!=null
  const rate=data.rate!=null
  const city=q?.scope==='city'
  const country=q?.scope==='country'
  const subtotal=q?.itemAndShipping!=null
  const heading=subtotal?(q.dutyIncluded?'Import charges included':q.dutyExcluded&&price?'Estimated cost with separate duty':
    q.role==='tracker'?'Dated subtotal':'Item + shipping'+(q.tax==null?'':' + tax')):q?'Potential duty if billed separately':'US customs check'
  const details=<section aria-label="US customs estimate" className="customs-estimate">
      {!data.hts ? <small>{data.status==='retry'?'The official schedule could not be refreshed.':'A unique tariff line depends on the material, function or selected model.'}
        {' '}<RecordLink url={data.archive}>USITC schedule</RecordLink>{data.checkedAt && <> · {recordDate(data.checkedAt)}</>}</small> :
      <>
        <div className="price-board-heading">
          <span>{heading}</span>
          <strong>{subtotal?usd(q.comparisonAmount??q.beforeSeparateDuty??q.itemAndShipping):q?usd(q.duty):rate?data.rate+'%':data.base+' base'}</strong>
        </div>
        {q && <>
          <div><RecordLink url={q.url}>{q.seller}</RecordLink> · AliExpress · {q.option || q.title}</div>
          <small>{offerBasis(q)} · 1 unit · <ListingChecked at={q.checkedAt}/></small>
          {q.role==='tracker' && <small>
            <RecordLink url={q.referenceUrl}>ChartBuy · Price observed {recordDate(q.trackedAt)}</RecordLink> · SKU {q.sku}
            {q.sellerCountry==='HK'?' · Hong Kong seller':q.sellerCountry==='CN'?' · Mainland China seller':' · Seller location unconfirmed'}.
            Dispatch unconfirmed. Excluded from the mainland ranking.
          </small>}
          {country && <small>US-wide shipping terms. Checkout{data.postalCode && ' for ZIP '+data.postalCode} is unconfirmed.</small>}
          {city && <small>AliExpress showed a Portland rate. Checkout for ZIP {data.postalCode} is unconfirmed.</small>}
          {q.linkBlocked && <small>Direct listing check blocked. The price came from {q.sourceMethod || 'the earlier buyer page check'}.</small>}
          <dl>
            <div><dt>Item</dt><dd>{usd(q.price)}</dd></div>
            <div><dt>{country?'US shipping':city?'Shipping to Portland, OR':data.postalCode?'Shipping to '+data.postalCode:'Shipping'}</dt><dd>{q.shipping==null?'Rate unconfirmed':usd(q.shipping)}</dd></div>
            <div><dt>{q.taxSource && <RecordLink url={q.taxSource}>{q.taxSource===q.url?'Checkout tax':'Oregon general sales tax'}</RecordLink> || 'Sales tax'}</dt>
              <dd>{q.tax==null?'Tax basis needed':usd(q.tax)}</dd></div>
            {q.dutyIncluded?<div><dt>Import charges</dt><dd>Included</dd></div>:
              <div><dt>Estimated duty if unpaid · {q.rate}% of {usd(q.customsValue)}, rounded per tariff line</dt><dd>{usd(q.duty)}</dd></div>}
            {price && !q.dutyIncluded && <div className="customs-subtotal"><dt>If duty is billed separately, before fees</dt><dd>{usd(q.withDuty)}</dd></div>}
            {entry && <div><dt>With <RecordLink url={data.fees}>{usd(q.entryFee)} automated informal entry</RecordLink>, if charged</dt><dd>{usd(q.informalTotal)}</dd></div>}
          </dl>
        </>}
        <small>{data.classification}. {q?.dutyIncluded?'Duty is already included.':q?.dutyExcluded?'The seller states that duty is billed separately.':
          q?'Duty coverage unconfirmed. No duty added to the subtotal.':'Assumes the product was made in China.'}</small>
        {primary && data.otherOffers?.map(currentAliQuote).filter(Boolean).map(r=>
          <div className="customs-subtotal" key={r.url}>
            <div className="price-board-heading"><span><RecordLink url={r.url}>{r.seller}</RecordLink> · {offerBasis(r)}</span>
              <strong>{usd(r.withDuty)} {r.dutyIncluded?'with duty included':'if duty is extra'}</strong></div>
            <small>{r.option} · Item {usd(r.price)} · {r.scope==='city'?'Portland shipping':'Shipping'} {usd(r.shipping)} · Tax {usd(r.tax)}{!r.dutyIncluded&&' · Estimated duty '+usd(r.duty)}</small>
            <small><ListingChecked at={r.checkedAt}/>{r.role==='store-location-only' && ' · China store · Dispatch warehouse unconfirmed'}</small>
          </div>)}
        {!q && rate && <small>{expired?'The last price expired.':data.quantity>1?'A shipment quote for this quantity is needed.':'No current AliExpress offer confirmed the selected option and China seller together.'}</small>}
        {primary && tracked && <div className="customs-subtotal">
          <b>Returning-buyer comparison · {usd(tracked.price)}</b>
          <small><RecordLink url={tracked.url}>{tracked.seller}</RecordLink> · {tracked.option} · <RecordLink url={tracked.referenceUrl}>ChartBuy, {recordDate(tracked.trackedAt)}</RecordLink></small>
          <small>{tracked.shipping!=null && <>US shipping {usd(tracked.shipping)} · </>}{tracked.tax!=null && <>Tax {usd(tracked.tax)} · </>}
            If duty is extra, estimated duty {usd(tracked.duty)}{tracked.withDuty!=null && <> · {usd(tracked.withDuty)} before fees</>}</small>
          <small>{tracked.sellerCountry==='HK'?'Hong Kong seller. ':tracked.sellerCountry==='CN'?'Mainland China seller. ':'Seller location unconfirmed. '}
            US-wide price record. Dispatch and ZIP checkout unconfirmed. Excluded from the lowest delivered price.</small>
        </div>}
        {!rate && <small>Additional tariffs, exclusions or unit-based duties require review.</small>}
        <details className="product-data-other"><summary>View duty breakdown · HTS {data.hts}</summary>
          <p><RecordLink url={data.lineUrl}>{data.description}</RecordLink> · {data.hts}</p>
          {(q?.components||data.components)?.map((line,i)=><div key={line.code}>
            <RecordLink url={[data.lineUrl,data.actions,line.code==='9903.05.86'?data.exceptions:data.notice][i]}>{line.name} · {line.code}</RecordLink>
            {' · '}{line.rate}%{q && line.amount!=null && ' · '+usd(line.amount)}
          </div>)}
          <small><RecordLink url={data.release}>{data.edition}</RecordLink> · {recordDate(data.editionDate)} · Checked {recordDate(data.checkedAt)}</small>
          <small><RecordLink url={data.exceptions}>CBP exceptions</RecordLink> · July 24, 2026. Assumes no other exclusions or trade orders apply.</small>
          {q && <>
            <small><RecordLink url={q.referenceUrl||q.url}>{q.service || q.sourceMethod || 'Seller listing'}</RecordLink> · <ListingChecked at={q.checkedAt}/> {q.shippingLocator}</small>
            {q.dutyIncluded && typeof q.dutyBasis==='string' && <small>Duty coverage · {q.dutyBasis}</small>}
            {q.variantSource && <small>Option matched by {q.variantSource}{q.locationCheckedAt && ' · Store location checked '+recordDate(q.locationCheckedAt)}</small>}
            {q.taxCheckedAt && <small>Sales tax rule checked {recordDate(q.taxCheckedAt)}</small>}
            <small><RecordLink url={data.valuation}>Item value excluding separate shipping</RecordLink> · <RecordLink url={data.rounding}>Rounded to whole dollars</RecordLink></small>
            {entry && <small>FY 2027 fee scenario from Oct 1, 2026. Postal or courier entries may use different fees.</small>}
          </>}
        </details>
      </>}
    </section>
  return <tr><th scope="row">US customs</th><td>
    {compact&&primary&&subtotal?<details className="ali-tariff">
      <summary>{q.dutyIncluded?'Tariff evidence':'Tariff evidence and possible charges if duty is extra'}</summary>
      {details}
    </details>:details}
  </td></tr>
}

function DeliveryPrice({row}){
  const estimate=row.kind==='estimate'
  const uncertain=row.kind==='subtotal'
  const usd=n=>listingDollars.format(n)
  return <div className="ali-price-line">
    <div className="product-data-value-line"><strong>{usd(uncertain?row.subtotal:row.total)}</strong>
      <span>{uncertain?'Known subtotal · ZIP':estimate?'Estimate for':'Lowest delivered to'} {row.postalCode}</span>
      <RecordLink url={row.url}>View priced option</RecordLink>
    </div>
    <small>{row.seller} · {row.variant}{row.kind==='checkout'?' · Your checkout':''} · <ListingChecked at={row.checkedAt}/></small>
    <small>{row.quantity} × {usd(row.price)} · {estimate||uncertain?'US shipping':'Shipping'} {row.shippingIncluded?'included':usd(row.shippingEstimate)}
      {' · '}<RecordLink url={row.taxEvidence?.recordUrl||row.url}>Tax {row.taxIncluded?'included':usd(row.salesTax)}</RecordLink>
      {!uncertain&&<> · <RecordLink url={row.dutyEvidence?.recordUrl||row.url}>
        Duty {row.dutyIncluded?'included':usd(row.duty)}
      </RecordLink></>}</small>
    {uncertain&&<small>No duty added. If charged separately, {usd(row.ifDutyExtra.total)} before fees · <RecordLink url={row.lineUrl}>
      Estimated duty {usd(row.ifDutyExtra.duty)}{row.hts&&' · HTS '+row.hts}
    </RecordLink></small>}
    {(estimate||uncertain)&&<small>US rate only. ZIP checkout unconfirmed. Entry or carrier fees may apply.</small>}
  </div>
}

function AliPriceRow({source,photoBasis,customs}){
  const {aliPrices}=useMarketplacePrices()
  const {item,advertised,dated,specials=[],delivery,storeOptions=[]}=aliPrices||aliPriceHighlights(source,Date.now(),customs)
  if(!item&&!advertised&&!dated&&!specials.length&&!delivery&&!storeOptions.length&&!aliPrices?.recentOptions?.length&&!aliPrices?.unavailableOptions?.length)return null
  return <tr className="ali-price-lead"><th scope="row">{dated?'Recent AliExpress price':'Lowest AliExpress price'}</th>
    <td>
      {photoBasis&&<small className="product-data-note">Possible photo match · {photoBasis}</small>}
      <AliMinimum inline/>
      <AliItemPicker inline/>
      {delivery&&<DeliveryPrice row={delivery}/>}
      {specials.length>0&&!aliPrices?.sellerGroups?.length&&<div className="ali-price-line">
        <b>{specials[0].variant} · New shoppers only</b>
        {specials.map(r=><div key={r.url} className="ali-promo-option">
          <div className="product-data-value-line"><strong>{listingDollars.format(r.price)}</strong>
            <RecordLink url={r.url}>{r.store}</RecordLink>
          </div>
          <small>{r.sellerCountry==='HK'?'Hong Kong seller · ':''}Ships from China
            {r.shippingCountry==='US'&&Number.isFinite(r.countryShipping)&&r.countryShipping>=0&&
              ' · US shipping '+listingDollars.format(r.countryShipping)}
            {r.onePerShopper?' · One per buyer':''} · <ListingChecked at={r.checkedAt}/></small>
        </div>)}
        <small>Omkar US feed estimates. Your checkout can differ. Excluded from regular prices and delivered totals.</small>
      </div>}
      {dated&&!aliPrices?.pickerOptions?.includes(dated)?<div className="ali-price-line">
        <div className="product-data-value-line"><strong>{listingDollars.format(dated.price)}</strong>
          <RecordLink url={dated.url}>{dated.store||dated.title}</RecordLink>
        </div>
        <small><RecordLink url={dated.referenceUrl}>{dated.sourceMethod} · {recordDate(dated.observedAt)}</RecordLink>
          {' · '}Last observed item price. Current price unconfirmed.</small>
      </div>:null}
    </td>
  </tr>
}

function AliListingRow({report,asComparison=false}) {
  const {result,supplierOnly,photoBasis,aliPrices}=useMarketplacePrices()
  const wholesale=!asComparison && report.direction==='CN_US' && !supplierOnly && !report.priceSearch?.supplierOnly
    && report.sourceScope!=='aliexpress-only' && !report.productEvidence?.aliexpress?.storefrontOnly && result?.alibaba
  return <>
    {!asComparison&&(result?.supplier||aliPrices?.pickerOptions?.length>0)&&
      <AliPriceRow source={result?.supplier} photoBasis={photoBasis} customs={result?.customs}/>}
    {wholesale && <AlibabaWholesale data={wholesale}/>}
    <AliListingDetails report={report} asComparison={asComparison}/>
  </>
}

function AliListingDetails({report,asComparison=false}) {
  const {result,busy,error,query,photoBasis,supplierOnly,checkout,aliPrices} = useMarketplacePrices()
  const board=mainlandBoard(result?.supplier)
  const source = asComparison ? competitorSource(result.supplier,board) : result?.supplier
  const historical = (report.productEvidence || report.investmentContext?.dossier)?.aliexpress
  if (!query && !source && !busy && !error && !historical) return null
  const customs=!busy && !asComparison && report.direction==='CN_US' && <AliCheckout>
    <CustomsRow data={result?.customs} compact={checkout?.target.primary}/>
  </AliCheckout>
  if(board && !asComparison && !supplierOnly)return <><tr><th scope="row">AliExpress listings</th>
    <td><MainlandSuppliers board={board} source={source} photoBasis={photoBasis} customs={!busy && report.direction==='CN_US' && result?.customs}/></td></tr>{customs}</>
  const makerUrls=new Set((source?.manufacturerListings || []).map(row=>row.url))
  const tracked=aliReferences(source)
  const offers = (source?.status === 'results' ? source.listings || [] : []).filter(offer=>
    offer?.title && aliExpressItem(offer.url) && linkAvailable(source,offer.url) && !makerUrls.has(offer.url)
    && Number.isFinite(Number(offer.price)) && Number(offer.price)>0)
    .sort((a,b)=>a.price-b.price)
    .slice(0,5)
  const links = [...(source?.links || []), ...(asComparison?[]:historical?.candidates || [])]
  const direct = new Map()
  for (const link of links) {
    const url = aliExpressItem(link.url || link.recordUrl)
    if (!url || link.makerReference || !linkAvailable(source,url) ||
        historical?.directChecks?.some(item=>item.url===url && (item.status==='dead' || [404,410].includes(item.httpStatus)))) continue
    const id = new URL(url).pathname.replace(/\/$/,'').split('/').pop().split('.')[0]
    const named = Boolean(link.title?.trim() && !link.unnamed && !/^AliExpress\s+item\s+\d+$/i.test(link.title))
    if (!direct.has(id) || !direct.get(id).named && named) {
      direct.set(id,{url,named,title:named ? link.title.trim() : 'AliExpress item '+id,provided:link.basis === 'user-provided-link',
        adCenter:link.basis==='ad-center-item' && link.checkedAt})
    }
  }
  const named = [...direct.values()].filter(link=>link.named || link.provided)
  const other = [...direct.values()].filter(link=>!link.named && !link.provided)
  const search = source?.lowestPriceSearchUrl || source?.searchUrl || historical?.searchUrl
  const indexStatus = {timeout:'The item index timed out.',error:'The item index could not be checked.'}[source?.linkStatus]
  const content=<>
    {photoBasis && <small className="product-data-note">Possible photo matches · {photoBasis} · {query}</small>}
    {!busy && <AdvertisedPrices source={source}/>}
    {board && <SellerLocationNotes board={board} source={source}/>}
    {!busy && <AliStorefront source={source}/>}
    <ManufacturerMatches source={source}/>
    {!busy && !offers.length && <AliReferences source={source}/>}
    {busy ? <span role="status">Checking AliExpress listing prices…</span> : offers.length ? <details className="product-data-other" open={(!makerUrls.size && !source.storefrontOffers?.length) || undefined}>
      <summary>{makerUrls.size?'Other listings · Manufacturer unconfirmed':source.feed==='export'?'Ad Center promotions':'AliExpress item prices'} · {offers.length} from {listingDollars.format(offers[0].price)}</summary>
      <p className="product-data-note">{source.feed==='export'?'Lowest promotion in the dated US export':'Lowest price found in this search'} <strong>{listingDollars.format(offers[0].price)}</strong></p>
      {(source.partial || source.feed==='export') && <p className="product-data-note">{source.reason}</p>}
      <ul className="product-data-offers">{offers.map(offer=><li key={offer.url}>
        <div className="product-data-value-line"><strong>{listingDollars.format(offer.price)}</strong><RecordLink url={offer.url}>{offer.title}</RecordLink></div>
        <ListingStore offer={offer} platform="AliExpress"/>
        {Number.isInteger(offer.recentSales) && offer.recentSales>=0 && <small className="product-data-note">
          {offer.recentSales} reported sales · {offer.recentSalesPeriod || 'Period unpublished'}</small>}
        <small className="product-data-note">AliExpress {supplierLabel(offer,source)} · <ListingChecked at={offer.checkedAt || source.checkedAt}/></small>
        <ListingLinkStatus source={source} url={offer.url}/>
      </li>)}</ul>
      <p className="product-data-note">AliExpress marketplace offers in USD. Store names alone do not establish who made the item. Shipping, tax and duty depend on the variant and address.</p>
    </details> : !makerUrls.size && <>
      {!aliPrices?.pickerOptions?.length && source?.refreshStatus!=='expired' && !source?.marketListings?.length && !tracked.length && !source?.storefrontOffers?.length && !source?.optionRecords?.length && !source?.listingPriceChecks?.length && <p className="product-data-note">{error ? 'The AliExpress price lookup could not finish.' : source ?
        unavailableReason(source) : 'This report has no observed AliExpress listing price.'} {indexStatus}</p>}
      {named.length>0 && <ul className="product-data-offers">{named.slice(0,5).map(link=><li key={link.url}>
        <RecordLink url={link.url}>{link.title}</RecordLink><small className="product-data-note">{link.adCenter ?
          <>Ad Center item · <ListingChecked at={link.adCenter}/> · Promotion expired</> :
          link.provided ? 'Item linked in this chat' : 'Indexed item link'} · Check current price and variant on AliExpress.</small>
        <ListingLinkStatus source={source} url={link.url}/>
      </li>)}</ul>}
      {other.length>0 && <details className="product-data-other"><summary>Other indexed item links ({other.length})</summary>
        <ul className="product-data-offers">{other.map(link=><li key={link.url}><RecordLink url={link.url}>{link.title}</RecordLink></li>)}</ul></details>}
      {search && <RecordLink url={search}>{source?.lowestPriceSearchUrl ? 'Browse AliExpress by price' : 'Search AliExpress'}</RecordLink>}
      <AliExpressListingNotes report={report} query={query}/>
    </>}
    {!busy && offers.length>0 && <AliReferences source={source}/>}
  </>
  if(asComparison)return <div className="ali-comparison" tabIndex={-1}>
    <strong>Other AliExpress offers</strong>
    <small className="product-data-note">For comparison only. Seller location, dispatch or purchase terms need confirmation.</small>
    {content}
  </div>
  return <><tr><th scope="row">AliExpress listings</th><td>
    {board && <MainlandSuppliers board={board} source={source} photoBasis={photoBasis} compare={false}/>}{content}
  </td></tr>{customs}</>
}

function AliChargeRows({capture,report,showEmpty}) {
  const records = capture?.records || []
  return aliMetrics.map(([label,gap,roles])=>{
    const rows = records.filter(row=>roles.some(role=>row.priceRole==='aliexpress-capture-'+role) &&
      (row.priceRole!=='aliexpress-capture-total' || capture.complete))
    if (!rows.length && !showEmpty) return null
    return <tr key={label}><th scope="row">{label}</th><td>{rows.length ? rows.map(row=><Figure key={row.priceRole}
      figure={{row,status:'User-provided',value:row.value}} report={report} compact/>) :
      <div className="product-data-pending"><strong>Checkout evidence needed</strong><p className="product-data-note">{gap}</p></div>}</td></tr>
  })
}

function RetailBoard({rows,similar=false}) {
  return <section className="mp-references price-board" aria-label={similar?'Related eBay listings':'Lowest competitor prices'}>
    {similar?<p>Related eBay listings · The exact option was not confirmed. Excluded from the ranking and profit.</p>:
      <div className="price-board-heading"><span>Lowest US asking price</span><strong>{listingDollars.format(rows[0].price)}</strong></div>}
    <ol>{rows.slice(0,5).map(r=><li key={r.url}>
      <div><RecordLink url={r.url}>{r.title}</RecordLink>
        <small>{r.marketplace||'eBay'}{r.seller?' · '+r.seller:''}{r.shipsFrom && r.shippingUS==null?' · Ships from '+r.shipsFrom:''}
          {' · '}<ListingChecked at={r.checkedAt}/></small>
      </div>
      <div className="mp-sku-price"><strong>{listingDollars.format(r.price)}</strong>
        {r.packQuantity>0 && <small><ListingUnits offer={r}/></small>}
        <ShippingEstimate offer={r}/>
      </div>
    </li>)}</ol>
    {rows.some(r=>r.sourceMethod==='OneFindMe') && <p>eBay via OneFindMe · US shipping estimates cover the country. Final charges depend on the destination.</p>}
  </section>
}

function CompetitorSummaryRow({report={}}) {
  const {result,supplierOnly,display} = useMarketplacePrices()
  const analysis = result?.analysis
  if (supplierOnly || !analysis) return null
  const {retail,zip,country,related,piece:perPiece}=shoppingBoard(result)
  const board=mainlandBoard(result.supplier)
  const sources=result.competitors || []
  if(!analysis.competitorOfferCount && !related.length && !board && !sources.some(s=>s.catalogReferences?.length))return null
  const quote = zip[0]
  const countryLow=country[0]
  const historic=analysis.lowestWithShipping?.comparisonOnly ? null : analysis.lowestWithShipping
  return <tr><th scope="row">Competitor analysis</th><td>
    {board && <AliListingRow report={report} asComparison/>}
    {board && <ChinaStoreRow report={report} asComparison/>}
    {retail.length>0 && <RetailBoard rows={retail}/>}
    <CatalogReferences rows={display?.sorted||[]}/>
    {countryLow && <p className="product-data-note">Lowest eBay item plus published US shipping · <RecordLink url={countryLow.url}>{listingDollars.format(countryLow.priceWithUSShipping)}</RecordLink> before tax and duty.</p>}
    {related.length>0 && <details open={!retail.length||undefined}><summary>Related models on eBay ({related.length})</summary><RetailBoard rows={related} similar/></details>}
    {sources.filter(m=>m.count>0).map(m=>
      <RetailLinkNote key={m.name} offer={m.listings[0]} alternatives={m.listings}/>)}
    {analysis.competitorOfferCount>0 && <details className="product-data-other">
    <summary>Marketplace samples and exclusions</summary>
    {sources.filter(m=>m.count>0).map(m=><div key={m.name}>
      <strong>{m.name}</strong> · {m.count} {m.count===1?'listing':'listings'}{m.sellerCount>0 && <> · {m.sellerCount} {m.sellerCount===1?'seller':'sellers'}</>}
      <div>Median {listingDollars.format(m.median)} across the advertised sample</div>
      {m.partial && m.reason && <small className="product-data-note">{m.reason}</small>}
      {m.priceGap!=null && <div>Price gap {listingDollars.format(m.priceGap)} · {m.priceGapBasis}.</div>}
      <small className="product-data-note">Retail asking prices · <ListingChecked at={m.checkedAt}/></small>
      {m.catalogScope==='US-market' && <small className="product-data-note">U.S. catalog prices. Delivery to this ZIP was not established.</small>}
    </div>)}
    </details>}
    {quote && <div className="product-data-note"><strong>Lowest retail subtotal with shipping</strong> to {quote.shippingPostalCode} · {zip.length} {zip.length===1?'quote':'quotes'}{analysis.defaultDestination && ' · Default destination'}
      <div><RecordLink url={quote.url}>{quote.title}</RecordLink>{' · '}{listingDollars.format(quote.price)}</div>
      <ShippingEstimate offer={quote}/>
      <RetailLinkNote offer={quote}/>
      <details><summary>View shipping evidence</summary>{quote.shippingLocator} · One listed package · <ListingChecked at={quote.checkedAt}/></details>
    </div>}
    {!quote && historic && <div className="product-data-note">Earlier shipping evidence · Excluded from current ranking
      <ShippingEstimate offer={historic}/>
      <details><summary>View shipping evidence</summary><RecordLink url={historic.url}>{historic.title}</RecordLink> · {historic.shippingLocator} · <ListingChecked at={historic.checkedAt}/></details>
    </div>}
    {perPiece && <div className="product-data-note">Lowest retail price per piece with a published count · <RecordLink url={perPiece.url}>{perPiece.title}</RecordLink> · <ListingUnits offer={perPiece}/> before shipping</div>}
    {retail.length>0 && <p className="product-data-note">Asking prices only. Compare pack sizes and options before estimating resale profit.</p>}
  </td></tr>
}

function coveredByLookup(metric,buying) {
  if(!buying)return false
  const {resale,choice,sales,calc}=buying
  if(metric==='completed')return resale?.sale || sales.length>0
  if(metric==='sales')return resale?.sale || sales.length>0 || buying.references.some(r=>r.priceRole==='category-sold-benchmark')
  if(metric==='profit')return buying.transaction || calc?.afterCharges!=null || calc?.delivered && calc.sellingKnown && !calc.blocked
  if(metric==='sellingFees')return buying.transaction || calc?.fee!=null || calc?.estimatedFee
  return choice?.kind==='delivered' && ['supplierPrice','landed','tax','freight','purchaseTax'].includes(metric)
}

function PurchaseRows(){
  const {buying}=useMarketplacePrices()
  return <><ResaleEvidenceRows buying={buying}/><ScenarioRow/><FactoryRow buying={buying}/></>
}

function ScenarioRow(){
  const {buying}=useMarketplacePrices()
  const {calc,choice,inputs,automaticAsk,assumedMargin}=buying||{}
  if(!choice || !calc || calc.blocked || calc.sale==null)return null
  if(buying.transaction)return null
  const usd=n=>listingDollars.format(n)
  return <tr><th scope="row">Resale scenario</th><td>
    <div className="product-data-value-line"><strong>{calc.complete ? usd(calc.contribution)+' contribution per sale':
      calc.afterCharges!=null ? usd(calc.afterCharges)+(calc.estimates?' modeled per order':' after stated costs'):
      usd(Math.abs(calc.room))+(calc.room<0?' above the cost limit':' for remaining costs')}</strong>
      <span className="product-data-state" data-state="context">Scenario</span></div>
    {calc.afterCharges!=null && <p className="product-data-note">{usd(calc.sale)} resale − {usd(choice.amount)} delivered − {usd(calc.fee)} selling fee
      {' '}− {usd(calc.outbound)} outbound{Number(inputs.extras)>0?' − '+usd(inputs.extras)+' other costs':''}. {calc.complete?'':'Additional costs reduce this result.'}</p>}
    <p className="product-data-note">{usd(calc.sale)} resale · {inputs.margin}% {assumedMargin?'illustrative ':''}margin target
      {calc.fee!=null && calc.afterCharges==null && ' · '+usd(calc.fee)+' selling fee'}
      {calc.complete?' · Break-even '+usd(calc.breakEven):' · Still to cover '+calc.missing.join(', ')}</p>
    <details><summary>View calculation</summary>
      <p>Selected price <RecordLink url={choice.row.url}>{usd(choice.amount)} · {choice.row.title}</RecordLink>
        {choice.row.referenceUrl && <> · <RecordLink url={choice.row.referenceUrl}>Price record</RecordLink></>}</p>
      <p>{automaticAsk?'Asking price scenario':buying.automaticSale?'Latest matched sale':'Resale target'} · {usd(calc.sale)} × (1 − {inputs.margin}%) = {usd(calc.ceiling)} total cost limit.</p>
      <p>{calc.complete?'Contribution':calc.afterCharges!=null?'After stated costs':'Remaining allowance'} = {usd(calc.complete || calc.afterCharges!=null?calc.sale:calc.ceiling)} − {usd(calc.fixed)} in selected costs
        {calc.fee!=null && <> − {usd(calc.fee)} selling fee</>}. One package per sale.</p>
      <small className="product-data-note">This scenario uses the buying plan inputs. It does not establish a completed sale or realized profit.</small>
    </details>
  </td></tr>
}

function MerchantPagesRow() {
  const {result,supplierOnly}=useMarketplacePrices()
  if (supplierOnly || !result?.webOffers?.length) return null
  return <tr><th scope="row">Independent stores</th><td>
    <ul className="product-data-offers">{result.webOffers.map(row=><li key={row.url}>
      <div className="product-data-value-line"><strong>{listingDollars.format(row.price)}</strong><RecordLink url={row.url}>{row.title}</RecordLink></div>
      <small className="product-data-note">{row.seller} · <ListingChecked at={row.checkedAt}/> · <ListingUnits offer={row}/></small>
      <details><summary>View evidence</summary>{row.recordLocator}</details>
    </li>)}</ul>
    <p className="product-data-note">USD asking prices on public product pages. Seller location, delivery terms and final charges need separate evidence.</p>
  </td></tr>
}

function ShopifyListingRow() {
  const {result,busy,supplierOnly,query,display} = useMarketplacePrices()
  const source = result?.competitors?.find(item=>item.name==='Shopify')
  if (supplierOnly || !source && !(busy && query)) return null
  const offers = (display?.sorted||[]).filter(offer=>offer.marketplace==='Shopify')
  const renderOffers = entries=><ul className="product-data-offers">{entries.map(offer=><li key={offer.url}>
    <div className="product-data-value-line"><strong>{listingDollars.format(offer.price)}</strong><ShopifyProductLink offer={offer}/></div>
    <ListingStore offer={offer} platform="Shopify"/>
    {offer.comparisonOnly ? <small className="product-data-note">Catalog reference · Seller price unconfirmed</small> :
      <ShippingEstimate offer={offer}/>}
    <small className="product-data-note"><ListingChecked at={offer.checkedAt || source.checkedAt}/></small>
  </li>)}</ul>
  return <tr><th scope="row">Shopify retail listings</th><td>{busy ?
    <span role="status">Checking Shopify retail listings…</span> : offers.length ? <>
      <p className="product-data-note">U.S. retail asking prices in USD, before shipping and tax.</p>
      {renderOffers(offers.slice(0,5))}
      {offers.length>5 && <details className="product-data-other"><summary>{offers.length-5} more Shopify {offers.length===6?'listing':'listings'}</summary>
        {renderOffers(offers.slice(5))}</details>}
    </> : <p className="product-data-note">{source.status==='results' ? 'No matching retail offer had both a price and a product link.' : unavailableReason(source)}</p>}
  </td></tr>
}

const factoryLabels = {
  'manufacturer-declared':'Supplier lists itself as the manufacturer',
  'factory-owner-declared':'Seller declares factory ownership or manufacturing',
  'reseller-declared':'Seller declares wholesale distribution',
  'trading-company':'Supplier lists itself as a trading company',
  'factory-unconfirmed':'Factory status unconfirmed',
}

function FactoryEvidence({record}) {
  const status = factoryLabels[record.manufacturerStatus] || factoryLabels['factory-unconfirmed']
  const evidenceUrl = record.manufacturerUrl || record.supplierRoleEvidence?.recordUrl
  return verifiedURL(evidenceUrl) ? <RecordLink url={evidenceUrl}>{status}</RecordLink> : status
}

function wholesalePrice(record, value = Number(record.price)) {
  if (!Number.isFinite(value) || value<=0 || !/^[A-Z]{3}$/.test(record.currency || '')) return null
  return new Intl.NumberFormat('en-US',{style:'currency',currency:record.currency,
    currencyDisplay:'code',maximumFractionDigits:6}).format(value)
}

const quantityNumber = new Intl.NumberFormat('en-US')

function factoryQuantity(value, unit = 'sale unit') {
  const quantity = Number(value)
  if (!Number.isInteger(quantity) || quantity <= 0) return ''
  const noun = String(unit || 'sale unit').replace(/^[A-Z]{3}\s+per\s+|^one\s+/i,'').trim() || 'sale unit'
  return `${quantityNumber.format(quantity)} ${noun}${quantity===1 || noun.endsWith('s')?'':'s'}`
}

function FactoryMarketChecks({checks}) {
  if (!checks.length) return null
  const links=checks.reduce((total,check)=>total+(check.links?.length || 0),0)
  const retail=checks.reduce((total,check)=>total+(check.retailCount || 0),0)
  const labels={timeout:'Search timed out',error:'Search interrupted',offline:'Offline',skipped:'No public query',
    'no match':'No matching indexed items'}
  return <details className="product-data-other factory-checks">
    <summary>Marketplace checks ({checks.length}) · {retail} retail listings · {links} indexed links</summary>
    <p className="product-data-note">Indexed links are leads. A factory price requires the maker’s own record.</p>
    <ul className="product-data-offers">{checks.map(check=><li key={check.key}>
      <div className="product-data-value-line">
        <strong>{check.name}</strong>
        {verifiedURL(check.searchUrl) && <RecordLink url={check.searchUrl}>Search {check.name}</RecordLink>}
      </div>
      <small className="product-data-note">
        {check.retailCount>0 ? check.retailCount+' retail listings' :
          ['blocked','key missing'].includes(check.catalogStatus)?'Public index only':'No matching catalog prices'}
        {check.storefrontAttempts>0 && <> · {check.storefrontAttempts} storefront checks</>}
        {check.manufacturerRecords>0 && <> · {check.manufacturerRecords} manufacturer offers</>}
        {labels[check.indexStatus] && <> · {labels[check.indexStatus]}</>}
        {check.checkedAt && <> · <ListingChecked at={check.checkedAt}/></>}
      </small>
      {(check.links || []).map(link=><RecordLink key={link.url} url={link.url}>{link.title}</RecordLink>)}
    </li>)}</ul>
  </details>
}

function ChinaStoreRow({report,asComparison=false}) {
  const {result,busy,supplierOnly,photoBasis}=useMarketplacePrices()
  const sample=result?.chinaStores
  if (report.direction!=='CN_US' || supplierOnly || !sample || busy || Boolean(result.supplier?.chinaSourcing)!==asComparison) return null
  const stores=storeOffers(result).filter(r=>!asComparison || r.platform!=='AliExpress')
  if(asComparison && !stores.length)return null
  const quote=stores.find(row=>row.total!=null)
  const ali=result.supplier
  const content=<>
    {quote && <div className="product-data-value-line">
      <strong>{listingDollars.format(quote.total)}</strong>
      <span className="product-data-state" data-state="context">{quote.duty==='included'
        ? (asComparison?'Lowest competitor delivery estimate · Shipping, tax and duty included':'Lowest delivered estimate · Shipping, tax and duty included')
        : quote.duty==='domestic' ? 'Estimated total if shipped within the US'
        : 'Lowest subtotal · Shipping and sales tax included'}</span>
    </div>}
    <small className="product-data-note">
      {sample.defaultDestination?'Default destination · ':''}{sample.postalCode==='97201'?'Portland, OR ':''}{sample.postalCode || 'No delivery ZIP'}
      {sample.quantity===1?' · One listed package':' · '+sample.quantity+' ordered'}
      {photoBasis && ' · Possible photo matches'}
    </small>
    {!asComparison && <small className="product-data-note">AliExpress first · {ali?.listingPriceChecks?.length?'Listing price checked separately · Import charges unconfirmed':
      ali?.status==='key missing'?'Public sources checked · Official affiliate feed inactive':
      ali?.chinaListings?.length?'Mainland store located':'No confirmed mainland store price'}</small>}
    {stores.length ? <>
      {asComparison && quote && <small className="product-data-note"><RecordLink url={quote.offer.url}>{quote.store} · {quote.offer.title}</RecordLink>
        {' · '}<ListingChecked at={quote.offer.checkedAt}/>{!quote.offer.dispatchEvidence?.recordLocator && ' · Dispatch warehouse unconfirmed'}</small>}
      <details open={!asComparison||undefined}><summary>Store offers and evidence ({stores.length})</summary>
      <ul className="product-data-offers" aria-label="Store offers">{stores.map(({store,platform,offer,total,duty})=>
        <li key={offer.url}>
          <div className="product-data-value-line"><strong>{store}</strong>
            <span className="product-data-state" data-state="context">{platform}</span>
            {stores.length>1 && total!=null && <strong>{listingDollars.format(total)} {duty==='included'?'delivered estimate':'subtotal'}</strong>}
          </div>
          <RecordLink url={offer.url}>{offer.title}</RecordLink>
          {asComparison && <small className="product-data-note">{offer.shipsFromCountry==='CN' && offer.dispatchEvidence?.recordLocator?
            'China dispatch available':'Dispatch warehouse unconfirmed'}</small>}
          <div className="product-data-note">Item {listingDollars.format(offer.price)}
            {offer.shippingEstimate!=null && <> + shipping {listingDollars.format(offer.shippingEstimate)}</>}
            {total!=null && <> + sales tax {listingDollars.format(offer.salesTax)}</>}
          </div>
          {offer.shippingService && <small className="product-data-note">{offer.shippingService}</small>}
          {offer.storeLocation.officeNote && <small className="product-data-note">{offer.storeLocation.officeNote}</small>}
          {total==null && <small className="product-data-note">{offer.shippingEstimate==null ?
            'No shipping quote for this order.' : 'Sales tax has not been confirmed for this order.'}</small>}
          {total!=null && <small className="product-data-note">
            {duty==='included' ? 'Duty included in the quoted price.' :
              duty==='domestic' ? <>No buyer import duty if fulfilled from <RecordLink url={offer.dutyEvidence.stockUrl}>US stock</RecordLink>. Confirm dispatch before ordering.</> :
              duty==='checkout' ? 'Duty included at checkout. The final checkout amount may differ from the subtotal.' :
              'Duty not confirmed. This subtotal excludes any additional import charges.'}
            {duty!=='unknown' && <> <RecordLink url={offer.dutyEvidence.recordUrl}>
              {offer.dutyEvidence.basis==='service'?'Delivery option':'Shipping policy'}</RecordLink></>}
          </small>}
          <small className="product-data-note"><RecordLink url={offer.storeLocation.recordUrl}>Mainland China location</RecordLink>
            {offer.storeLocation.basis==='dated-location' && ' · Previously checked'}
            {' · '}<ListingChecked at={offer.checkedAt}/></small>
          <details className="product-data-other"><summary>View evidence</summary>
            <p className="product-data-note">{offer.storeLocation.recordLocator} · <ListingChecked at={offer.storeLocation.checkedAt}/></p>
            {offer.storeLocation.companyUrl && <p className="product-data-note"><RecordLink url={offer.storeLocation.companyUrl}>Company in China</RecordLink></p>}
            {offer.categoryEvidence && <p className="product-data-note">{offer.categoryEvidence.recordLocator}
              {' '}<RecordLink url={offer.categoryEvidence.recordUrl}>Brand guide</RecordLink>
              {' · '}<ListingChecked at={offer.categoryEvidence.checkedAt}/></p>}
            {offer.shippingLocator && <p className="product-data-note">{offer.shippingLocator}</p>}
            {offer.storeLocation.policyNote && <p className="product-data-note">{offer.storeLocation.policyNote}
              {' '}<RecordLink url={offer.storeLocation.shippingPolicy}>Merchant terms</RecordLink>
              {' · '}<ListingChecked at={offer.dutyEvidence?.checkedAt || offer.storeLocation.checkedAt}/></p>}
            {total!=null && <p className="product-data-note"><RecordLink url={offer.taxEvidence.recordUrl}>{offer.taxEvidence.sourceName}</RecordLink>
              {' · '}{offer.taxEvidence.recordLocator} · <ListingChecked at={offer.taxEvidence.checkedAt}/></p>}
          </details>
        </li>)}</ul>
      </details>
      <p className="product-data-note">{asComparison?stores.length:sample.storeCount} mainland {(asComparison?stores.length:sample.storeCount)===1?'store':'stores'} matched.
        {' '}One offer per store. Package sizes and variants may differ.
        {quote && quote.duty!=='included' && ' No duty-inclusive total confirmed.'}</p>
      {sample.dutySearch?.requested>0 && <small className="product-data-note">
        {sample.dutySearch.completed} of {sample.dutySearch.requested} extra searches completed for duty-inclusive offers.
      </small>}
      {result.competitors?.some(source=>source.excludedConflicts>0) &&
        <p className="product-data-note">Conflicting prices for the same variant were excluded.</p>}
    </> : <p className="product-data-note">No current offer had a confirmed mainland China seller location.
      {sample.checkedDomains>0 && <> Checked {sample.checkedDomains} storefronts.</>}</p>}
  </>
  if(asComparison)return <div className="ali-comparison"><strong>Other marketplaces · Mainland sellers</strong>{content}</div>
  return <tr><th scope="row">China stores</th><td>{content}</td></tr>
}

function ManufacturerPricing({report}) {
  const {result,supplierOnly,buying}=useMarketplacePrices()
  if (report.direction!=='CN_US' || supplierOnly || report.priceSearch?.supplierOnly) return null
  const makers=buying?.factories?.catalog || result?.manufacturers
  const checks=makers?.marketChecks || []
  const pricing=makers?.directPricing
  const eligible = row=>verifiedURL(row.url) && row.quantity>0 && row.priceLow>0 && row.goodsLow>0 && row.checkedAt
  const offers=(pricing?.offers || []).filter(eligible)
  const guides=(pricing?.guides || []).filter(eligible)
  const partial=(makers?.priceGuides || []).filter(row=>row.manufacturerStatus==='factory-owner-declared' &&
    row.supplierRoleEvidence && row.checkedAt && !row.minOrderQuantity && row.priceLow>0 && row.currency && verifiedURL(row.url))
  if (!offers.length && !guides.length && !checks.length && !partial.length) return null
  const render=(row,index)=>{
    const guide=row.basis==='published-guide'
    const range=(low,high)=>wholesalePrice(row,Number(low))+(Number(high)>Number(low)?' – '+wholesalePrice(row,Number(high)):'')
    const label=guide?'Factory guide':row.supplierCount>1?'Lowest of '+row.supplierCount+' comparable manufacturers':'Manufacturer offer'
    const floor=row.minimumBasis!=='price-tier' && row.minOrderQuantity>0 ? row.minOrderQuantity :
      row.basis==='merchant-minimum'?row.quantity:null
    return <li key={row.url+index}>
      <div className="product-data-value-line"><strong>{range(row.priceLow,row.priceHigh)} per {row.unit}</strong>
        <strong className="factory-floor">{floor?'MOQ '+factoryQuantity(floor,row.unit):'MOQ not published'}</strong>
        <span className="product-data-state" data-state="context">{label}</span></div>
      <RecordLink url={row.url}>{row.supplier} · {row.title}</RecordLink>
      {row.marketplaceUrl && <RecordLink url={row.marketplaceUrl}>View {row.platform} item</RecordLink>}
      <small className="product-data-note">
        {row.basis==='requested'?'Requested order':floor?'Minimum order':row.basis==='single-offer'?'Listed quantity':'Published tier'}
        {Number(floor)!==Number(row.quantity) && <> · {factoryQuantity(row.quantity,row.unit)}</>} · {guide?'Indicative goods subtotal':'Goods subtotal'} <strong>{range(row.goodsLow,row.goodsHigh)}</strong>
      </small>
      {row.terms && <small className="product-data-note">{row.terms}</small>}
      <small className="product-data-note"><FactoryEvidence record={row}/> · <ListingChecked at={row.checkedAt}/></small>
      <details className="product-data-other"><summary>View evidence</summary>
        <p className="product-data-note">{row.recordLocator}</p>
        {row.minOrderEvidence?.locator && <p className="product-data-note">MOQ · {row.minOrderEvidence.locator}</p>}
        {row.publishedDate && <p className="product-data-note">Published {row.publishedDate}</p>}
      </details>
    </li>
  }
  return <tr><th scope="row">Factory price &amp; MOQ</th><td>
    {offers.length+guides.length>0 ? <>
      <ul className="product-data-offers" aria-label="Manufacturer price comparison">{offers.map(render)}{guides.map(render)}</ul>
      <p className="product-data-note">Goods only. Freight, duty and tax are separate. Compare the same variant, unit and order terms.</p>
    </> : partial.length ? <><FactoryPriceGuide guide={partial[0]}/><small className="product-data-note">MOQ not published for this listing.</small></> :
      <p className="product-data-note">{makers?.orderQuantity ? 'No published factory price covered this order quantity.' :
        'No matching factory price and minimum order were confirmed together.'} Retail offers are shown separately.</p>}
    <FactoryMarketChecks checks={checks}/>
  </td></tr>
}

function WholesaleOffer({offer,checkedAt,orderQuantity}) {
  const minimum = Number(offer.tierMinQuantity)
  const maximum = Number(offer.tierMaxQuantity)
  const count = n=>quantityNumber.format(n)
  const lot = (offer.salesUnit || offer.unit || '').replace(/^[A-Z]{3}\s+per\s+/,'').trim()
  let tier = 'Not specified'
  if (minimum>0) {
    tier = count(minimum)+(maximum>=minimum ? maximum===minimum ? '' : '–'+count(maximum) : '+')
  } else if (maximum>0) tier = 'Up to '+count(maximum)
  const minOrder = Number(offer.minOrderQuantity)
  const outsideTier = orderQuantity>0 && (orderQuantity<Math.max(minimum,minOrder) || maximum>0 && orderQuantity>maximum)
  return <li>
    <div className="product-data-value-line"><strong>{wholesalePrice(offer)}{lot && ' per '+lot}</strong><RecordLink url={offer.url}>{offer.title}</RecordLink></div>
    <small className="product-data-note">{[...new Set([offer.supplier,offer.platform || offer.sourceName,offer.market || offer.country].filter(Boolean))].join(' · ')}</small>
    <dl className="product-data-offer-terms">
      <dt>Price tier</dt><dd>{tier}{lot && (minimum>0 || maximum>0) && ' ('+lot+')'}</dd>
      <dt>Minimum order</dt><dd>{minOrder>0 ? count(minOrder)+(lot?' ('+lot+')':'') : 'Not specified'}</dd>
      {Number(offer.packQuantity)>0 && <><dt>Pack size</dt><dd>{count(offer.packQuantity)} {Number(offer.packQuantity)===1?'item':'items'} per package</dd></>}
      {offer.appliesToQuantity === true && !outsideTier && orderQuantity>0 && <>
        <dt>Merchandise subtotal</dt><dd>{wholesalePrice(offer,Number(offer.price)*orderQuantity)} for {count(orderQuantity)} {orderQuantity===1?'sale unit':'sale units'}</dd>
      </>}
    </dl>
    {outsideTier && <small className="product-data-note">This tier does not cover the requested quantity of {count(orderQuantity)}.</small>}
    <small className="product-data-note"><FactoryEvidence record={offer}/></small>
    {offer.terms && <small className="product-data-note">{offer.terms}</small>}
    <small className="product-data-note"><ListingChecked at={offer.checkedAt || checkedAt}/></small>
  </li>
}

function DeliveredFactoryOffer({offer, label, quantity: fallbackQuantity}) {
  const price = amount=>{
    if (!['string','number'].includes(typeof amount) || String(amount).trim()==='') return null
    return Number(amount)===0 && offer.currency==='USD' ? 'USD 0.00' : wholesalePrice(offer,Number(amount))
  }
  const total = price(offer.totalAmount)
  const bundle = price(offer.bundledTotalAmount)
  const quantity = offer.quantity ?? offer.orderQuantity ?? fallbackQuantity
  const orderSize = factoryQuantity(quantity, offer.unit)
  const records = [['Delivered total',offer.totalEvidence],['Goods',offer.goodsEvidence],['Shipping',offer.freightEvidence],
    ['Import charges',offer.importEvidence],['Purchase tax',offer.taxEvidence]]
  return <li>
    <div className="product-data-value-line">
      {total && <strong>{total}</strong>}<RecordLink url={offer.url}>{offer.title}</RecordLink>
    </div>
    <small className="product-data-note">{[label,offer.supplier].filter(Boolean).join(' · ')}</small>
    <dl className="product-data-offer-terms">
      {orderSize && <><dt>Quote quantity</dt><dd>{orderSize}{offer.minimumBasis==='lowest-published-tier' && ' · Lowest published tier'}</dd></>}
      {total && Number(quantity)>1 && <><dt>Delivered per sale unit</dt><dd>{price(Number(offer.totalAmount)/quantity)}</dd></>}
      {price(offer.goodsAmount) && <><dt>Goods</dt><dd>{price(offer.goodsAmount)}</dd></>}
      {bundle && !total && <><dt>Published bundle</dt><dd>{bundle}</dd></>}
      <dt>Shipping</dt><dd>{offer.shippingIncluded ? 'Included in total' : price(offer.shippingAmount) || 'Not published'}
        {offer.shippingName && ' · '+offer.shippingName}</dd>
      <dt>Import duty and tax</dt><dd>{offer.importEvidence ? 'Included by seller' : 'Not published for this shipment'}</dd>
      <dt>Purchase tax</dt><dd>{offer.purchaseTaxIncluded ? 'Included by seller' : price(offer.purchaseTaxAmount) || 'Not published for this shipment'}</dd>
    </dl>
    {offer.conditional && total && <small className="product-data-note">Published shipping terms applied. Confirm the total at checkout.</small>}
    {records.some(([,record])=>record?.url) && <details className="product-data-other"><summary>View delivery evidence</summary>
      <ul>{records.filter(([,record])=>record?.url).map(([type,record])=><li key={type}>
        <RecordLink url={record.url}>{type} record</RecordLink>
        {record.locator && <small className="product-data-note">{record.locator}</small>}
        <small className="product-data-note"><ListingChecked at={record.checkedAt}/></small>
      </li>)}</ul>
    </details>}
    <small className="product-data-note"><ListingChecked at={offer.checkedAt}/></small>
  </li>
}

function factoryQuoteKey(offer) {
  return [offer.url,offer.title,offer.quantity,offer.shippingName].join('|')
}

function FactoryDeliveredRow({delivery,resellers,busy}) {
  if (!delivery && !busy) return null
  const destination = delivery?.postalCode === '97201' ? 'Portland, OR 97201' : delivery?.postalCode && 'ZIP '+delivery.postalCode
  const atMinimum = delivery?.mode === 'minimum-order'
  const lowest = delivery?.lowest
  const matches = lowest ? [lowest,...(delivery.matches || []).filter(offer=>factoryQuoteKey(offer)!==factoryQuoteKey(lowest))] : delivery?.matches || []
  const partial = delivery?.partial || []
  const quoted = new Set([...matches,...partial].map(offer=>`${offer.url}|${offer.quantity}`))
  const minimums = (delivery?.minimumOrders || []).filter(offer=>offer.title && verifiedURL(offer.url) &&
    factoryQuantity(offer.quantity,offer.unit) && !quoted.has(`${offer.url}|${offer.quantity}`))
  const scope = atMinimum ? 'Supplier minimum orders' : factoryQuantity(delivery?.quantity)
  return <tr><th scope="row">Factory delivered price</th><td>{busy ?
    <span role="status">Checking factory shipping, duties and tax…</span> : <>
      {destination && <p className="product-data-note">{[destination,scope].filter(Boolean).join(' · ')}</p>}
      {matches.length ? <ul className="product-data-offers" aria-label="Verified factory delivery">{matches.map(offer=>{
        const label = offer===lowest ? 'Lowest verified order total' : offer.comparedOffers>1 ?
          `Lowest of ${offer.comparedOffers} verified offers for this variant` : 'Verified delivered factory offer'
        return <DeliveredFactoryOffer key={factoryQuoteKey(offer)} offer={offer} label={label} quantity={delivery.quantity}/>
      })}</ul> : <p className="product-data-note">{!destination ? 'A U.S. ZIP code is needed to match an exact delivery rate.' :
        atMinimum ? 'No public factory record confirms a duty-paid total at its minimum order.' :
        'No public factory offer confirmed the item price, shipping and all taxes for this order.'}</p>}
      {partial.length>0 && <details className="product-data-other" open={!matches.length || undefined}><summary>Factory offers with partial delivery data</summary>
        <ul className="product-data-offers">{partial.map(offer=><DeliveredFactoryOffer key={factoryQuoteKey(offer)} offer={offer} quantity={delivery.quantity}/>)}</ul>
      </details>}
      {atMinimum && minimums.length>0 && <details className="product-data-other" open={!matches.length || undefined}>
        <summary>Published minimum orders ({minimums.length})</summary>
        <ul className="product-data-offers">{minimums.map(offer=><li key={`${offer.url}|${offer.title}|${offer.quantity}`}>
          <RecordLink url={offer.url}>{offer.title}</RecordLink>
          <small className="product-data-note">{factoryQuantity(offer.quantity,offer.unit)} · {offer.minimumBasis==='lowest-published-tier' ?
            'Lowest published tier' : 'Minimum order'}{offer.supplier && ' · '+offer.supplier}</small>
          {offer.terms && <small className="product-data-note">{offer.terms}</small>}
          <small className="product-data-note"><ListingChecked at={offer.checkedAt}/></small>
        </li>)}</ul>
      </details>}
      {resellers?.length>0 && <div><p className="product-data-note">Reseller delivery alternatives</p>
        <ul className="product-data-offers" aria-label="Reseller delivery alternatives">{resellers.map(offer=><DeliveredFactoryOffer
          key={factoryQuoteKey(offer)} offer={offer} label="Reseller"/>)}</ul></div>}
    </>}</td></tr>
}

function FactoryPriceGuide({guide,orderQuantity,firstTier}) {
  const format = value=>guide.currency ? wholesalePrice(guide,Number(value)) :
    guide.displayCurrency==='$' && Number(value)>0 ? '$'+Number(value).toLocaleString('en-US',{minimumFractionDigits:2}) : null
  const low = format(guide.priceLow)
  const high = format(guide.priceHigh)
  const minimum = Number(guide.minOrderQuantity)
  if (!low || !guide.title || !verifiedURL(guide.url)) return null
  return <>
    <div className="product-data-value-line"><strong>{low}{high && high!==low && '–'+high}{guide.unit && ' per '+guide.unit}</strong>
      {!firstTier && <RecordLink url={guide.url}>{guide.title}</RecordLink>}</div>
    {!firstTier && <small className="product-data-note">{guide.supplier} · Published price guide{!guide.currency && ' · Currency code unlisted'}</small>}
    {!firstTier && <small className="product-data-note"><FactoryEvidence record={guide}/>
      {guide.publishedDate && ' · Published '+guide.publishedDate}</small>}
    {guide.recordLocator && <small className="product-data-note">{guide.recordLocator}</small>}
    {minimum>0 && <small className="product-data-note">{firstTier || guide.minimumBasis==='price-tier' ? 'Tier starts at ' : 'Minimum '}{factoryQuantity(minimum,guide.unit)}
      {orderQuantity>0 && minimum>orderQuantity && ' · Above requested quantity'}</small>}
    {guide.terms && guide.terms!==firstTier?.terms && <small className="product-data-note">{guide.terms}</small>}
    {guide.checkedAt!==firstTier?.checkedAt && <small className="product-data-note"><ListingChecked at={guide.checkedAt}/></small>}
  </>
}

function FactoryPriceGuides({guides,orderQuantity,atMinimum}) {
  const grouped = new Map()
  guides.forEach((guide,index)=>{
    const key = atMinimum && Number(guide.minOrderQuantity)>0 ? JSON.stringify([
      guide.url,guide.title,guide.unit,guide.currency || guide.displayCurrency,guide.supplier,
    ]) : String(index)
    if (!grouped.has(key)) grouped.set(key,[])
    grouped.get(key).push(guide)
  })
  return <ul className="product-data-offers" aria-label="Factory price guides">{Array.from(grouped,([key,group])=>{
    group.sort((a,b)=>a.minOrderQuantity-b.minOrderQuantity)
    const lowest = Number(group[0].minOrderQuantity)
    const primary = group.length===1 ? group : group.filter(guide=>Number(guide.minOrderQuantity)===lowest)
    const tiers = group.slice(primary.length)
    return <li key={key}>
      {primary.map((guide,index)=><FactoryPriceGuide key={index} guide={guide} orderQuantity={orderQuantity}/>)}
      {tiers.length>0 && <details className="product-data-other"><summary>Higher quantity price tiers ({tiers.length})</summary>
        <ul className="product-data-offers">{tiers.map((guide,index)=><li key={index}><FactoryPriceGuide guide={guide} firstTier={group[0]}/></li>)}</ul>
      </details>}
    </li>
  })}</ul>
}

function ManufacturerSourcingRow({report}) {
  const {result,busy,supplierOnly,query,buying} = useMarketplacePrices()
  const source = buying?.factories?.catalog || result?.manufacturers
  if (supplierOnly || report.direction!=='CN_US' || !source && !(busy && query)) return null
  const offers = (source?.offers || []).filter(offer=>offer.title && verifiedURL(offer.url) && wholesalePrice(offer) &&
    !(Date.parse(offer.expiresAt)<=Date.now()))
  const guides = source?.priceGuides || []
  const direct = offers.filter(offer=>offer.manufacturerStatus==='manufacturer-declared')
  const remainder = offers.filter(offer=>offer.manufacturerStatus!=='manufacturer-declared')
  const atMinimum = source?.delivery?.mode === 'minimum-order'
  const requestedQuantity = atMinimum ? null : Number(source?.orderQuantity)
  const pricedUrls = new Set(offers.map(offer=>offer.url))
  const leads = (source?.leads || []).filter(lead=>lead.title && verifiedURL(lead.url) && !pricedUrls.has(lead.url))
  return <>
    <tr><th scope="row">Manufacturer sourcing</th><td>{busy ?
    <span role="status">Checking wholesale listings and factory records…</span> : <>
      {direct.length>0 && <><p className="product-data-note">Manufacturer asking prices for the stated quantity tiers.</p>
        <ul className="product-data-offers" aria-label="Wholesale offers">{direct.map((offer,i)=>
          <WholesaleOffer key={[offer.url,offer.tierMinQuantity,i].join('|')} offer={offer}
            checkedAt={source.checkedAt} orderQuantity={requestedQuantity}/>)}</ul></>}
      {!offers.length && <p className="product-data-note">{source.status==='offline' ? 'Live supplier research is turned off.' :
        ['unavailable','timeout'].includes(source.status) ? 'The wholesale lookup could not finish.' :
        guides.length ? 'Published factory prices and minimum order quantities.' :
        'The supplier search returned no current wholesale price for a matching product.'}</p>}
      {guides.length>0 && <FactoryPriceGuides guides={guides} orderQuantity={requestedQuantity} atMinimum={atMinimum}/>}
      {remainder.length>0 && <details className="product-data-other" open={!direct.length || undefined}>
        <summary>Other wholesale sellers ({remainder.length}) · Product manufacturer unconfirmed</summary>
        <ul className="product-data-offers" aria-label="Other wholesale sellers">{remainder.map((offer,i)=>
          <WholesaleOffer key={offer.url+i} offer={offer} checkedAt={source.checkedAt} orderQuantity={requestedQuantity}/>)}</ul>
      </details>}
      {leads.length>0 && <details className="product-data-other" open={!offers.length || undefined}><summary>Supplier leads ({leads.length})</summary>
        <ul className="product-data-offers">{leads.map(lead=><li key={lead.url}><RecordLink url={lead.url}>{lead.title}</RecordLink>
          <small className="product-data-note">{[lead.supplier,lead.platform].filter(Boolean).join(' · ')}</small>
          <small className="product-data-note"><FactoryEvidence record={lead}/></small>
          {lead.terms && <small className="product-data-note">{lead.terms}</small>}
          <small className="product-data-note"><ListingChecked at={lead.checkedAt || source.checkedAt}/></small>
        </li>)}</ul></details>}
      {source?.searchUrl && <RecordLink url={source.searchUrl}>Search wholesale suppliers</RecordLink>}
    </>}</td></tr>
    <FactoryDeliveredRow delivery={source?.delivery} resellers={source?.resellerOffers} busy={busy}/>
  </>
}

function AliExpressProductData({report,exclusive}) {
  const capture = report.aliexpressCapture
  const records = capture?.records || []
  const context = report.investmentContext || {}
  const quantity = records.length && capture.quantity ? capture.quantity : report.economicInputs?.quantity || 1
  const caption = exclusive ? 'Product data' : 'AliExpress product data'
  const destination = context.deliveryDestination || capture?.destination
  const identify = records.length ? [report.title === capture.variant ? null : capture.variant, capture.seller].filter(Boolean).join(' · ') : ''
  return <table className="product-data" aria-label={caption}>
    <caption>{caption}</caption>
    <colgroup><col className="product-data-key"/><col/></colgroup>
    <thead><tr><th scope="col">Metric</th><th scope="col">Result and evidence</th></tr></thead>
    <tbody>
      <tr><th scope="row">Product</th><td><strong>{report.title}</strong>{identify && <small className="product-data-note">{identify}</small>}</td></tr>
      <tr><th scope="row">Order quantity</th><td>{context.quantityUnconfirmed ? <strong>One order quantity needed</strong> : <>
        <strong>{quantity} {quantity===1?'unit':'units'}</strong>{(context.quantityAssumed === true ||
          !records.length && report.economicInputs?.quantity == null) && <small className="product-data-note">Assumed when quantity is blank.</small>}</>}</td></tr>
      <tr><th scope="row">Delivery destination</th><td>{destination || 'Delivery destination unspecified'}</td></tr>
      <AliListingRow report={report}/>
      <AliChargeRows capture={capture} report={report} showEmpty/>
    </tbody>
  </table>
}

// This table needs only the independent marketplace response. A longer research
// job can still be running, or may have failed after a successful price check.
export function PricePreview({search}) {
  const {result,busy}=useMarketplacePrices()
  if (!search?.query || !result) return null
  const report={title:search.query,direction:search.direction || 'CN_US',priceSearch:search}
  return <table className="product-data" aria-label="Product data">
    <caption>Product data</caption>
    <colgroup><col className="product-data-key"/><col/></colgroup>
    <thead><tr><th scope="col">Metric</th><th scope="col">Result and evidence</th></tr></thead>
    <tbody>
      <tr><th scope="row">Product</th><td>{search.query}</td></tr>
      <AliListingRow report={report}/>
      {!search.supplierOnly && <PurchaseRows/>}
      {!search.supplierOnly && <CompetitorSummaryRow report={report}/>}
      <MerchantPagesRow/>
    </tbody>
  </table>
}

export default function ProductDataTable({report, compact = false, calculatorInputs, aliasCheckout = false}) {
  const {buying,display}=useMarketplacePrices()
  const exclusive = report.sourceScope === 'aliexpress-only' || report.priceSearch?.supplierOnly || report.productEvidence?.aliexpress?.storefrontOnly
  if (aliasCheckout || exclusive) return <AliExpressProductData report={report} exclusive={exclusive}/>
  if (report.productQueryScope) return <FocusedProductData scope={report.productQueryScope} report={report} compact={compact}/>
  const inputs=activeInputs(report,report.direction)
  const dossier = report.productEvidence || report.investmentContext?.dossier || {}
  const rows = currentRetailEvidence(productMetricRows([...(report.sections || []).flatMap(group=>group.items || []),
    ...(dossier.observations || []), ...(dossier.facts || [])].filter(Boolean),report),display)
  const saved=report.direction==='CN_US' && !display?.minima.length && savedPriceDisplay(rows).minima
  const figures=productFigures(report,inputs,calculate(inputs),rows)
  const quantity=inputs.quantity
  const capture=report.aliexpressCapture
  const assumed = !report.economics && (report.investmentContext?.quantityAssumed === true || report.inputSources?.quantity?.assumed === true)
  return <table className="product-data" aria-label="Product data">
    <caption>Product data</caption>
    <colgroup><col className="product-data-key"/><col/></colgroup>
    <thead><tr><th scope="col">Metric</th><th scope="col">Result and evidence</th></tr></thead>
    <tbody>
      {saved?.length>0 && <tr><th scope="row">Retail price</th><td><LowestPrices minima={saved} saved/></td></tr>}
      {Number(quantity) > 0 && <tr>
        <th scope="row">Order quantity</th>
        <td><div className="product-data-value-line"><strong>{quantity} {Number(quantity) === 1 ? 'unit' : 'units'}</strong>
          <span className="product-data-state" data-state="context">{assumed ? 'Assumed' : 'Order input'}</span></div>
          {assumed && <p className="product-data-note">Used when you leave quantity blank.</p>}
        </td>
      </tr>}
      <AliListingRow report={report}/>
      <PurchaseRows/>
      <ChinaStoreRow report={report}/>
      <ManufacturerPricing report={report}/>
      <CompetitorSummaryRow report={report}/>
      <MerchantPagesRow/>
      <ManufacturerSourcingRow report={report}/>
      <ShopifyListingRow/>
      {compact ? <CompactRows figures={figures} report={report} calculatorInputs={calculatorInputs} rows={rows}/> : Object.entries(metricLabels).map(([metric,label])=>{
        const items = figures.get(metric) || []
        if(!items.length && coveredByLookup(metric,buying))return null
        if (['origin', 'orderMinimum', 'itemSpecs', 'alternateSellers', 'wholesaleDeliveries', 'outbound', 'auction',
          'auctionReference', 'cameraArchive', 'retailDelivered', 'purchaseTax', 'resaleCostFloor'].includes(metric) && !items.length) return null
        if (metric === 'chinaPrice' && report.direction !== 'CN_US' && !items.length) return null
        if (metric === 'usPrice' && !items.length && !report.productEvidence?.attempts?.some(check => check.sourceName === 'US retail source-market search')) return null
        const missing = !items.some(figure => completeFigure(metric,figure)) && missingFigure(report,metric,items,rows)
        return <tr key={metric}><th scope="row">{label}</th><td>
          {items.map(figure=><Figure key={figure.key} figure={figure} report={report}/>)}
          {missing && <div className="product-data-pending">
            {!items.length && <strong>{missing[0]}</strong>}
            <p className="product-data-note">{(items.length && partialGaps[metric]) || missing[1]}</p>
          </div>}
        </td></tr>
      })}
    </tbody>
    {capture?.records?.length > 0 && <tbody>
      <tr><th scope="rowgroup" colSpan="2">AliExpress checkout · {capture.seller} · {capture.variant}
        {capture.destination && <small> · {capture.destination}</small>}</th></tr>
      <AliChargeRows capture={capture} report={report}/>
    </tbody>}
  </table>
}

function FocusedProductData({scope,compact,report}) {
  const price = scope.metric === 'price'
  const title = price ? 'Current asking prices' : scope.metric === 'completed' ? 'Completed sale prices' : 'Sold count'
  const records = (scope.items || []).filter(row => (row.status === 'sourced' ||
    scope.metric === 'sales' && row.priceRole === 'documented-completed-sales' && row.status === 'calculated') &&
    !['Future-dated', 'Expired', 'Unconfirmed record', 'Conflicting reports', 'Research reference'].includes(stateFor(row)) &&
    (!price || !uncertainStates.has(stateFor(row))))
  return <section className="product-query-scope" aria-label={title}>
    <h3>{title}</h3>
    <p>{scope.scope} · {scope.window} ({scope.timeZone})</p>
    {records.length > 0 && <p>{scope.summary}</p>}
    <table className="product-data" aria-label={title}>
      <thead><tr><th scope="col">Publisher record</th><th scope="col">Result and evidence</th></tr></thead>
      <tbody>{price && scope.scope === 'seller markets checked' && report.priceSearch?.query && <>
        <AliListingRow report={report}/><ManufacturerPricing report={report}/><CompetitorSummaryRow report={report}/><MerchantPagesRow/><ManufacturerSourcingRow report={report}/><ShopifyListingRow/></>}
        {records.length ? (compact ? records.slice(0,1) : records).map((row,index)=><tr key={`${row.recordLocator}-${index}`}>
        <th scope="row">{row.label}</th>
        <td><Figure figure={{row,value:row.value,status:stateFor(row)}} compact={compact}/>
          {compact && <OtherRecords items={records.slice(1).map((entry,index)=>({
            row:entry,value:entry.value,status:stateFor(entry),key:`${entry.recordLocator}-${index}`,
          }))}/>}
        </td>
      </tr>) : <tr><th scope="row">{title}</th><td>{scope.empty}</td></tr>}</tbody>
    </table>
  </section>
}
