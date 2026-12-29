import {uncertainRetailCondition} from './retailSample.js'

const exactSources = new Set(['Verified record', 'Calculated', 'Conditional calculation', 'User-provided'])
const fullCostRole = 'merchant-delivered-landed-cost'
const completedSaleRoles = new Set(['marketplace-completed-sale', 'municipal-completed-sale', 'open-prices-receipt'])
const reportedSaleCount = new Set(['documented-completed-sales', 'county-reported-sold-units', 'municipal-sold-lots', 'merchant-reported-sold-units'])
const comparableSaleCount = 'documented-comparable-sales'
const transactionFee = 'marketplace-completed-sale-fee'
const projectedNet = 'completed-resale-projected-net'
const modeledNet = 'benchmark-one-unit-net'
const priceParityNet = 'benchmark-price-parity-net'

const naming = value => String(value || '').normalize('NFKC').toLowerCase().replace(/[^\p{L}\p{N}]+/gu, ' ').trim()
const identifier = value => naming(value).replace(/ /g, '')
const source = row => row.recordUrl || row.evidence?.recordUrl
const date = row => row.soldAt || row.observationDate || row.periodEnd || row.effectiveDate || row.checkedAt
const freshness = row => Date.parse(date(row)) || 0
const identityFields = ['mpn', 'sku', 'gtin', 'variantId', 'isbn']
const orderMetrics = new Set(['landed','costSubtotal','retailDelivered','freight','tax','purchaseTax','delivery','profit'])
const quoteMetrics = new Set(['supplierPrice','price','freight','tax','purchaseTax','landed','retailDelivered'])
const orderQuantity = row => Number(row.quantity) || null
const listingRoles = new Set(['merchant-retail-ask','shop-catalog-price-reference','china-seller-ask',
  'china-price-reference','us-source-retail-ask','county-retail-ask','china-wholesale-listing'])
const referenceStates = new Set([...exactSources,'Catalog reference','Published benchmark','Published freight estimate',
  'Published schedule','Official reference','Different kit','Observed listing price','Category example','Saved publisher record','Estimated',
  'Listing snapshot'])
const referenceRules = {
  completed: {
    'marketplace-comparable-sale': 'Comparable completed sale',
  },
  sales: {
    [comparableSaleCount]: 'Comparable sale sample',
    'marketplace-comparable-listing-sold': 'Listing snapshot · different kit',
    'documented-completed-sales': 'Documented sale sample',
    'county-reported-sold-units': 'Publisher-reported count',
    'municipal-sold-lots': 'Publisher-reported sold lots',
    'merchant-reported-sold-units': 'Seller-reported count',
    'captured-ebay-listed-sold': 'User-provided listing count',
  },
  retailDelivered: {
    'merchant-checkout-delivered-price': 'Retail delivery reference',
    'alternate-domestic-delivered-price': 'Alternate domestic total',
  },
  delivery: {
    'merchant-buyer-shipping': 'Published buyer shipping',
    'alternate-seller-shipping-rate': 'Alternate seller shipping',
    'china-domestic-shipping': 'China domestic shipping',
    'marketplace-sale-buyer-shipping': 'Shipping on a completed sale',
  },
  freight: {
    'exact-international-freight': 'Published freight reference',
    'buycn-freight-estimate': 'Published freight estimate',
    'carrier-shipping-benchmark': 'Published freight benchmark',
    'carrier-base-tariff': 'Published carrier base rate',
    'carrier-fuel-surcharge': 'Published fuel surcharge',
    'USPS published base postage': 'Published postage benchmark',
    'USPS published small-parcel postage benchmark': 'Published postage benchmark',
    'merchant-dispatch-terms': 'Published dispatch terms',
  },
  tax: {
    'seller-prepaid-import-charges': 'Published import terms',
    'china-us-origin-surcharge-reference': 'Official tariff reference',
    'us-base-duty-reference': 'Official base duty rate',
    'us-section-301-product-exclusion': 'Official tariff exclusion',
    'USITC published General column': 'Official base duty rate',
    'General-column duty scenario': 'Conditional duty estimate',
    'Import VAT valuation provision': 'Official import VAT basis',
    'China standard goods VAT rate': 'Official VAT rate',
  },
  purchaseTax: {
    'merchant-purchase-local-tax': 'Purchase tax reference',
  },
  sellingFees: {
    'marketplace-fee-schedule': 'Published fee schedule',
    'marketplace-withdrawal-fee-reference': 'Published payout fee',
    [transactionFee]: 'Fee from a documented sale',
    'benchmark-marketplace-fee': 'Modeled selling fee',
  },
  outbound: {
    'benchmark-domestic-fulfillment': 'Published US resale postage benchmark',
    'marketplace-sale-fulfillment': 'Postage for a completed sale',
  },
  profit: {
    [modeledNet]: 'Modeled net profit',
    [priceParityNet]: 'Modeled price-parity net',
    [projectedNet]: 'Net projection for another sourced offer',
  },
  landedCeiling: {
    'benchmark-landed-cost-ceiling': 'Landed-cost ceiling reference',
    'alternate-marketplace-net-proceeds': 'Comparable sale proceeds',
  },
  breakEvenPrice: {
    'benchmark-resale-floor-after-fees': 'Published-fee break-even reference',
  },
  resaleCostFloor: {
    'published-cost-resale-floor': 'Acquisition cost only',
  },
}
const productReferences = new Set(['supplierPrice','price','completed','retailDelivered','delivery','purchaseTax','landedCeiling',
  'breakEvenPrice','resaleCostFloor','sales','profit'])
