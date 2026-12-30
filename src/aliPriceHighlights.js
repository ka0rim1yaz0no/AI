import {checkoutTargets} from './checkoutTargets.js'
import {mainlandBoard,regularItems,supplierBoard} from './priceBoard.js'
import {aliExpressItem,listingChecks} from './storeOffers.js'
import {comparisonStore,comparisonVariant,eligibleOption,matchesVariant,selectionKey} from './aliVariant.js'
import {checkoutComparison} from './checkoutComparison.js'
import {amount,cents} from './aliMainland.js'

const byPrice=(a,b)=>a.price-b.price||Date.parse(b.checkedAt)-Date.parse(a.checkedAt)||a.url.localeCompare(b.url)
const current=(at,now,ms)=>Date.parse(at)<=now+60000&&Date.parse(at)>now-ms
const orderable=r=>!r.newShopper&&!r.onePerShopper&&!r.conditionalPrice&&!r.couponCode&&!r.conflict&&
  !r.promotion&&r.available!==false&&r.inStock!==false&&r.stock!==0&&!r.usedPrice&&
  (!r.condition||r.condition==='new')&&r.priceBasis!=='new-shopper'
const listing=url=>url.split('?')[0]
const merchant=r=>String(r.seller||r.store||'').toLowerCase().replace(/[^\p{L}\p{N}]/gu,'')

// Both prepaid imports and an explicit checkout duty line can reconcile.
// Unknown coverage, a country-wide estimate or a welcome price never can.
export function confirmedZip(row,zip){
  const d=row.delivery
  if(!zip||row.tier!==0||!orderable(row)||row.availabilityReason||row.dutyConflict||
    !['delivered','checkout'].includes(d?.kind)||d.postalCode!==zip||row.postalCode&&row.postalCode!==zip||
    d.total!==row.value||!amount(d.total)||!amount(row.price)||d.dutyConflict||
    [row,d].some(o=>o.shippingConflict||o.taxConflict||o.priceConflict||
      o.shippingPostalCode!=null&&o.shippingPostalCode!==zip)||
    d.url!=null&&d.url!==row.url||d.taxIncluded&&d.salesTax!=null&&d.salesTax!==0)return false
  const qty=row.quantity??1
  if(!Number.isSafeInteger(qty)||qty<1||(d.quantity??qty)!==qty||
    ['seller','sku','variant','price'].some(k=>d[k]!=null&&d[k]!==row[k]))return false
  const prepaid=d.dutyIncluded===true
  if(prepaid?(row.excluded||row.dutyExcluded||d.dutyExcluded||d.duty!=null&&d.duty!==0):
    (!amount(d.duty)||(row.covered||row.dutyIncluded)&&d.duty>0))return false
  const goods=cents(row.price)*qty
  if(d.shippingIncluded)return d.kind==='delivered'&&prepaid&&d.taxIncluded===true&&
    !!d.totalEvidence&&cents(d.total)>=goods
  const shipping=d.shippingEstimate??row.shipping
  const tax=d.taxIncluded?0:d.salesTax
  return amount(shipping)&&amount(tax)&&
    goods+cents(shipping)+cents(tax)+(prepaid?0:cents(d.duty))===cents(d.total)
}

// SKU numbers are local to each seller. A cheaper offer for a different
// color, pack, plug or destination cannot win this comparison.
export function sameVariantOffers(options, selected){
  if(!selected?.postalCode||!selected.variant)return {stores:[],confirmedCount:0}
  const key=selected.variantGroup||selectionKey(selected), sellers=new Map()
  const confirmed=row=>confirmedZip(row,selected.postalCode)
  const compare=(a,b)=>Number(confirmed(b))-Number(confirmed(a))||
    a.tier-b.tier||a.value-b.value||byPrice(a,b)
  let winner
  for(const row of options){
    if(!row.seller||!orderable(row)||row.postalCode!==selected.postalCode||
      (row.quantity??1)!==(selected.quantity??1)||(row.variantGroup||selectionKey(row))!==key)continue
    const store=merchant(row)
    if(!store)continue
    // A merchant may publish another listing with a cheaper total and
    // separately billed duty. Keep both answers, counting the store once.
    if(confirmed(row)&&row.delivery.dutyIncluded===true&&(!winner||compare(row,winner)<0))winner=row
    const prior=sellers.get(store)
    if(!prior||compare(row,prior)<0)sellers.set(store,row)
  }
  const stores=[...sellers.values()].sort(compare)
  const totals=stores.filter(confirmed)
  return {stores,winner,lowestConfirmed:totals[0],confirmedCount:totals.length}
}

