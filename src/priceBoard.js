import {aliExpressItem} from './storeOffers.js'
import {retailBoard} from './retailSample.js'
import {amount,cents,current,mainlandCandidates,record} from './aliMainland.js'
import {matchesVariant,selectionKey} from './aliVariant.js'
import {checkoutTargets} from './checkoutTargets.js'

// Supplier preference and the lowest complete checkout are independent.
// Published offers use the same SKU/alias reconciliation as checkout.
export function mainlandBoard(source,now=Date.now()){
  const scope=source?.chinaSourcing
  if(!scope)return null
  const rows=mainlandCandidates(source,now)
  const joined=new Map()
  if(rows.some(r=>r.total!=null&&r.sku)){
    for(const target of checkoutTargets(source,null,now)){
      if(target.quote)joined.set(target.quote,target.expected)
    }
  }
  const offers=[]
  for(const row of rows){
    const selection=joined.get(row)
    if(selection){
      offers.push({...row,variant:selection.variant,url:selection.url})
    }else if(row.total!=null&&row.sku&&(row.priceBasis==='regular'||row.publishedDelivery&&row.url.includes('?'))){
      // Sibling selections, rejected aliases or conflicting checkout charges.
      continue
    }else if(matchesVariant(source,row))offers.push(row)
  }
  offers.sort((a,b)=>Number(a.role!=='manufacturer')-Number(b.role!=='manufacturer') ||
    Number(a.total==null)-Number(b.total==null) || (a.total??a.price)-(b.total??b.price))
  const totals=offers.filter(r=>r.total!=null)
  const multipleVariants=new Set(totals.map(selectionKey)).size>1
  const cheapest=multipleVariants?undefined:[...totals].sort((a,b)=>a.total-b.total)[0]
  const leads=(scope.leads||[]).filter(r=>r.comparisonOnly && aliExpressItem(r.url) &&
    /^(?:cn|china|mainland china|china mainland|china \(mainland\)|people's republic of china|中国|中国大陆|中国内地)$/i.test(r.sellerCountry?.trim()) &&
    r.shipsFrom==='China' && /^https:\/\/melovo\.shop\//.test(r.referenceUrl) && current(r,now,60) &&
    Date.parse(r.priceDate)<=now && now-Date.parse(r.priceDate)<91*86400000)
  return {offers,preferred:totals[0]||offers[0],cheapest,multipleVariants,leads,postalCode:scope.postalCode,quantity:scope.quantity}
}

// A manufacturer's checkout and an unselected ad for the same listing are
// not two sellers. Preserve explicitly different selections for comparison.
export function competitorSource(source,board){
  if(!board?.offers.length)return source
  const identity=r=>{
    const url=aliExpressItem(r.url||r.recordUrl)
    if(!url)return {}
    const {pathname,searchParams}=new URL(url)
    return {item:pathname.match(/\d+/)[0],sku:String(r.sku||searchParams.get('sku_id')||searchParams.get('skuId')||'')}
  }
  const primary=board.offers.map(identity)
  const other=r=>{
    const {item,sku}=identity(r)
    return !primary.some(p=>p.item===item && (!p.sku || !sku || sku===p.sku))
  }
  const result={...source}
  for(const key of ['listings','marketListings','manufacturerListings','links','storefrontOffers',
    'lastObservedOffers','optionRecords','priceReferences','skuChecks','listingPriceChecks']){
    if(Array.isArray(source[key]))result[key]=source[key].filter(other)
  }
  const comparison=source.alternativeSellers
  if(comparison?.groups){
    const groups=comparison.groups.map(group=>({...group,
      original:group.original && other(group.original)?group.original:null,
      offers:group.offers.filter(other)})).filter(group=>group.original||group.offers.length)
    result.alternativeSellers={...comparison,groups,additional:(comparison.additional||[]).filter(other)}
  }
  return result
}

// The regular item price is separate from the delivered-price ranking. A
// tracker can name the listing without identifying which option it priced.
export function regularItem(source,now=Date.now()){
  return regularItems(source,now)[0]
}

export function regularItems(source,now=Date.now()){
  const eligible=r=>{
    const observed=Date.parse(r.trackedAt)
    if(!aliExpressItem(r.url) || !r.store || r.currency!=='USD' || !amount(r.price) || !r.price ||
      r.sourceMethod!=='ChartBuy' || !r.trackedRegular || !r.comparisonOnly ||
      r.newShopper || r.onePerShopper || r.conditionalPrice || r.conflict || r.promotion || r.couponCode ||
      !current(r,now,60) || !/^\d{4}-\d{2}-\d{2}$/.test(r.trackedUntil) ||
      !(Date.parse(r.trackedUntil+'T23:59:59.999Z')>=now && observed<=now && now-observed<7*86400000) ||
      !/^100\d{12,15}$/.test(r.listingId) || !/^[1-9]\d{10,20}$/.test(r.sku) ||
      !/^https:\/\/www\.chartbuy\.com\/products\/[a-z0-9-]+$/i.test(r.referenceUrl) ||
      !r.referenceUrl.endsWith('-'+r.listingId+'-'+r.sku) ||
      ['dead','invalid'].includes(source.linkChecks?.[r.url]?.linkStatus))return false
    return true
  }
  const byPrice=(a,b)=>a.price-b.price || Date.parse(b.trackedAt)-Date.parse(a.trackedAt)
  const exact=(source?.skuChecks||[]).filter(r=>r.variant && matchesVariant(source,r) && eligible(r))
  if(exact.length)return exact.sort(byPrice)
  return (source?.regularLeads||[]).filter(r=>!r.variant && r.matchScope==='family' && eligible(r)).sort(byPrice)
}

export function supplierBoard(source,now=Date.now(),include=()=>true){
  source=competitorSource(source,mainlandBoard(source,now))
  const observed=source?.marketListings||[]
  const direct=source?.feed==='export'?[]:source?.listings||[]
  const seen=new Set(),amounts=new Map(),cards=[]
  for(const input of [...direct,...observed]){
    // Affiliate feeds can return a decimal string for an otherwise identical USD price.
    const r=typeof input.price==='string' && /^\d+(?:\.\d{1,2})?$/.test(input.price)
      ? {...input,price:Number(input.price)} : input
    const url=aliExpressItem(r.url)
    if(!url || !r.title || !amount(r.price) || r.price===0 || r.available===false || r.inStock===false ||
      r.stock===0 || r.priceBasis==='new-shopper' || r.usedPrice===true || (r.condition && r.condition!=='new') ||
      r.newShopper || r.onePerShopper || r.couponCode || r.conditionalPrice || r.promotion ||
      r.conflict || (r.currency && r.currency!=='USD') ||
      ['dead','invalid'].includes(source.linkChecks?.[url]?.linkStatus) ||
      !current(r,now,r.sourceMethod==='OneFindMe'?15:10))continue
    const price=amounts.get(url)
    amounts.set(url,price===undefined||price===r.price?r.price:null)
    cards.push({...r,url})
  }
  return cards.sort((a,b)=>a.price-b.price || a.url.localeCompare(b.url)).filter(r=>{
    const name=(r.seller||r.store||'').toLowerCase().replace(/[^\p{L}\d]/gu,'')||r.url
    // An already covered listing must not use a slot or hide another
    // listing from that merchant. Price conflicts still check every row.
    if(amounts.get(r.url)==null||!include(r)||seen.has(name)||seen.has(r.url))return false
    seen.add(name)
    seen.add(r.url)
    return true
  }).slice(0,5)
}

export function deliveryChecks(source,board,now=Date.now()){
  const search=source?.deliverySearch
  if(!board || !search || !current(search,now,60))return null
  const seen=new Set([...board.offers,...supplierBoard(source,now)].map(r=>r.url))
  const additional=(search.additionalAds||[]).filter(r=>{
    if(!r.comparisonOnly || r.sourceMethod!=='OneFindMe' || !r.title || !r.seller || !aliExpressItem(r.url) ||
      !amount(r.price) || !r.price || r.currency!=='USD' || !current(r,now,15) || seen.has(r.url) ||
      ['dead','invalid','blocked'].includes(source.linkChecks?.[r.url]?.linkStatus))return false
    seen.add(r.url)
    return true
  }).sort((a,b)=>a.price-b.price)
  const tax=source.generalTax
  const state=board.postalCode==='97201' && tax?.amount===0 && record(tax,now,1440) &&
    tax.sourceName==='Oregon Department of Revenue' &&
    tax.recordUrl.toLowerCase()==='https://www.oregon.gov/dor/programs/businesses/pages/sales-tax.aspx' ? tax : null
  return {search,additional,state}
}

export function shoppingBoard(result,now=Date.now()){
  const retail=retailBoard(result,now)
  const postal=result?.analysis?.postalCode
  const quotes=(freight,total)=>retail.filter(r=>amount(r[freight]) && amount(r[total]) &&
    cents(r.price)+cents(r[freight])===cents(r[total])).sort((a,b)=>a[total]-b[total])
  const zip=quotes('shippingEstimate','priceWithShipping')
    .filter(r=>postal && r.shippingPostalCode===postal && r.shippingLocator)
  const country=quotes('shippingUS','priceWithUSShipping').filter(r=>r.marketplace==='eBay')
  const related=(result?.competitors||[]).flatMap(s=>s.name==='eBay'?(s.similarListings||[]):[])
    .filter(r=>r.matchScope==='family' && r.comparisonOnly && amount(r.price) && r.price>0 &&
      current(r,now,15) && /^https:\/\/(?:www\.)?ebay\.com\/itm\/\d+(?:\?var=\d+)?$/.test(r.url))
    .sort((a,b)=>a.price-b.price)
  const piece=retail.filter(r=>r.countBasis==='piece' && r.packQuantity>0 && r.unitPrice>0)
    .sort((a,b)=>a.unitPrice-b.unitPrice)[0]
  return {retail,zip,country,related,piece}
}
