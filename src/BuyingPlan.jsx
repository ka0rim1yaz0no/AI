import {RecordLink,recordDate,checkedDate} from './RecordLink.jsx'
import {listingChecks} from './storeOffers.js'
import {aliVariants,regularComparison} from './aliVariants.js'
import {mainlandBoard,shoppingBoard} from './priceBoard.js'
import {aliPriceHighlights,selectedAliPrice} from './aliPriceHighlights.js'
import {useMarketplacePrices} from './marketplacePriceState.js'
import {FactoryAlternatives} from './FactoryAlternatives.jsx'
import {CostScreen, PriceBreakdown, ModelSources, SaleRange} from './ResaleEvidence.jsx'
import './buyingPlan.css'

const usd = new Intl.NumberFormat('en-US',{style:'currency',currency:'USD'})
const money = n=>usd.format(n)
const labels = {
  direct:'AliExpress item', tracked:'AliExpress tracker', store:'China store item',
  subtotal:'China store subtotal', delivered:'China store delivery', factory:'Factory delivery',
}

export function ListingActivity({row}) {
  if(row.conflict || !Number.isInteger(row.reportedOrders) || !row.referenceUrl) return null
  return <small className="bp-activity">
    <b>{row.reportedOrders.toLocaleString('en-US')} reported {row.reportedOrders===1?'order':'orders'}</b>
    {row.reportedRating!=null && <> · {row.reportedRating}/5 rating</>}
    {' · '}Period and market unspecified
  </small>
}