function itemLink(r){
  const url=aliExpressItem(r.url)
  if(!url)return null
  const u=new URL(url)
  if(!r.sku)return url
  if(!/^[1-9]\d{10,20}$/.test(r.sku))return null
  const selectors=[...u.searchParams].filter(([key])=>/^sku_?id$/i.test(key))
  if(selectors.length>1||selectors.some(([,v])=>v!==String(r.sku)))return null
  return u.origin+u.pathname+'?sku_id='+r.sku
}

export function stateTaxEvidence(rule,zip,now=Date.now()){
  if(zip==='97201'&&rule?.postalCode===zip&&rule.amount===0&&
    rule.sourceName==='Oregon Department of Revenue'&&current(rule.checkedAt,now,86400000)&&
    typeof rule.recordUrl==='string'&&rule.recordUrl.toLowerCase()==='https://www.oregon.gov/dor/programs/businesses/pages/sales-tax.aspx')return rule
}

// Reviews are informational. They never supply a checkout charge, change
// the ranking or make a promotional SKU available to returning shoppers.
export const routeAgreement='https://cdn.contract.alibaba.com/terms/b_platform_service_agreement/20240710161002714/20240710161002714.html'

function reviewFor(raw,offer,now){
  let q=raw?.dutyReview
  const zip=offer.postalCode
  const shipping=raw?.shippingCountry==='US'?raw.countryShipping:null
  if(!q||!zip||offer.tier===0||raw.sourceMethod!=='Omkar'||raw.currency!=='USD'||
    raw.shipsFrom!=='China'||(raw.quantity??1)!==1||(offer.quantity??1)!==1||raw.taxConflict||
    !current(raw.checkedAt,now,3600000)||!(Date.parse(raw.expiresAt)>now)||
    !current(q.checkedAt,now,3600000)||!(Date.parse(q.expiresAt)>now)||
    raw.shippingPostalCode&&raw.shippingPostalCode!==zip||q.postalCode!==zip||
    raw.store!==offer.seller||q.seller!==raw.store||raw.url!==q.url||q.sourceUrl!==offer.url||
    itemLink(raw)!==offer.url||!['sku','price','variant'].every(k=>raw[k]===q[k]&&q[k]===offer[k])||
    raw.newShopper!==!!offer.newShopper||q.priceBasis!==raw.priceBasis||
    (offer.newShopper?q.priceBasis!=='new-shopper':!['standard-sale','regular'].includes(q.priceBasis))||
    (q.service||'')!==(raw.shippingMethod||'')||(q.shipping??null)!==(shipping??null)||
    !offer.newShopper&&(offer.shipping!==q.shipping||offer.shippingMethod!==(q.service||'')||
      offer.priceBasis!==q.priceBasis))return
  const status=raw.dutyConflict||raw.dutyIncluded&&raw.dutyExcluded?'conflict':
    raw.dutyIncluded&&raw.dutyBasis?'included':raw.dutyExcluded&&raw.dutyBasis?'separate':'unknown'
  if(q.status!==status&&q.status!=='conflict')return
  const route=q.routePolicy
  if(route && (q.status!=='unknown'||offer.newShopper||route.recordUrl!==routeAgreement||
    !current(route.checkedAt,now,10800000)||route.code!==raw.shippingCode||!q.service||
    !/^[A-Z][A-Z0-9_]{1,79}$/.test(route.code)||typeof route.listed!=='boolean')){
    q={...q,routePolicy:undefined}
  }
  if(q.status==='conflict')return {...q,tax:undefined,taxSource:undefined,
    duty:undefined,withDuty:undefined,lineUrl:undefined,hts:undefined}
  const tax=stateTaxEvidence(raw.stateTaxRule,zip,now)
  // A state tax record can stand alone when the product has no tariff
  // classification. It must pass the same evidence checks in either case.
  if((q.tax!=null||q.taxSource!=null||q.withDuty!=null)&&
    (!tax||tax.amount!==q.tax||tax.recordUrl!==q.taxSource||raw.taxIncluded||raw.salesTax!=null||
     raw.shippingCountry!=='US'||raw.originCountry!=null&&raw.originCountry!=='CN'||
     raw.countryOfOrigin!=null&&!['CN','China'].includes(raw.countryOfOrigin)))return
  if(q.withDuty==null)return {...q,duty:undefined,withDuty:undefined,lineUrl:undefined,hts:undefined}
  if(!q.service||!amount(q.shipping)||
    q.scheduleCheckedAt&&!current(q.scheduleCheckedAt,now,86400000)||
    !amount(q.duty)||!amount(q.withDuty)||!amount(q.price)||status==='included'&&q.duty!==0||
    cents(q.withDuty)!==cents(q.price)+cents(q.shipping)+cents(q.tax)+cents(q.duty)||
    !/^\d{4}\.\d{2}\.\d{2}(?:\.\d{2})?$/.test(q.hts)||q.lineUrl!=='https://hts.usitc.gov/search?query='+q.hts)return
  return q
}

