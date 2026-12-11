import {activeInputs,calculate} from './economics'
import {FigureEvidence} from './FigureEvidence'
import { EvidencePanel, verifiedURL } from './EvidencePanel'
import {compactProductFigures} from './productMetricSummary.js'
import {RecordLink} from './RecordLink.jsx'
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
  chinaPrice: ['No mainland China offer verified', 'The search could not confirm a listing for the same brand and variant in mainland China.'],
  usPrice: ['No US retail offer verified', 'The public records checked did not establish an active US offer for this exact item.'],
  price: ['No current price verified', 'The available records do not establish a current price for the exact product.'],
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
  if (row.priceRole === 'shop-catalog-price-reference') scope.push('Seller page unconfirmed')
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

function productFigures(report, inputs, result) {
  const dossier = report.productEvidence || report.investmentContext?.dossier || {}
  const rows = [...(report.sections || []).flatMap(group => group.items || []), ...(dossier.observations || []), ...(dossier.facts || [])]
    .filter(Boolean)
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

function missingFigure(report, metric, figures) {
  const attempts = report.productEvidence?.attempts || []
  const rows = (report.sections || []).flatMap(section => section.items || [])
  if (metric === 'completed' && [...rows, ...figures.map(figure=>figure.row)].some(row => row.priceRole === 'marketplace-comparable-sale' || row.comparisonOnly)) {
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

function CompactRows({figures,report,calculatorInputs}) {
  const selected = compactProductFigures(figures,report,calculatorInputs)
  return [...selected].map(([metric,{main,visible=[],other,conflict}])=>{
    if (!main && !visible.length && !other.length && !compactRequired.has(metric)) return null
    const expectedGap = !main && (!visible.length || visibleExactGaps.has(metric))
    const gap = expectedGap && (metric === 'profit' && visible.length
      ? ['Net for the selected purchase is unconfirmed', 'The displayed figures apply to their linked offers and price assumptions.']
      : missingFigure(report,metric === 'supplierPrice' ? report.direction === 'CN_US' ? 'chinaPrice' : 'usPrice' : metric,[...visible,...other]))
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

function AliExpressProductData({report}) {
  const capture = report.aliexpressCapture
  const records = capture?.records || []
  const context = report.investmentContext || {}
  const quantity = records.length && capture.quantity ? capture.quantity : report.economicInputs?.quantity || 1
  const caption = report.sourceScope === 'aliexpress-only' ? 'Product data' : 'AliExpress product data'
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
      <AliChargeRows capture={capture} report={report} showEmpty/>
    </tbody>
  </table>
}

export default function ProductDataTable({report, compact = false, calculatorInputs, aliasCheckout = false}) {
  if (aliasCheckout || report.sourceScope === 'aliexpress-only') return <AliExpressProductData report={report}/>
  if (report.productQueryScope) return <FocusedProductData scope={report.productQueryScope} compact={compact}/>
  const inputs=activeInputs(report,report.direction)
  const figures=productFigures(report,inputs,calculate(inputs))
  const quantity=inputs.quantity
  const capture=report.aliexpressCapture
  const assumed = !report.economics && (report.investmentContext?.quantityAssumed === true || report.inputSources?.quantity?.assumed === true)
  return <table className="product-data" aria-label="Product data">
    <caption>Product data</caption>
    <colgroup><col className="product-data-key"/><col/></colgroup>
    <thead><tr><th scope="col">Metric</th><th scope="col">Result and evidence</th></tr></thead>
    <tbody>
      {Number(quantity) > 0 && <tr>
        <th scope="row">Order quantity</th>
        <td><div className="product-data-value-line"><strong>{quantity} {Number(quantity) === 1 ? 'unit' : 'units'}</strong>
          <span className="product-data-state" data-state="context">{assumed ? 'Assumed' : 'Order input'}</span></div>
          {assumed && <p className="product-data-note">Used when you leave quantity blank.</p>}
        </td>
      </tr>}
      {compact ? <CompactRows figures={figures} report={report} calculatorInputs={calculatorInputs}/> : Object.entries(metricLabels).map(([metric,label])=>{
        const items = figures.get(metric) || []
        if (['origin', 'orderMinimum', 'itemSpecs', 'alternateSellers', 'wholesaleDeliveries', 'outbound', 'auction',
          'auctionReference', 'cameraArchive', 'retailDelivered', 'purchaseTax', 'resaleCostFloor'].includes(metric) && !items.length) return null
        if (metric === 'chinaPrice' && report.direction !== 'CN_US' && !items.length) return null
        if (metric === 'usPrice' && !items.length && !report.productEvidence?.attempts?.some(check => check.sourceName === 'US retail source-market search')) return null
        const missing = !items.some(figure => completeFigure(metric,figure)) && missingFigure(report,metric,items)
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

function FocusedProductData({scope,compact}) {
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
      <tbody>{records.length ? (compact ? records.slice(0,1) : records).map((row,index)=><tr key={`${row.recordLocator}-${index}`}>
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