// The research report keeps its verdict and citations for verified outcomes.
// Only an otherwise unresolved import decision gets a live scenario instead.
export function PlanRecommendation({market,report,fallback}) {
  const {buying,photoBasis,supplierOnly}=market
  if(!buying || supplierOnly || report?.direction!=='CN_US' || report.importDecision?.status!=='pending'
    || report.importDecision.figures?.length || report.evidenceConflicts?.some(row=>row.material && row.status==='unresolved')) return fallback
  const {choice,inputs,calc,offer,sample,automaticAsk,assumedMargin,earlierSelectionExpired,resale,automaticSale,transaction}=buying
  const {margin,sale,budget,quantity}=inputs
  if(!choice && !offer && !sale && !buying.factories?.explicit) return fallback
  const link=choice && <RecordLink url={choice.row.referenceUrl || choice.row.url}>{money(choice.amount)}</RecordLink>
  const priceContext=automaticAsk?'At the asking price':'At this resale price'
  const goal=assumedMargin?'the illustrative':'your'
  const baseline=automaticSale?<RecordLink url={resale.sale.recordUrl}>{money(sale)} sold price</RecordLink>:
    automaticAsk?<RecordLink url={offer?.url}>{money(sale)} asking price</RecordLink>:<>{money(sale)} resale price</>
  let verdict='Check costs',reason
  if(photoBasis){
    verdict='Confirm the model'
    reason=<>Compare the label and pack in the photo with the selected listing. Avoid ordering on visual similarity alone.</>
  } else if(earlierSelectionExpired){
    verdict='Offer changed'
    reason=<>Your previous selection expired or disappeared. Review the replacement before using these figures.</>
  } else if(!calc){
    verdict='Check inputs'
    reason=<>Correct the highlighted assumptions to update the decision.</>
  } else if(calc.blocked){
    verdict='Revise the target'
    reason=<>The fee rate and margin together consume the entire resale price. A higher sale price alone cannot fix this.</>
  } else if(buying.factories?.explicit && buying.factories.possible && (calc.sale==null || buying.factories.limit<Math.round(calc.maxDelivered*100))){
    const f=buying.factories
    verdict=f.eligible?'Check the variant':f.loading?'Checking factories':'Hold off'
    reason=<>{f.eligible ? <><RecordLink url={f.best.row.url}>{f.best.row.supplier}</RecordLink> lists {money(f.best.total/100)} delivered for {f.quantity}. Verify the exact pack before ordering.</>:
      <>Keep delivery within <strong>{money(f.limit/100)} per unit</strong> including shipping, tax and duty.
        {f.shortfall>0 && <> The selected offer exceeds that by {money(f.shortfall/100)} per unit.</>}
        {!f.loading && ' No manufacturer total met all the checks.'}</>}</>
  } else if(!choice){
    verdict='Find a supplier'
    reason=<>No current supplier price qualifies.{calc.ceiling!=null && <> Keep total costs below {money(calc.ceiling)} per sale to protect the {margin}% margin.</>}</>
  } else if(calc.perUnit!=null && calc.acquisition>calc.perUnit){
    verdict='Over budget'
    reason=<>For {quantity} {quantity===1?'unit':'units'}, {money(budget)} allows {money(calc.perUnit)} each. The selected purchase already costs {money(calc.acquisition)} each. Reduce the order or negotiate the price down.</>
  } else if(transaction) {
    const net=Number(resale.projectedNet)
    const gap=(Math.round(Number(sale)*100)-Math.round(calc.ceiling*100)-Math.round(net*100))/100
    verdict=net<=0?'Avoid this offer':gap>0?'Below target':'Test small'
    reason=<>At the matched {baseline}, projected net is {money(net)} per order after the {link} delivery, fees and fulfillment.
      {gap>0?' That falls '+money(gap)+' short of '+goal+' '+margin+'% margin.':' Check repeat demand before buying in bulk.'}</>
  } else if(calc.afterCharges<0) {
    verdict='Avoid this offer'
    reason=<>At the {baseline}, the {link} delivered offer would lose <strong>{money(-calc.afterCharges)} per order</strong>
      {' '}under {calc.estimates?'the assumptions below':'the stated costs'}. For {goal} {margin}% margin, total costs must stay within {money(calc.ceiling)}.
      {calc.maxDelivered>0?<> Aim for <strong>{money(calc.maxDelivered)} delivered or less</strong>{!calc.complete?' before extras':''}.</>:
        ' Selling costs alone use up that limit. Raise the price or cut fees and postage.'}</>
  } else if(calc.afterCharges!=null && !calc.complete) {
    verdict=calc.room<0?'Below target':calc.stress[0].room<0?'Thin margin':'Check remaining costs'
    reason=<>At the {baseline}, the {link} delivery leaves <strong>{money(calc.afterCharges)} per order</strong> before extra costs.
      {calc.room<0?<> Cut costs by {money(-calc.room)} or raise the resale price to at least {money(calc.minimum)} to reach {goal} {margin}% margin.</>:
        <> Keep packaging, ads and returns within {money(calc.room)} combined for {goal} {margin}% margin.
        {calc.stress[0].room<0?' A 10% discount would miss that target.':''}</>}</>
  } else if(calc.room!=null) {
    const stressed=calc.stress[0]
    const ceiling=<>At {money(sale)} per sale, {assumedMargin?'the illustrative':'your'} {margin}% margin limits total costs to {money(calc.ceiling)}.</>
    if(calc.room<0 || calc.room===0 && !calc.complete){
      verdict='Avoid this offer'
      reason=<>{ceiling} {calc.room<0?<>Costs exceed the limit by {money(-calc.room)}. </>:<>There is no room for the remaining charges. </>}
        A price of at least {money(calc.minimum)} would cover {calc.complete?'the modeled costs':'known costs alone'} at that margin.</>
    } else if(calc.complete){
      verdict=stressed.room<0?'Thin margin':'Test small'
      reason=<>{ceiling} {priceContext}, the modeled contribution is {money(calc.contribution)} per sale.
        {stressed.room<0?' A 10% price cut misses your margin target.':' The model still meets your target after a 10% price cut.'}</>
    } else {
      verdict=stressed.room<0?'Little room for a discount':'Check remaining costs'
      reason=<>{ceiling} After the {link} offer and any entered costs, {money(calc.room)} remains for {calc.missing.join(', ')}.
        {stressed.room<0 && ' A 10% price cut would put known costs above the limit.'}</>
    }
  } else if(calc.delivered && calc.sellingKnown) {
    verdict='Hold off on bulk orders'
    reason=<>At {link} delivered, the resale price needs to reach <strong>{money(calc.covered)} to break even</strong> and <strong>{money(calc.minimum)} for {goal} {margin}% margin</strong> under the {calc.estimates?'assumptions below':'entered costs'}.
      {resale?.sale?' Compare those thresholds with the matched sale below.':' I found no recent completed sale for this exact package.'}</>
  } else if(calc.minimum!=null) {
    const above=sample.count>=3 && calc.minimum>sample.median
    verdict=above?'Check the price premium':calc.delivered?'Verify resale demand':'Check delivery costs'
    reason=<>At {link}, the {assumedMargin?'illustrative ':''}{margin}% margin requires at least {money(calc.minimum)} per sale
      {calc.complete?' with the entered costs.':' before remaining costs.'}
      {above?<> That already exceeds the median asking price of {money(sample.median)}. Look for a feature buyers will pay extra for.</>:
        calc.delivered?' Verify a completed sale for the same variant before ordering.':' Confirm the checkout total for this variant before buying.'}</>
  } else return fallback
  const warning=['Avoid this offer','Below target','Over budget','Thin margin','Check inputs','Revise the target','Little room for a discount','Hold off'].includes(verdict)
  return <section className="tl-answer-section"><h3>Recommendation</h3>
    <div className="tl-paragraph bp-recommendation" aria-live="polite">
      <b className="tl-verdict" data-verdict={warning?'avoid':'test small'}>{verdict}</b><p>{reason}</p></div>
  </section>
}

