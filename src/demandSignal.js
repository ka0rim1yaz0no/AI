import {compactProductFigures, productMetricRows} from './productMetricSummary.js'
import {aliExpressItem} from './storeOffers.js'

const day = 86400000
const sales = new Map([
  ['marketplace-completed-sale', 'Completed resale'],
  ['municipal-completed-sale', 'Municipal sale'],
  ['open-prices-receipt', 'Retail receipt'],
])
const volumes = new Map([
  ['county-reported-sold-units', 'County sales'],
  ['municipal-sold-lots', 'Municipal assets sold'],
  ['merchant-reported-sold-units', 'Seller-reported units'],
  ['documented-completed-sales', 'Documented sample'],
])
const array = value => Array.isArray(value) ? value : []
const stamp = value => {
  if (typeof value !== 'string' || !/^\d{4}-\d{2}-\d{2}(?:T.+(?:Z|[+-]\d{2}:?\d{2}))?$/.test(value)) return NaN
  const date = value.slice(0,10)
  return Number.isFinite(Date.parse(date)) && new Date(date).toISOString().startsWith(date) ? Date.parse(value) : NaN
}
const dateOf = ms => new Date(ms).toISOString().slice(0,10)
const number = value => ['number','string'].includes(typeof value) && /^\d{1,12}(?:\.\d{1,6})?$/.test(value)
  ? Number(value) : NaN
function link(row) {
  try {
    const url = new URL(row.recordUrl || row.evidence?.recordUrl)
    if (url.protocol==='https:' && !url.username && !url.password && url.pathname!=='/' &&
      (row.recordLocator || row.evidence?.recordLocator)?.trim()) return url
  } catch { /* Missing record or locator */ }
}

function reportFigure(row, country, checked, now) {
  const role = row?.priceRole
  const sale = sales.has(role)
  const sample = role==='documented-completed-sales'
  if (!sale && !volumes.has(role)) return
  const quality = row.quality?.status || row.evidence?.quality?.status
  const at = stamp(row.checkedAt || row.evidence?.checkedAt)
  const end = stamp(sale ? row.soldAt || row.observationDate : row.periodEnd)
  const start = sale ? end : stamp(row.periodStart)
  const ref = link(row)
  const regionalSale = country==='US' && !row.country && row.marketplace==='mana-pool-us' &&
    row.market==='Mana Pool · United States and Canada' && (sale || sample)
  if (!ref || row.country!==country && !regionalSale || !row.variant || row.comparisonOnly || row.comparableExample ||
      row.disputed || row.conflict || row.priceConflict || row.alternativeBundle ||
      row.status!==(sample?'calculated':'sourced') || row.salesEvidenceMode==='saved-publisher-record' ||
      quality && !['observed','dated','calculated'].includes(quality) ||
      !(start<=end && end<=at && end<=checked && at<=checked+300000 && at<=now && now-end<90*day)) return
  const n = number(sale || sample ? row.amount : row.quantity)
  if (!Number.isFinite(n) || (role!=='county-reported-sold-units' && !sale && !Number.isSafeInteger(n))) return
  if (sale && (!(n>0) || row.currency!==(country==='US'?'USD':'CNY'))) return
  if (role==='marketplace-completed-sale' && (row.saleState!=='completed' ||
    row.saleMarketType!=='consumer-resale' || row.priceBasis!=='item-only')) return
  if (sample) {
    const inputs = array(row.calculationInputs)
    if (!n || n!==inputs.length || inputs.some(input=>!input || !link(input) || input.status!=='sourced' ||
        input.variant!==row.variant || input.country!==row.country || input.marketplace!==row.marketplace ||
        !(start<=stamp(input.observationDate) && stamp(input.observationDate)<end+day &&
          stamp(input.observationDate)<=stamp(input.checkedAt) && stamp(input.checkedAt)<=at))) return
    const ids = inputs.map(r=>r.transactionId || JSON.stringify([r.recordUrl,r.recordLocator]))
    if (new Set(ids).size!==n) return
  }
  const unit = sample?'sale':role==='county-reported-sold-units'?'case':role==='municipal-sold-lots'?'asset':'unit'
  const value = sale ? row.currency+' '+n.toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:6})
    : n.toLocaleString('en-US',{maximumFractionDigits:6})+' '+unit+(n===1?'':'s')
  const label = role==='county-reported-sold-units' ? row.label || volumes.get(role) : sales.get(role) || volumes.get(role)
  const date = dateOf(end)
  const period = start===end ? date : dateOf(start)+' to '+date
  const detail = ['Report product',row.variant,row.condition,row.market || country,period].filter(Boolean).join(' · ')
  const signal = {kind:sale?'sale':'volume', scope:'report', value, label, detail, url:ref.href,
    source:row.sourceName || row.quality?.publisher || ref.hostname, date}
  const key = sale && row.transactionId ? [row.marketplace,row.transactionId]
    : [role, ref.href, row.recordLocator || row.evidence?.recordLocator, start, end]
  return {row,value,status:sample?'Calculated':'Verified record',signal,key:JSON.stringify(key)}
}