const supplementalMetrics = new Set(['price','completed','sales','sellingFees'])
const variantFreightRoles = new Set(['exact-international-freight','merchant-dispatch-terms'])
const destinationMarkets = {
  CN_US: new Set(['us','usa','united states','united states of america']),
  US_CN: new Set(['cn','china','mainland china','china mainland','people s republic of china']),
}

function marketMatches(row, direction) {
  const country = naming(row.country)
  return !country || !destinationMarkets[direction] || destinationMarkets[direction].has(country)
}

function sourceMarket(row, direction) {
  if (row.shipsFromCountry) return row.shipsFromCountry === (direction === 'US_CN' ? 'US' : 'CN')
  return direction === 'US_CN' ? row.priceRole === 'us-source-retail-ask' && row.country === 'US'
    : ['china-seller-ask','china-wholesale-listing'].includes(row.priceRole) && row.country === 'CN'
}

// Retail comparisons may include several products that match a broad search. Only
// the selected variant's retail evidence belongs in its product metrics.
const retailReferenceRoles = new Set(['merchant-retail-ask','shop-catalog-price-reference',
  'merchant-buyer-shipping','merchant-checkout-delivered-price','alternate-domestic-delivered-price',
  'merchant-photo-candidate-ask','merchant-photo-candidate-shipping','merchant-comparable-ask'])
const domesticRetailModes = new Set(['live-merchant-cart-quote','reviewed-us-retail-quote','public-us-product-catalog'])

function destinationRetailReference(row, direction) {
  if (!retailReferenceRoles.has(row.priceRole) || row.crossBorderOffer || sourceMarket(row,direction)) return false
  if (['destination-retail','retail-market-unconfirmed'].includes(row.evidenceScope)) return true
  if (row.country) return destinationMarkets[direction]?.has(naming(row.country)) === true
  return ['merchant-retail-ask','shop-catalog-price-reference'].includes(row.priceRole) ||
    domesticRetailModes.has(row.evidenceMode) && direction === 'CN_US'
}

const citationKey = (url, locator) => url && locator ? JSON.stringify([url,locator]) : null

function sameRetailSelection(row, scope) {
  const productUrl = scope.selected.productUrl || scope.selected.url
  if (productUrl && [source(row),row.offerRecordUrl].includes(productUrl)) return true
  if (identityFields.some(field=>scope.selected[field] && row[field] && identifier(scope.selected[field]) === identifier(row[field]))) {
    return matchesVariant(row,scope)
  }
  // A brand can list its product under the bare category name. A catalog match
  // to the shopper's search words alone does not select that brand.
  const query = naming(scope.name).split(' ')
  const namedCode = identityFields.some(field=>row[field] && query.includes(naming(row[field])))
  if (row.brand && !naming(row.brand).split(' ').every(word=>query.includes(word)) && !namedCode) return false
  if (!row.brand && !namedCode && domesticRetailModes.has(row.evidenceMode)) return false
  return matchesVariant({...row,matchedSubject:null},scope)
}