function OfferBasis({choice,postalCode,source}) {
  const {row,kind}=choice
  const delivered=['delivered','factory'].includes(kind)
  const seller=row.store || row.seller || row.supplier
  const linkCheck=source.linkChecks?.[row.url]?.linkStatus
  return <div className="bp-basis">
    <RecordLink url={row.url}>{row.title}</RecordLink>
    <small>{seller && <>{seller} · </>}
      {row.packQuantity>0 && <>{row.packQuantity} {row.countBasis||'piece'}{row.packQuantity===1?'':'s'} · </>}
      {kind==='tracked'?<RecordLink url={row.referenceUrl}>{row.sourceMethod} · {row.priceDate?'Price dated ':'Page updated '}{recordDate(row.priceDate||row.pageDate)}</RecordLink>:
        <>Checked {checkedDate(row.checkedAt||source.checkedAt)}</>}
    </small>
    {kind==='tracked' && <small>{row.priceDate?'Item only.':'Item only, price date unknown.'} Verify the variant, seller location and U.S. checkout.{linkCheck==='blocked' && ' AliExpress blocked the link check.'}</small>}
    {row.role && <small>AliExpress · {row.role==='manufacturer'?'China manufacturer':'China store'} · Ships from China{row.variant && ' · '+row.variant}</small>}
    {kind==='direct' && <small>{row.manufacturerEvidence?'Manufacturer listing. ':''}Shipping, tax and duty excluded.</small>}
    {kind==='store' && <small>Store in mainland China. Shipping, tax and duty excluded.</small>}
    {kind==='delivered' && <><PriceBreakdown choice={choice}/><small>{row.shipsFromCountry==='CN' && row.dispatchEvidence?
      'Shipping from China is available. Final warehouse may vary.':'Mainland seller. Dispatch warehouse unconfirmed.'}</small></>}
    {kind==='subtotal' && <small>Includes shipping and sales tax to {postalCode}. Import duty still needs confirmation.</small>}
    {delivered && <small>Includes shipping, tax and duty to {postalCode}. Confirm the delivery terms at checkout.</small>}
    {row.dutyEvidence && <RecordLink url={row.dutyEvidence.recordUrl}>Duty terms</RecordLink>}
    {row.importEvidence && <RecordLink url={row.importEvidence.url}>Delivery terms</RecordLink>}
  </div>
}


const fieldLabels={salePrice:'resale price',sellingFeePercent:'selling fee',otherCost:'outbound shipping',targetMargin:'margin',budget:'budget',orderQuantity:'quantity',deliveredLimit:'delivered limit'}

function PlanInput({label,field,buying,percent=false}) {
  const value=buying.inputs[field]
  return <label>{label}<input inputMode="decimal" type="number" min={field==='sale'?'.01':'0'} step=".01"
    max={percent?'99.99':undefined} value={value} placeholder={field==='sale'?'Optional':'Unknown'} aria-invalid={!buying.calc && value!=='' || undefined}
    onChange={e=>buying.update(field,e.target.value)}/></label>
}

