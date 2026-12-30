import {useEffect, useRef, useState} from 'react'
import {RefreshCw} from 'lucide-react'
import {RecordLink, recordDate} from './RecordLink.jsx'
import {aliExpressItem,listingChecks} from './storeOffers.js'
import {aliVariants,regularComparison} from './aliVariants.js'
import {supplierBoard} from './priceBoard.js'
import {retailPriceDisplay} from './retailSample.js'
import {aliPriceHighlights,selectedAliPrice,trackedCharges,trackedCoupon,listingComparison} from './aliPriceHighlights.js'
export {aliExpressItem}
import {api} from './store.js'
import {nextPriceCheck,retryPriceCheck,retainMarketListings,recentSellerItems,withRecentItems} from './priceRefresh.js'
import {analystTopic,rememberOffer} from './analystTopic.js'
import BuyingPlan, {ListingActivity} from './BuyingPlan.jsx'
import {useBuyingPlan} from './useBuyingPlan.js'
import {combinedCatalog,compareFactories,sourcingTarget} from './factoryTarget.js'
import {MarketplacePriceContext, useMarketplacePrices} from './marketplacePriceState.js'
import {useAliCheckout} from './AliCheckout.jsx'
import AliItemPicker,{sellerLocation} from './AliItemPicker.jsx'
import './marketplacePrices.css'

const dollars = new Intl.NumberFormat('en-US', {style:'currency', currency:'USD'})
const unitDollars = new Intl.NumberFormat('en-US', {style:'currency', currency:'USD',maximumFractionDigits:4})
const clock = new Intl.DateTimeFormat('en-US', {
  year:'numeric', month:'short', day:'numeric', hour:'2-digit', minute:'2-digit', timeZoneName:'short',
})

function money(amount,formatter=dollars) {
  if (amount == null || String(amount).trim() === '' || !Number.isFinite(Number(amount))) return '—'
  return formatter.format(Number(amount))
}

function Checked({at}) {
  const time = Date.parse(at)
  return Number.isFinite(time) ? <time dateTime={at} title={new Date(time).toUTCString()}>{clock.format(time)}</time> : null
}

export function ListingUnits({offer}) {
  const n=offer.packQuantity
  if (!(n>0)) return null
  const unit=['pack','component'].includes(offer.countBasis)?offer.countBasis:'piece'
  return <>{n} {unit}{Number(n)===1?'':'s'}{offer.unitPrice!=null && unit!=='component' &&
    <> · {money(offer.unitPrice,unitDollars)}/{unit}</>}</>
}

export function ShippingEstimate({offer}) {
  if (Number.isFinite(offer.shippingUS) && Number.isFinite(offer.priceWithUSShipping)) return <small className="mp-shipping">
    {money(offer.shippingUS)} US shipping · <b>{money(offer.priceWithUSShipping)}</b> before tax and duty
    {offer.shipsFrom && ' · Ships from '+offer.shipsFrom}
  </small>
  if (offer.priceWithShipping==null || offer.shippingEstimate==null || !offer.shippingPostalCode) return null
  return <small className="mp-shipping" title={offer.shippingLocator}>
    + {money(offer.shippingEstimate)} shipping to {offer.shippingPostalCode}
    {' · '}<strong>{money(offer.priceWithShipping)}</strong> est. before tax
    {offer.shippingService && <> · {offer.shippingService}</>}
  </small>
}

export function supplierLabel(offer,source) {
  if (source.feed==='export') return 'Ad Center export · Promotion'
  if (offer.sourceMethod==='OneFindMe') return 'US listing via OneFindMe'
  if (offer.sourceMethod?.endsWith('.productdetail.get')) return 'Affiliate API · Product details'
  if (offer.sourceMethod?.endsWith('.hotproduct.query')) return 'Affiliate API · Hot products'
  return 'Affiliate API'
}

export function RetailLinkNote({offer,alternatives=[]}) {
  if (offer?.priceBasis==='seller-variant-ask' && offer.catalogPrice>0 && offer.catalogPrice!==offer.price)
    return <small className="mp-link-note">Seller price replaces the {money(offer.catalogPrice)} catalog price.</small>
  if (offer?.retailCheckReason) return <small className="mp-link-note">{offer.retailCheckReason}</small>
  if (offer?.retailLinkStatus==='currency-mismatch') return <small className="mp-link-note">
    Seller currency differs{offer.sellerCurrency && <> · {offer.sellerCurrency} {offer.sellerAmount}</>}. Check the US price with the store.
  </small>
  if (!offer?.retailLinkStatus || offer.retailLinkStatus==='responded') return null
  const other=alternatives.find(row=>row.retailLinkStatus==='responded' && row.url!==offer.url)
  return <small className="mp-link-note">
    {offer.retailLinkStatus==='blocked'?'Store blocked the link check':'Store link unconfirmed'}
    {offer.linkCheckedAt && <> · <Checked at={offer.linkCheckedAt}/></>}
    {other && <>{' · '}<RecordLink url={other.url}>Another listing · {money(other.price)} · {other.title}</RecordLink></>}
  </small>
}

function PriceAge({source}) {
  const lifetime = (source.name==='Shopify' ? 10 : 60)*60000
  const expires = Date.parse(source.checkedAt)+lifetime
  const [now,setNow] = useState(Date.now)
  useEffect(()=>{
    const update=()=>setNow(Date.now())
    const remaining=expires-Date.now()
    const timer=remaining>0 ? setTimeout(update,remaining+1) : null
    document.addEventListener('visibilitychange',update)
    return ()=>{clearTimeout(timer);document.removeEventListener('visibilitychange',update)}
  },[expires])
  if (Number.isFinite(expires) && now<expires) return null
  return <small className="mp-age">Earlier observation · Refresh for current prices.</small>
}

export function unavailableReason(source) {
  const reason = source.reason || ''
  if(source.optionCheck==='free-limit')return 'The free AliExpress option lookup has reached its limit. No current price was returned for this selection.'
  if (source.catalogReferences?.length && !source.listings?.length) return 'Catalog prices found. Seller confirmation unavailable.'
  if (source.status === 'key missing') {
    return source.name === 'AliExpress' ? 'The AliExpress Affiliate price feed is awaiting connection.' : 'Price feed awaiting connection.'
  }
  if (source.status === 'no match') return 'The search returned no matching item price in USD.'
  if (/offline/i.test(reason)) return 'Live price checks are turned off.'
  if (source.name === 'TikTok Shop' && source.status === 'blocked') return 'Search link available.'
  if (/written approval/i.test(reason)) return 'The marketplace requires approval for price comparisons.'
  if (/timeout|timed? out|deadline|time limit/i.test(reason)) return 'The price lookup timed out.'
  if (source.status === 'blocked') return 'The marketplace restricted access to its prices.'
  return 'The price lookup could not finish.'
}

function SearchLink({source}) {
  return source.searchUrl ? <RecordLink url={source.searchUrl}>Search {source.name}</RecordLink> : null
}

export function linkAvailable(source,url) {
  return !['dead','invalid'].includes(source?.linkChecks?.[url]?.linkStatus)
}

