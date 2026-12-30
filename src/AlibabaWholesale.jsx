import {RecordLink,checkedDate} from './RecordLink.jsx'
import AliRouteNote from './AliRouteNote.jsx'
import {useMarketplacePrices} from './marketplacePriceState.js'
import {alternativeServices,plugRequirement,requestedVariant,verifiedCheckout,wholesaleComparison,wholesaleEstimates,wholesaleGroups} from './wholesaleComparison.js'
import {current} from './aliMainland.js'
import {trackedCharges} from './aliPriceHighlights.js'
import './alibabaWholesale.css'

const usd = new Intl.NumberFormat('en-US',{style:'currency',currency:'USD',maximumFractionDigits:4})
const timestamp = new Intl.DateTimeFormat('en-US',{dateStyle:'medium',timeStyle:'short'})
const valid = n => Number.isFinite(n) && n>=0
const price = n => valid(n) ? usd.format(n) : 'Unconfirmed'
const checked = at => Number.isFinite(Date.parse(at)) ? timestamp.format(new Date(at)) : ''
const plural = (unit='unit') => unit==='kg'||unit.endsWith('s') ? unit : unit==='box' ? 'boxes' : unit+'s'
const amount = (n,unit='unit') => n.toLocaleString('en-US')+' '+(n===1 ? unit : plural(unit))

function Quote({name,row,estimate=false}) {
  const isAli=name==='AliExpress'
  const evidence=isAli ? [row.goodsEvidence,row.freightEvidence,row.taxEvidence,row.dutyEvidence,row.totalEvidence].filter(Boolean) : row.deliveryEvidence||[]
  const shipping=isAli ? row.shippingEstimate : row.shipping
  const tax=isAli ? row.salesTax : row.tax
  return <div className="wholesale-quote">
    <b>{name}</b>
    <small>{estimate?'US estimate':verifiedCheckout(row)?'Verified checkout':'Seller delivery quote'}</small>
    <strong>{price(estimate ? row.estimatedTotal : row.total)}</strong>
    <RecordLink url={row.url}>{row.seller || row.title || 'View offer'}</RecordLink>
    <small>{row.variant}</small>
    {isAli&&row.shippingService&&<small>Delivery via {row.shippingService}</small>}
    {row.dispatchComparison && <small>Ships from China · {row.sellerCountry||'Other'} seller</small>}
    {!estimate && <dl>
      <div><dt>Goods</dt><dd>{price(isAli?Math.round(row.price*100)*row.quantity/100:row.goodsTotal)}</dd></div>
      <div><dt>Shipping</dt><dd>{row.shippingIncluded?'Included':price(shipping)}</dd></div>
      <div><dt>Sales tax</dt><dd>{row.taxIncluded?'Included':price(tax)}</dd></div>
      <div><dt>Duty</dt><dd>{row.dutyIncluded?'Included':price(row.duty)}</dd></div>
    </dl>}
    {row.checkedAt && <small>Checked {checked(row.checkedAt)}</small>}
    {evidence.length>0 && <details><summary>View evidence</summary>
      {evidence.map((ev,i)=><small key={i}><RecordLink url={ev.recordUrl||ev.url}>{ev.recordLocator||ev.locator||ev.sourceName||'Source record'}</RecordLink> · {checked(ev.checkedAt)}</small>)}
    </details>}
  </div>
}