function Target({buying}) {
  const {choice,inputs,calc,carriedFields,assumedMargin,automaticAsk,automaticSale,resale,transaction}=buying
  const {budget,quantity}=inputs
  return <div className="bp-target">
    <div className="bp-fields">
      <PlanInput label="Resale per pack ($)" field="sale" buying={buying}/>
      <PlanInput label="Margin (%)" field="margin" buying={buying} percent/>
    </div>
    <div aria-live="polite" className="bp-insight">
      {!calc ? <p>Check amounts and percentages. Use up to two decimal places and a positive sale price.</p> :
        calc.blocked?<p>Set a combined fee and margin below 100%.</p>:
        transaction ? <CostScreen resale={resale}/>:
        calc.complete && calc.contribution!=null ? <>
          <strong data-warning={calc.contribution<=0}>{money(calc.contribution)}</strong> modeled per sale
          <p>{calc.contributionMargin.toFixed(1)}% contribution margin · Break-even {money(calc.breakEven)}</p>
          <p>{money(calc.ceiling)} cost limit · {money(Math.abs(calc.room))} {calc.room>=0?'under':'over'} the limit</p>
        </>:calc.afterCharges!=null ? <>
          <strong data-warning={calc.afterCharges<=0}>{money(calc.afterCharges)}</strong> {calc.estimates?'modeled per order':'after stated costs'}
          <p>{money(calc.sale)} resale − {money(choice.amount)} delivered − {money(calc.fee)} fee − {money(calc.outbound)} outbound</p>
          <p>{money(calc.ceiling)} cost limit · {money(Math.abs(calc.room))} {calc.room>=0?'under':'over'} the limit</p>
        </>:calc.sale==null && calc.delivered && calc.sellingKnown?<>
          <strong>{money(calc.covered)}</strong> estimated break-even
          <p>{money(calc.acquisition)} delivered + {money(calc.outbound)} outbound + {money(calc.covered-calc.fixed)} selling fee
            {inputs.extras>0?' + '+money(inputs.extras)+' extra costs':''}</p>
        </>:calc.room!=null ? <>
          <strong data-warning={calc.room<=0}>{money(Math.abs(calc.room))}</strong>
          {calc.room<0?' over your cost limit':' left per pack'}
          <p>Cost limit {money(calc.ceiling)}{calc.fee!=null?' · Selling fee '+money(calc.fee):''}</p>
        </>:calc.minimum!=null?<><strong>{money(calc.minimum)}</strong> minimum resale
          <p>A 10% markdown would require a list price of {money(calc.markdownFloor)} or more.</p></>:
          <p>Enter a resale price to set a spending limit.</p>}
      {!transaction && <ModelSources buying={buying}/>}
      {calc?.estimatedPostage && buying.rates.length>1 && <label className="bp-postage">Test another packed weight
        <select aria-label="USPS packed weight" value={buying.postage.weightLb}
          onChange={e=>buying.update('weight',e.target.value)}>
          {buying.rates.map(r=><option key={r.weightLb} value={r.weightLb}>{r.weightLb} lb · {money(r.amount)} outbound</option>)}
        </select>
      </label>}
      {inputs.useEstimate && inputs.otherCost==='' && buying.weight!=null && !buying.postage &&
        <p>That postage band is no longer available. Reset the inputs to use the current rate.</p>}
      {calc?.missing.length>0 && !transaction && <p className="bp-missing">Allow for {calc.missing.join(', ')}.</p>}
      {calc?.perUnit!=null && <p className="bp-budget">{calc.acquisition>calc.perUnit?'Over budget. ':''}
        {money(budget)} for {quantity.toLocaleString('en-US')} {quantity===1?'unit':'units'} allows {money(calc.perUnit)} each.</p>}
    </div>
    <details className="bp-expenses">
      <summary>Fees and other costs{inputs.sellingFeePercent!==''?' · '+inputs.sellingFeePercent+'% fee':''}
        {inputs.otherCost!==''?' · '+money(inputs.otherCost)+' outbound':''}</summary>
      <div className="bp-fields">
        {choice && !['delivered','factory'].includes(choice.kind) &&
          <PlanInput label={choice.kind==='subtotal'?'Duty and clearance ($)':'Inbound freight, duty and tax ($)'} field="inbound" buying={buying}/>}
        <PlanInput label="Selling fee (%)" field="sellingFeePercent" buying={buying} percent/>
        <PlanInput label="Outbound shipping ($)" field="otherCost" buying={buying}/>
        <PlanInput label="Other costs ($)" field="extras" buying={buying}/>
      </div>
      <small>Per sale in USD. Include packaging, ads, returns and fixed fees under other costs. Enter zero only if a charge does not apply. Percentage fees use the resale price.</small>
      {resale?.screen && <label className="bp-model"><input type="checkbox" checked={inputs.useEstimate}
        onChange={e=>buying.update('useEstimate',e.target.checked)}/>Use eBay and USPS estimates for blank selling costs</label>}
    </details>
    {buying.edited && <button type="button" className="bp-reset" onClick={()=>buying.update('reset')}>Reset to original inputs</button>}
    <small>{assumedMargin?'Illustrative margin. ':'Your margin target. '}
      {automaticAsk?'Retail asking price used for illustration. ':''}
      {automaticSale && <><RecordLink url={resale.sale.recordUrl}>Sold {recordDate(resale.sale.observationDate)}</RecordLink> · </>}
      One listed package per sale.{calc?.complete?' Modeled contribution excludes overhead and income tax.':''}</small>
    {carriedFields.length>0 && <small>From the previous question · {carriedFields.map(key=>fieldLabels[key]).filter(Boolean).join(', ')}</small>}
  </div>
}