function groupSellers(source,regular,promos,unavailable,postalCode,now){
  const groups=new Map()
  const groupFor=row=>{
    const variant=comparisonVariant(source,row)
    const key=selectionKey({...row,variant})
    if(!groups.has(key))groups.set(key,{key,variant,rows:[],conditional:[],unavailable:[],seen:new Set()})
    return groups.get(key)
  }
  for(const row of [...regular,...promos.map(r=>({...r,seller:r.store}))]){
    if(!row.variant||!merchant(row))continue
    const group=groupFor(row)
    const offer={...row,seller:row.seller||row.store,url:itemLink(row),variantGroup:group.key,
      postalCode:row.postalCode||postalCode}
    // A shop's lowest item can have expensive shipping, or no shipping
    // quote yet. Keep its own link before collapsing shops and limiting rows.
    if(!offer.newShopper&&(!group.lowestItem||offer.price<group.lowestItem.price))group.lowestItem=offer
    // Regular offers arrive in delivered-cost order. Scan every option
    // before imposing the five-store display limit or collapsing a shop.
    const verified=confirmedZip(offer,postalCode)
    if(verified&&group.lowestVerified==null)group.lowestVerified=offer.value
    const firstPaid=verified&&offer.delivery.dutyIncluded===true&&!group.dutyPaid
    if(firstPaid)group.dutyPaid=offer
    const seller=merchant(offer)
    if(group.seen.has(seller))continue
    if(group.seen.size>=5){
      if(!firstPaid)continue
      // The cheapest overall quote stays first. Reserve a slot for the
      // lowest prepaid seller even when five cheaper orders bill duty.
      group.seen.delete(merchant(group.rows.pop()))
    }
    group.seen.add(seller)
    if(offer.newShopper)group.conditional.push({...offer,dutyReview:reviewFor(row,offer,now)})
    else group.rows.push(offer)
  }
  const result=[...groups.values()].sort((a,b)=>
    Number(!a.rows.length)-Number(!b.rows.length)||
    (a.lowestVerified??Infinity)-(b.lowestVerified??Infinity)||
    Number(/\bus[ -]*plug\b/i.test(b.variant))-Number(/\bus[ -]*plug\b/i.test(a.variant))||
    (a.lowestItem?.price??Infinity)-(b.lowestItem?.price??Infinity)||
    b.seen.size-a.seen.size)
  for(const row of unavailable){
    const group=groupFor(row)
    // Keep otherwise orphaned options visible with their full variant label.
    const target=group.seen.size?group:result[0]
    if(target)target.unavailable.push(row)
  }
  return result.map(({seen,...group})=>group)
}

