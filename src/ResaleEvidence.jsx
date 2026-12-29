import {RecordLink,recordDate,checkedDate} from './RecordLink.jsx'

const dollars=new Intl.NumberFormat('en-US',{style:'currency',currency:'USD'})
const usd=n=>dollars.format(n)
const note='product-data-note'

export function PriceBreakdown({choice}) {
  const r=choice.row
  return <div className="bp-charges">
    <span>Item <b>{usd(r.price)}</b></span>
    <span>Shipping <b>{r.shippingIncluded?'Included':usd(r.shippingEstimate)}</b></span>
    <span>Sales tax <RecordLink url={r.taxEvidence.recordUrl}>{r.taxIncluded?'Included':usd(r.salesTax)}</RecordLink></span>
    <span>Duty <RecordLink url={r.dutyEvidence.recordUrl}>{Number.isFinite(r.duty)?usd(r.duty):'Covered'}</RecordLink></span>
  </div>
}

function Sale({row}) {
  return <div><strong>{usd(row.amount)}</strong> · <RecordLink url={row.listingUrl || row.recordUrl}>{row.variant}</RecordLink>
    <small className={note}>{row.sourceName} · {row.condition} · Sold {recordDate(row.observationDate)} · Checked {checkedDate(row.checkedAt)}</small>
    <details><summary>View evidence</summary><p className={note}><RecordLink url={row.recordUrl}>{row.recordLocator}</RecordLink>. {row.conditions}</p></details>
  </div>
}

export function CostScreen({resale}) {
  if(!resale)return null
  const {sale,projectedNet,buyerShipping,postage,fee}=resale
  if(sale && projectedNet!=null)return <>
    <strong>{usd(projectedNet)} projected net per order</strong>
    <p className={note}>{usd(sale.amount)} resale + <RecordLink url={buyerShipping.recordUrl}>{usd(buyerShipping.amount)} buyer shipping</RecordLink> − {usd(resale.landed)} delivered
      {' '}− <RecordLink url={fee.recordUrl}>{usd(fee.amount)} fee</RecordLink> − <RecordLink url={postage.recordUrl}>{usd(postage.amount)} fulfillment</RecordLink>.</p>
    <small className={note}>One comparable transaction, before overhead, returns and income tax. {fee.conditional?'Fee from a published schedule.':''}</small>
  </>
  return null
}

export function ModelSources({buying}) {
  const {calc,resale,postage}=buying
  if(!calc?.estimates || !resale?.screen)return null
  const {schedule}=resale.screen
  return <div className={note}>
    <small>Estimated for one Oregon sale · {calc.estimatedFee &&
      <RecordLink url={schedule.recordUrl}>eBay standard fee</RecordLink>}
      {calc.estimatedFee && calc.estimatedPostage && ' + '}
      {calc.estimatedPostage && <RecordLink url={postage.recordUrl}>{usd(postage.amount)} USPS, Zone 1 at {postage.weightLb??1} lb</RecordLink>}</small>
    <details><summary>View assumptions</summary>
      {calc.estimatedFee && <p>US seller without a Store, most categories, seller-paid postage and no add-ons. Confirm the category before using this rate.
        {' '}{schedule.value.replaceAll(';',', ')}. {schedule.orderFeeTiers.map((t,i)=>usd(t.amount)+(t.through?' through '+usd(t.through):i?' above that':'') ).join(', ')} per order. Checked {checkedDate(schedule.checkedAt)}.</p>}
      {calc.estimatedPostage && <p>{postage.recordLocator} · Effective {recordDate(postage.effectiveDate)} · Checked {checkedDate(postage.checkedAt)}.
        {' '}Actual postage depends on the packed weight, box size and buyer ZIP.</p>}
      <p>Change fees and shipping in the buying plan to test your own costs.</p>
    </details>
  </div>
}

export function SaleRange({resale}) {
  const rows=resale?.sampleSales || []
  if(!rows.length)return null
  const prices=rows.map(r=>Number(r.amount))
  const low=Math.min(...prices), high=Math.max(...prices)
  return <><strong>{usd(low)}{low!==high && ' to '+usd(high)}</strong> across {rows.length===1?'one matched sale':rows.length+' matched sales'}
    <small>{resale.sale.sourceName} · {recordDate(rows.at(-1).observationDate)}
      {rows[0].observationDate!==rows.at(-1).observationDate && ' to '+recordDate(rows[0].observationDate)} · Sample only</small></>
}

function SpecialistSale({row}){
  return <div><strong>{row.value}</strong> · <RecordLink url={row.listingUrl || row.recordUrl}>{row.variant}</RecordLink>
    <small className={note}>{row.label} · {row.market} · {recordDate(row.observationDate)} · Excluded from profit.</small>
    <details><summary>View evidence</summary><p className={note}><RecordLink url={row.recordUrl}>{row.sourceName}</RecordLink>
      {' '}· {row.recordLocator} · Checked {checkedDate(row.checkedAt)}. {row.conditions}</p></details>
  </div>
}