function BuyingLimits({buying}) {
  const {calc,choice,inputs,assumedMargin,transaction,update,plan}=buying
  if(!choice || !calc || calc.blocked || transaction || plan.photoBasis || !calc.sellingKnown)return null
  const cap=calc.maxDelivered
  const atGoal=calc.sale!=null
  const limits=calc.hasInbound
  const gap=calc.room==null?null:Math.abs(calc.room)
  const target=inputs.margin+'% '+(assumedMargin?'example':'target')
  const budget=calc.perUnit!=null && cap!=null && cap>calc.perUnit
  return <section className="bp-limits" aria-label="Buying limits">
    <dl>
      <div><dt>{limits?'Break-even resale':'Resale floor so far'}</dt><dd>{money(calc.covered)}</dd></div>
      <div><dt>Resale for {target}</dt><dd>{money(calc.minimum)}</dd></div>
      <div><dt>{atGoal?'Max delivered cost':'List before 10% off'}</dt>
        <dd data-warning={cap!=null && cap<=0}>{!atGoal?money(calc.markdownFloor):cap>0?money(cap):'No room'}</dd></div>
    </dl>
    <div className="bp-action">
      <span>{!limits && <>Resale floors exclude missing import costs. </>}
        {budget?<>Your budget sets a tighter limit of <b>{money(calc.perUnit)} delivered</b> per package.</>:
        !atGoal?<>Check whether buyers will pay <b>{money(calc.minimum)}</b> for this exact pack before ordering.</>:
        cap<=0?'Reduce selling costs before buying inventory.':
        calc.room<0?<>Cut {limits?'the delivered cost':'the purchase price'} by <b>{money(gap)}</b>{!limits?' or more, plus import charges':''} or increase resale by <b>{money(calc.minimum-calc.sale)}</b>.</>:
        !limits?<>Freight, tax and duty must fit within <b>{money(gap)}</b> per pack.</>:
        calc.stress[0].room<0?<>A 10% discount misses the target by <b>{money(-calc.stress[0].room)}</b>. List at <b>{money(calc.markdownFloor)}</b> or more before discounting.</>:
        <>A 10% price cut still leaves <b>{money(calc.stress[0].room)}</b> above the margin target.</>}
        {inputs.extras==='' && ' Excludes extra costs.'}
      </span>
      {limits && calc.sale!==calc.minimum && calc.minimum<=999999999 && <button type="button"
        onClick={()=>update('sale',calc.minimum.toFixed(2))}>Test {money(calc.minimum)} resale</button>}
    </div>
  </section>
}

function Sensitivity({buying}) {
  const {calc,choice,inputs}=buying
  if(!calc || calc.blocked || !choice || buying.transaction) return null
  const rows=calc.stress
  const qty=inputs.quantity
  const labels=['10% price cut','Current scenario','10% increase']
  const afterCharges=calc.afterCharges!=null
  return <>
    {rows.length>0 && <div className="bp-stress" role="group" aria-label="Price sensitivity">
      <div className="bp-line bp-heading"><span>Price sensitivity</span><span>Resale</span><span>Cost limit</span><span>{calc.complete?'Contribution':afterCharges?'After costs':'Room left'}</span></div>
      {rows.map((r,i)=><div key={i} className="bp-line" data-base={i===1}>
        <span>{labels[i]}</span><span>{money(r.sale)}</span><span>{money(r.ceiling)}</span>
        <span data-warning={r.room<0}>{money(calc.complete?r.contribution:afterCharges?r.afterCharges:r.room)}</span>
      </div>)}
      <small>{calc.complete?'Contribution is resale less modeled variable costs. Highlighted figures fall below the margin target.':afterCharges?'After costs uses the delivered offer, selling fee and outbound shipping. Additional expenses reduce the result.':'Room left covers missing charges after protecting the target margin. A negative amount signals a shortfall.'}</small>
    </div>}
    {qty>1 && calc.orderCost!=null && <div className="bp-order">
      <b>{qty.toLocaleString('en-US')} packages · {money(calc.orderCost)} {calc.hasInbound?'purchase estimate':'before remaining import costs'}</b>
      {calc.complete && calc.contribution!=null && <> · {money(calc.contribution*qty)} modeled contribution if all sell</>}
      <small>Extends the single-package price. Bulk rates and delivery for this quantity need a separate check.</small>
    </div>}
  </>
}