export function aliReferences(source) {
  return (source?.priceReferences || []).filter(row=>row?.title && row.referenceUrl &&
    aliExpressItem(row.url) && linkAvailable(source,row.url) && Number.isFinite(row.price) && row.price>0)
    .sort((a,b)=>Number(!!a.conflict)-Number(!!b.conflict) || a.price-b.price).slice(0,5)
}

export function AdvertisedPrices({source}) {
  if(!source?.marketListings?.length)return null
  const rows=supplierBoard(source)
  if(!rows.length)return null
  const leader=rows[0]
  const earlier=aliReferences(source).find(row=>!row.conflict && row.price<leader.price &&
    row.priceDate && Date.parse(row.priceDate)<=Date.now() && Date.now()-Date.parse(row.priceDate)<90*86400000)
  const byUnit=rows.filter(r=>r.unitPrice>0 && r.packQuantity>1 && r.countBasis==='piece')
    .sort((a,b)=>a.unitPrice-b.unitPrice)[0]
  return <section className="mp-references price-board" aria-label="AliExpress advertised prices">
    <div className="price-board-heading">
      <span>Lowest advertised item price</span><strong>{money(leader.price)}</strong>
    </div>
    <small>US market · <Checked at={leader.checkedAt}/> · One offer per store</small>
    <ol>{rows.map(r=><li key={r.url}>
      <div><RecordLink url={r.url}>{r.seller||r.store||r.title}</RecordLink>
        <small>{r.title}</small>
        {(r.reportedOrders>0 || r.reportedRating>0) && <small>
          {r.reportedOrders>0 && r.reportedOrders.toLocaleString('en-US')+' listing orders · period unspecified'}
          {r.reportedRating>0 && (r.reportedOrders>0?' · ':'')+r.reportedRating+'/5'}
        </small>}
      </div>
      <div className="mp-sku-price"><strong>{money(r.price)}</strong>
        {r.packQuantity>0 && <small><ListingUnits offer={r}/></small>}
        <small>{r.sourceMethod==='OneFindMe'?'OneFindMe':'AliExpress'}</small>
      </div>
    </li>)}</ol>
    {byUnit && <small>Lowest per piece among counted multipacks · <RecordLink url={byUnit.url}>{money(byUnit.unitPrice,unitDollars)} × {byUnit.packQuantity}</RecordLink></small>}
    {earlier && <p>Lower price seen earlier · <RecordLink url={earlier.url}>{money(earlier.price)} · {earlier.store||earlier.title}</RecordLink>
      {' · '}<RecordLink url={earlier.referenceUrl}>{earlier.sourceMethod}, {recordDate(earlier.priceDate)}</RecordLink>. Current price unconfirmed.</p>}
    <p>{rows.some(r=>r.matchScope==='knownListing')?'These listings previously offered the selected model. ':''}
      The advertised price can apply to a different option or a first order. Confirm the variant, seller location and delivery charges before costing.</p>
  </section>
}

function RegularSellers({data,tax}) {
  const {groups,additional,postalCode,quantity}=data
  return <section className="mp-regular" aria-label="AliExpress regular price comparison">
    <strong>Regular price check{postalCode?' · '+postalCode:''} · {quantity} {quantity===1?'unit':'units'}</strong>
    {groups.filter(g=>g.offers.length).map(({variant,offers,regular,delivered})=><div className="mp-regular-group" key={variant}>
      <b>{variant}</b>
      {delivered?<p>Lowest confirmed delivery total · <strong>{money(delivered.total)}</strong> from {delivered.store}</p>:
        regular?<p>Lowest regular item price · <strong>{money(regular.price)}</strong> from {regular.store}. Delivery total unconfirmed.</p>:
        <p>{offers.every(r=>r.state==='promotion')?'Only new-shopper deals matched.':
          offers.some(r=>r.priceBasis==='public-sale')?'Public discounts are shown separately from regular prices.':
          'No regular price confirmed at another store.'}</p>}
      {offers.length>0 && <ul className="mp-skus">
        {offers.map(r=><li key={r.url}>
          <div><RecordLink url={r.url}>{r.store}</RecordLink>
            <small>{r.sku && <>SKU {r.sku} · </>}{r.referenceUrl?
              <RecordLink url={r.referenceUrl}>{r.sourceMethod} · {recordDate(r.priceDate)}</RecordLink>:
              <>Checked <Checked at={r.checkedAt}/></>}</small></div>
          <div className="mp-sku-price">
            <strong>{money(r.price)}</strong>{' '}
            <span className={'mp-eligibility is-'+r.state}>{r.state==='promotion'?'New shopper only':r.priceBasis==='public-sale'?'Public sale':r.state==='unconfirmed'?'Eligibility unclear':'Regular'}</span>
            <small>{Number.isFinite(r.shipping)?money(r.shipping)+' '+(r.shippingMethod||'shipping'):Number.isFinite(r.listedShipping)?
              money(r.listedShipping)+' listed shipping':'Shipping unconfirmed'}</small>
            {r.state==='delivered' && <small>{money(r.tax)} tax · {money(r.duty)} duty · <b>{money(r.total)} delivered</b></small>}
          </div>
        </li>)}
      </ul>}
    </div>)}
    {groups.some(g=>!g.delivered || g.offers.some(r=>r.state!=='delivered')) && <p>
      {tax?<><RecordLink url={tax.recordUrl}>Oregon general sales tax {money(tax.amount)} · <Checked at={tax.checkedAt}/></RecordLink>. </>:'Tax requires checkout confirmation. '}
      {groups.some(g=>g.offers.some(r=>Number.isFinite(r.shipping) && !r.total)) && postalCode==='97201' && 'Shipping shown for Portland before duty. '}
      {groups.some(g=>g.offers.some(r=>Number.isFinite(r.listedShipping))) && 'Listed shipping is a store banner. '}
      {groups.every(g=>!g.delivered)?'Duty to this destination is unconfirmed.':'Only complete quotes count toward the lowest delivered total.'}
    </p>}
    {additional.length>0 && <details>
      <summary>Other seller leads · {additional.length} without a confirmed option</summary>
      {additional.map(r=><small key={r.url}><RecordLink url={r.url}>{r.store}</RecordLink> · {r.sourceMethod} · <Checked at={r.checkedAt}/></small>)}
    </details>}
  </section>
}