// One selection for the table, top summary and the listing action. An
// explicit choice stays within its group even if a different SKU costs less.
export function selectedAliPrice(prices,url){
  const groups=prices?.sellerGroups||[]
  const previous=prices?.recentOptions?.find(r=>r.url===url)
  const active=groups.find(g=>g.rows.some(r=>r.url===url)||g.conditional.some(r=>r.url===url))||
    groups.find(g=>previous&&g.key===previous.variantGroup)||groups[0]
  const item=active?active.lowestItem:prices?.storeOptions?.[0]
  const tracked=!active&&!item&&!prices?.delivery&&prices?.trackedOptions?.[0]||undefined
  const ad=!active&&!item&&prices?.advertised
  const option=ad&&prices.listingOptions?.find(r=>r.url===ad.url&&r.price===ad.price)
  return {active,item,tracked,primary:item||tracked||option||ad||undefined}
}

// A country-level observation is never a delivered quote. Only show the
// conditional customs calculation attached to this exact price and SKU.
// This is a dated shopping lead only. Never substitute it for an observed
// price or treat promotional eligibility as part of a delivered quote.
export function trackedCoupon(row,quantity=1,now=Date.now()){
  const c=row?.couponScenario
  if(!c||quantity!==1||!row.variant||!row.trackedRegular||!row.comparisonOnly||row.sourceMethod!=='ChartBuy'||
    !current(row.checkedAt,now,3600000)||row.conflict||row.newShopper||row.conditionalPrice||
    c.sku!==row.sku||c.listingId!==row.listingId||row.currency!=='USD'||c.currency!=='USD'||c.country!=='US'||
    !/^https:\/\/www\.chartbuy\.com\/products\/[a-z0-9-]+$/.test(row.referenceUrl)||
    !row.referenceUrl.endsWith('-'+row.listingId+'-'+row.sku)||!/^[A-Z0-9_-]{3,28}$/.test(c.code)||
    ![row.price,c.minimum,c.discount,c.itemPrice].every(n=>Number.isFinite(n)&&n>0&&n===cents(n)/100)||
    c.minimum>row.price||cents(row.price)-cents(c.discount)!==cents(c.itemPrice))return
  const start=Date.parse(c.startsAt),end=Date.parse(c.expiresAt)
  const validUntil=Date.parse(row.trackedUntil+'T23:59:59Z')
  if(!(start<end&&end>now&&start<=now+14*86400000&&start<=validUntil&&now<=validUntil))return
  return {...c,upcoming:start>now}
}

export function trackedCharges(row,customs,postal,now=Date.now()){
  const shipping=row?.shippingCountry==='US'&&amount(row.countryShipping)?row.countryShipping:null
  const q=customs?.tracked
  if(shipping==null||!postal||customs?.postalCode!==postal||customs.quantity!==1||
    q?.platform!=='AliExpress'||q.role!=='tracker'||q.scope!=='country'||q.dutyStatus!=='unknown'||
    itemLink(q)!==row.url||q.seller!==row.store||q.sku!==row.sku||q.option!==row.variant||
    q.referenceUrl!==row.referenceUrl||q.trackedAt!==row.trackedAt||q.checkedAt!==row.checkedAt||
    !(Date.parse(q.expiresAt)>now)||q.price!==row.price||q.shipping!==shipping||
    !amount(q.tax)||!q.taxSource||!amount(q.duty)||!q.lineUrl||!amount(q.beforeSeparateDuty)||
    !amount(q.withDuty)||cents(q.beforeSeparateDuty)!==cents(row.price)+cents(shipping)+cents(q.tax)||
    cents(q.withDuty)!==cents(q.beforeSeparateDuty)+cents(q.duty))return {shipping}
  return {shipping,scenario:q}
}

// DipScout reads the entire US listing. It can corroborate an item amount
// or expose a discrepancy, but does not by itself confirm the option.
export function listingComparison(source,row,now=Date.now()){
  if(!row?.url||!row.store)return
  return listingChecks(source).find(r=>r.currency==='USD'&&r.market==='us'&&
    r.url===listing(row.url)&&r.store===row.store&&r.title===row.title&&
    !r.conflict&&orderable(r)&&current(r.observedAt,now,86400000)&&current(r.checkedAt,now,3600000))
}