function MarketRead({buying}) {
  const {sample,demand,inputs,calc,choice,resale,sales,references,offer,comparable}=buying
  const {count,low,median,high,rows}=sample
  const current=inputs.sale!==''?Number(inputs.sale):null
  const more=count>1
  const category=references.find(r=>r.priceRole==='category-sold-benchmark')
  const related=sales[0]
  const words=choice?.row
  const search=words && (words.brand && words.mpn?[words.brand,words.mpn].join(' '):
    [words.brand||words.seller,words.title?.split(' · ')[0]].filter(Boolean).join(' ')).slice(0,100)
  return <div className="bp-research">
    <div>
      <b>Demand evidence</b>
      {resale?.sale?<><p><SaleRange resale={resale}/></p>
        <p>Latest <RecordLink url={resale.sale.listingUrl||resale.sale.recordUrl}>{money(resale.sale.amount)} on {recordDate(resale.sale.observationDate)}</RecordLink>.
          {' '}These records cannot establish monthly demand.</p>
      </>:demand?<><p className="bp-activity"><strong>{demand.value}</strong> {demand.label.toLowerCase()}</p>
        <small>{demand.detail} · <RecordLink url={demand.url}>{demand.source}</RecordLink></small>
        <p>{demand.kind==='orders'?'Use this as listing activity. It cannot predict U.S. sell-through.':demand.kind==='sale'?
          'One transaction supports a price point. It cannot establish sales velocity.':'Check whether the period and market reflect the customers you plan to reach.'}</p>
      </>:related?<><p><strong>{money(related.amount)}</strong> sold on {recordDate(related.observationDate)}</p>
        <p><RecordLink url={related.listingUrl||related.recordUrl}>{related.variant}</RecordLink> is a separate sale. The exact package is unconfirmed, so the analysis excludes it from profit.</p></>:
      category?<><p><strong>{money(category.amount)}</strong> median in the broader eBay search</p>
        <small><RecordLink url={category.recordUrl}>Nuva Supply</RecordLink> · {recordDate(category.observationDate)} · First page of sold results, mixed variants. Excluded from profit.</small></>:
      <p>No recent completed sale matched this package. Confirm the exact model, condition and pack size before buying in bulk.</p>}
      {search && <small><RecordLink url={'https://www.ebay.com/sch/i.html?'+new URLSearchParams({_nkw:search,LH_Sold:'1',LH_Complete:'1',_sop:'13'})}>Look for recent eBay sales</RecordLink></small>}
    </div>
    <div>
      <b>U.S. competition</b>
      {count ? <><p><strong>{money(median)}</strong> {more?'median ask':'asking price'} · {count} {more?'sellers':'seller'}</p>
        {more && <small>{money(low)} to {money(high)} · One low ask per seller, before delivery and tax</small>}
        {comparable && calc?.covered!=null && calc.sellingKnown && calc.hasInbound && !buying.transaction ?
        <p>The matched <RecordLink url={offer.url}>{money(offer.price)} ask</RecordLink> is {money(Math.abs(offer.price-calc.covered))} {offer.price<calc.covered?'below':'above'} your modeled break-even. A listing does not confirm a sale.</p>:
        count>=3 && current>0 && calc && <p>{current>high?'Your resale target exceeds every seller in this sample. Test buyer interest at this price.':
          current<low?'Your target undercuts the sampled sellers. Check whether the margin survives a price cut.':
          'Your target sits within the observed asking range. Compare features and pack sizes.'}</p>}
        {!current && count>=3 && choice && <p>Check the pack and model before using the median as a resale target.</p>}
        <details><summary>View seller evidence ({count})</summary>
          <small>Market context only. These offers may cover different variants. Each seller counts once.</small>
          <ol>{rows.map(row=><li key={row.url}><b>{money(row.price)}</b>
            <div><RecordLink url={row.url}>{row.title}</RecordLink><small>{row.seller} · {row.marketplace} · {checkedDate(row.checkedAt)}</small></div>
          </li>)}</ol>
        </details>
      </>:offer?<><p><strong>{money(offer.price)}</strong> {comparable?'matched ask':'related asking price'}</p>
        <p><RecordLink url={offer.url}>{offer.title}</RecordLink></p>
        <small>{offer.marketplace} · {checkedDate(offer.checkedAt)} · {comparable?'No independent price range.':'Package differs or is unconfirmed. Excluded from profit.'}</small></>:
      <p>No independent seller sample matched this selection. Compare the same model and pack size before setting a retail target.</p>}
    </div>
  </div>
}

