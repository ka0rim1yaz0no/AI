import {request} from '../checkout-extension/guard.js'
import {amount,mainlandCandidates,reconciles} from './aliMainland.js'
import {candidateOption,comparisonStore,matchesVariant} from './aliVariant.js'

const hour=3600000
const usItem=/^https:\/\/www\.aliexpress\.us\/item\/3256\d{12}\.html$/
const globalItem=/^https:\/\/www\.aliexpress\.com\/item\/100\d{12,15}\.html$/
const placeholder=label=>/^SKU \d+$/i.test(label)
const itemLink=(url,sku)=>url+'?sku_id='+sku

// The quote expires with its earliest underlying record, even if another
// source has refreshed the item price more recently.
function quoteExpiry(q){
  const cutoff=(r,hours=1)=>r?Math.min(Date.parse(r.checkedAt)+hours*hour,
    r.expiresAt?Date.parse(r.expiresAt):Infinity):Infinity
  return Math.min(cutoff(q),cutoff(q.storeLocation,24),cutoff(q.manufacturerEvidence,24),
    cutoff(q.dispatchEvidence),cutoff(q.goodsEvidence),cutoff(q.freightEvidence),
    cutoff(q.taxEvidence,q.taxBasis==='state-rule'?24:1),cutoff(q.dutyEvidence),cutoff(q.totalEvidence))
}

// A seller declaration must still agree with the current selection after
// a refresh, including its destination, freight service and evidence dates.
function declaredQuote(row,postal,now){
  const q=row.sellerDeclaration
  if(!q||q.publishedDelivery!==true||q.currency!=='USD'||q.quantity!==1||
    !row.dutyBasis||row.dutyIncluded!==true||q.dutyIncluded!==true||row.originCountry!=='CN'||
    q.url!==row.url||q.sku!==row.sku||q.price!==row.price||q.variant!==row.variant||
    q.seller!==row.store||q.shippingPostalCode!==postal||row.shippingPostalCode!==postal||
    !row.shippingMethod||q.shippingService?.toLowerCase()!==row.shippingMethod.toLowerCase()||
    q.shippingEstimate!==row.countryShipping||q.shippingIncluded||
    (q.taxIncluded===true ? q.salesTax!=null || (row.salesTax!=null&&row.salesTax!==0)
      : q.taxIncluded || (row.salesTax!=null&&row.salesTax!==q.salesTax))||
    !reconciles(q,{postalCode:postal,quantity:1},now)||
    (!q.taxIncluded&&row.stateTaxRule?.postalCode===postal&&row.stateTaxRule.amount!==q.salesTax)||
    !(Date.parse(q.checkedAt)<=now+60000&&Date.parse(q.expiresAt)>now&&quoteExpiry(q)>now))return
  return q
}