function ItemLead({result,aliPrices,quantity,postalCode}) {
  const now=Date.now()
  const live=r=>r && current(r,now,60) && r.available!==false && !r.conflict && !r.promotion &&
    !r.newShopper && !r.onePerShopper && !r.conditionalPrice && !r.couponCode && !r.matchIssue
  const store=aliPrices?.storeOptions?.find(r=>live(r)&&valid(r.price)&&(r.quantity??1)===quantity&&
    requestedVariant(result,r))
  const tracked=!store&&quantity===1&&aliPrices?.trackedOptions?.find(r=>live(r)&&requestedVariant(result,r))
  if(tracked){
    const {shipping,scenario}=trackedCharges(tracked,result.customs,postalCode,now)
    return <div data-basis="tracked"><b>AliExpress</b>
      <small>Tracked variant · {tracked.variant}</small>
      <strong>{price(tracked.price)}</strong>
      <RecordLink url={tracked.url}>{tracked.store}</RecordLink>
      {shipping!=null&&<small>US shipping {price(shipping)}
        {scenario&&<> · <RecordLink url={scenario.taxSource}>Tax {price(scenario.tax)}</RecordLink></>}</small>}
      {scenario&&<small>If duty is extra, <RecordLink url={scenario.lineUrl}>{price(scenario.withDuty)} before fees</RecordLink></small>}
      <small>ZIP checkout unconfirmed · <RecordLink url={tracked.referenceUrl}>ChartBuy · {checkedDate(tracked.trackedAt)}</RecordLink></small>
    </div>
  }
  const ad=quantity===1 && aliPrices?.advertised
  const first=store || (live(ad)&&valid(ad.price) ? ad : null)
  const review=store && aliPrices.deliveryOptions?.find(r=>r.url===store.url&&r.sku===store.sku&&
    r.seller===store.seller&&r.price===store.price&&r.variant===store.variant&&r.postalCode===postalCode)?.dutyReview
  const regional=quantity===1 && review && review.postalCode===postalCode && current(review,now,60) &&
    valid(review.shipping) && valid(review.tax) && review.taxSource && review.status!=='conflict'
  const scenario=regional && valid(review.withDuty) && valid(review.duty)
  const shipping=store && quantity===1 && store.shippingCountry==='US' && store.shippingMethod &&
    (!store.shippingPostalCode||store.shippingPostalCode===postalCode) && valid(store.countryShipping)
  const desktop=review?.desktopCheck||store?.desktopCheck
  const mobile=review?.publicCheck||store?.publicCheck
  const method=review?.service||(shipping?store.shippingMethod:'')
  return <div><b>AliExpress</b>
    {first ? <>
      <small>{store ? 'Item price' : 'Advertised price · option unconfirmed'}</small>
      <strong>{price(first.price)}</strong>
      <RecordLink url={first.url}>{first.seller||first.store||'View listing'}</RecordLink>
      <small>{store ? [store.variant,store.comparisonOnly&&'Ships from China',store.comparisonOnly&&store.sellerCountry&&store.sellerCountry+' seller'].filter(Boolean).join(' · ') : first.title}</small>
      {regional ? <>
        <small>US shipping {price(review.shipping)} · <RecordLink url={review.taxSource}>tax {price(review.tax)}</RecordLink></small>
        {review.status==='unknown' || !scenario ? <>
          <b>Subtotal {price(first.price+review.shipping+review.tax)}</b>
          <small className="wholesale-alert">{review.status==='included'?'Seller lists duty as included':
            review.status==='separate'?'Duty is extra':'Duty coverage unconfirmed'}</small>
          {scenario && <small>If duty is extra, <RecordLink url={review.lineUrl}>{price(review.duty)} estimated duty</RecordLink> brings it to {price(review.withDuty)}.</small>}
        </> : <>
          <small><RecordLink url={review.lineUrl}>{review.status==='included'?'Duty included':'Duty estimate '+price(review.duty)}</RecordLink></small>
          <b>Estimate {price(review.withDuty)}</b>
        </>}
      </> : shipping ? <>
        <small>US shipping {price(store.countryShipping)}</small>
        <small>{review?.status==='conflict'?'Duty records disagree.':
          review?.status==='included'?'Seller lists duty as included. ZIP total unconfirmed.':
          review?.status==='separate'?'Duty is extra. ZIP total unconfirmed.':'Tax and duty still need confirmation for this ZIP.'}</small>
      </> : <small>Shipping, tax or duty still needs confirmation for this ZIP.</small>}
      {method && <small>{method}{!store.shippingPostalCode && ' · US rate only'}</small>}
      <AliRouteNote review={review}/>
      {store && (desktop||mobile) && <details className="supplier-terms">
        <summary>Seller delivery terms</summary>
        {mobile && <small>Mobile listing · {mobile}</small>}
        {desktop && <small>Desktop listing · {desktop}</small>}
        <small>SKU {store.sku} · No checkout total confirmed{postalCode?' for '+postalCode:''}.</small>
      </details>}
      <small>Checked {checked(first.checkedAt)}</small>
    </> : <small>No current item price confirmed for this selection.</small>}
  </div>
}

