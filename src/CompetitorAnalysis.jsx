import {useId, useState} from 'react'
import {ChevronDown, ExternalLink, Store} from 'lucide-react'
import {EvidencePanel, EvidenceRecord, verifiedURL} from './EvidencePanel'
import {useMarketplacePrices} from './marketplacePriceState.js'
import './competitorAnalysis.css'

const availabilityLabels = {'reported-available': 'In stock', 'in-stock': 'In stock', 'backorder': 'Back order', limited: 'Limited stock'}
const checkLabels = {
  confirmed: 'Record opened', opened: 'Record opened', 'opened-no-match': 'No matching offer', blocked: 'Access blocked',
  unavailable: 'Unavailable', 'link-only': 'Direct check', 'discovery-only': 'Search leads',
}
const deliveryCheckLabels = {
  ...checkLabels, 'requires-approved-api': 'Requires approved API', 'rate limited': 'Rate limited',
  'publisher error': 'Publisher error', 'not found': 'Record unavailable',
}
const whenChecked = new Intl.DateTimeFormat('en', {dateStyle: 'medium', timeStyle: 'short'})

function checkDate(value) {
  const time = Date.parse(value)
  return Number.isFinite(time) ? whenChecked.format(time) : ''
}

function checkedSources(attempts, labels) {
  const sources = new Map()
  for (const attempt of attempts) {
    if (!attempt?.sourceName || !labels[attempt.status]) continue
    const key = JSON.stringify([attempt.sourceName, attempt.url, attempt.status, attempt.reason])
    if (!sources.has(key) || Date.parse(attempt.checkedAt) > Date.parse(sources.get(key).checkedAt)) sources.set(key, attempt)
  }
  return [...sources.values()]
}

function SourceLink({url, children}) {
  const link = verifiedURL(url)
  return link ? <a href={link} target="_blank" rel="noreferrer">{children}<ExternalLink size={12} aria-hidden="true"/></a> : children
}

function OrderFigure({item, empty, rank}) {
  if (!item) return <small>{empty}</small>
  return <>
    <strong className="competitor-amount">{item.value}</strong>
    {rank === 1 && <span className="competitor-rank">Lowest delivered price</span>}
    {item.salesTax && <small>Sales tax {item.salesTax}</small>}
    {item.evidenceMode === 'live-merchant-cart-quote' && <small>Live cart quote · {checkDate(item.checkedAt)}</small>}
    <small>{item.marketBasis || item.label}</small>
  </>
}