// Only an explicit pair from a fresh Omkar detail can connect two item
// URLs. A SKU number alone cannot join two listings or two sellers.
export function checkoutTargets(source,data,now=Date.now(),{includeStores=false}={}){
  const scope=source?.chinaSourcing
  const postalCode=data?.postalCode??scope?.postalCode
  const quantity=data?.quantity??scope?.quantity??1
  if((scope?.postalCode && scope.postalCode!==postalCode) ||
    (scope?.quantity && scope.quantity!==quantity))return []
  const blocked=url=>['dead','invalid','blocked'].includes(source.linkChecks?.[url]?.linkStatus)
  const aliases=new Map(),reverse=new Map(),conflicts=new Set()
  const activeItems=new Set(),entries=[]
  function add(row,live){
    const comparison=live&&includeStores&&comparisonStore(source,row)
    if(live&&!comparison&&!candidateOption(source,row))return
    if(live && (row?.sourceMethod!=='Omkar'||(!comparison&&row.sellerCountry!=='CN')||row.shipsFrom!=='China'||
        row.newShopper!==false||row.publishedDelivery))return
    if(live&&(quantity!==1||row.taxConflict||row.dutyConflict||row.dutyExcluded&&row.dutyIncluded))return
    const published=!live&&row.publishedDelivery===true
    // The seller feed labels regular unit prices only for quantity one.
    // Larger orders must have a published quote for this exact quantity.
    if(!live&&row.priceBasis!=='regular'&&!(published&&row.priceBasis==null&&quantity>1))return
    if(row.currency!=='USD'||(live&&!['standard-sale','regular'].includes(row.priceBasis))||
      (row.shippingPostalCode!=null&&row.shippingPostalCode!==postalCode)||
      (row.quantity!=null&&row.quantity!==quantity)||typeof row.url!=='string')return
    const {sku,price,title}=row
    const seller=live?row.store:row.seller
    const url=live?row.url:row.url.split('?')[0]
    const direct=itemLink(url,sku)
    // The publisher uses both selectors. Accept exactly one matching SKU
    // and keep the original URL for the source record and its link status.
    const alternate=url+'?skuId='+sku
    if(row.url!==direct&&row.url!==alternate&&(published||row.url!==url))return
    if(['dead','invalid'].includes(source.linkChecks?.[url]?.linkStatus)||
       !live&&[url,direct,alternate].some(blocked))return
    const variant=row.variant||(published?'SKU '+sku:'')
    if(placeholder(variant)&&(!published||variant!=='SKU '+sku))return
    const quote=live?declaredQuote(row,postalCode,now):row.total!=null?row:null
    if(live&&row.sellerDeclaration&&!quote)return
    if(published&&!quote)return
    const checked=Date.parse(row.checkedAt)
    const expiry=Math.min(quote?quoteExpiry(quote):Date.parse(row.expiresAt),live?Date.parse(row.expiresAt):Infinity,
      row.promotionEndsAt?Date.parse(row.promotionEndsAt):Infinity)
    if(!(checked<=now+60000 && now<expiry && checked<expiry && expiry-checked<=hour))return
    const target=request({id:'selection',expected:{url:direct,sku,variant,price,title,seller,quantity,postalCode,shipsFromCountry:'CN'}})
    if(!target)return
    const {expected}=target
    if(live){
      activeItems.add(url)
      const global=row.globalUrl
      if(usItem.test(url)&&typeof global==='string'&&globalItem.test(global)&&
        !blocked(url)&&!blocked(global)&&!blocked(direct)&&!blocked(itemLink(global,sku))&&
        (row.quantity??1)===quantity&&checked<=now){
        const alias=itemLink(global,sku)
        activeItems.add(global)
        if(aliases.has(direct)&&aliases.get(direct)!==alias)conflicts.add(direct)
        if(reverse.has(alias)&&reverse.get(alias)!==direct)conflicts.add(alias)
        aliases.set(direct,alias)
        reverse.set(alias,direct)
      }
    }
    const primary=data?.quote?.url?.split('?')[0]===url&&data.quote.sku===sku
    const shipping=quantity===1&&row.shippingCountry==='US'&&amount(row.countryShipping)?row.countryShipping:null
    const covered=row.dutyIncluded===true&&!!row.dutyBasis
    const route=row.shippingMethod||''
    const rule=live&&row.stateTaxRule
    const taxTime=Date.parse(rule?.checkedAt)
    const tax=rule&&rule.amount===0&&postalCode==='97201'&&rule.postalCode===postalCode&&
      rule.sourceName==='Oregon Department of Revenue'&&taxTime<=now&&now<taxTime+24*hour&&
      rule.recordUrl?.toLowerCase()==='https://www.oregon.gov/dor/programs/businesses/pages/sales-tax.aspx'
      ?rule:null
    entries.push({expected,expiry,primary,checked,shipping,covered,route,hasPrimary:!!data?.quote,priceBasis:row.priceBasis,
      excluded:row.dutyExcluded===true&&!!row.dutyBasis,dutyEvidence:row.dutyEvidence,dutyBasis:row.dutyBasis,
      comparison,sellerCountry:row.sellerCountry,
      matches:matchesVariant(source,row),packQuantity:row.packQuantity,
      quote,published,live,url,tax})
  }
  for(const row of source?.liveOptions||[])add(row,true)
  for(const row of mainlandCandidates(source,now))add(row,false)

  const groups=new Map()
  for(const entry of entries){
    const key=aliases.get(entry.expected.url)||entry.expected.url
    if(conflicts.has(key)||conflicts.has(entry.expected.url)||conflicts.has(reverse.get(key)))continue
    if(!groups.has(key))groups.set(key,[])
    groups.get(key).push(entry)
  }
  const result=[]
  for(const rows of groups.values()){
    // Prefer the actual variant label and its own title over a seller's
    // placeholder. Do not offer a sibling SKU discovered on a known item.
    const local=rows.filter(r=>!r.published)
    if(!local.length&&rows.some(r=>activeItems.has(r.url)))continue
    const selected=local.find(r=>r.live&&aliases.has(r.expected.url))||local[0]||rows[0]
    if(!selected.matches)continue
    if(rows.some(r=>r.comparison!==selected.comparison||r.comparison&&r.sellerCountry!==selected.sellerCountry))continue
    const {expected:e,primary,checked,shipping,covered,route,hasPrimary}=selected
    if(rows.some(({expected:o})=>o.sku!==e.sku||o.price!==e.price||o.seller!==e.seller||
      (!placeholder(o.variant)&&o.variant!==e.variant)))continue
    if(rows.some(r=>r.packQuantity!=null&&!matchesVariant(source,{...e,packQuantity:r.packQuantity})))continue
    if(local.some(r=>r.expected.title!==e.title))continue
    // Two different default services or charges for the same live SKU are
    // ambiguous. A separately evidenced ZIP quote can still stand on its own.
    const liveRows=local.filter(r=>r.live)
    const conflicting=liveRows.some(r=>r.shipping!==shipping||r.route!==route||r.covered!==covered||r.excluded!==selected.excluded)
    const target={expected:e,expiry:selected.expiry,primary,checked,shipping,covered,route,hasPrimary,
      priceBasis:selected.priceBasis,comparison:selected.comparison,sellerCountry:selected.sellerCountry}
    if(selected.excluded)target.excluded=true
    if(selected.dutyBasis)target.dutyBasis=selected.dutyBasis
    if(selected.dutyEvidence)target.dutyEvidence=selected.dutyEvidence
    if(selected.tax){
      target.tax=selected.tax
      target.expiry=Math.min(target.expiry,Date.parse(selected.tax.checkedAt)+24*hour)
    }
    const quotes=rows.filter(r=>r.quote)
    // Two services explicitly named by the same seller can be compared.
    // Two prices for an unnamed or duplicate service cannot settle delivery.
    const routes=new Set(quotes.map(r=>r.quote.shippingService?.trim().toLowerCase()))
    if(quotes.length>1&&(![...routes].every(Boolean)||routes.size!==quotes.length))quotes.length=0
    if(conflicting&&!quotes.length)continue
    if(quotes.length){
      quotes.sort((a,b)=>a.quote.total-b.quote.total)
      target.quote=quotes[0].quote
      target.expiry=Math.min(target.expiry,quotes[0].expiry)
    }
    if(!local.length){
      if(!target.quote)continue
      target.publishedOnly=true
    }
    result.push(target)
  }
  // A US-wide service rate is only a subtotal, never a ZIP delivery quote.
  const subtotal=t=>t.shipping==null?Infinity:Math.round(t.expected.price*100)+Math.round(t.shipping*100)
  return result.sort((a,b)=>(a.quote?.total??Infinity)-(b.quote?.total??Infinity)||
    subtotal(a)-subtotal(b)||
    Number(b.primary)-Number(a.primary)||a.expected.price-b.expected.price)
}