// Dated observations are display-only. Deduplicate after validating each
// option, so an invalid or expired low price cannot hide another seller.
function trackedRows(source,rows,covered,sellers){
  const result=[]
  for(const r of rows){
    const url=itemLink(r)
    if(!url||!orderable(r)||covered.has(listing(url))||
      [url,r.url,listing(url)].some(u=>['dead','invalid','blocked'].includes(source.linkChecks?.[u]?.linkStatus)))continue
    const seller=merchant(r)
    if(seller&&sellers.has(seller))continue
    if(seller)sellers.add(seller)
    covered.add(listing(url))
    result.push({...r,url,observedAt:r.sourceMethod==='ChartBuy'?r.trackedAt:r.observedAt})
    if(result.length===5)break
  }
  return result
}

// Item prices, listing-wide ads and delivered totals have different winners.
// Use this display-only ranking in the table and buying plan. It never
// supplies a purchase cost or makes a generic listing into a SKU quote.
export function aliPriceHighlights(source,now=Date.now(),customs=null){
  if(!source)return {}
  const board=mainlandBoard(source,now)
  const qty=board?.quantity??1
  const unavailable=url=>['dead','invalid'].includes(source.linkChecks?.[url]?.linkStatus)
  const options=[]
  const allTargets=checkoutTargets(source,customs,now,{includeStores:true})
  const targets=allTargets.filter(t=>!t.comparison)
  for(const t of targets){
    const r=t.expected
    if(t.expiry>now&&!unavailable(r.url)&&!unavailable(r.url.split('?')[0])){
      const maker=board?.offers.find(o=>o.role==='manufacturer'&&o.seller===r.seller&&
        o.sku===r.sku&&itemLink(o)===r.url&&o.price===r.price)
      options.push({...r,checkedAt:new Date(t.checked).toISOString(),mainland:true,
        role:maker?'manufacturer':'store'})
    }
  }
  // An item price can be valid before a merchant has supplied any freight.
  for(const r of [...(board?.offers||[]),...(source.storefrontOffers||[])]){
    const url=itemLink(r)
    if(!url||unavailable(url)||unavailable(r.url)||unavailable(url.split('?')[0])||
        !eligibleOption(source,r)||r.currency!=='USD'||!(r.price>0)||!Number.isFinite(r.price)||
        (r.quantity??1)!==qty||!current(r.checkedAt,now,3600000)||
        (r.expiresAt&&!(Date.parse(r.expiresAt)>now))||
        (r.promotionEndsAt&&!(Date.parse(r.promotionEndsAt)>now)))continue
    const mainland=board?.offers.includes(r)||(r.sellerCountry==='CN'&&r.shipsFrom==='China')
    if(!mainland||!r.variant||/^sku \d+$/i.test(r.variant)||(!r.seller&&!r.store))continue
    // Do not restore an offer rejected during live SKU reconciliation.
    if(!board?.offers.includes(r)&&[...(source.liveOptions||[]),...(source.chinaSourcing?.offers||[])]
      .some(other=>[other.url,other.globalUrl].some(u=>u?.split('?')[0]===url.split('?')[0])))continue
    options.push({...r,url,seller:r.seller||r.store,mainland:true,
      role:board?.offers.includes(r)&&r.role==='manufacturer'?'manufacturer':'store'})
  }
  const delivery=deliveryHighlight(board,targets,customs,now)
  const seen=new Set()
  const matched=options.sort(byPrice).filter(r=>{
    if(seen.has(r.url))return false
    seen.add(r.url)
    return true
  })
  const item=matched.find(r=>!delivery||selectionKey(delivery)===selectionKey(r))

  // Keep the lowest China-dispatched store price visible even when the
  // seller is registered elsewhere. Never turn it into a mainland quote.
  const otherStores=new Map()
  for(const r of source.liveOptions||[]){
    if(qty!==1||!comparisonStore(source,r)||!r.sku||!r.store||!r.variant||!r.title||
        r.currency!=='USD'||!Number.isFinite(r.price)||r.price<=0||
        !current(r.checkedAt,now,3600000)||!(Date.parse(r.expiresAt)>now)||
        (r.promotionEndsAt&&!(Date.parse(r.promotionEndsAt)>now)))continue
    const url=itemLink(r)
    if(!url||unavailable(url)||unavailable(r.url)||seen.has(url))continue
    const prior=otherStores.get(url)
    if(prior===null||prior&&(prior.price!==r.price||prior.seller!==r.store||prior.variant!==r.variant||
      prior.sellerCountry!==r.sellerCountry)){
      otherStores.set(url,null)
      continue
    }
    otherStores.set(url,{...r,url,role:'store',seller:r.store,mainland:false,comparisonOnly:true})
  }
  const storeOptions=[...matched,...Array.from(otherStores.values()).filter(Boolean)].sort(byPrice)
  const deliveryOptions=rankDeliveryOptions(storeOptions,allTargets,board,customs,now)
  const reviews=new Map()
  for(const raw of source.liveOptions||[]){
    if(!raw.dutyReview)continue
    const url=itemLink(raw)
    reviews.set(url,reviews.has(url)?null:raw)
  }
  for(const offer of deliveryOptions){
    const raw=reviews.get(offer.url)
    const review=reviewFor(raw,offer,now)
    offer.dutyReview=review&&raw.desktopCheck?{...review,desktopCheck:raw.desktopCheck}:review
  }
  // A later read of an equally priced item must not hide a documented
  // shipping and tax breakdown. Keep every charge bound to its own SKU.
  const bySku=new Map(deliveryOptions.map(r=>[r.url,r]))
  const coverage=r=>confirmedZip(r,r.postalCode)?3:amount(r.dutyReview?.withDuty)?2:
    amount(r.shipping)&&r.shippingMethod?1:0
  const freight=r=>amount(r.shipping)?r.shipping:Infinity
  storeOptions.sort((a,b)=>{
    if(a.price!==b.price)return a.price-b.price
    const left=bySku.get(a.url),right=bySku.get(b.url)
    return coverage(right)-coverage(left)||freight(left)-freight(right)||byPrice(a,b)
  })

  // Include the main listing as well as additional sellers. The competitor
  // table deliberately removes the primary merchant to avoid double counting.
  const scan=source.deliverySearch
  const extra=current(scan?.checkedAt,now,3600000)?(scan.additionalAds||[]).filter(r=>
    r.sourceMethod==='OneFindMe'&&r.currency==='USD'&&r.comparisonOnly&&r.seller&&
    source.linkChecks?.[r.url]?.linkStatus!=='blocked'):[]
  const unselected=(board?.offers||[]).filter(r=>!r.variant||/^sku \d+$/i.test(r.variant))
  const marketListings=[...(source.marketListings||[]),...extra,...unselected]
  const listings=[...(source.listings||[]),...(source.manufacturerListings||[])]
  const adSource={...source,chinaSourcing:null,marketListings,listings}
  const [advertised]=supplierBoard(adSource,now)
  const shown=advertised&&(!item||advertised.price<item.price)?advertised:undefined
  // This is an item link only. The mainland purchase and customs paths
  // continue to use item, matched and delivery, never a comparison store.
  const primary=storeOptions[0]||shown
  const promos=qty===1?(source.variantChecks||[]).filter(r=>r.sourceMethod==='Omkar'&&
    r.comparisonOnly===true&&r.newShopper===true&&r.priceBasis==='new-shopper'&&r.currency==='USD'&&
    r.store&&r.sku&&r.variant&&r.shipsFrom==='China'&&Number.isFinite(r.price)&&r.price>0&&
    !r.conflict&&!r.conditionalPrice&&!r.couponCode&&r.inStock!==false&&r.available!==false&&r.stock!==0&&
    matchesVariant(source,r)&&current(r.checkedAt,now,3600000)&&Date.parse(r.expiresAt)>now&&
    itemLink(r)&&!unavailable(r.url)&&!unavailable(itemLink(r))).sort(byPrice):[]
  // Never explain an ad with another store's option, even for tied prices.
  const check=shown?promos.find(r=>r.url===shown.url&&
    r.store.toLowerCase()===(shown.store||shown.seller||'').toLowerCase()):promos[0]
  const promo=check&&{...check,url:itemLink(check)}
  const promoGroup=check||promos[0]
  const stores=new Set()
  const specials=promos.filter(r=>{
    const seller=r.store.toLowerCase()
    if(selectionKey(r)!==selectionKey(promoGroup)||stores.has(seller))return false
    stores.add(seller)
    return true
  }).slice(0,5).map(r=>({...r,url:itemLink(r)}))
  // A listing-level price is a useful fallback even without a checkout SKU.
  // Do not offer a second, cheaper "store" for the same item or a welcome deal.
  const covered=new Set(storeOptions.map(r=>listing(r.url)))
  const sellers=new Set(storeOptions.map(merchant).filter(Boolean))
  for(const r of [...(source.liveOptions||[]),...(source.variantChecks||[]),...(source.unavailableOptions||[])]){
    if(!r?.url||typeof r.url!=='string')continue
    if(r.newShopper||r.onePerShopper||r.priceBasis==='new-shopper'||r.availabilityReason)covered.add(listing(r.url))
    if(covered.has(listing(r.url))&&aliExpressItem(r.globalUrl))covered.add(listing(r.globalUrl))
  }
  // Filter before the five-store limit, including when the cheaper page
  // prices were all welcome deals. Keep the separate headline ad intact.
  const listingOptions=supplierBoard(adSource,now,r=>!covered.has(listing(r.url))&&!sellers.has(merchant(r))&&
      source.linkChecks?.[r.url]?.linkStatus!=='blocked').map(r=>{
      if(r.sourceMethod!=='OneFindMe')return r
      const hints=r.previousOption?[r.previousOption]:r.previousOptions
      if(!Array.isArray(hints)||!hints.length||hints.length>8)return r
      const links=hints.flatMap(hint=>{
        if(!hint?.sku||!hint.variant||hint.variant!==hints[0]?.variant||
          !matchesVariant(source,{...hint,title:r.title}))return []
        const url=itemLink({url:r.url,sku:hint.sku})
        return url&&!unavailable(url)?[{sku:hint.sku,variant:hint.variant,url}]:[]
      })
      if(!links.length)return r
      return r.previousOption?{...r,optionLink:links[0].url}:{...r,optionLinks:links}
    }).sort((a,b)=>a.price-b.price||Number(!!b.optionLink)-Number(!!a.optionLink))

  const prior=qty===1?regularItems(source,now):[]
  const live=storeOptions.length||delivery
  // Without a live SKU, a dated exact variant still leads the listing ads.
  // A current ad for the same direct selection always owns that menu URL.
  function coverAds(){
    for(const r of listingOptions){
      covered.add(listing(r.url))
      sellers.add(merchant(r))
    }
  }
  if(live)coverAds()
  const adUrls=new Set(listingOptions.map(r=>r.url))
  const trackedOptions=trackedRows(source,prior.filter(r=>r.variant&&!adUrls.has(itemLink(r))),covered,sellers)
  if(!live)coverAds()
  const history=listingChecks(source).filter(r=>qty===1&&r.currency==='USD'&&
    (!r.variant||matchesVariant(source,r))&&
    current(r.observedAt,now,86400000)&&current(r.checkedAt,now,3600000)&&
    (!r.expiresAt||Date.parse(r.expiresAt)>now)).sort(byPrice)
  const observedListings=trackedRows(source,history,covered,sellers)
  const inactive=new Map()
  for(const r of [...(source.unavailableOptions||[]),...(source.liveOptions||[])]){
    const url=itemLink(r)
    if(!url||!r.sku||!r.store||!r.variant||r.sourceMethod!=='Omkar'||r.currency!=='USD'||
      !matchesVariant(source,r)||!current(r.checkedAt,now,3600000)||!(Date.parse(r.expiresAt)>now)||
      unavailable(url)||unavailable(r.url)||storeOptions.some(o=>o.url===url)||
      r.price!=null&&(!Number.isFinite(r.price)||r.price<=0))continue
    let reason=r.availabilityReason
    if(!reason&&r.newShopper===false&&orderable(r)&&qty===1&&r.price>0){
      if(r.shipsFrom&&r.shipsFrom!=='China')reason='other-origin'
      else if(r.countryShipping==null&&r.shippingEstimate==null)reason='no-shipping-rate'
    }
    if(['no-us-shipping','out-of-stock','not-orderable','other-origin','no-shipping-rate'].includes(reason)){
      inactive.set(url,{...r,url,availabilityReason:reason,seller:r.store,comparisonOnly:true})
    }
  }
  const unavailableOptions=[...inactive.values()]
  const sellerGroups=groupSellers(source,deliveryOptions,promos,unavailableOptions,board?.postalCode||source.chinaSourcing?.postalCode,now)
  const pickerOptions=sellerGroups.length?[...sellerGroups[0].rows,...sellerGroups[0].conditional]:
    [...deliveryOptions,...trackedOptions,...listingOptions,...observedListings]
  const dated=!live?(trackedOptions[0]||(!listingOptions.length?observedListings[0]:undefined)):undefined
  if(primary||specials.length||delivery||pickerOptions.length||unavailableOptions.length){
    return {item,advertised:shown,primary,promo,specials,delivery,dated,
      matched,storeOptions,deliveryOptions,trackedOptions,listingOptions,observedListings,pickerOptions,sellerGroups,unavailableOptions}
  }
  // Family prices have no selected option and remain outside the picker.
  const [family]=trackedRows(source,prior.filter(r=>!r.variant),covered,sellers)
  return family?{dated:family}:{}
}