export function AliStorefront({source}) {
  const {nextAt}=useMarketplacePrices()
  const now=Date.now()
  const {rows,past}=aliVariants(source,now)
  const checks=listingChecks(source)
  const comparison=regularComparison(source,now)
  if(!rows.length && !checks.length && !comparison && source?.refreshStatus!=='expired')return null
  const tax=source.generalTax?.recordUrl && source.generalTax.amount===0 ? source.generalTax : null
  const primary=rows.find(r=>r.active)?.item
  const hasCatalog=rows.some(r=>r.records.length)
  const replacement=rows.find(r=>r.recheck)?.recheck
  const knownEnd=past.some(item=>Date.parse(item.promotionEndsAt)<=now)
  const included=comparison?.groups.flatMap(g=>g.offers)||[]
  const compact=included.length>0 || (!primary && !replacement && source?.marketListings?.length>0)
  const EvidenceWrapper=compact?'details':'div'
  const otherRows=rows.filter(({item,active,records})=>records.length || !active ||
    !included.some(r=>r.url===item.url && r.variant===item.variant && r.price===item.price))
  return <section className="mp-references" aria-label="AliExpress variant prices">
    {comparison?<RegularSellers data={comparison} tax={tax}/>:
      primary?.checkout && !primary.newShopper && !primary.onePerShopper?<strong>Lowest checkout total · {money(primary.checkout.total)} to {primary.checkout.postalCode}</strong>:
      primary?<strong>Lowest observed subtotal · {money(primary.price+primary.shipping)} before duty</strong>:
      replacement?<strong>Latest option price · {money(replacement.price)} before delivery</strong>:
      rows.length>0 && <strong>AliExpress · {rows.length} matched {rows.length===1?'option':'options'}</strong>}
    {!comparison && past.length>0 && !primary && <p>{knownEnd?'The recorded promotion ended.':'The last store check expired.'} {replacement?'The updated option price still needs delivery terms.':'No newer regular price confirmed for these options.'}</p>}
    {!comparison && rows.length>0 && !primary?.checkout && <p>
      {primary && <>One unit to {primary.city}. </>}
      {tax?<><RecordLink url={tax.recordUrl}>Oregon general sales tax {money(tax.amount)} · <Checked at={tax.checkedAt}/></RecordLink>. </>:'Tax unconfirmed. '}
      Duty is unconfirmed. Shipping alone does not establish a delivered total.
    </p>}
    {nextAt && <small>Next automatic check · <Checked at={new Date(nextAt).toISOString()}/></small>}
    {comparison && past.length>0 && !primary && <small>{knownEnd?'The recorded promotion ended.':'The last store check expired.'}</small>}
    <EvidenceWrapper className="mp-option-details">
    {compact && <summary>Price history and other listings</summary>}
    {otherRows.length>0 && <ul className="mp-skus" aria-label="AliExpress variant records">
      {otherRows.map(({item,active,recheck,records})=>{
        const quote=active && item.checkout
        const label=item.optionValues?Object.entries(item.optionValues).filter(([k])=>!/^ships from$/i.test(k))
          .map(([k,v])=>/plug/i.test(k)?v+' plug':v).join(' / '):item.variant
        const last=!active && !recheck && item.expiresAt
        const prior=records.filter(r=>r!==recheck)
        return <li key={item.url+item.variant+(item.sku||'')}>
          <div><RecordLink url={item.url}>{label}</RecordLink>
            <small>{item.store}{item.sku?' · SKU '+item.sku:''}</small>
            {active && <small>{item.newShopper?'New shopper only · ':''}{item.onePerShopper?'Limit 1 · ':''}<Checked at={item.checkedAt}/></small>}
            {last && <small>Last checked <Checked at={item.checkedAt}/></small>}
            {recheck && <small><RecordLink url={recheck.referenceUrl}>{recheck.sourceMethod} · {recordDate(recheck.priceDate)}</RecordLink> · Item only</small>}
          </div>
          <div className="mp-sku-price">
            {active?<><strong>{money(item.price)}</strong><small>{money(item.shipping)} {item.shippingMethod||'shipping'}</small>
              {quote && <small>{money(quote.tax)} tax · {money(quote.duty)} duty · <b>{money(quote.total)} delivered</b></small>}</>:
              recheck?<strong>{money(recheck.price)}</strong>:
              last?<><small>Last seen{item.newShopper?' · promo':''}</small><b>{money(item.price)} item</b>
                <small>{money(item.shipping)} shipping · {item.city}</small></>:
              <><small>{item.newShopper?'Past promotion':'Past price'} · {recordDate(item.priceDate)}</small>
                <b>{money(item.price)} item</b></>}
          </div>
          {prior.length>0 && <details className="mp-sku-source" open={item===prior[0] || undefined}>
            <summary>{item===prior[0]?'View evidence':'Earlier option prices'}</summary>
            <small>{prior.map(r=>
            <span key={r.referenceUrl+r.variant}><RecordLink url={r.referenceUrl}>{r.sourceMethod} · {recordDate(r.priceDate)}</RecordLink>
              {r!==item && ' · '+money(r.price)+(r.newShopper?' promotional':' observed')}
              {r.shippingBanner && ' · Listing shows '+r.shippingBanner+' '+(r.shippingMethod||'shipping')+' before address selection'}
            </span>)}</small></details>}
        </li>
      })}
    </ul>}
    {otherRows.length>0 && <small>Choose the named option on the item page. {hasCatalog?'Catalog prices and shipping banners are for comparison only. ':''}Past offers are excluded from profit.</small>}
    {checks.length>0 && <section aria-label="AliExpress listing price checks">
      <strong>Listing price · options vary</strong>
      <ol>{checks.map(row=><li key={row.listingId}>
        <strong>{money(row.price)}<small><RecordLink url={row.referenceUrl}>DipScout</RecordLink></small></strong>
        <div><RecordLink url={row.url}>{row.title}</RecordLink>
          <small>{row.store && <>{row.store} · </>}Observed <Checked at={row.observedAt}/></small>
        </div>
      </li>)}</ol>
      <p>For comparison only. The listing price does not confirm the selected option, shipping, tax or duty.</p>
    </section>}
    {past.length>0 && <details>
      <summary>Expired offers ({past.length})</summary>
      <ol>{past.map(item=><li key={item.url+item.variant+item.checkedAt}>
        <strong>{money(item.price)}</strong>
        <div><RecordLink url={item.url}>{item.variant}</RecordLink>
          <small>{item.store} · {item.title}</small>
          <small>{item.newShopper?'New-shopper promotion · ':''}{money(item.shipping)} shipping to {item.city}</small>
          <small>Checked <Checked at={item.checkedAt}/> · Check expired <Checked at={item.expiresAt}/></small>
        </div>
      </li>)}</ol>
    </details>}
    </EvidenceWrapper>
  </section>
}

export function AliReferences({source}) {
  const rows=aliReferences(source)
  if (!rows.length) return null
  const best=rows.find(row=>!row.conflict)
  const current=source.marketListings?.length>0
  const primary=current || source.listings?.length>0 || source.manufacturerListings?.length>0 || source.storefrontOffers?.length>0
  return <details className="mp-references" open={!primary || undefined}>
    <summary>{current?'Other AliExpress price records':best ? <>Lowest tracked AliExpress item price · <strong>{money(best.price)}</strong></> :
      'AliExpress price records disagree'} · {rows.length} {rows.length===1?'item':'items'}</summary>
    <p>Independent price records. Check the variant and US availability on AliExpress. Shipping, tax, duty and seller location are unconfirmed.</p>
    <ol aria-label="AliExpress price references">{rows.map(row=><li key={row.url}>
      <strong>{money(row.price)}</strong>
      <div><RecordLink url={row.url}>{row.title}</RecordLink>
        <small>{row.store && <>{row.store} · </>}{row.packQuantity>0 && <><ListingUnits offer={row}/> · </>}
          <RecordLink url={row.referenceUrl}>{row.sourceMethod} · {row.priceDate ? 'Price dated' : 'Page updated'} {recordDate(row.priceDate || row.pageDate)}</RecordLink>
          {row.sku && <> · SKU {row.sku}</>}
        </small>
        <small>{!row.priceDate && 'Price date unpublished · '}Checked <Checked at={row.checkedAt}/></small>
        <ListingActivity row={row}/>
        {row.conflict && <small>Excluded from ranking. <RecordLink url={row.conflict.referenceUrl}>{row.conflict.sourceMethod} reports {money(row.conflict.price)} · {row.conflict.priceDate?'Price dated':'Page updated'} {recordDate(row.conflict.priceDate || row.conflict.pageDate)}</RecordLink></small>}
        <ListingLinkStatus source={source} url={row.url}/>
      </div>
    </li>)}</ol>
  </details>
}