function WholesaleLead({groups,quantity,catalog}) {
  const leads=catalog.discoveryChecks?.listingsFound
  const row=groups.order[0]||groups.bulk[0]||groups.reference[0]
  const reference=groups.reference.includes(row)
  const bulk=groups.bulk.includes(row)
  const example=!reference&&!bulk ? row?.dutyScenario?.total??row?.estimatedTotal??row?.scenarioTotal : null
  return <div data-basis={reference?'reference':bulk?'bulk':row?'order':'none'}><b>Alibaba.com</b>
    {row ? <>
      <small className={reference||bulk?'wholesale-alert':''}>
        {reference?'Reference only':bulk?'Bulk only':row.scope==='range'?'Option range':'Item price'} · MOQ {amount(row.moq,row.unit)}
      </small>
      <strong>{valid(row.unitPrice)?price(row.unitPrice):price(row.minPrice)+'–'+price(row.maxPrice)} / {row.unit}</strong>
      <RecordLink url={row.url}>{row.seller}</RecordLink>
      <small>{row.variant||row.title}</small>
      {row.packQuantity>1 && <small>Pack size {row.packQuantity} · Order {amount(row.quantity)}</small>}
      {valid(row.goodsTotal) && row.quantity>1 && <small>{price(row.goodsTotal)} for {amount(row.quantity,row.unit)}</small>}
      {reference && <small className="wholesale-alert">{!current(row,Date.now(),60)?'Price expired':row.referenceReason||row.matchIssue||'Selection unconfirmed'}</small>}
      {row.moq>quantity && <small className="wholesale-alert">Minimum exceeds your order of {amount(quantity)}.</small>}
      {valid(example) && <b>Estimate {price(example)} for {amount(row.quantity,row.unit)}
        {row.dutyScenario?' if duty is extra':' if tariffs are covered'}</b>}
      <small>Checked {checked(row.checkedAt)}</small>
    </> : <small>{groups.unavailable.length?'Matching sellers cannot fill this order.':
      leads>0?amount(leads,'listing')+' found. No delivered quote confirmed for this selection.':
      catalog.discoveryChecks?.interrupted||catalog.status==='interrupted'?'Supplier search interrupted.':'No matching offer confirmed.'}</small>}
  </div>
}

