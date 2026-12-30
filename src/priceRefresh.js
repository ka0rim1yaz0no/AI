// Rechecking a listing never extends the life of a price observation.
const hour=60*60*1000

// Keep only public item observations from a successful picker. These are
// display rows, never inputs to checkout, customs, ranking or buying plans.
export function recentSellerItems(previous,current,menu,history=[],now=Date.now()){
  const old=previous?.supplier,next=current?.supplier
  const from=old?.chinaSourcing,to=next?.chinaSourcing
  if(!from||!to||old.name!=='AliExpress'||next.name!==old.name||!previous.query||
    previous.query!==current.query||previous.translatedQuery!==current.translatedQuery||
    old.variantQuery!==next.variantQuery||previous.market!=='US'||current.market!=='US'||
    previous.currency!=='USD'||current.currency!=='USD'||!from.postalCode||
    from.postalCode!==to.postalCode||from.quantity!==1||to.quantity!==1||
    old.supplierOnly||next.supplierOnly||next.liveOptions?.length===0)return []
  const replaced=new Set(['liveOptions','variantChecks','unavailableOptions','storefrontOffers','listings','skuChecks','optionRecords']
    .flatMap(k=>next[k]||[]).concat(to.offers||[])
    .flatMap(r=>[r?.url,r?.globalUrl]).filter(Boolean).map(url=>url.split('?')[0]))
  const shown=new Set((menu?.deliveryOptions||[]).map(o=>o.url))
  const groups=new Map((menu?.sellerGroups||[]).flatMap(g=>g.rows.map(o=>[o.url,g.key])))
  const retained=new Map()
  for(const r of [...(old.liveOptions||[]),...history]){
    const item=r.item||r.url
    const url=item+'?sku_id='+r.sku
    const expires=Date.parse(r.expiresAt),checked=Date.parse(r.checkedAt)
    if(!/^https:\/\/www\.aliexpress\.(?:us|com)\/item\/\d{12,18}\.html$/.test(item)||
      !/^\d{11,21}$/.test(r.sku)||!(checked<=now&&now<expires&&expires-checked<=hour)||
      (!r.recent&&(!shown.has(url)||r.sourceMethod!=='Omkar'||r.newShopper!==false||
        r.shipsFrom!=='China'||!['regular','standard-sale'].includes(r.priceBasis)))||
      !r.store||!r.variant||r.currency!=='USD'||!Number.isFinite(r.price)||r.price<=0||
      [item,url,r.globalUrl].some(link=>link&&(replaced.has(link)||
        [old,next].some(s=>['blocked','invalid','dead'].includes(s.linkChecks?.[link]?.linkStatus)))))continue
    retained.set(url,{url,item,sku:r.sku,globalUrl:r.globalUrl,price:r.price,store:r.store,seller:r.store,
      variantGroup:groups.get(url)||r.variantGroup,
      variant:r.variant,currency:'USD',checkedAt:r.checkedAt,expiresAt:r.expiresAt,recent:true})
  }
  return [...retained.values()].slice(0,24)
}

export function withRecentItems(prices,history,now=Date.now()){
  if(!history?.length)return prices
  const rows=prices?.pickerOptions||[]
  const seen=new Set(rows.map(r=>r.url))
  const groups=prices?.sellerGroups||[]
  const store=row=>row.seller?.toLowerCase().replace(/[^\p{L}\p{N}]/gu,'')
  const recentOptions=history.filter(r=>{
    if(!(Date.parse(r.expiresAt)>now)||seen.has(r.url))return false
    const g=groups.find(g=>g.key===r.variantGroup)
    return !groups.length||g&&![...g.rows,...g.conditional,...g.unavailable].some(row=>store(row)===store(r))
  })
  return recentOptions.length?{...prices,recentOptions,pickerOptions:[...rows,...recentOptions]}:prices
}