export function ListingLinkStatus({source,url}) {
  const check=source?.linkChecks?.[url]
  if (!source?.manufacturerSearch || !check) return null
  const message=check.linkStatus==='responded'?'Link responded · Stock unchecked':
    check.linkStatus==='blocked'?'Link check blocked by marketplace':'Link availability unconfirmed'
  return <small title={check.linkReason}>{message}{check.linkCheckedAt && <> · <Checked at={check.linkCheckedAt}/></>}</small>
}

export function ManufacturerMatches({source}) {
  if (!source?.manufacturerSearch) return null
  const offers=source.manufacturerListings || []
  const leads=(source.links || []).filter(row=>row.makerReference && linkAvailable(source,row.url))
  return <div className="mp-maker">
    {offers.length>0 && <><strong>China manufacturer · Lowest item price found {money(offers[0].price)}</strong>
      {offers.map(row=><div key={row.url}>
        <span><RecordLink url={row.url}>{row.title}</RecordLink> · {money(row.price)}</span>
        <RecordLink url={row.manufacturerEvidence.recordUrl}>{row.manufacturerEvidence.manufacturer} · Manufacturer record</RecordLink>
        <small>Made in China · Manufacturer-declared seller · Before shipping, tax and duty</small>
        <small>{row.manufacturerEvidence.recordLocator} · <Checked at={row.manufacturerEvidence.checkedAt}/></small>
        <small>{supplierLabel(row,source)} · <Checked at={row.checkedAt}/></small>
        <ListingLinkStatus source={source} url={row.url}/>
      </div>)}</>}
    {!offers.length && !source.marketListings?.length && !source.listings?.length && !source.storefrontOffers?.length && !source.optionRecords?.length && !listingChecks(source).length && !aliReferences(source).length && <p className="mp-note">No priced listing tied the exact item to its Chinese manufacturer as seller.</p>}
    {leads.map(row=><div key={row.url}><RecordLink url={row.url}>{row.title}</RecordLink>
      {' · '}<RecordLink url={row.makerReference.recordUrl}>{row.makerReference.manufacturer} · Manufacturer record</RecordLink>
      <ListingLinkStatus source={source} url={row.url}/></div>)}
  </div>
}

function SupplierLeads({source}) {
  const {aliPrices}=useMarketplacePrices()
  const named=[], unnamed=[]
  for (const link of source.links || []) {
    if (!linkAvailable(source,link.url) || link.makerReference) continue
    const url = aliExpressItem(link.url)
    if (!url) continue
    const title=link.title?.trim()
    if (!title || link.unnamed || /^AliExpress\s+item\s+\d+$/i.test(title)) unnamed.push({...link,url})
    else named.push({...link,url})
  }
  const lookupMessage = {timeout:'The product lookup timed out.',error:'The product lookup could not finish.'}[source.linkStatus]
  return <>
    {!aliPrices?.pickerOptions?.length && source.refreshStatus!=='expired' && !source.marketListings?.length && !source.storefrontOffers?.length && !source.optionRecords?.length && !listingChecks(source).length && !aliReferences(source).length && <p className="mp-detail">{unavailableReason(source)} {lookupMessage}{lookupMessage && ' '}
      {named.length ? 'Open an item to check its current price and pack options.' : 'Browse AliExpress to see the current selection.'}</p>}
    {named.length>0 && <div className="mp-scroll">
      <table aria-label="AliExpress product listings"><thead><tr>
        <th scope="col">Product</th><th scope="col">AliExpress item page</th>
      </tr></thead><tbody>
        {named.slice(0,5).map(link=><tr key={link.url}>
          <th scope="row">{link.title}</th>
          <td className="mp-item-action"><RecordLink url={link.url}>Open item<span className="mp-sr-only"> on AliExpress: {link.title}</span></RecordLink>
            <ListingLinkStatus source={source} url={link.url}/></td>
        </tr>)}
      </tbody></table>
    </div>}
    <div className={named.length ? "mp-links" : "mp-search-action"}>
      {source.lowestPriceSearchUrl ? <RecordLink url={source.lowestPriceSearchUrl}>Browse AliExpress by price</RecordLink> : <SearchLink source={source}/>}
    </div>
    {unnamed.length>0 && <details className="mp-other">
      <summary>Other indexed links ({unnamed.length})</summary>
      <ul>{unnamed.map(link=><li key={link.url}><RecordLink url={link.url}>{link.title || link.url}</RecordLink></li>)}</ul>
    </details>}
  </>
}