export default function ResaleEvidenceRows({buying}) {
  if(!buying)return null
  const {resale,sales,references,choice,plan,inputs,calc,transaction}=buying
  const context=references.filter(r=>r.specialistSale && r.comparisonOnly)
  const delivered=choice?.kind==='delivered'
  const r=choice?.row
  const category=references.find(row=>row.priceRole==='category-sold-benchmark')
  const auction=references.find(row=>row.priceRole==='auction-closed-high-bid')
  return <>
    {delivered && <tr><th scope="row">Selected delivery</th><td>
      <div className="product-data-value-line"><strong>{usd(choice.amount)} to {r.shippingPostalCode}</strong> · {r.seller}</div>
      <RecordLink url={r.url}>{r.title}</RecordLink>
      <PriceBreakdown choice={choice}/>
      <small className={note}>{r.shipsFromCountry==='CN' && r.dispatchEvidence?'China dispatch option. Final warehouse assigned at fulfillment.':'Seller in China. Dispatch warehouse unconfirmed.'}
        {' '}Duty covered by the seller. Amount not itemized. {r.shippingService} · Checked {checkedDate(r.checkedAt)}.</small>
      <details><summary>View evidence</summary>
        <p className={note}>{r.dispatchEvidence?.recordLocator} {r.shippingLocator}</p>
        <p className={note}>{r.taxEvidence.recordLocator} · Checked {checkedDate(r.taxEvidence.checkedAt)}</p>
        <p className={note}>{r.dutyEvidence.recordLocator} · Checked {checkedDate(r.dutyEvidence.checkedAt)}</p>
      </details>
    </td></tr>}
    {resale?.sale && <tr><th scope="row">Matched completed sale</th><td><Sale row={resale.sale}/>
      {resale.sampleSales?.length>1 && <details><summary>Earlier matches ({resale.sampleSales.length-1})</summary>
        {resale.sampleSales.slice(1).map(row=><Sale key={row.transactionId} row={row}/>)}</details>}
    </td></tr>}
    {transaction && <tr><th scope="row">Projected net profit</th>
      <td><CostScreen resale={resale}/></td></tr>}
    {!transaction && !calc?.blocked && calc?.sellingKnown && calc.delivered && <tr><th scope="row">Resale thresholds</th><td>
      <strong>{usd(calc.covered)} break-even</strong> · {usd(calc.minimum)} for a {inputs.margin}% margin
      {calc.maxDelivered!=null && <p className={note}>{calc.maxDelivered>0?'Maximum delivered cost at '+usd(calc.sale)+' resale is '+usd(calc.maxDelivered)+'.':'Selling costs leave no room for the purchase at this margin.'}</p>}
      <small className={note}>One package · {usd(calc.acquisition)} delivered + {usd(calc.outbound)} outbound
        {inputs.extras!==''?' + '+usd(inputs.extras)+' extras':' before extras'}{!calc.estimatedFee?' · '+inputs.sellingFeePercent+'% fee':''}</small>
      <ModelSources buying={buying}/>
    </td></tr>}
    {sales.length>0 && <tr><th scope="row">Other completed sales</th><td>
      <Sale row={sales[0]}/>
      <small className={note}>Separate sale. The {plan.photoBasis?'photo':'selected offer'} has no confirmed match to this variant. Excluded from profit.</small>
      {sales.length>1 && <details><summary>More sale records ({sales.length-1})</summary>
        {sales.slice(1).map(row=><Sale key={row.marketplace+row.transactionId} row={row}/>)}</details>}
    </td></tr>}
    {context.length>0 && <tr><th scope="row">Related market records</th><td>
      <SpecialistSale row={context[0]}/>
      {context.length>1 && <details><summary>More records ({context.length-1})</summary>
        {context.slice(1).map((row,i)=><SpecialistSale key={i} row={row}/>)}</details>}
    </td></tr>}
    {category && <tr><th scope="row">Sold market sample</th><td>
      <strong>{usd(category.amount)} median</strong> · {category.soldListings.toLocaleString('en-US')} sold listings in the full eBay search
      {category.broaderCategory && <small className={note}>Category comparison only. The sales record covers multiple pack sizes.</small>}
      <small className={note}>“{category.searchTerm}” · {recordDate(category.observationDate)} · First-page prices across packs and conditions. Excluded from profit.</small>
      <small className={note}><RecordLink url={category.recordUrl}>V. W. Couey, Nuva Supply</RecordLink> · <RecordLink url={category.licenseUrl}>CC BY 4.0</RecordLink> · <RecordLink url={category.methodologyUrl}>Method</RecordLink></small>
    </td></tr>}
    {auction && <tr><th scope="row">Closed auction</th><td>
      <strong>{usd(auction.amount)} high bid</strong> · <RecordLink url={auction.recordUrl}>{auction.variant}</RecordLink>
      <small className={note}>{recordDate(auction.observationDate)} · Payment unconfirmed. Excluded from profit.</small>
    </td></tr>}
  </>
}