function SellerChecks({result,verifiedStores}){
  const {supplier={},alibaba={}}=result
  const scan=supplier.deliverySearch||{}
  const count=n=>Number.isInteger(n)&&n>=0
  const ali=scan.allDetailStores??supplier.detailStores
  const b2b=alibaba.sellersChecked
  const discovery=alibaba.discoveryChecks||{}
  const published=alibaba.publishedChecks||{}
  const leads=scan.candidateStores??scan.matchedSellers
  const itemCount=scan.itemIdsSearched||0
  const b2bCount=published.itemIdsSearched||0
  const recent=published.recentIds||0
  const publicSearch=itemCount>0||b2bCount>0||recent>0||discovery.listingsFound>0||scan.catalogSearchesAttempted>0
  const targeted=[['AliExpress',supplier.ddpSearch],['Alibaba.com',alibaba.ddpSearch]].filter(([,s])=>s)
  if(!count(ali)&&!count(b2b)&&!publicSearch)return null
  const details=[
    ['AliExpress',ali,(supplier.detailRead||0)+(scan.alternativeRead||0),verifiedStores.ali],
    ['Alibaba.com',b2b,alibaba.detailChecks,verifiedStores.alibaba]
  ].filter(([,stores])=>count(stores))
  const totals=verifiedStores.ali+verifiedStores.alibaba
  const metrics=details.length?details.map(([name,n])=>name+' '+n):[
    itemCount>0&&'AliExpress '+amount(itemCount,'ID'),
    (b2bCount+recent)>0&&'Alibaba.com '+amount(b2bCount+recent,'ID'),
    totals===0?'No verified total':amount(totals,'seller')+' with verified totals'
  ].filter(Boolean)
  return <details className="seller-checks">
    <summary>Seller checks · {metrics.join(' · ')}</summary>
    {details.map(([name,n,read,verified])=><small key={name}>
      <b>{name}</b> · {amount(n,'seller')} in {amount(read||0,'listing')} reviewed · {amount(verified,'seller')} with a verified total
    </small>)}
    {details.length>0&&<small>Counts cover marketplace listings read, including rejected options. Totals also include matching seller quotes and checkouts for this order.</small>}
    {itemCount>0&&<small data-search-ids="ali">AliExpress · {leads>0&&amount(leads,'potential store')+' · '}
      {amount(itemCount,'listing ID')} submitted, including regional links to the same item.
      {scan.itemIdsIncomplete>0&&' Searches for '+scan.itemIdsIncomplete+' did not finish.'}</small>}
    {scan.sellerLeads?.length>0&&<>
      <ul className="wholesale-leads">
        {scan.sellerLeads.map(r=><li key={r.url}>
          <RecordLink url={r.url}>{r.store}</RecordLink>
          <small>{r.option?'SKU lookup · '+r.option:'Related listing · option unknown'}</small>
        </li>)}
      </ul>
      <small>These are search leads. Availability and checkout charges can change.</small>
    </>}
    {targeted.map(([name,s])=><small key={'ddp-'+name} data-ddp-source={name}>
      {name} duty-paid search · {s.status==='completed'?amount(s.candidates,'candidate listing'):
        s.status==='limit'?'Free quota reached':s.status==='no-results'?'No usable listings':
        s.status==='not-configured'?'Feed disconnected':'Search interrupted'}
    </small>)}
    {supplier.choiceSearch && <small data-choice-check>
      AliExpress Choice · {amount((supplier.choiceSearch.opened||0)+(scan.choiceAdditionalRead||0),'listing')} checked for shipping terms
    </small>}
    {targeted.length>0 && <small>Search matches are leads. Only a seller quote or checkout covering this order can confirm prepaid duty.</small>}
    {scan.skuIdsSearched>0 && <small>AliExpress · Public indexes searched for {scan.skuIdsSearched-(scan.skuIdsIncomplete||0)} of {amount(scan.skuIdsSearched,'SKU')}.</small>}
    {scan.familySearchTerm && <small>Also searched for {scan.familySearchTerm} delivery terms. Only quotes for the requested variant qualify.</small>}
    {scan.catalogSearchesAttempted>0&&<small data-catalog-coverage>
      Seller catalogs · {scan.catalogSearches} of {scan.catalogSearchesAttempted} searches completed · {amount(scan.catalogPagesAttempted,'page')} requested.
      {scan.catalogPriorPagesAttempted>0&&' Retried '+amount(scan.catalogPriorPagesAttempted,'link')+' found in the last 24 hours. Each price needs a fresh record.'}
    </small>}
    {b2bCount>0 && <small data-search-ids="alibaba">Alibaba.com delivery terms searched for {amount(b2bCount,'item ID')}.</small>}
    {recent>0 && <small>Alibaba.com · {amount(recent,'recent lookup')} reused or still running.</small>}
    {discovery.priorListings>0 && <small>Alibaba.com · {amount(discovery.priorListings,'listing')} from the last 24 hours retained for a fresh delivery search.</small>}
    {publicSearch&&<small>Only a matching seller quote or checkout can confirm prepaid duty. A search result alone cannot.</small>}
    {(scan.catalogInterrupted||scan.alternativeInterrupted||scan.optionSearchInterrupted||alibaba.pricingIncomplete||
      discovery.interrupted||published.interrupted||scan.termsSearchCompleted===false||
      scan.itemSearchesCompleted<Math.ceil(itemCount/5)||scan.skuSearchesCompleted<Math.ceil(scan.skuIdsSearched/5))&&
      <small>Some additional supplier checks could not finish.</small>}
  </details>
}