// One item-price link above both comparisons. Never substitute a delivered
// winner, an active seller choice or a shopping search URL for this listing.
export function AliMinimum({inline=false}) {
  const {aliPrices,selectedPrice,result}=useMarketplacePrices()
  const {item,tracked,primary}=selectedAliPrice(aliPrices,selectedPrice)
  if(!primary)return null
  if(tracked){
    const zip=result?.supplier?.chinaSourcing?.postalCode||result?.customs?.postalCode
    const {shipping,scenario:q}=trackedCharges(tracked,result?.customs,zip)
    const coupon=trackedCoupon(tracked,result?.supplier?.chinaSourcing?.quantity??result?.quantity??1)
    const ad=aliPrices.advertised
    const second=listingComparison(result?.supplier,tracked)
    return <div className="ali-minimum" data-price-kind="tracked">
      <div className="ali-minimum-amount">
        <span>{!inline&&'AliExpress · '}Lowest tracked variant</span>
        <strong>{money(tracked.price)}</strong>
      </div>
      <div>
        <b>{tracked.store} · {tracked.variant}</b>
        <small>Regular item price · <RecordLink url={tracked.referenceUrl}>ChartBuy · {recordDate(tracked.trackedAt)}</RecordLink>
          {' · '}{tracked.variantSource==='AliExpress option ID'?'Saved SKU match':'SKU'} {tracked.sku}</small>
        {shipping!=null&&<small>US shipping {money(shipping)}
          {q&&<> · <RecordLink url={q.taxSource}>Sales tax {money(q.tax)}</RecordLink> · Subtotal {money(q.beforeSeparateDuty)}</>}
        </small>}
        {q&&<small>Assuming Chinese origin, if duty is extra add <RecordLink url={q.lineUrl}>{money(q.duty)} under HTS {q.hts}</RecordLink>
          {' · '}{money(q.withDuty)} before entry or carrier fees.</small>}
        <small>Duty coverage and {zip?zip+' ':''}checkout total unconfirmed. Checked <Checked at={tracked.checkedAt}/></small>
        {tracked.recheckDeferred&&<small>Source temporarily busy. Showing the last check.</small>}
        {coupon&&<details className="ali-coupon">
          <summary>{coupon.upcoming?'Upcoming US coupon':'US coupon to check'} · Save {money(coupon.discount)} if eligible</summary>
          <small>Code <b>{coupon.code}</b> · {money(coupon.minimum)} minimum · Estimated item price {money(coupon.itemPrice)} if accepted.</small>
          <small><RecordLink url={tracked.referenceUrl}>ChartBuy schedule</RecordLink> · <Checked at={coupon.startsAt}/> to <Checked at={coupon.expiresAt}/></small>
          <small>Checkout eligibility can vary. Totals use the regular price.</small>
        </details>}
        {second&&<small><RecordLink url={second.referenceUrl}>DipScout · {recordDate(second.observedAt)}</RecordLink>
          {' · '}US listing {money(second.price)} · No SKU specified</small>}
        {ad&&ad.price<tracked.price&&<small><RecordLink url={ad.url}>{money(ad.price)} advertised</RecordLink> · Option unconfirmed</small>}
      </div>
      <RecordLink url={tracked.url}>View AliExpress variant</RecordLink>
    </div>
  }
  const label=item?'Lowest matched item':'Lowest advertised price'
  const vendor=primary.seller||primary.store||primary.title
  const history=!item&&listingComparison(result?.supplier,primary)
  const limited=!item&&result?.supplier?.optionCheck==='free-limit'
  return <div className="ali-minimum" data-price-kind={item?'item':'advertised'}>
    <div className="ali-minimum-amount">
      <span>{!inline&&'AliExpress · '}{label}</span>
      <strong>{money(primary.price)}</strong>
    </div>
    <div>
      <b>{vendor}</b>
      <small>{item?<>{item.variant} · {sellerLocation(item)}</>:
        <>{primary.sourceMethod&&primary.sourceMethod+' · '}Listing price only · Selected option unconfirmed</>}</small>
      <small>Before shipping, tax and duty · <Checked at={primary.checkedAt}/></small>
      {history&&<small><RecordLink url={history.referenceUrl}>DipScout · {recordDate(history.observedAt)}</RecordLink>
        {' · '}US listing {money(history.price)} · No SKU specified</small>}
      {limited&&<small>The free option lookup has reached its limit. Check the seller’s variant price before ordering.</small>}
    </div>
    <RecordLink url={primary.url}>{inline?(item?'View matched item':'View listing'):'View lowest price on AliExpress'}</RecordLink>
  </div>
}

function SupplierTable({source}) {
  const makerUrls=new Set((source.manufacturerListings || []).map(row=>row.url))
  const offers = (source.listings || []).filter(row=>linkAvailable(source,row.url) && !makerUrls.has(row.url))
    .sort((a,b)=>a.price-b.price)
  return <section className="mp-group">
    <h4>{source.chinaSourcing?'AliExpress · Marketplace records':makerUrls.size?'AliExpress · China manufacturers':offers.length ? 'AliExpress supplier prices' : 'AliExpress listings'}</h4>
    {source.chinaSourcing && <p>Comparison records. See Product data for verified sellers shipping from mainland China.</p>}
    <AdvertisedPrices source={source}/>
    <AliStorefront source={source}/>
    <ManufacturerMatches source={source}/>
    {!offers.length && <AliReferences source={source}/>}
    {offers.length ? <details className="mp-other" open={(!makerUrls.size && !source.storefrontOffers?.length) || undefined}>
    <summary>{makerUrls.size?'Other marketplace listings · Manufacturer unconfirmed':source.feed==='export'?'Ad Center promotions':'AliExpress asking prices'} · {offers.length} from {money(offers[0].price)}</summary>
    <p className="mp-detail">{source.feed==='export'?'Lowest promotion in the dated export':'Lowest price found in this search'} <strong>{money(offers[0].price)}</strong>
      {source.matchedCount>offers.length && <> · Showing {offers.length} of {source.matchedCount} matches</>}<PriceAge source={source}/></p>
    {source.feed==='export' && <p className="mp-note">{unavailableReason({...source,status:source.apiStatus})} {source.reason} Refresh checks the API again and keeps the original export date.</p>}
    {source.partial && <p className="mp-note">{source.reason}</p>}
    <div className="mp-scroll" role="region" aria-label="AliExpress offer details" tabIndex={0}>
      <table aria-label="AliExpress supplier prices"><thead><tr>
        <th scope="col">Product</th><th scope="col">Item price</th><th scope="col">Pack</th>
        <th scope="col">Rating &amp; recent sales</th><th scope="col">Checked</th>
      </tr></thead><tbody>
        {offers.slice(0,5).map(offer=><tr key={offer.url}>
          <th scope="row"><div className="mp-product">
            {typeof offer.imageUrl==='string' && offer.imageUrl.startsWith('https://') &&
              <img src={offer.imageUrl} alt="" loading="lazy" referrerPolicy="no-referrer" width="42" height="42"
                onError={event=>{event.currentTarget.hidden=true}}/>}
            <div><RecordLink url={offer.url}>{offer.title}</RecordLink>{offer.seller && <small>{offer.seller}</small>}
            <ListingLinkStatus source={source} url={offer.url}/></div>
          </div></th>
          <td data-label="Item price" className="mp-number">{money(offer.price)}</td>
          <td data-label="Pack">{offer.packQuantity>0 ? <ListingUnits offer={offer}/> : 'Unspecified'}</td>
          <td data-label="Rating and sales">{offer.rating || 'Rating unpublished'}
            <small>{offer.recentSales!=null && offer.recentSales!=='' ? `Reported sales ${offer.recentSales} (${offer.recentSalesPeriod || 'period unpublished'})` : 'Sales unpublished'}</small></td>
          <td data-label="Checked">{supplierLabel(offer,source)}<small><Checked at={offer.checkedAt || source.checkedAt}/></small></td>
        </tr>)}
      </tbody></table>
    </div>
    <p className="mp-note">Prices are for listings offered to U.S. buyers. Check the selected variant, shipping and import charges on the listing.</p>
    </details> : !makerUrls.size && <SupplierLeads source={source}/>}
    {offers.length>0 && <AliReferences source={source}/>}
    {source.manufacturerSearch && (offers.length>0 || makerUrls.size>0) && source.lowestPriceSearchUrl &&
      <RecordLink url={source.lowestPriceSearchUrl}>Search current AliExpress listings</RecordLink>}
  </section>
}

export function ShopifyProductLink({offer}) {
  return <><RecordLink url={offer.url}>{offer.title}<span className="mp-store-action" aria-hidden="true">View product</span></RecordLink>
    <RetailLinkNote offer={offer}/></>
}