export function productMetricRows(rows, report) {
  const scope = selectedScope(report,null,new Map())
  if (!scope.name || report.productQueryScope) return rows
  const excluded = new Set()
  const citations = new Set()
  for (const row of rows) {
    if (row.status === 'calculated' && /asking price/i.test(row.marketBasis || '') && !matchesVariant(row,scope)) {
      excluded.add(row)
      continue
    }
    if (!destinationRetailReference(row,report.direction)) continue
    const confirmed = ['destination-retail','retail-market-unconfirmed'].includes(row.evidenceScope) && row.comparisonOnly === false
    const uncertain=uncertainRetailCondition(row)
    if (!uncertain && !row.comparisonOnly && (confirmed || sameRetailSelection(row,scope))) continue
    // Keep matched, display-only catalog prices in the table. Always exclude
    // any saved totals or projections that used those references as inputs.
    const catalogOnly = !uncertain && row.priceRole === 'shop-catalog-price-reference' && row.status === 'sourced' &&
      row.comparisonOnly && row.displayOnly && row.useForCost === false && row.actionablePrice === false &&
      !row.disputed && !row.priceConflict && marketMatches(row,report.direction) && relatedProduct(row,scope)
    if (!catalogOnly) excluded.add(row)
    const key = citationKey(source(row),row.recordLocator)
    if (key) citations.add(key)
  }
  if (!excluded.size && !citations.size) return rows
  // Older saved reports can contain modeled fees and profits calculated from a
  // category listing. Keep the independent fee schedule and completed sales.
  return rows.filter(row=>!excluded.has(row) && !citations.has(citationKey(row.offerRecordUrl,row.offerRecordLocator)) &&
    !(row.status === 'calculated' && (row.calculationInputs || []).some(input=>
      citations.has(citationKey(source(input),input.recordLocator)))))
}

function sameTransaction(row, sale) {
  if (!sale || (row.marketplace && sale.marketplace && identifier(row.marketplace) !== identifier(sale.marketplace)) ||
      (row.currency && sale.currency && row.currency !== sale.currency)) return false
  if (row.marketplace && sale.marketplace && row.transactionId && sale.transactionId) {
    return String(row.transactionId) === String(sale.transactionId)
  }
  const saleUrl = source(sale)
  return Boolean(saleUrl && sale.recordLocator && ((row.saleRecordUrl===saleUrl && row.saleRecordLocator===sale.recordLocator) ||
    [row,...(row.calculationInputs || [])].some(record=>source(record)===saleUrl && record.recordLocator===sale.recordLocator)))
}

function sameAcquisition(row, offer) {
  return Boolean(offer && row.acquisitionRecordUrl && row.acquisitionRecordLocator && row.acquisitionRecordUrl===source(offer) &&
    row.acquisitionRecordLocator===offer.recordLocator && (!row.currency || !offer.currency || row.currency===offer.currency))
}

function sameCatalogScope(row, offer) {
  return Boolean(offer && row.variant && naming(row.variant) === naming(offer.variant) &&
    row.condition && naming(row.condition) === naming(offer.condition) && row.packQuantity &&
    Number(row.packQuantity) === Number(offer.packQuantity) && !identityFields.some(field=>
      row[field] && offer[field] && identifier(row[field]) !== identifier(offer[field])))
}

function validPeriod(row, report) {
  const start = Date.parse(row.periodStart)
  const end = Date.parse(row.periodEnd)
  const checked = Date.parse(report.checkedAt)
  return Number.isFinite(start) && Number.isFinite(end) && start <= end && (!Number.isFinite(checked) || end <= checked)
}

function validSaleDate(row, report) {
  const sold = Date.parse(row.soldAt || row.observationDate)
  const checked = Date.parse(report.checkedAt)
  return Number.isFinite(sold) && (!Number.isFinite(checked) || sold <= checked)
}

function selectedScope(report, calculatorInputs, figures) {
  const state = report.investmentContext
  const selected = state?.candidates?.[state.selected] || report.productOverview || {}
  const name = selected.name || report.title
  const namedScenario = calculatorInputs?.sources?.some(entry => entry.url && ['sellingPrice', 'landedTotal'].includes(entry.field))
  const seedName = namedScenario ? calculatorInputs.name : null
  const selectedRecords = [...(figures.get('completed') || []), ...(figures.get('landed') || [])]
  const anchor = seedName && selectedRecords.find(figure =>
    namedVariants(figure.row).includes(naming(seedName))
      && (seeded(figure,'sellingPrice',calculatorInputs) || seeded(figure,'landedTotal',calculatorInputs)))
  return {selected, name, seedName, anchor:anchor?.row}
}

function namedVariants(row) {
  const variant = naming(row.variant)
  const condition = naming(row.condition)
  return variant ? [variant, ...(condition ? [variant+' '+condition] : [])] : []
}