function DutyPaidResult({selection,postalCode,shown}){
  const {market,offer}=selection
  const alreadyShown=shown.some(row=>row&&row.url===offer.url&&row.sku===offer.sku&&
    row.total===offer.total&&row.dutyIncluded===true&&row.seller===offer.seller)
  return <section className="wholesale-duty-paid" aria-label="Lowest duty-paid total" data-paid-source={market}>
    <div className="wholesale-line">
      <b>Lowest duty-paid total · {postalCode}</b>
      <strong>{price(offer.total)}</strong>
    </div>
    <small>{market} · <RecordLink url={offer.url}>{offer.seller}</RecordLink> · {offer.variant}</small>
    <small>{verifiedCheckout(offer)?'Verified checkout':'Seller delivery quote'} · Shipping, tax and duty covered · {checked(offer.checkedAt)}</small>
    {!alreadyShown&&market==='AliExpress'&&offer.shippingService&&<small>Delivery via {offer.shippingService}</small>}
    {!alreadyShown && <details>
      <summary>View charges and evidence</summary>
      <Quote name={market} row={offer}/>
    </details>}
  </section>
}

function Comparison({result,aliPrices,groups}) {
  const actual=wholesaleComparison(result,aliPrices)
  const alternatives=actual.dutyPaid||actual.ali?[]:alternativeServices(result,aliPrices)
  const {quantity,postalCode,checkout,lowest}=actual
  const plug=plugRequirement(result)
  const product=result.query||result.translatedQuery||result.supplier?.query
  const scope=[quantity && amount(quantity),plug&&!/plug/i.test(product)&&plug+' plug',postalCode && 'ZIP '+postalCode].filter(Boolean).join(' · ')
  const estimate=!actual.ali&&!actual.alibaba&&wholesaleEstimates(result,aliPrices)
  // Compare two checkouts first. A delivery quote can stand on its own
  // without being mistaken for an observed marketplace checkout.
  const pair=checkout.winner?checkout:actual
  const {ali,alibaba}=estimate||pair
  const summary=checkout.winner?'Matched checkouts':estimate?'Estimated delivery totals':
    pair.winner?'Matched delivery quotes':ali||alibaba?'Delivery by marketplace':'Marketplace prices'
  const platforms=[['ali','AliExpress'],['alibaba','Alibaba.com']]
  const other=platforms.flatMap(([key,name])=>[lowest[key],checkout.lowest[key]]
    .filter((row,i,rows)=>row && row!==pair[key] && rows.indexOf(row)===i)
    .map(row=>({name,row})))
  if(!result.alibaba.offers?.length&&!ali&&!aliPrices?.storeOptions?.length&&!aliPrices?.trackedOptions?.length&&!aliPrices?.advertised&&
     !result.supplier?.detailRead&&!result.alibaba.detailChecks&&!result.alibaba.discoveryChecks?.listingsFound&&
     !result.supplier?.deliverySearch?.itemIdsSearched&&!result.alibaba.publishedChecks?.itemIdsSearched)return null
  return <div className="wholesale-comparison" data-winner={checkout.winner||undefined}>
    {product && <b className="wholesale-product">{product}</b>}
    <div className="wholesale-line">
      <b>{summary}</b>
      <small>{scope}</small>
    </div>
    <SellerChecks result={result} verifiedStores={actual.verifiedStores}/>
    {actual.dutyPaid && <DutyPaidResult selection={actual.dutyPaid} postalCode={postalCode} shown={[ali,alibaba]}/>}
    <div className="wholesale-totals">
      {ali ? <Quote name="AliExpress" row={ali} estimate={!!estimate}/> :
        <ItemLead result={result} aliPrices={aliPrices} quantity={quantity} postalCode={postalCode}/>}
      {alibaba ? <Quote name="Alibaba.com" row={alibaba} estimate={!!estimate}/> :
        <WholesaleLead groups={groups} quantity={quantity} catalog={result.alibaba}/>}
    </div>
    {alternatives.length>0 && <section className="wholesale-routes" aria-label="Other AliExpress shipping options">
      <b>Other AliExpress sellers on listed US routes</b>
      <small>These services support prepaid duty. The sellers haven’t confirmed coverage for this order.</small>
      {alternatives.map(r=><div key={r.url} data-route-seller={r.seller}>
        <div className="wholesale-line">
          <RecordLink url={r.url}>{r.seller}</RecordLink>
          <b>Item {price(r.price)} · US shipping {price(r.dutyReview.shipping)}</b>
        </div>
        <small>{r.variant} · <RecordLink url={r.dutyReview.routePolicy.recordUrl}>{r.shippingMethod}</RecordLink> · {checkedDate(r.checkedAt)}</small>
      </div>)}
    </section>}
    {checkout.winner ? <>
      <b>{checkout.winner==='Tie'?'Same checkout total':checkout.winner+' is cheaper by '+price(checkout.savings)}</b>
      <small>Lowest matched checkouts found for this variant, quantity and ZIP.</small>
    </> : pair.winner ?
      <small>{pair.winner==='Tie'?'Both delivered quotes are equal.':pair.winner+' quotes '+price(pair.savings)+' less for this variant.'} Both checkouts must be verified to confirm the cheaper order.</small>
      : <small>{!actual.dutyPaid&&postalCode&&!actual.ali&&!actual.alibaba&&
          (result.supplier?.ddpSearch||result.alibaba?.ddpSearch||result.supplier?.deliverySearch?.itemIdsSearched||
            result.alibaba?.publishedChecks?.itemIdsSearched)?
          'No seller confirmed a duty-paid total for this order to ZIP '+postalCode+'.':actual.reason}</small>}
    {estimate && <small>{estimate.assumptions.join(' ')}</small>}
    {other.map(({name,row})=><div className="wholesale-other" key={name+row.url+row.variant+row.total}>
      <small>Lowest {name} {verifiedCheckout(row)?'checkout':'delivery quote'} found separately · <b>{price(row.total)}</b></small>
      <small><RecordLink url={row.url}>{row.seller}</RecordLink> · {row.variant} · {checked(row.checkedAt)}</small>
    </div>)}
  </div>
}