function ListingEvidence({offers,sourceName,showSupplierSearch}) {
  const amazon=sourceName==='Amazon'
  return <ul className="mp-priced-list" aria-label={sourceName+' offers'}>
    {offers.map(offer=><li key={offer.url}>
      <div>{sourceName==='Shopify' ? <ShopifyProductLink offer={offer}/> : <RecordLink url={offer.url}>{offer.title}</RecordLink>}
        {offer.seller && <small>{offer.seller}</small>}
        {offer.comparisonOnly && <small>{offer.sourceMethod==='OneFindMe'?'OneFindMe advertisement':'Catalog reference'} · Seller price unconfirmed</small>}
        {showSupplierSearch && offer.supplierSearchUrl && <small className="mp-find">
          <RecordLink url={offer.supplierSearchUrl}>Search AliExpress<span className="mp-sr-only"> for {offer.title}</span></RecordLink>
        </small>}
      </div>
      <div className="mp-list-price"><strong className="mp-number">{money(offer.price)}</strong>
        {offer.packQuantity>0 && <small><ListingUnits offer={offer}/></small>}
        {!offer.comparisonOnly && <ShippingEstimate offer={offer}/>}
        {amazon && <small>New featured offer</small>}
        {amazon && offer.usedPrice!=null && <small>Used featured offer {money(offer.usedPrice)}</small>}
      </div>
    </li>)}
  </ul>
}

const lowLabels={catalog:'Catalog reference',deal:'Deal listing',ad:'OneFindMe ad',seller:'Seller checked',listing:'Marketplace listing'}
export function LowestPrices({minima,saved=false}){
  if (!minima?.length) return null
  return <section className="mp-lowest" aria-label="Lowest US item prices">
    {minima.map((row,i)=><div className="mp-lowest-row" key={row.basis} data-basis={row.basis}>
      <div>
        <span>{i===0 ? (saved?'Lowest saved price':'Lowest advertised price') :
          ({seller:'Lowest seller price',catalog:'Lowest catalog price',deal:'Lowest deal price',ad:'Lowest ad price',listing:'Lowest listing price'})[row.basis]}</span>
        <strong>{money(row.price)}</strong>
      </div>
      <div>
        <RecordLink url={row.url}>{row.seller || row.marketplace} · {row.title}</RecordLink>
        {row.packQuantity>1 && row.countBasis && <small><ListingUnits offer={row}/></small>}
        <small>{lowLabels[row.basis]}{row.comparisonOnly && ' · Unconfirmed'}{row.basis==='ad' && ' · Check condition on eBay'} · <Checked at={row.checkedAt}/></small>
        <RetailLinkNote offer={row}/>
      </div>
    </div>)}
    <p>Per listing before shipping and tax. Check the exact option and pack.
      {minima.some(r=>r.comparisonOnly) && ' Unconfirmed prices are excluded from costs and profit.'}
      {saved && ' Recheck for current prices.'}</p>
  </section>
}

export function CatalogReferences({rows}) {
  const offers = rows.filter(row=>row.comparisonOnly)
  if (!offers.length) return null
  const expanded = offers.length<=5 && offers.length===rows.length
  return <details className="mp-references" open={expanded || undefined}>
    <summary>Unconfirmed asking prices ({offers.length})</summary>
    <p>These catalog prices and advertisements are excluded from purchase and profit calculations. Confirm the exact option, currency and stock with the seller.</p>
    <ul className="mp-priced-list">{offers.map(row=><li key={row.marketplace+row.url}>
      <div><RecordLink url={row.url}>{row.title}</RecordLink>
        <small>{row.marketplace}{row.sourceMethod==='OneFindMe' && ' via OneFindMe'}{row.seller && ' · '+row.seller} · <Checked at={row.checkedAt}/></small>
        <RetailLinkNote offer={row}/>
      </div>
      <div className="mp-list-price"><strong className="mp-number">{money(row.price)}</strong></div>
    </li>)}</ul>
  </details>
}

function MarketTable({display,sources,showSupplierSearch}) {
  const bySource=sources.map(source=>({...source,offers:display.sorted.filter(row=>row.marketplace===source.name)}))
  const priced=bySource.filter(source=>source.offers.length).sort((a,b)=>a.offers[0].price-b.offers[0].price)
  const other=bySource.filter(source=>!source.offers.length)
  const hasAmazon=priced.some(source=>source.name==='Amazon')
  const hasGap=priced.some(source=>source.priceGap!=null)
  return <section className="mp-group">
    <h4>U.S. competitor prices</h4>
    {priced.length>0 && <div className="mp-scroll" role="region" aria-label="Competitor price details" tabIndex={0}>
      <table aria-label="U.S. competitor prices"><thead><tr>
        <th scope="col">Marketplace</th><th scope="col">Lowest</th><th scope="col">Median</th><th scope="col">Listings</th>
        {hasGap && <th scope="col">Price gap</th>}
      </tr></thead>
        {priced.map(source=><tbody key={source.name}><tr>
          <th scope="row">{source.name}<small><Checked at={source.checkedAt}/></small><PriceAge source={source}/>
            {source.catalogScope==='US-market' && <small>U.S. catalog · Delivery to your ZIP unconfirmed</small>}
            {source.name==='Amazon' && <small><RecordLink
              url="https://affiliate-program.amazon.com/help/operating/policies#:~:text=Product%20prices%20and%20availability%20are%20accurate">
              Price and availability disclosure</RecordLink></small>}</th>
          <td data-label="Lowest" className="mp-number">{money(source.offers[0].price)}
            {source.offers[0].comparisonOnly && <small>Unconfirmed</small>}</td>
          <td data-label="Median" className="mp-number">{money(source.median)}</td>
          <td data-label="Listings">{source.offers.length}{source.catalogReferences?.length>0 ?
            <small>{source.count} in median sample</small>:source.sellerCount>0 && <small>{source.sellerCount} {source.sellerCount===1?'seller':'sellers'}</small>}
            {source.partial && <small>Partial search</small>}</td>
          {hasGap && <td data-label="Price gap">{source.priceGap!=null ? <><span className="mp-number">{money(source.priceGap)}</span>
            {source.priceGapMedian!=null && <small>Matched median {money(source.priceGapMedian)}</small>}
            {source.gapCount>0 && <small>{source.gapCount} comparable {source.gapCount===1?'listing':'listings'}</small>}
            {source.priceGapBasis && <small>{source.priceGapBasis}</small>}</> : 'No comparable pair'}</td>}
        </tr><tr className="mp-offer-row"><td colSpan={hasGap?5:4}>
          <ListingEvidence offers={source.offers.slice(0,5)} sourceName={source.name} showSupplierSearch={showSupplierSearch}/>
          {source.offers.length>5 && <details className="mp-extra"><summary>{source.offers.length-5} more {source.offers.length===6?'listing':'listings'} from {source.name}</summary>
            <ListingEvidence offers={source.offers.slice(5)} sourceName={source.name} showSupplierSearch={showSupplierSearch}/></details>}
        </td></tr></tbody>)}
      </table>
    </div>}
    {priced.length>0 && <p className="mp-note">Compare pack sizes and check shipping and tax before ordering.
      {hasGap && ' Price gap compares the matched U.S. median with the AliExpress item price before other costs.'}</p>}
    {other.length>0 && <details className="mp-other" open={priced.length===0 || undefined}>
      <summary>Other marketplaces ({other.length})</summary>
      <ul>{other.map(source=><li key={source.name}><div><strong>{source.name}</strong><small>{unavailableReason(source)}</small></div>
        <SearchLink source={source}/></li>)}</ul>
    </details>}
    {hasAmazon && <p className="mp-note">As an Amazon Associate I earn from qualifying purchases. CERTAIN CONTENT THAT APPEARS ON AI/SSISTLY COMES FROM AMAZON. THIS CONTENT IS PROVIDED “AS IS” AND IS SUBJECT TO CHANGE OR REMOVAL AT ANY TIME.</p>}
  </section>
}