export default function BuyingPlan({result,buying}) {
  const {choices,choice,delivered,offer,benchmark,comparable,different,plan,now}=buying
  const mainland=mainlandBoard(result.supplier,now)
  const returning=regularComparison(result.supplier,now)?.best
  const {aliPrices,selectedPrice}=useMarketplacePrices()
  const lows=aliPrices||aliPriceHighlights(result.supplier,now,result.customs)
  const {item,tracked,primary}=selectedAliPrice(lows,selectedPrice)
  const advertised=!returning && !item && !tracked && lows.advertised
  const highlight=lows.delivery||primary
  const asking=advertised && shoppingBoard(result,now).retail[0]
  const firstItem=!returning && !advertised && choices.find(c=>c.kind==='tracked'||c.kind==='direct')
  const variant=aliVariants(result.supplier,now).rows[0]
  const observed=variant?.active
  const option=variant?.display
  const listing=!variant && listingChecks(result.supplier)[0]
  const {postalCode,defaultDestination,lowestWithShipping:quote,competitorOfferCount}=result.analysis||{}
  const quoted=quote && !quote.comparisonOnly && quote.url===offer?.url && Date.parse(quote.checkedAt || result.checkedAt)>now-600000
  if(!highlight && !advertised && !returning && !choice && !benchmark && plan.salePrice==null && !buying.factories && !listing && !option) return null
  return <section className="buying-plan" aria-label="Supplier and competitor comparison">
    {(mainland||tracked)&&highlight?<div className="bp-ali-first" aria-label="AliExpress price summary">
      <div><b>{tracked?'AliExpress · Tracked variant':lows.delivery?.kind==='subtotal'?'Mainland store subtotal':lows.delivery?.kind==='estimate'?'Mainland store estimate':lows.delivery?'Mainland store delivered':item?.mainland?'Mainland store item':item?'China dispatch · Item':'AliExpress listing'}</b>
        <strong>{money(lows.delivery?.total??lows.delivery?.subtotal??highlight.price)}</strong></div>
      <div><RecordLink url={highlight.url}>{highlight.seller||highlight.store||highlight.title}</RecordLink>
        <small>{lows.delivery?.kind==='subtotal'?highlight.variant+' · US shipping and tax · Duty coverage unconfirmed. No duty added.':
          lows.delivery?.kind==='estimate'?highlight.variant+' · US shipping and tax · '+
            (highlight.dutyIncluded?'Duty included':'Separate duty estimated')+' · ZIP checkout unconfirmed':
          lows.delivery?'Lowest delivered cost to '+mainland.postalCode+' · Shipping, tax and duty included':
          tracked?tracked.variant+' · Regular item price observed '+recordDate(tracked.trackedAt)+' · Rechecked':
          item?(highlight.variant||'SKU '+highlight.sku)+' · Ships from China · Item only':
          'Advertised item price · Option and delivery unconfirmed'} · {checkedDate(highlight.checkedAt)}</small>
        {lows.advertised&&lows.advertised.price<highlight.price&&<small>
          <RecordLink url={lows.advertised.url}>Advertised from {money(lows.advertised.price)}</RecordLink>
          {lows.promo?<> · <RecordLink url={lows.promo.url}>{lows.promo.variant} {money(lows.promo.price)}</RecordLink> for new shoppers only</>:' · Option unconfirmed'}
        </small>}
      </div>
    </div>:<>
    {advertised && <div className="bp-ali-first" aria-label="Lowest observed item prices">
      <div><b>AliExpress from</b><strong>{money(advertised.price)}</strong></div>
      <div><RecordLink url={advertised.url}>{advertised.seller||advertised.title}</RecordLink>
        <small>{checkedDate(advertised.checkedAt)} · Listing price before delivery. The selected option may cost more.</small>
        {asking && <small>Lowest US ask · <RecordLink url={asking.url}>{money(asking.price)} on {asking.marketplace}</RecordLink> · {checkedDate(asking.checkedAt)} · Check pack and variant</small>}
      </div>
    </div>}
    {returning && <div className="bp-ali-first" aria-label="AliExpress option check">
      <div><b>AliExpress</b><strong>{money(returning.total??returning.price)}</strong></div>
      <div><RecordLink url={returning.url}>{returning.variant}</RecordLink>
        <small>{returning.store} · {returning.state==='delivered'?'Delivered to '+returning.postalCode:'Regular item price · Delivery total unconfirmed'} · {checkedDate(returning.checkedAt)}</small></div>
    </div>}
    {firstItem && firstItem!==choice && <div className="bp-ali-first" aria-label="AliExpress price check">
      <div><b>AliExpress{firstItem.kind==='tracked'?' tracker':''}</b><strong>{money(firstItem.amount)}</strong></div>
      <div><RecordLink url={firstItem.row.url}>{firstItem.row.title}</RecordLink>
        <small>{firstItem.kind==='tracked'?<RecordLink url={firstItem.row.referenceUrl}>{firstItem.row.sourceMethod} · {firstItem.row.priceDate?'Price dated ':'Page updated '}{recordDate(firstItem.row.priceDate||firstItem.row.pageDate)}</RecordLink>:
          <>Checked {checkedDate(firstItem.row.checkedAt || result.supplier.checkedAt)}</>}
          {' · '}Item only. Check the exact variant and delivery charges.</small></div>
    </div>}
    {!advertised && !returning && !firstItem && variant && !option && <div className="bp-ali-first" aria-label="AliExpress option check">
      <div><b>AliExpress</b><strong>{variant.item.expiresAt?'Last seen':'Past price'} · {money(variant.item.price)}</strong></div>
      <div><RecordLink url={variant.item.url}>{variant.item.variant}</RecordLink>
        <small>{variant.item.store} · {variant.item.newShopper?'New-shopper promotion · ':''}
          {variant.item.priceDate?recordDate(variant.item.priceDate):checkedDate(variant.item.checkedAt)}
          {' · '}No current regular price confirmed. Excluded from profit.</small></div>
    </div>}
    {!advertised && !returning && !firstItem && option && <div className="bp-ali-first" aria-label="AliExpress option check">
      <div><b>AliExpress</b><strong>{money(option.price)}</strong></div>
      <div><RecordLink url={option.url}>{option.variant}</RecordLink>
        <small>{option.store} · {observed?<>Store check {checkedDate(option.checkedAt)} · {money(option.shipping)} shipping to {option.city}</>:
          <RecordLink url={option.referenceUrl}>Option price · {recordDate(option.priceDate)}</RecordLink>}
          {option.newShopper?' · New-shopper promotion':''}
          {option.checkout?' · '+money(option.checkout.total)+' delivered to '+option.checkout.postalCode:' · Duty unconfirmed.'} Excluded from profit.</small></div>
    </div>}
    {!advertised && !returning && !firstItem && listing && <div className="bp-ali-first" aria-label="AliExpress listing price">
      <div><b>AliExpress</b><strong>{money(listing.price)}</strong><small><RecordLink url={listing.referenceUrl}>DipScout</RecordLink></small></div>
      <div><RecordLink url={listing.url}>{listing.title}</RecordLink>
        <small>Listing price · options vary · Observed {checkedDate(listing.observedAt)}. Excluded from delivered cost and profit.</small></div>
    </div>}
    {!advertised && !returning && !firstItem && !variant && !listing && !result.supplier.listings?.length &&
      result.supplier.lowestPriceSearchUrl && <p className="bp-ali-none">
        <RecordLink url={result.supplier.lowestPriceSearchUrl}>AliExpress</RecordLink> · No current matching item price returned. Other suppliers are shown separately.</p>}
    </>}
    <div className="bp-grid">
      <div className="bp-lead">
        {choice?<><div className="bp-leadline"><strong>{money(choice.amount)}</strong>
          <span>{labels[choice.kind]}{['delivered','factory'].includes(choice.kind)?' estimate':''}</span></div>
          <OfferBasis choice={choice} postalCode={choice.row.shippingPostalCode || postalCode || result.manufacturers?.delivery?.postalCode} source={result.supplier}/>
          {choices.length>1 && <label className="bp-choice">Compare a different offer
            <select aria-label="Offer for margin check" value={choice.key} onChange={event=>buying.update('selected',event.target.value)}>
              {choices.map(c=><option key={c.key} value={c.key}>{money(c.amount)} · {c.row.seller||c.row.store||labels[c.kind]} · {c.row.variant||c.row.title}</option>)}
            </select>
          </label>}</>:<><strong>Set a buying limit</strong>
          <p>{lows.listingOptions?.length?'The store prices above are advertised starting prices. Check the exact option before using one for margin.':
            'No recurring supplier price cleared the checks.'}{benchmark?' Start with the retail asking price and work backward.':''}</p></>}
      </div>
      <Target buying={buying}/>
    </div>
    <BuyingLimits buying={buying}/>
    <FactoryAlternatives buying={buying}/>
    <Sensitivity buying={buying}/>
    <MarketRead buying={buying}/>
    {delivered && delivered!==choice && <div className="bp-delivery">
      <div><b>Separate offer with duty included to {defaultDestination?'default ZIP ':''}{delivered.row.shippingPostalCode || postalCode || result.manufacturers?.delivery?.postalCode}</b>
        <small><RecordLink url={delivered.row.url}>{delivered.row.title}</RecordLink> · {checkedDate(delivered.row.checkedAt)}</small></div>
      <button type="button" onClick={()=>buying.update('selected',delivered.key)}>Test {money(delivered.amount)} delivered</button>
    </div>}
    {offer && buying.sample.count>0 && <div className="bp-comparison">
      <b>{comparable?'Matched retail ask':'Retail benchmark'} · {money(offer.price)}</b>{' '}
      <RecordLink url={offer.url}>{offer.title}</RecordLink>
      <small>{offer.marketplace} · {checkedDate(offer.checkedAt)}{competitorOfferCount>0 && <> · {competitorOfferCount} retail {competitorOfferCount===1?'listing':'listings'} checked</>}
        {quoted && <> · <RecordLink url={quote.url}>{money(quote.priceWithShipping)} with shipping</RecordLink> to {defaultDestination?'default ZIP ':''}{postalCode}, before tax</>}
      </small>
      {choice && !comparable && <small>{choice.row.packQuantity && offer.packQuantity && choice.row.packQuantity!==offer.packQuantity?
        'Pack counts differ ('+choice.row.packQuantity+' vs '+offer.packQuantity+').':different?'Product specifications differ.':'Same variant and pack unconfirmed.'} Excluded from the margin calculation.</small>}
    </div>}
    {!offer && benchmark && <div className="bp-comparison">Public asking price <RecordLink url={benchmark.url}>{money(benchmark.price)} · {benchmark.title}</RecordLink> · {checkedDate(benchmark.checkedAt)}</div>}
  </section>
}