function matchesVariant(row, scope) {
  if ([scope.selected.kind, row.kind].some(kind => ['photo category','photo candidate'].includes(kind))) return false
  if (identityFields.some(field => scope.selected[field] && row[field] && identifier(scope.selected[field]) !== identifier(row[field]))) return false
  const asNamed = namedVariants(row)
  const [variant] = asNamed
  if (scope.seedName) {
    // A chosen printing or bundle takes precedence over the original broad search.
    const anchor = scope.anchor
    if (anchor && row.condition && anchor.condition && naming(row.condition) !== naming(anchor.condition)) return false
    return asNamed.includes(naming(scope.seedName)) || Boolean(anchor && variant && variant === naming(anchor.variant))
  }
  if (row.matchedSubject && naming(row.matchedSubject) === naming(scope.name)) return true
  if (source(row) && [scope.selected.productUrl, scope.selected.url].includes(source(row))) return true
  if (identityFields.some(field => scope.selected[field] && row[field] && identifier(scope.selected[field]) === identifier(row[field]))) return true
  const name = naming(scope.name)
  if (!name || !variant) return false
  if (asNamed.includes(name)) return true
  // Identifiers published on the offer can establish a full label abbreviated in the query.
  const codes = identityFields.map(field => naming(row[field])).filter(code => code.length >= 4 && /\d/.test(code))
  return codes.some(code => name === code || (' '+name+' ').includes(' '+code+' ')
    && variant.split(' ')[0] === name.split(' ')[0])
}

function seeded(figure, field, seed) {
  const {row, value} = figure
  const amount = row.amount ?? (/^[A-Z]{3}\s-?[\d,.]+$/.test(value) ? value.slice(4).replaceAll(',','') : null)
  return seed?.[field] != null && amount != null && Number(seed[field]) === Number(amount)
    && seed?.sources?.some(entry => entry.field === field && (entry.url === source(row)
      || (!entry.url && figure.status === 'User-provided')))
}

function sameQuote(row, quoted) {
  if (!quoted || !source(row)) return false
  if (row.variant && quoted.variant && naming(row.variant) !== naming(quoted.variant)) return false
  if (row.postalCode && quoted.postalCode && String(row.postalCode) !== String(quoted.postalCode)) return false
  if (orderQuantity(row) && orderQuantity(quoted) && orderQuantity(row) !== orderQuantity(quoted)) return false
  if (row.quoteContext && row.quoteContext !== (quoted.priceRole === fullCostRole ? 'International order' : 'Destination retail order')) return false
  return [quoted, ...(quoted.calculationInputs || [])].some(operand=>operand.recordLocator && (
    (source(operand) === source(row) && operand.recordLocator === row.recordLocator)
    || (source(operand) === row.offerRecordUrl && operand.recordLocator === row.offerRecordLocator)))
}

function currentWindow(row, report) {
  if (['out-of-stock','not-reconfirmed','reported-unavailable'].includes(row.availabilityStatus) || row.previousVersion) return false
  const checked = Date.parse(report.checkedAt)
  return ![row.expiresAt,row.validUntil,row.validThrough,row.quoteExpiresAt].some(value =>
    value && Date.parse(/^\d{4}-\d{2}-\d{2}$/.test(value) ? value+'T23:59:59.999Z' : value) <= checked)
}

function current(figure, report) {
  return exactSources.has(figure.status) && currentWindow(figure.row,report)
}

function contradictory(a, b) {
  return a.value !== b.value && source(a.row) && source(a.row) === source(b.row)
    && ['recordLocator','variant','seller','currency','unit','quantity','postalCode','couponConditions','shippingTerms']
      .every(field => a.row[field] === b.row[field])
    && String(date(a.row) || '').slice(0,10) === String(date(b.row) || '').slice(0,10)
}

function relatedProduct(row, scope) {
  if (matchesVariant(row,scope)) return true
  if (row.alternativeBundle || row.comparableExample || ['marketplace-comparable-sale','marketplace-comparable-listing-sold',
    comparableSaleCount].includes(row.priceRole)) return true
  const query = naming(scope.name)
  if (query === naming(row.matchedProduct) && query) return true
  // The catalog matches a Chinese case request to its handset size. The phone's
  // storage capacity is unrelated to the fit. Keep Pro and Pro Max distinct.
  if (row.priceRole === 'shop-catalog-price-reference') {
    const phone = query.match(/^(?:苹果\s*)?(iphone)\s*(\d{1,2})(?:\s+(pro max|pro|plus|mini))?(?:\s+\d{1,4}\s*(?:gb|tb))?\s*(?:手机壳|保护壳)$/)
    if (phone && [phone[1],phone[2],phone[3],'case'].filter(Boolean).join(' ')===naming(row.matchedProduct)) return true
  }
  const nameTokens = query.split(' ')
  return nameTokens.length > 1 && nameTokens.every(word=>naming(row.variant).split(' ').includes(word))
}