function useFactorySearch(result,buying,revision,busy){
  const [response,setResponse]=useState(null)
  const target=sourcingTarget(buying)
  const query=buying?.plan.query, destination=buying?.plan.deliveryDestination
  const quantity=target?.quantity
  const primary=target && result && !busy && compareFactories(result,buying,target)
  const enabled=Boolean(primary && (!primary.best || target.possible && !target.automatic && !primary.eligible))
  const checked=result?.additionalManufacturers
  const embedded=primary && checked?.orderQuantity===quantity && checked?.delivery?.postalCode===primary.postalCode
    ? checked : null
  const ready=Boolean(embedded) || (response?.result===result && response?.revision===revision)
  // Start only after the primary AliExpress comparison. Changing the user's
  // margin or fees re-ranks the same observations locally.
  useEffect(()=>{
    if(!enabled || ready)return
    const controller=new AbortController()
    const {signal}=controller
    let timeout
    // Only retry the supplemental lookup after a transport failure or when
    // every catalog request failed. A completed search with no hits is final.
    function recover(attempt){
      if(signal.aborted || attempt!==0)return false
      timeout=setTimeout(()=>expand(1),1200+Math.random()*1400)
      return true
    }
    async function expand(attempt=0){
      try{
        const data=await api('/manufacturer-alternatives',{method:'POST',signal,
          body:JSON.stringify({query,orderQuantity:quantity,refresh:revision>0,...(destination && {deliveryDestination:destination})})})
        if(data.status!=='offline' && data.searchesAttempted>0 && data.searchesCompleted===0 && recover(attempt))return
        if(!signal.aborted)setResponse({result,revision,data,error:!data.delivery || data.status==='offline'})
      }catch(error){
        if(signal.aborted)return
        if((error instanceof TypeError || ([502,503,504].includes(error.status) && !error.retryAfter)) && recover(attempt))return
        if(error.status===429 && error.retryAfter>0 && error.retryAfter<=5 && attempt<3){
          timeout=setTimeout(()=>expand(attempt+1),error.retryAfter*1000+Math.random()*300)
        }else setResponse({result,revision,error:true})
      }
    }
    timeout=setTimeout(expand,280)
    return ()=>{clearTimeout(timeout);controller.abort()}
  },[enabled,ready,query,quantity,destination,result,revision])
  if(!primary)return null
  const data=embedded || (ready?response.data:null)
  return {...target,...(data?compareFactories(result,buying,target,data):primary),loading:enabled && !ready,
    unavailable:ready && !embedded && (response?.error || data?.searchesCompleted===0),extra:data,
    catalog:combinedCatalog(result.manufacturers,data)}
}

function PriceLookup({query,supplierOnly,direction,orderQuantity,deliveryDestination,photoBasis,plan,report,eager,jobId,children}) {
  const container = useRef(null)
  const [visible,setVisible] = useState(eager)
  const [inView,setInView] = useState(false)
  const [nextAt,setNextAt] = useState(null)
  const failures=useRef(0)
  const lastAutomatic=useRef(0)
  const scheduled=useRef(false)
  const previousSample=useRef(null)
  const [revision,setRevision] = useState(0)
  const [result,setResult] = useState(null)
  const [picked,setPicked]=useState(()=>{
    const saved=jobId&&analystTopic()
    return saved&&saved.id===jobId?saved.offer:null
  })
  const [recent,setRecent]=useState([])
  function pick(url){
    setPicked(url)
  }
  // The price request can finish before the analysis job is saved.
  useEffect(()=>{if(jobId&&report)rememberOffer(jobId,picked)},[jobId,report,picked])
  const checkout=useAliCheckout(direction==='US_CN'?null:result,picked,pick)
  const [error,setError] = useState('')
  const [busy,setBusy] = useState(true)
  const [waiting,setWaiting] = useState(false)
  const scenario=useBuyingPlan(result,plan,report)
  const factories=useFactorySearch(result,scenario,revision,busy)
  const buying=scenario && {...scenario,factories}
  const sample=result||previousSample.current
  const aliPrices=withRecentItems(sample&&aliPriceHighlights(sample.supplier,Date.now(),sample.customs),recent)
  const selectedPrice=checkout?.specified||checkout?.pinned?checkout.target.expected.url:picked
  function selectPrice(url){
    const automatic=url===aliPrices?.pickerOptions?.[0]?.url
    if(checkout)checkout.choose(automatic?'':url)
    else pick(automatic?null:url)
    const matched=aliPrices?.matched?.find(r=>r.url===url)
    if(!matched)return
    const direct=buying?.choices.find(c=>c.kind==='direct'&&c.row.url===url&&c.amount===matched.price)
    if(direct)buying.update('selected',direct.key)
  }
  useEffect(()=>{
    if(!recent.length)return
    const end=Math.min(...recent.map(r=>Date.parse(r.expiresAt)))
    const timer=setTimeout(()=>setRecent(rows=>rows.filter(r=>Date.parse(r.expiresAt)>Date.now())),Math.max(0,end-Date.now()+10))
    return ()=>clearTimeout(timer)
  },[recent])

  useEffect(()=>{
    if(eager)setVisible(true)
    if(!container.current || !('IntersectionObserver' in window)){setVisible(true);setInView(true);return}
    const observer = new IntersectionObserver(entries=>{
      const onScreen=entries.at(-1).isIntersecting
      setInView(onScreen)
      if(onScreen)setVisible(true)
    })
    observer.observe(container.current)
    return ()=>observer.disconnect()
  },[eager])

  // A hidden tab or a long chat history must not fan out price requests.
  // Drop expired data on time and catch up once on resume or reconnect.
  const active=eager || inView
  useEffect(()=>{
    if(busy || !nextAt)return
    let timer,started=false
    function wake(){
      if(started)return
      clearTimeout(timer)
      const now=Date.now()
      if(now<nextAt){
        timer=setTimeout(wake,Math.min(nextAt-now+10,2147483647))
        return
      }
      setResult(null)
      if(!active || document.hidden || navigator.onLine===false)return
      // A repeatedly short deadline cannot create a hot request loop.
      if(now<lastAutomatic.current+30000){
        setNextAt(lastAutomatic.current+30000)
        return
      }
      started=true
      lastAutomatic.current=now
      scheduled.current=true
      setRevision(n=>n+1)
    }
    wake()
    document.addEventListener('visibilitychange',wake)
    window.addEventListener('pageshow',wake)
    window.addEventListener('online',wake)
    return ()=>{
      clearTimeout(timer)
      document.removeEventListener('visibilitychange',wake)
      window.removeEventListener('pageshow',wake)
      window.removeEventListener('online',wake)
    }
  },[active,busy,nextAt])

  useEffect(()=>{
    if (!visible) return
    const controller = new AbortController()
    const automatic=scheduled.current
    let timer,expiry
    async function request(attempt=0) {
      if (controller.signal.aborted) return
      setWaiting(false)
      try {
        const value = await api('/product-prices',{
          method:'POST', signal:controller.signal,
          ...(automatic && {headers:{'Content-Type':'application/json','X-Price-Refresh':'scheduled'}}),
          body:JSON.stringify({query,refresh:revision>0,supplierOnly,
            ...(direction==='US_CN' && {direction}),...(orderQuantity!=null && {orderQuantity}),
            ...(deliveryDestination && {deliveryDestination})}),
        })
        if (controller.signal.aborted) return
        if (!value.supplier) throw new Error('The server returned an incomplete price check.')
        const deadline=nextPriceCheck(value)
        if(deadline<=Date.now())throw new Error('This price check expired before it arrived.')
        failures.current=0
        setNextAt(deadline)
        // This lookup is keyed by product, scope, quantity and destination.
        // Drop retained ads locally, without scheduling extra network calls.
        function publish(){
          if(controller.signal.aborted || Date.now()>=deadline)return
          const current=retainMarketListings(previousSample.current,value,{scheduled:automatic,supplierOnly,direction})
          const last=previousSample.current
          if(last&&!supplierOnly&&direction!=='US_CN'){
            const menu=aliPriceHighlights(last.supplier,Date.now(),last.customs)
            const at=Date.now()
            setRecent(history=>recentSellerItems(last,current,menu,history,at))
          }
          previousSample.current=current
          clearTimeout(expiry)
          setResult(current)
          if(current!==value){
            const end=Math.min(...current.supplier.marketListings.map(r=>Date.parse(r.expiresAt)))
            if(end<deadline)timer=setTimeout(publish,Math.max(0,end-Date.now()+10))
          }
        }
        publish()
      } catch(failure) {
        if (controller.signal.aborted) return
        if (failure.status===429 && failure.retryAfter>0 && failure.retryAfter<=5 && attempt<8) {
          setWaiting(true)
          timer=setTimeout(()=>request(attempt+1),failure.retryAfter*1000+Math.random()*300)
          return
        }
        setError(failure.message)
        setNextAt(retryPriceCheck(failure,failures.current++))
      }
      setBusy(false)
    }
    setBusy(true);setError('');setWaiting(false);setNextAt(null)
    // Keep the current comparison usable during a manual recheck. Expired
    // figures are removed even if that request is delayed or fails.
    const prior=previousSample.current
    if(prior){
      const limit=nextPriceCheck(prior,Date.parse(prior.checkedAt)||Date.now())
      if(limit<=Date.now())setResult(null)
      else expiry=setTimeout(()=>setResult(null),limit-Date.now()+5)
    }
    // Strict Mode replays effects before this task starts. Only the active mount sends a request.
    timer=setTimeout(request,0)
    return ()=>{clearTimeout(timer);clearTimeout(expiry);controller.abort()}
  },[visible,revision,query,supplierOnly,direction,orderQuantity,deliveryDestination])

  const display=retailPriceDisplay(result,Date.now(),report)
  const cartExpiry=Math.min(...display.sorted.filter(r=>r.evidenceMode==='live-merchant-cart-quote').map(r=>Date.parse(r.expiresAt)))
  const [,expireCart]=useState(0)
  useEffect(()=>{
    if(!Number.isFinite(cartExpiry))return
    const timer=setTimeout(()=>expireCart(n=>n+1),Math.max(0,cartExpiry-Date.now()+5))
    return ()=>clearTimeout(timer)
  },[cartExpiry])
  return <MarketplacePriceContext.Provider value={{
    query,supplierOnly,container,result,busy,error,waiting,nextAt,photoBasis,plan,buying,checkout,
    display,
    aliPrices,selectedPrice,selectPrice,refresh:()=>{scheduled.current=false;setRevision(n=>n+1)},
  }}>{children}</MarketplacePriceContext.Provider>
}