function OfferRows({offer, showTax, emphasizeDelivery}) {
  const [showEvidence, setShowEvidence] = useState(false)
  const evidenceId = useId()
  const checked = checkDate(offer.checkedAt)
  const landed = offer.landedRecord
  const taxes = new Set(landed?.calculationInputs?.filter(item=>item.status==='sourced' &&
    /\b(?:import duties|import duty|sales tax|local tax|VAT|GST)\b/i.test(item.label || '') && item.value)
    .map(item=>`${item.label} · ${item.value}`))
  const listing = {status:'sourced', kind:'record', label:'Seller’s item price', value:offer.price, sourceName:offer.marketplace,
    recordUrl:offer.recordUrl, recordLocator:offer.recordLocator, country:offer.country, variant:offer.variant, condition:offer.condition,
    packSize:offer.packQuantity, currency:offer.currency, checkedAt:offer.checkedAt, observationDate:offer.observationDate,
    conditions:offer.conditions, taxTreatment:offer.taxTreatment}
  return <>
    <tr role="row" className="competitor-offer">
      <th role="rowheader" scope="row">
        <strong>{offer.seller}</strong>
        {offer.marketplace && offer.marketplace !== offer.seller && <small>{offer.marketplace}</small>}
        {offer.shippingOrigin || offer.shipsFromCountry ? <small>Ships from {offer.shippingOrigin || offer.shipsFromCountry}</small> : null}
        {availabilityLabels[offer.availability] && <small>{availabilityLabels[offer.availability]}</small>}
        <button type="button" className="competitor-evidence-toggle" aria-label={`${showEvidence ? 'Hide' : 'View'} evidence for ${offer.seller}, ${offer.variant}`}
          aria-expanded={showEvidence} aria-controls={evidenceId} onClick={()=>setShowEvidence(open=>!open)}>
          {showEvidence ? 'Hide evidence' : 'View evidence'}<ChevronDown size={13} aria-hidden="true"/>
        </button>
      </th>
      <td role="cell">
        <span className="competitor-mobile-label" aria-hidden="true">Item price</span>
        <strong className="competitor-amount">{offer.price}</strong>
        {offer.itemPriceRank === 1 && !emphasizeDelivery && <span className="competitor-rank">Lowest item price</span>}
        <small>{offer.packQuantity ? `${offer.packQuantity} ${offer.packQuantity === 1 ? 'unit' : 'units'} per offer` : 'Pack size unpublished'}</small>
        {offer.couponConditions && <small>{offer.couponConditions}</small>}
        {offer.appliedDiscount && <small>{offer.appliedDiscount}</small>}
      </td>
      <td role="cell">
        <span className="competitor-mobile-label" aria-hidden="true">{showTax ? 'Shipping & tax' : 'Shipping'}</span>
        {offer.shipping ? <strong className="competitor-amount">{offer.shipping}</strong> : <small>{offer.shippingTerms || 'Rate unpublished'}</small>}
        {offer.shippingDestination && <small>{offer.shippingDestination}</small>}
        {showTax && (taxes.size > 0
          ? Array.from(taxes,value=><small key={value}>{value}</small>)
          : <small>{landed?.salesTax ? `Sales tax ${landed.salesTax}` : landed?.taxTreatment || 'Tax unconfirmed'}</small>)}
      </td>
      <td role="cell"><span className="competitor-mobile-label" aria-hidden="true">Delivered cost</span>
        <OrderFigure item={offer.landedRecord} empty="Total unconfirmed" rank={offer.deliveredPriceRank}/>
      </td>
      <td role="cell"><span className="competitor-mobile-label" aria-hidden="true">Projected net</span>
        <OrderFigure item={offer.netRecord} empty={offer.alternativeBundle ? 'Other variant' : 'Projection unavailable'}/>
      </td>
    </tr>
    <tr id={evidenceId} role="row" className="competitor-proof" hidden={!showEvidence}>
      <td role="cell" colSpan={5}>
        {showEvidence && <div className="competitor-proof-content">
          <div className="competitor-proof-heading"><SourceLink url={offer.recordUrl}>Open original listing</SourceLink>
            {checked && <small>Checked {checked}</small>}</div>
          <EvidenceRecord item={listing}/>
          {verifiedURL(offer.shippingRecordUrl) && <p><SourceLink url={offer.shippingRecordUrl}>Shipping record</SourceLink>
            {offer.shippingRecordLocator && <small>{offer.shippingRecordLocator}</small>}</p>}
          {offer.landedRecord && <EvidencePanel item={offer.landedRecord} label="Delivered cost calculation"/>}
          {offer.netRecord && <EvidencePanel item={offer.netRecord} label="Projected net calculation"/>}
        </div>}
      </td>
    </tr>
  </>
}

function ComparisonGroup({group, showTax}) {
  const scope = [group.market, group.currency, group.condition, group.packQuantity && `${group.packQuantity} per offer`].filter(Boolean)
  const alternate = group.offers.every(offer=>offer.alternativeBundle)
  const emphasizeDelivery = showTax && group.offers.some(offer=>offer.deliveredPriceRank===1)
  return <tbody role="rowgroup">
    <tr role="row" className="competitor-scope">
      <th role="rowheader" scope="rowgroup" colSpan={5}>
        <div className="competitor-scope-line"><strong>{group.variant}</strong>{alternate && <span>Other variant</span>}</div>
        <small>{scope.join(' · ')}</small>
        {(group.itemPriceSpread || group.deliveredPriceSpread) && <div className="competitor-spreads">
          {group.itemPriceSpread && <span>Item price spread <b>{group.itemPriceSpread}</b></span>}
          {group.deliveredPriceSpread && <span>Delivered price spread <b>{group.deliveredPriceSpread}</b></span>}
        </div>}
        {group.offers.length > 1 && group.comparison && <div className="competitor-scope-note">{group.comparison}</div>}
        {(showTax || group.offers.length > 1) && group.deliveryComparison && <div className="competitor-scope-note">{group.deliveryComparison}</div>}
      </th>
    </tr>
    {group.offers.map(offer=><OfferRows key={JSON.stringify([offer.recordUrl, offer.recordLocator, offer.seller])}
      offer={offer} showTax={showTax} emphasizeDelivery={emphasizeDelivery}/>)}
  </tbody>
}