function verifiedReference(figure, report) {
  const {row,value,status} = figure
  if (!referenceStates.has(status) || !currentWindow(row,report) || value == null || !String(value).trim() ||
      !String(row.recordLocator || row.evidence?.recordLocator || '').trim()) return false
  if (row.route && row.route !== report.direction || row.disputed || row.priceConflict) return false
  const checked = Date.parse(report.checkedAt)
  const observed = Date.parse(row.checkedAt || row.evidence?.checkedAt || date(row))
  if (!Number.isFinite(observed) || Number.isFinite(checked) && observed > checked + 300_000) return false
  const quality = row.quality?.status || row.evidence?.quality?.status
  const scopedSnapshot = row.priceRole === 'marketplace-comparable-listing-sold' && row.comparisonOnly &&
    row.status === 'sourced' && row.checkedAtBasis && !row.observationDate && !row.periodEnd
  if (['unverified','conflicting','expired','future','directory'].includes(quality) || quality === 'date-unknown' && !scopedSnapshot) return false
  if (['stale','cached','historical'].includes(quality) && row.salesEvidenceMode !== 'saved-publisher-record') return false
  try {
    const url = new URL(source(row))
    return ['http:','https:'].includes(url.protocol) && !url.username && !url.password
  } catch { return false }
}

function displayReference(figure, metric, scope, report, quantity, links) {
  if (!verifiedReference(figure,report)) return null
  const {row} = figure
  const role = row.priceRole
  const listing = ['supplierPrice','price'].includes(metric) && (listingRoles.has(role) ||
    (metric === 'price' && role === 'merchant-comparable-ask') || role === 'ebay-browse-observation' && /asking price|刊登标价/i.test(row.label))
  const listingEstimate = metric === 'sales' && role === 'ebay-browse-observation' && /estimated sold|预估销量/i.test(row.label)
  const listingCount = listingEstimate || ['marketplace-comparable-listing-sold','captured-ebay-listed-sold'].includes(role)
  const status = listingEstimate ? 'Marketplace listing estimate'
    : metric === 'completed' && row.comparisonOnly && completedSaleRoles.has(role) ? 'Comparable completed sale'
    : listing ? role === 'china-wholesale-listing' ? 'China domestic wholesale'
    : role === 'shop-catalog-price-reference' ? 'Catalogue asking price'
    : role === 'merchant-comparable-ask' || row.alternativeBundle ? 'Comparable listing price' : 'Listing price only'
    : referenceRules[metric]?.[role] || referenceRules[metric]?.[row.shippingRole] || referenceRules[metric]?.[row.label]
  if (!status) return null
  if (metric === 'supplierPrice' && listing && !sourceMarket(row,report.direction)) return null
  if (listing && (!row.currency || !(Number(row.amount) > 0 || /^[A-Z]{3}\s[\d,.]+$/.test(String(figure.value))))) return null
  const showProductMatch = productReferences.has(metric) || variantFreightRoles.has(role)
  if (showProductMatch && !relatedProduct(row,scope) && !sameTransaction(row,links.sale)) return null
  if (['completed','sales'].includes(metric) && !marketMatches(row,report.direction)) return null
  if (metric === 'completed' && !validSaleDate(row,report)) return null
  if (metric === 'sales' && !listingCount && !validPeriod(row,report)) return null
  if (metric === 'sales' && role === 'documented-completed-sales' && links.sale && !sameTransaction(row,links.sale)) return null
  if (metric === 'sellingFees' && links.sale?.marketplace && row.marketplace && row.marketplace !== links.sale.marketplace) return null
  if (metric === 'sellingFees' && role === 'benchmark-marketplace-fee' && !sameTransaction(row,links.sale) &&
    !links.acquisitions.some(offer=>sameAcquisition(row,offer)) && !matchesVariant(row,scope)) return null
  if (metric === 'profit' && (!links.acquisitions.some(offer=>sameAcquisition(row,offer)) || !row.calculationInputs?.length)) return null
  let referenceNote
  if (role === 'china-wholesale-listing') referenceNote = 'Wholesale price for the listed pack and minimum order in China. U.S. delivery and import charges are separate.'
  else if (listing) referenceNote = row.shipsFromCountry
    ? `Ships from ${row.shippingOrigin || row.shipsFromCountry}. Listing price excludes separate charges.`
    : 'Dispatch warehouse unconfirmed. Listing price excludes separate charges.'
  if (metric === 'retailDelivered' || metric === 'delivery' || metric === 'purchaseTax') {
    const destination = row.destinationRegion || [row.country,row.postalCode].filter(Boolean).join(' ')
    referenceNote = destination ? `Published for ${destination}.` : 'The listing may apply a different delivery rate for your address.'
    if (orderQuantity(row) && orderQuantity(row) !== quantity) referenceNote += ` Applies to ${row.quantity} units.`
  }
  if (metric === 'freight' && !variantFreightRoles.has(role)) referenceNote = 'Carrier reference. The exact parcel and route determine the charge.'
  if (metric === 'outbound' && role === 'benchmark-domestic-fulfillment') referenceNote = 'Carrier reference. Actual postage depends on the resale shipment.'
  if (metric === 'tax') referenceNote = 'Reference for the published tariff or purchase terms. Full shipment charges remain unresolved.'
  if (metric === 'completed') referenceNote = 'Same model, different kit or condition. The exact selected offer still needs its own matching sale.'
  if (role === comparableSaleCount) referenceNote = 'Counts public transactions for the comparable kit. The exact selected variant’s volume is unresolved.'
  if (role === 'documented-completed-sales') referenceNote = 'Counts the matching public records found. Total marketplace sales volume was not published.'
  if (listingCount) referenceNote = 'Applies to this listing. The publisher does not state a dated sales period.'
  if (row.salesEvidenceMode === 'saved-publisher-record') referenceNote = 'Earlier dated publisher count. The current recheck could not confirm a newer count.'
  if (metric === 'sellingFees' && role === 'benchmark-marketplace-fee') referenceNote = 'Uses published selling terms. The seller’s actual charge is unpublished.'
  if (metric === 'profit' && role === modeledNet) referenceNote = 'Uses the cited sale-price basis and modeled charges. Actual fees and postage can differ.'
  if (metric === 'profit' && role === priceParityNet) referenceNote = 'Assumes a resale at the stated comparison price and uses modeled charges.'
  if (metric === 'profit' && role === projectedNet) referenceNote = 'Applies to the separate acquisition record cited here.'
  return {...figure,status,referenceNote}
}