// Scheduled checks omit the on-demand market search. A faster-expiring
// competitor record shouldn't erase a still-current AliExpress ad. Reuse
// only the ad itself, never the previous checkout, shipping or analysis.
export function retainMarketListings(previous,result,{scheduled,supplierOnly,direction},now=Date.now()){
  const old=previous?.supplier,next=result.supplier
  const from=old?.chinaSourcing,to=next?.chinaSourcing
  if(!scheduled || supplierOnly || (direction && direction!=='CN_US') ||
      !Array.isArray(old?.marketListings) || !next || 'marketListings' in next ||
      !previous.query || previous.query!==result.query || previous.translatedQuery!==result.translatedQuery ||
      previous.currency!=='USD' || result.currency!=='USD' || previous.market!=='US' || result.market!=='US' ||
      old.name!=='AliExpress' || next.name!==old.name || !from || !to ||
      from.postalCode!==to.postalCode || from.quantity!==to.quantity)return result
  const replaced=new Set([...(next.listings||[]),...(next.storefrontOffers||[]),...(to.offers||[])]
    .flatMap(r=>[r?.url,r?.globalUrl]).filter(url=>typeof url==='string').map(url=>url.split('?')[0]))
  const prices=new Map()
  for(const ad of old.marketListings){
    if(!ad)continue
    if(prices.has(ad.url) && prices.get(ad.url)!==ad.price)prices.set(ad.url,null)
    else prices.set(ad.url,ad.price)
  }
  const marketListings=old.marketListings.filter(ad=>{
    if(!ad)return false
    const start=Date.parse(ad.checkedAt),end=Date.parse(ad.expiresAt)
    return ad.sourceMethod==='OneFindMe' && ad.comparisonOnly===true && ad.priceBasis==='advertised' && ad.currency==='USD' &&
      ad.title && ad.store && ad.store===ad.seller && /^3256\d{12}$/.test(ad.listingId) &&
      ad.url==='https://www.aliexpress.us/item/'+ad.listingId+'.html' &&
      Number.isFinite(ad.price) && ad.price>0 && Math.round(ad.price*100)/100===ad.price && prices.get(ad.url)===ad.price &&
      start<=now && now<end && end-start<=15*60000 && !replaced.has(ad.url) &&
      ad.available!==false && !ad.newShopper && !ad.onePerShopper && !ad.couponCode &&
      !ad.conditionalPrice && !ad.promotion && !ad.conflict &&
      ![old,next].some(s=>['dead','invalid','blocked'].includes(s.linkChecks?.[ad.url]?.linkStatus))
  })
  return marketListings.length?{...result,supplier:{...next,marketListings}}:result
}

export function nextPriceCheck(result,receivedAt=Date.now()) {
  const supplier=result.supplier
  const rows=[...(supplier.listings||[]),...(supplier.storefrontOffers||[]),...(supplier.marketListings||[]),
    ...(supplier.chinaSourcing?.offers||[]),...(result.alibaba?.offers||[]),
    ...(result.chinaStores?.listings||[])]
    const retail=(result.competitors||[]).flatMap(s=>[...s.listings||[],...s.catalogReferences||[],...s.similarListings||[]]
    .map(r=>Date.parse(r.checkedAt || s.checkedAt)+(s.name==='Shopify'?10:r.sourceMethod==='OneFindMe'?15:60)*60000))
  const ends=[...retail,...(result.webOffers||[]).map(r=>Date.parse(r.checkedAt)+300000)]
    .filter(end=>end>receivedAt)
  for(const r of supplier.skuChecks||[]){
    for(const at of [r.couponScenario?.startsAt,r.couponScenario?.expiresAt]){
      const boundary=Date.parse(at)
      if(boundary>receivedAt)ends.push(boundary)
    }
    const end=Math.min(Date.parse(r.checkedAt)+hour,Date.parse(r.trackedAt)+7*24*hour,
      Date.parse(r.trackedUntil+'T00:00:00Z')+24*hour)
    if(end>receivedAt)ends.push(end)
  }
  for(const r of [...supplier.liveOptions||[],...supplier.variantChecks||[],...supplier.deliverySearch?.additionalAds||[]]){
    const until=Math.min(Date.parse(r.expiresAt),Date.parse(r.checkedAt)+hour)
    if(until>receivedAt)ends.push(until)
  }
  const deadlines=[result.nextRefreshAt,supplier.nextRefreshAt,
    supplier.refreshStatus==='expired'?null:supplier.expiresAt,...rows.map(row=>row.expiresAt)]
    .map(value=>Date.parse(value)).filter(Number.isFinite)
  // Older servers may have no deadline for a keyless search. Do not keep the
  // same response on screen indefinitely, even if no items matched.
  return Math.min(receivedAt+hour,...deadlines,...ends)
}

export function retryPriceCheck(error,failures,now=Date.now()) {
  if(error.status>=400 && error.status<500 && ![408,429].includes(error.status))return null
  // Respect server backoff. Otherwise retry transient failures after 1, 2,
  // 4, 8, then every 15 minutes at most, only while this view is active.
  const seconds=Math.max(Number(error.retryAfter)||0,Math.min(900,60*2**Math.min(failures,4)))
  return now+seconds*1000
}