export default function CompetitorAnalysis({analysis, product, attempts = [], expanded = false, inline = false, onRecheck, busy}) {
  const [filter, setFilter] = useState(null)
  const headingId = useId()
  const market = useMarketplacePrices()
  if (market.supplierOnly) return null
  if (!analysis && !product) return null
  const groups = analysis?.currencyGroups || []
  const conflicts = analysis?.conflicts || []
  const labels = inline ? deliveryCheckLabels : checkLabels
  const sources = checkedSources(attempts, labels)
  const offers = groups.flatMap(group=>group.offers)
  const sellerCount = analysis?.sellerCount ?? new Set(offers.map(offer=>offer.seller)).size
  const rankable = groups.filter(group=>group.bestOffer || group.bestDeliveredOffer || group.offers.some(offer=>offer.itemPriceRank))
  const alternatives = groups.filter(group=>group.offers.every(offer=>offer.alternativeBundle))
  const matching = groups.filter(group=>!alternatives.includes(group))
  const scopedFilters = inline && alternatives.length>0 && matching.length>0
  const filters = scopedFilters ? [{id:'matching',label:'Matching offers',groups:matching},{id:'alternate',label:'Other variants',groups:alternatives}]
    : [{id:'all', label:'All offers', groups}, ...(rankable.length && rankable.length !== groups.length ?
    [{id:'ranked', label:'Comparable sellers', groups:rankable}] : []), ...(alternatives.length && alternatives.length !== groups.length ?
    [{id:'alternate', label:'Other variants', groups:alternatives}] : [])]
  const active = filters.find(option=>option.id===filter) || filters[0]
  const checked = checkDate(analysis?.asOf)
  const currentListings=market.result?.analysis?.competitorOfferCount
  const marketOnly = currentListings>0 && !offers.length
  const coverage = marketOnly ? currentListings+' retail '+(currentListings===1?'listing':'listings') : !analysis && !inline ? 'No comparison saved' : sellerCount ?
    `${sellerCount} verified ${sellerCount === 1 ? 'seller' : 'sellers'} · ${offers.length} ${offers.length === 1 ? 'offer' : 'offers'}` :
    'No verified offers'
  const summary = marketOnly
    ? 'See the retail listings above for current asking prices and shipping estimates. A delivered comparison still needs the same variant, quantity, destination and tax treatment.'
    : inline && offers.some(offer=>offer.deliveredPriceRank===1)
    ? 'Delivered-price rankings compare the same variant, quantity and destination.'
    : analysis?.summary || (inline
    ? 'No current seller offer matched this product. A delivered-price ranking needs quotes from two sellers for the same variant and destination.'
    : 'This report has no saved seller comparison.')
  const body = <div className="competitor-body">
      <div className="competitor-brief">
        <div><p>{summary}</p>{checked && <small>Research checked {checked}</small>}</div>
        {onRecheck && <button type="button" className="chat-action" disabled={busy} onClick={onRecheck}>Recheck sellers</button>}
      </div>
      {filters.length > 1 && <div className="competitor-filters" role="group" aria-label="Filter competitor offers">
        {filters.map(option=><button type="button" key={option.id} aria-pressed={active.id===option.id}
          onClick={()=>setFilter(option.id)}>{option.label}</button>)}
      </div>}
      {active.groups.length > 0 && <table className="product-data competitor-table" role="table" aria-label="Competitor offers">
        <thead role="rowgroup"><tr role="row">
          {['Seller','Item price',inline ? 'Shipping & tax' : 'Shipping','Delivered cost','Projected net'].map(label=><th role="columnheader" scope="col" key={label}>{label}</th>)}
        </tr></thead>
        {active.groups.map((group,index)=><ComparisonGroup key={JSON.stringify([group.market, group.currency, group.variant, group.condition, group.packQuantity, index])} group={group} showTax={inline}/>)}
      </table>}
      {conflicts.length > 0 && <details className="competitor-audit"><summary>Conflicting listing prices ({conflicts.length})</summary><ul>
        {conflicts.map(offer=><li key={`${offer.recordUrl}-${offer.recordLocator}`}>
          <SourceLink url={offer.recordUrl}>{offer.seller}</SourceLink><small>{offer.amounts.join(' / ')}</small>
        </li>)}
      </ul></details>}
      {sources.length > 0 && <details className="competitor-audit"><summary>Source checks ({sources.length})</summary><ul>
        {sources.map(attempt=><li key={JSON.stringify([attempt.sourceName, attempt.url, attempt.status, attempt.reason])}>
          <SourceLink url={attempt.url}>{attempt.sourceName}</SourceLink><strong>{labels[attempt.status]}</strong>
          {attempt.reason && <small>{attempt.reason}</small>}
          {checkDate(attempt.checkedAt) && <small>Checked {checkDate(attempt.checkedAt)}</small>}
        </li>)}
      </ul></details>}
  </div>
  if (inline) return <section className="competitor-panel competitor-inline" aria-labelledby={headingId}>
    <header><h3 id={headingId}><Store size={18} aria-hidden="true"/>Competitor analysis</h3><small>{coverage}</small></header>
    {body}
  </section>
  return <details className="competitor-panel" open={expanded || undefined}>
    <summary><Store size={18} aria-hidden="true"/><span>Competitor analysis</span>
      <small>{coverage}</small>
      <ChevronDown size={16} className="competitor-chevron" aria-hidden="true"/>
    </summary>
    {body}
  </details>
}