function pickReferences(candidates, metric, scope, report, quantity, primary, links) {
  const records = [...new Set(candidates)].flatMap(figure=>{
    const display = displayReference(figure,metric,scope,report,quantity,links)
    if (!display) return []
    const {row} = figure
    const linkedFee = metric === 'sellingFees' && (sameTransaction(row,links.sale) ||
      links.acquisitions.some(offer=>sameAcquisition(row,offer)))
    const priority = Number(matchesVariant(row,scope)) + Number(row.priceRole !== 'shop-catalog-price-reference') +
      (linkedFee ? 3 : 0) +
      Number(row.shippingRole === 'carrier-shipping-benchmark' || row.priceRole === 'marketplace-fee-schedule')
    return [{figure,display,priority}]
  })
  const conflicts = quoteMetrics.has(metric) ? records.filter(({figure})=>records.some(right=>contradictory(figure,right.figure))) : []
  const used = new Set()
  const visible = records.filter(record=>record.figure !== primary && !conflicts.includes(record))
    .sort((left,right)=>right.priority-left.priority || freshness(right.figure.row)-freshness(left.figure.row))
    .filter(({display,figure})=>{
      const key = JSON.stringify([display.status,source(figure.row),figure.row.recordLocator,figure.value])
      if (used.has(key)) return false
      used.add(key)
      return true
    }).slice(0,metric === 'price' ? undefined : metric === 'tax' ? 3 : 2)
  return {visible,conflicts}
}

function listingIdentity({row, value}) {
  return JSON.stringify([source(row),row.recordLocator,row.variant,row.seller,row.currency,row.unit,row.quantity,row.couponConditions,value])
}