function Charges({offer,confirmed}) {
  const {shipping,countryFreight,freightQuantity,freightMethod,freightUnit,unit,tax,taxUrl,duty,dutyIncluded,tariffFlag}=offer
  const bundled=confirmed?.shippingIncluded===true
  const national=!bundled && !valid(shipping) && valid(countryFreight) && freightQuantity>0
  const tariff=dutyIncluded ? 'Included' : valid(duty) ? price(duty) : tariffFlag ? 'Listed as included' : 'Unconfirmed'
  const ref=!bundled && !national && !valid(shipping) && valid(offer.freightReference)
  if (!ref && !national && !valid(shipping) && !valid(tax) && !valid(duty) && !tariffFlag && !dutyIncluded) return null
  return <>
    <dl className="wholesale-charges">
      <div><dt>{national?'US shipping':ref?'US rate reference':'Shipping'}</dt><dd>{bundled?'Included':price(national?countryFreight:ref?offer.freightReference:shipping)}</dd></div>
      <div><dt>Sales tax</dt><dd><RecordLink url={taxUrl}>{confirmed?.taxIncluded?'Included':price(tax)}</RecordLink></dd></div>
      <div><dt>Duty</dt><dd>{tariff}</dd></div>
    </dl>
    {national && <small>{[freightMethod, 'US rate for '+amount(freightQuantity,freightUnit||unit)].filter(Boolean).join(' · ')}. ZIP rate unconfirmed.</small>}
    {offer.conflictingFreight!=null && <small className="wholesale-alert">Another service lists {price(offer.conflictingFreight)} for this order. Conflicting rates excluded from totals.</small>}
    {tariffFlag && !dutyIncluded && !valid(duty) && <small>The listing mentions tariff coverage. Checkout confirmation is missing.</small>}
  </>
}