function reportSignal(report, now) {
  const country = {CN_US:'US', US_CN:'CN'}[report?.direction]
  const checked = stamp(report?.checkedAt)
  const state = report?.investmentContext
  if (!country || !(checked<=now) || state?.photoIdentification ||
      array(report.evidenceConflicts).some(c=>c?.status==='unresolved' && c.material!==false)) return null
  const dossier = report.productEvidence || state?.dossier
  const rows = report.productQueryScope ? array(report.productQueryScope.records) : [
    ...array(report.sections).flatMap(section=>array(section?.items)),
    ...array(dossier?.observations), ...array(dossier?.facts),
  ]
  const picked = new Map()
  const selected = state?.candidates?.[state.selected] || report.productOverview
  const demand = rows.filter(r=>sales.has(r?.priceRole) || volumes.has(r?.priceRole))
  for (const row of productMetricRows(demand, report)) {
    if (row.route && row.route!==report.direction || ['condition','size','packQuantity','color'].some(key=>
      selected?.[key]!=null && String(selected[key]).toLowerCase()!==String(row[key]).toLowerCase())) continue
    const figure = reportFigure(row,country,checked,now)
    if (!figure) continue
    const previous = picked.get(figure.key)
    if (!picked.has(figure.key)) picked.set(figure.key,figure)
    else if (previous && (previous.value!==figure.value || previous.row.variant!==row.variant ||
      previous.signal.date!==figure.signal.date || previous.row.condition!==row.condition)) picked.set(figure.key,null)
  }
  const records = [...picked.values()].filter(Boolean)
  if (!records.length) return null
  const groups = compactProductFigures(new Map([
    ['completed', records.filter(f=>f.signal.kind==='sale')],
    ['sales', records.filter(f=>f.signal.kind==='volume')],
  ]), report)
  const sale = groups.get('completed')?.main?.signal
  const volume = groups.get('sales')?.main?.signal
  return volume && (!sale || volume.date>sale.date) ? volume : sale || null
}

function listingSignal(choice, now) {
  const row = choice?.row
  const checked = stamp(row?.checkedAt)
  if (!row || row.conflict || !aliExpressItem(row.url) || !row.title ||
      !(checked<=now && now-checked<3600000) || row.expiresAt && !(stamp(row.expiresAt)>now)) return null
  const date = dateOf(checked)
  const tracked = choice.kind==='tracked' && row.sourceMethod==='Kubabu'
  const count = tracked ? row.reportedOrders : row.recentSales
  if (!Number.isSafeInteger(count) || count<0 || count>=1e9) return null
  if (tracked) {
    const item = String(row.url).match(/\/item\/(\d+)\.html$/)?.[1]
    const reference = /^https:\/\/kubabu\.com\/item\/(\d+)\/[a-z0-9-]+\/$/.exec(row.referenceUrl)
    const age = stamp(date)-stamp(row.pageDate)
    if (!item || item!==reference?.[1] || item!==row.listingId || !(age>=0 && age<=14*day)) return null
  } else if (choice.kind!=='direct') return null
  const rating = row.reportedRating
  const period = !tracked && row.recentSalesPeriod==='Last 30 days' ? 'Last 30 days' : 'Period unspecified'
  const detail = ['Selected listing',period,'Market unspecified', 'Checked '+date]
  if (tracked && Number.isFinite(rating) && rating>=1 && rating<=5) detail.push(rating+'/5 rating')
  return {kind:'orders',scope:'listing',value:count.toLocaleString('en-US'),
    label:tracked?'Reported orders':'Reported sales',detail:detail.join(' · '),date,
    source:tracked?'Kubabu':'AliExpress',url:tracked?row.referenceUrl:row.url}
}

// Product-level evidence never becomes the selected supplier's track record.
export function demandSignal(report, choice, now=Date.now()) {
  return reportSignal(report,now) || listingSignal(choice,now)
}