function metricOf(metric, row) {
  const {priceRole:role,label} = row
  if (label === 'Supplier cost per purchased unit' || role === 'china-wholesale-listing' || metric === 'chinaPrice' || metric === 'usPrice') return 'supplierPrice'
  if (label === 'Expected US-dollar selling price per sale') return 'enteredSellingPrice'
  if (metric === 'landed') {
    if (role === 'benchmark-landed-cost-ceiling') return 'landedCeiling'
    if (role === 'merchant-price-and-international-delivery' || label === 'Known upfront subtotal' || role === 'published-cost-subtotal') return 'costSubtotal'
  }
  if (metric === 'profit' && role === 'published-cost-resale-floor') return 'resaleCostFloor'
  if (metric === 'profit' && (role === 'benchmark-resale-floor-after-fees' || label === 'Break-even selling price per sale')) return 'breakEvenPrice'
  if (metric === 'profit' && role === 'alternate-marketplace-net-proceeds') return 'landedCeiling'
  return metric
}

function rank(figure, metric, scope, seed, landed, retail, subtotal, links = {}) {
  const {row, status} = figure
  const role = row.priceRole
  const matches = matchesVariant(row,scope)
  const input = status === 'User-provided'
  const sameShipment = sameQuote(row,landed?.row) || sameQuote(row,subtotal?.row)
  switch (metric) {
    case 'supplierPrice':
      return seeded(figure,'unitPrice',seed) && (input || sameShipment || sourceMarket(row,links.report.direction)) ? 4
        : sameShipment ? 3 : matches && sourceMarket(row,links.report.direction) && role !== 'china-wholesale-listing' ? 2 : 0
    case 'price':
      return role === 'merchant-retail-ask' && matches ? sameQuote(row,retail?.row) ? 3 : 2 : 0
    case 'enteredSellingPrice':
      return Number(input)
    case 'completed':
      return !row.comparisonOnly && completedSaleRoles.has(role) && validSaleDate(row,links.report) && marketMatches(row,links.report.direction) &&
        (matches || sameCatalogScope(row,landed?.row)) ? seeded(figure,'sellingPrice',seed) ? 3 : 2 : 0
    case 'sales':
      return !row.comparisonOnly && reportedSaleCount.has(role) && validPeriod(row,links.report) && marketMatches(row,links.report.direction) &&
        (matches || sameTransaction(row,links.sale)) ? role === 'documented-completed-sales' ? 2 : 3 : 0
    case 'freight':
      return input ? 4 : role === 'exact-international-freight' && (matches || sameShipment) ? sameShipment ? 3 : 2 : 0
    case 'tax':
      return row.label === 'Combined entry charges for this order quantity' ? 4
        : role === 'seller-prepaid-import-charges' && (matches || sameShipment) ? sameShipment ? 3 : 2 : 0
    case 'purchaseTax':
      return role === 'merchant-purchase-local-tax' && sameQuote(row,landed?.row) ? 4
        : role === 'merchant-purchase-local-tax' && sameQuote(row,retail?.row) ? 3 : 0
    case 'landed':
      return row.label === 'Projected landed cash cost' ? 4
        : role === fullCostRole && (matches || seeded(figure,'landedTotal',seed)) ? seeded(figure,'landedTotal',seed) ? 3 : 2 : 0
    case 'costSubtotal':
      return row.label === 'Known upfront subtotal' ? 3 : matches ? 2 : 0
    case 'retailDelivered':
      return matches ? 2 : 0
    case 'delivery':
      return sameQuote(row,retail?.row) ? 4 : matches && role === 'merchant-buyer-shipping' && row.postalCode ? 2 : 0
    case 'sellingFees':
      return role === transactionFee && sameTransaction(row,links.sale) ? 5
        : role !== 'benchmark-marketplace-fee' && seeded(figure,'totalSellingFee',seed) ? 4
        : row.label === 'Projected selling and fulfillment charges' ? 3 : 0
    case 'outbound':
      return seeded(figure,'sellerShipping',seed) ? 4
        : matches && (role === 'marketplace-sale-fulfillment' || role === 'benchmark-domestic-fulfillment' && row.marketBasis === 'completed sale') ? 2 : 0
    case 'profit':
      return row.label === 'Projected order contribution' ? 4
        : role === projectedNet && sameAcquisition(row,landed?.row) && (matches || sameTransaction(row,links.sale)) ? 3 : 0
    case 'landedCeiling':
      return matches && role === 'benchmark-landed-cost-ceiling' ? 2 : 0
    case 'breakEvenPrice':
      return row.label === 'Break-even selling price per sale' ? 3
        : matches && landed && (!row.acquisitionRecordUrl || row.acquisitionRecordUrl === source(landed.row)) ? 2 : 0
    case 'resaleCostFloor':
      return matches && sameQuote(row,landed?.row) ? 2 : 0
    default:
      return Number(matches)
  }
}