function Evidence({offer,provider}) {
  const {url,title,checkedAt,expiresAt,available,sku,terms,shipsFrom,packQuantity,tiers=[],unit}=offer
  const status=available===true?'Available':available===false?'Unavailable for this order':'Availability unconfirmed'
  return <details className="wholesale-evidence">
    <summary>View evidence{tiers.length>0 && ' and price tiers'}</summary>
    <div>
      <RecordLink url={url}>{title||'Alibaba.com listing'}</RecordLink>
      {offer.sourceMethod==='Manufacturer catalog'&&[offer.priceEvidence,offer.moqEvidence].map((ev,i)=>ev&&<small key={i}>
        <RecordLink url={ev.url}>{ev.locator|| (i?'Minimum order':'Item price')}</RecordLink> · {checked(ev.checkedAt)}</small>)}
      <small>{[provider,'Alibaba.com',checkedAt && 'Checked '+checked(checkedAt)].filter(Boolean).join(' · ')}</small>
      <small>{[status,shipsFrom==='CN'?'Ships from China':shipsFrom||'Ship origin unconfirmed',terms,sku && 'SKU '+sku,
        packQuantity>1 && amount(packQuantity)+' per pack',expiresAt && 'Recheck by '+checked(expiresAt)].filter(Boolean).join(' · ')}</small>
      {offer.taxUrl && offer.taxCheckedAt && <small><RecordLink url={offer.taxUrl}>General sales tax</RecordLink> · {checked(offer.taxCheckedAt)}</small>}
      {offer.deliveryEvidence?.map((ev,i)=><small key={i}><RecordLink url={ev.url}>{ev.locator}</RecordLink> · {checked(ev.checkedAt)}</small>)}
      {offer.dutyScenario && <small>{offer.dutyScenario.reason}. {offer.dutyScenario.components.map(c=>c.code+' · '+c.rate+'%').join(' / ')} · {checked(offer.dutyScenario.checkedAt)}</small>}
      {tiers.length>0 && <dl className="wholesale-tiers">
        {tiers.map(({minimum,maximum,price:cost},i)=><div key={i}>
          <dt>{maximum===minimum ? amount(minimum,unit) : minimum.toLocaleString('en-US')+(maximum?'–'+maximum.toLocaleString('en-US'):'+')+' '+plural(unit)}</dt>
          <dd>{price(cost)} each</dd>
        </div>)}
      </dl>}
    </div>
  </details>
}

function Offer({offer,provider,requested,confirmed,group}) {
  const {unit='unit',unitPrice,minPrice,maxPrice,quantity,moq,goodsTotal,available,scope}=offer
  const expired=offer.expiresAt && Date.parse(offer.expiresAt)<=Date.now()
  const reference=group==='reference'||scope==='reference'||available===false||expired||offer.matchIssue||(scope==='delivered'&&!confirmed)
  const range=scope==='range'||(!valid(unitPrice)&&valid(minPrice)&&valid(maxPrice))
  const label=range ? price(minPrice)+(maxPrice!==minPrice?'–'+price(maxPrice):'') : price(unitPrice)
  return <li className="wholesale-offer" data-listing-id={offer.listingId}>
    <div className="wholesale-line">
      <RecordLink url={offer.url}>{offer.seller||offer.title}</RecordLink>
      {reference ? <small className="wholesale-alert">{expired?'Expired':available===false?'Unavailable for this order':offer.referenceReason||'Reference only'}</small>
        : offer.manufacturer && <small>Manufacturer</small>}
    </div>
    {offer.seller && <small>{[offer.title,offer.variant].filter(Boolean).join(' · ')}</small>}
    {offer.sourceMethod==='Manufacturer catalog'&&<small>
      <RecordLink url={offer.referenceUrl}>Manufacturer-published Alibaba offer</RecordLink> · SKU {offer.sku}
    </small>}
    {offer.matchIssue && <small className="wholesale-alert">{offer.matchIssue} · excluded from exact matches</small>}
    <div className="wholesale-line">
      <span><strong>{label}</strong> / {unit}</span>
      <b>{moq>0?'MOQ '+amount(moq,unit):'MOQ unconfirmed'}</b>
    </div>
    {range ? <small>Price varies by option. Choose a variant to confirm the subtotal.</small>
      : valid(goodsTotal) && quantity>0 && <div className="wholesale-line">
        <span>Goods for {amount(quantity,unit)}</span><b>{price(goodsTotal)}</b>
      </div>}
    {moq>requested && <small className="wholesale-alert">Minimum exceeds the requested {amount(requested,unit)}.</small>}
    <Charges offer={offer} confirmed={confirmed}/>
    {offer.shippingNote && <small>{offer.shippingNote}</small>}
    {!reference && !range && valid(offer.freightReference) && (valid(offer.scenarioTotal)||valid(offer.beforeDuty)) &&
      <small>Assumes the original {offer.referenceMethod} rate applies to {amount(quantity,unit)}.</small>}
    {!reference && !range && valid(offer.scenarioTotal) &&
      <div className="wholesale-line"><span>If the listed tariff coverage applies</span><b>{price(offer.scenarioTotal)}</b></div>}
    {!reference && !range && valid(offer.beforeDuty) &&
      <div className="wholesale-line"><span>Estimate before duty</span><b>{price(offer.beforeDuty)}</b></div>}
    {!reference && !range && offer.dutyScenario && <>
      <div className="wholesale-line">
        <span>If duty is extra (+{price(offer.dutyScenario.duty)})</span>
        <b>{price(offer.dutyScenario.total)}</b>
      </div>
      <small>Assumes Chinese origin and <RecordLink url={offer.dutyScenario.lineUrl}>HTS {offer.dutyScenario.hts}</RecordLink>. Excludes possible entry and carrier fees.</small>
    </>}
    {confirmed ? <div className="wholesale-line"><b>Delivered to {confirmed.postalCode}</b><strong>{price(confirmed.total)}</strong></div>
      : !reference && !range && valid(offer.estimatedTotal) && <div className="wholesale-line">
        <span>Estimated US total</span><b>{price(offer.estimatedTotal)}</b>
      </div>}
    <Evidence offer={offer} provider={provider}/>
  </li>
}