// Keep advertised prices out of this ranking. Only exact option records
// from the same seller can supply a shipping rate or a complete total.
function rankDeliveryOptions(options,targets,board,customs,now){
  const {entries}=checkoutComparison(targets,customs,now)
  const lookup=new Map(entries.map(e=>[e.target.expected.url,e]))
  return options.map(row=>{
    const entry=lookup.get(row.url)
    const r=entry?.target.expected
    if(r&&r.price===row.price&&r.seller===row.seller&&r.variant===row.variant&&
        Boolean(entry.target.comparison)===!row.mainland){
      const {confirmed,estimate,tier,value,subtotal,target}=entry
      return {...row,tier,value,subtotal,delivery:confirmed||estimate,shipping:target.shipping,
        dutyBasis:target.dutyBasis,dutyEvidence:target.dutyEvidence,shippingMethod:target.route,priceBasis:target.priceBasis,
        taxRule:target.tax,covered:target.covered,excluded:target.excluded,postalCode:r.postalCode,quantity:r.quantity}
    }
    // Some published offers lack a checkout-reader SKU. They still qualify
    // if the server evidence and every charge passed mainlandBoard checks.
    const quote=board?.offers.filter(q=>q.total!=null&&itemLink(q)===row.url&&
      q.seller===row.seller&&q.variant===row.variant&&q.price===row.price)
    if(quote?.length===1){
      const delivery={...quote[0],url:row.url,kind:'delivered',postalCode:board.postalCode}
      return {...row,tier:0,value:delivery.total,delivery,postalCode:board.postalCode}
    }
    return {...row,tier:4,value:row.price}
  }).sort((a,b)=>a.tier-b.tier||a.value-b.value||byPrice(a,b))
}

// Include seller-published offers without a numeric SKU in the decision
// only when the board has already validated their identity and evidence.
function deliveryHighlight(board,targets,customs,now){
  if(!board?.postalCode||board.multipleVariants)return
  const {entries}=checkoutComparison(targets,customs,now)
  const confirmed=entries.filter(e=>e.confirmed).map(e=>e.confirmed)
  const complete=board.cheapest
  if(complete)confirmed.push({...complete,kind:'delivered',postalCode:board.postalCode,url:itemLink(complete)})
  if(new Set(confirmed.map(selectionKey)).size>1)return
  if(confirmed.length)return confirmed.sort((a,b)=>a.total-b.total||byPrice(a,b))[0]
  const estimates=entries.filter(e=>e.estimate).map(e=>e.estimate)
  if(new Set(estimates.map(selectionKey)).size===1)return estimates[0]
}