const order = ['supplierPrice','price','enteredSellingPrice','completed','sales','retailDelivered','delivery','freight',
  'tax','purchaseTax','landed','costSubtotal','sellingFees','outbound','profit','landedCeiling','breakEvenPrice','resaleCostFloor',
  'origin','orderMinimum','itemSpecs','alternateSellers','wholesaleDeliveries','auction','auctionReference','cameraArchive']

export function compactProductFigures(figures, report, seed) {
  const byMetric = new Map()
  for (const [original, records] of figures) {
    for (const figure of records) {
      const metric = metricOf(original,figure.row)
      const group = byMetric.get(metric) || []
      group.push(figure)
      byMetric.set(metric,group)
    }
  }
  const scope = selectedScope(report,seed,byMetric)
  const quantity = Number(seed?.quantity || report.economicInputs?.quantity) || 1
  const acquisitions = (byMetric.get('landed') || []).filter(figure=>figure.row.priceRole === fullCostRole &&
    current(figure,report) && (!orderQuantity(figure.row) || orderQuantity(figure.row) === quantity) &&
    (matchesVariant(figure.row,scope) || seeded(figure,'landedTotal',seed))).map(figure=>figure.row)
  const chosen = new Map()
  const shownSupplierListings = new Set()
  const bestRetail = report.competitorAnalysis?.currencyGroups?.flatMap(group=>group.bestDeliveredOffer?.landedRecord || []) || []
  function choose(metric) {
    const pool = byMetric.get(metric) || []
    const records = metric === 'price' ? pool.filter(figure=>!shownSupplierListings.has(listingIdentity(figure))) : pool
    const links = {report,acquisitions,sale:chosen.get('completed')?.main?.row}
    const options = records.filter(figure=>current(figure,report)
      && (!orderMetrics.has(metric) || !orderQuantity(figure.row) || orderQuantity(figure.row) === quantity))
      .map(figure=>{
        const priority = rank(figure,metric,scope,seed,chosen.get('landed')?.main,chosen.get('retailDelivered')?.main,chosen.get('costSubtotal')?.main,links)
        const winner = metric === 'retailDelivered' && bestRetail.some(quote=>sameQuote(figure.row,quote))
        return {figure,priority:priority + (winner && priority ? 2 : 0)}
      }).filter(option=>option.priority > 0)
      .sort((a,b)=>b.priority-a.priority || freshness(b.figure.row)-freshness(a.figure.row))
    const best = options[0]
    const primaryConflict = quoteMetrics.has(metric) && best && options.some(option=>contradictory(best.figure,option.figure))
    const primary = primaryConflict || metric === 'costSubtotal' && chosen.get('landed')?.main ? undefined : best?.figure
    const listingReferences = metric === 'supplierPrice' ? (byMetric.get('price') || []).filter(figure=>
      sourceMarket(figure.row,report.direction) &&
      (!current(figure,report) || !rank(figure,'price',scope,seed,undefined,chosen.get('retailDelivered')?.main))) : []
    const redundant = figure=>metric === 'sellingFees' && primary?.row.priceRole === transactionFee &&
      figure.row.priceRole === 'benchmark-marketplace-fee' && sameTransaction(figure.row,links.sale)
    const possibleReferences = [...records,...listingReferences].filter(figure=>!redundant(figure))
    const {visible,conflicts} = primary && !supplementalMetrics.has(metric) ? {visible:[],conflicts:[]}
      : pickReferences(possibleReferences,metric,scope,report,quantity,primary,links)
    const main = conflicts.some(record=>record.figure === primary) ? undefined : primary
    const directlyShown = new Set([main,...visible.map(record=>record.figure)])
    const other = [...new Set([...records,...conflicts.map(record=>record.figure)])].filter(figure=>
      !directlyShown.has(figure) && !redundant(figure))
    if (metric === 'supplierPrice') {
      for (const figure of directlyShown) if (figure) shownSupplierListings.add(listingIdentity(figure))
    }
    chosen.set(metric,{main,visible:visible.map(record=>record.display),other,conflict:Boolean(primaryConflict || conflicts.length)})
  }
  const dependent = ['landed','costSubtotal','retailDelivered']
  for (const metric of [...dependent,...order.filter(metric=>!dependent.includes(metric))]) choose(metric)
  return new Map(order.map(metric=>[metric,chosen.get(metric)]))
}