export function MarketplacePriceLookup({search,report,eager=false,jobId,children}) {
  if (!search?.query) return children
  const {query,direction,orderQuantity,deliveryDestination} = search
  const supplierOnly = Boolean(search.supplierOnly)
  return <PriceLookup key={JSON.stringify([query,supplierOnly,direction,orderQuantity,deliveryDestination])}
    query={query} supplierOnly={supplierOnly} direction={direction} orderQuantity={orderQuantity}
    deliveryDestination={deliveryDestination} photoBasis={search.photoBasis} plan={search} report={report} eager={eager} jobId={jobId}>{children}</PriceLookup>
}

export default function MarketplacePrices() {
  const {query,supplierOnly,container,result,busy,error,waiting,nextAt,refresh,photoBasis,plan,buying,display}=useMarketplacePrices()
  if (!query) return null
  const showPlan=!supplierOnly && plan?.direction!=='US_CN'
  const detail=result && <>
    <SupplierTable source={result.supplier}/>
    {!supplierOnly && result.competitors?.length>0 && <MarketTable display={display} sources={result.competitors} showSupplierSearch={!result.supplier.listings?.length}/>}
  </>
  const priced=result?.supplier.liveOptions?.length || result?.supplier.skuChecks?.length || result?.supplier.marketListings?.length || result?.supplier.listings?.length || result?.supplier.storefrontOffers?.length || result?.supplier.optionRecords?.length || listingChecks(result?.supplier).length || result?.supplier.priceReferences?.length || result?.chinaStores?.listings?.length || result?.analysis?.competitorOfferCount
  return <section className="market-prices" ref={container} aria-label="Marketplace price search">
    <header className="mp-head"><div><h3>{showPlan?'Buying plan':'Marketplace prices'}</h3>
      <p>{result?.query || query} · U.S. market · USD{result && <> · {result.cached?'Cached · ':''}Checked <Checked at={result.checkedAt}/></>}</p>
      {!busy && nextAt && <p>{nextAt>Date.now() ? <>Next automatic check · <Checked at={new Date(nextAt).toISOString()}/></>
        :'Prices will recheck when this view is open and online.'}</p>}</div>
      <button type="button" disabled={busy} onClick={refresh} aria-label={`Refresh marketplace prices for ${query}`}>
        <RefreshCw size={14} aria-hidden="true"/>Refresh</button>
    </header>
    {photoBasis && <p className="mp-note">Photo search · {photoBasis}. These are possible matches. Check the label, model and pack before relying on a price.</p>}
    {busy && <p role="status" className="mp-note">{waiting?'Waiting for a price search slot…':supplierOnly?'Checking AliExpress…':'Checking AliExpress, other sellers, shipping and sales records…'}</p>}
    {error && <p className="mp-note" role="alert">{error}</p>}
    <AliMinimum/>
    {showPlan && <LowestPrices minima={display.minima}/>}
    <AliItemPicker/>
    {result && <>
      {result.translatedQuery && result.translatedQuery!==result.query && <p className="mp-note">Searched for “{result.translatedQuery}”</p>}
      {result.translationNote && <p className="mp-note">{result.translationNote}</p>}
      {showPlan && buying && <BuyingPlan result={result} buying={buying}/>}
      {showPlan && priced ? <details className="mp-audit"><summary>All listings and marketplace checks</summary>{detail}</details> : detail}</>}
  </section>
}