const pricingMessages={
  checking:'Checking supplier prices and minimum orders…',
  interrupted:'The price check was interrupted.',
  limit:'The free price lookup limit was reached.',
  'not-configured':'Live Alibaba.com pricing is not connected.',
  'no-match':'No matching price and minimum order were confirmed.'
}

export default function AlibabaWholesale({data}) {
  const {result,aliPrices}=useMarketplacePrices()
  const {offers=[],links=[],pricingStatus,pricingCheckedAt,provider}=data
  const stamp=pricingCheckedAt||data.checkedAt
  const merged={...result,alibaba:data}
  const groups=wholesaleGroups(merged)
  const renderOffer=(offer,group)=><Offer key={[offer.listingId,offer.sku].join('-')} offer={offer} group={group}
    provider={provider} requested={data.quantity||1} confirmed={offer.scope==='delivered' &&
      wholesaleComparison({...result,alibaba:{...data,offers:[offer]}},null).alibaba}/>
  const discovery=links.length>0 && <ul className="product-data-offers">
    {links.map(row=><li key={row.listingId}>
      <RecordLink url={row.url}>{row.title}</RecordLink>
      {row.previouslyIndexedAt&&<small>Earlier search · {checked(row.previouslyIndexedAt)}</small>}
      <small>{row.kind==='supplier' ? (row.broader?'Related catalog · ':'Supplier page · ')+row.matchedTerm :
        row.broader?'Model family · '+row.matchedTerm+' · Selected variant unconfirmed':'Product listing'}</small>
    </li>)}
  </ul>
  return <tr data-marketplace="alibaba"><th scope="row">Alibaba.com <small className="product-data-note">Wholesale</small></th>
    <td><div className="wholesale-panel">
      <Comparison result={merged} aliPrices={aliPrices} groups={groups}/>
      {groups.order.length>0 && <ul className="wholesale-offers">{renderOffer(groups.order[0],'order')}</ul>}
      {Object.entries({order:'More offers for your quantity',bulk:'Higher minimum orders',
        reference:'Unconfirmed options and conditions',unavailable:'Unavailable for this order'}).map(([key,label])=>{
        const rows=key==='order'?groups.order.slice(1):groups[key]
        return rows.length>0 && <details key={key} className="wholesale-group" data-group={key}>
          <summary>{label} ({rows.length})</summary>
          <ul className="wholesale-offers">{rows.map(offer=>renderOffer(offer,key))}</ul>
        </details>
      })}
      {!offers.length && pricingMessages[pricingStatus] && <small role="status">{pricingMessages[pricingStatus]}</small>}
      {data.discoveryTerm && <small>Also searched “{data.discoveryTerm}” and checked the requested options.</small>}
      <div className="wholesale-line">
        <RecordLink url={data.searchUrl}>Search Alibaba.com</RecordLink>
        {stamp && <small>{data.pricingCached||data.cached?'Last checked':'Checked'} {checkedDate(stamp)}</small>}
      </div>
      {discovery ? offers.length ? <details>
        <summary>Additional search links ({links.length})</summary>{discovery}
      </details> : discovery : !offers.length && !pricingMessages[pricingStatus] && <small>Open the supplier search to see current listings and minimum orders.</small>}
    </div></td>
  </tr>
}
