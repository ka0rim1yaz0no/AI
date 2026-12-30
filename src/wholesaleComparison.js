import Decimal from 'decimal.js'
import {LIFETIME} from '../checkout-extension/guard.js'
import {amount,cents,current,reconciles} from './aliMainland.js'
import {confirmedZip,stateTaxEvidence,routeAgreement} from './aliPriceHighlights.js'
import {comparisonVariant,matchesVariant,selectionKey} from './aliVariant.js'
import {aliExpressItem} from './storeOffers.js'
import {checkoutTargets} from './checkoutTargets.js'
import {checkoutComparison} from './checkoutComparison.js'

const text=value=>typeof value==='string'?value.normalize('NFKC').toLowerCase().trim():''
const validCount=n=>Number.isSafeInteger(n)&&n>0
const active=r=>r && text(r.seller) && text(r.title) && !r.matchIssue && !r.conflict && !r.priceConflict && !r.dutyConflict &&
  !r.taxConflict && !r.shippingConflict && !r.comparisonOnly && !r.promotion && !r.newShopper && !r.onePerShopper &&
  !r.conditionalPrice && !r.couponCode && !r.sample && !r.isSample && !r.availabilityReason && !r.usedPrice &&
  (r.dutyIncluded==null||typeof r.dutyIncluded==='boolean') && !(r.dutyIncluded&&r.dutyExcluded) &&
  (r.packQuantity==null||validCount(r.packQuantity)) &&
  r.available!==false && r.inStock!==false && r.stock!==0 && (!r.condition||r.condition==='new') &&
  (!r.priceBasis||['regular','standard-sale'].includes(r.priceBasis)) &&
  !/\b(?:free sample|samples? only|sample (?:order|price)|welcome deal)\b/i.test(r.title+' '+r.variant) &&
  !/\bsamples?\b/i.test(r.variant)

function order(result){
  const board=result?.supplier?.chinaSourcing
  const quantity=board?.quantity??result?.alibaba?.quantity??1
  const postalCode=board?.postalCode??result?.alibaba?.postalCode
  return {quantity,postalCode:typeof postalCode==='string'&&/^\d{5}$/.test(postalCode)?postalCode:null}
}

// A ZIP is the shipping destination. It says nothing about the plug in
// the box. Preserve selectors even if the discovery query was broadened.
function selection(result){
  const source=result?.supplier||{}
  return {variantQuery:source.variantQuery||result?.translatedQuery||result?.query||source.query||''}
}

export function plugRequirement(result){
  for(const value of [result?.query,result?.translatedQuery,selection(result).variantQuery]){
    const plug=text(value).match(/\b(usa?|eu|uk|cn|au)[ -]*(?:type[ -]+)?plugs?\b|\bplug(?:[ -]+type)?\s*[:=-]?\s*(usa?|eu|uk|cn|au)\b/)
    if(plug)return (plug[1]||plug[2]).toUpperCase().replace(/^USA$/,'US')
  }
  return ''
}

export function requestedVariant(result,r){
  const plug=plugRequirement(result)||r.requestedPlug
  if(plug&&!matchesVariant({query:plug+' plug'},r))return false
  if(text(result?.query)&&!matchesVariant({query:result.query},r))return false
  return matchesVariant(selection(result),r)
}

const requested=requestedVariant

// A service on the US prepayment list is worth checking with another shop.
// It is deliberately outside paidOrder() and every profit calculation.
export function alternativeServices(result,prices,now=Date.now()){
  const scope=order(result)
  if(!scope.postalCode||scope.quantity!==1)return []
  const lead=prices?.storeOptions?.find(r=>current(r,now,60)&&requested(result,r)&&
    !r.newShopper&&!r.promotion&&amount(r.price)&&r.price>0)
  if(!lead)return []
  const key=r=>selectionKey({...r,variant:comparisonVariant(selection(result),r)})
  const sellers=new Set([text(lead.seller)])
  const options=(prices.deliveryOptions||[]).filter(r=>{
    const check=r.dutyReview,route=check?.routePolicy
    if(!route?.listed||route.listed!==true||check.status!=='unknown'||r.tier===0||
      !current(r,now,60)||!current(check,now,60)||!current(route,now,180)||
      route.recordUrl!==routeAgreement||!r.seller||r.newShopper||r.dutyConflict||
      r.dutyExcluded||r.promotion||r.conditionalPrice||r.available===false||
      check.sku!==r.sku||check.price!==r.price||check.seller!==r.seller||
      check.variant!==r.variant||check.sourceUrl!==r.url||!aliExpressItem(r.url)||
      r.postalCode!==scope.postalCode||check.postalCode!==scope.postalCode||
      !check.service||r.shippingMethod!==check.service||!amount(check.shipping)||
      !amount(r.price)||r.price<=0||!requested(result,r))return false
    return key(r)===key(lead)
  }).sort((a,b)=>a.price+a.dutyReview.shipping-b.price-b.dutyReview.shipping)
  return options.filter(r=>{
    if(sellers.has(text(r.seller)))return false
    sellers.add(text(r.seller))
    return true
  }).slice(0,3)
}

// Keep separate order bases even on restored reports, where a supplier's
// price may have expired since the report was saved.
export function wholesaleGroups(result,now=Date.now()){
  const {quantity,postalCode}=order(result)
  const groups={order:[],bulk:[],reference:[],unavailable:[]}
  for(const r of result.alibaba?.offers||[]){
    if(!r)continue
    const eligible=r.available===true && r.shipsFrom==='CN' && r.currency==='USD' &&
      active(r) && current(r,now,60) && validCount(r.moq) && r.quantity===Math.max(quantity,r.moq) &&
      ['tier','item','delivered','range'].includes(r.scope) &&
      (r.scope==='range'||(Number.isFinite(r.unitPrice)&&r.unitPrice>0&&amount(r.goodsTotal)&&r.goodsTotal>0&&
        new Decimal(r.unitPrice).times(r.quantity).toDecimalPlaces(2,Decimal.ROUND_HALF_UP).eq(r.goodsTotal))) &&
      (r.scope!=='delivered'||complete(r,now)) &&
      (r.checkoutVerified!==true||r.scope==='delivered'&&r.postalCode===postalCode&&
        result.alibaba.postalCode===postalCode&&(result.alibaba.quantity??1)===quantity&&r.quantity===quantity) &&
      requested(result,r.variant?r:{...r,variant:r.title})
    if(r.available===false||r.inStock===false||r.stock===0)groups.unavailable.push(r)
    else if(!eligible)groups.reference.push(r)
    else if(r.moq>quantity)groups.bulk.push(r)
    else groups.order.push(r)
  }
  const cost=r=>r.scope==='range'?Infinity:r.goodsTotal
  groups.order.sort((a,b)=>Number(b.scope==='delivered')-Number(a.scope==='delivered')||
    (a.scope==='delivered'?a.total-b.total:cost(a)-cost(b)))
  groups.bulk.sort((a,b)=>cost(a)-cost(b)||a.moq-b.moq)
  return groups
}

const alibabaId=url=>typeof url==='string'&&url.match(/^https:\/\/(?:www\.)?alibaba\.com\/product-(?:detail|introduction)\/[\w.~-]*_(\d{6,22})\.html\/?$/)?.[1]

// Restored reports may outlive the receipt even when the listing is still
// current. Require the exact record emitted by alibaba_prices._checkout.
function receiptMatches(r,now){
  const [proof]=Array.isArray(r.deliveryEvidence)?r.deliveryEvidence:[]
  const item=alibabaId(r.url)
  const prefix='Alibaba.com checkout · SKU '+r.sku+' · '
  return !!proof && r.deliveryEvidence.length===1 && !!item && item===String(r.listingId) &&
    alibabaId(proof.url)===item && typeof r.sku==='string' && /^\d+$/.test(r.sku) &&
    typeof proof.locator==='string' && proof.locator.startsWith(prefix) && !!proof.locator.slice(prefix.length).trim() &&
    typeof r.postalCode==='string' && /^\d{5}$/.test(r.postalCode) && r.shippingPostalCode===r.postalCode &&
    proof.checkedAt===r.checkedAt && Date.parse(r.checkedAt)<=now && current(proof,now,LIFETIME/60000) &&
    current(r,now,LIFETIME/60000) && Date.parse(r.expiresAt)>now && !r.shippingIncluded && !r.taxIncluded &&
    typeof r.dutyIncluded==='boolean' && amount(r.duty) && !(r.tariffFlag&&r.duty>0)
}

export function verifiedCheckout(r,now=Date.now()){
  if(r?.scope==='delivered')return r.checkoutVerified===true && complete(r,now)
  return r?.kind==='checkout' && current(r,now,LIFETIME/60000)
}

// Compare commercial identifiers, never marketplace-local SKU numbers or
// the query itself. A common spec such as USB3 or IP67 is not a model.
function models(r){
  const codes=label=>(text(label).match(/\b[a-z]{1,10}-?\d{2,10}[a-z0-9]*(?:-[a-z0-9]+)*\b/g)||[])
    .filter(v=>!/^(?:ip|usb|hdmi|rgb|smd|wifi|sku|led|ac|dc|cat|type)-?\d/.test(v))
    .map(v=>v.replace(/^([a-z]+)-(?=\d)/,'$1'))
  const selected=codes(r.variant)
  const parents=new Set()
  for(const code of selected){
    const bundle=code.match(/^([a-z]+\d+)([a-z]?)-[a-z0-9-]+$/)
    if(bundle){parents.add(bundle[1]);parents.add(bundle[1]+bundle[2])}
  }
  return [...new Set([...selected,...codes(r.title).filter(v=>!parents.has(v))])].sort().join(' ')
}

function gtin(value){
  if(!/^(?:\d{8}|\d{12,14})$/.test(value)||!Number(value))return false
  const sum=[...String(value)].reverse().reduce((n,d,i)=>n+Number(d)*(i%2?3:1),0)
  return sum%10===0
}

function sameProduct(a,b,source){
  if(!text(a.variant)||!text(b.variant)||!matchesVariant(source,a)||!matchesVariant(source,b))return false
  if(['brand','mpn','gtin'].some(k=>a[k]&&b[k]&&text(String(a[k]))!==text(String(b[k]))))return false
  const code=models(a), other=models(b)
  if(code&&other&&code!==other)return false
  const barcode=gtin(a.gtin)&&a.gtin===b.gtin
  const part=text(a.mpn)&&text(a.mpn)===text(b.mpn)&&text(a.brand)&&text(a.brand)===text(b.brand)
  if(!barcode&&!part&&!(code&&code===other))return false
  if((a.unit||'piece')!==b.unit || (a.packQuantity??1)!==(b.packQuantity??1))return false
  const key=r=>selectionKey({...r,variant:comparisonVariant(source,r),packQuantity:r.packQuantity??1})
  return key(a)===key(b)
}

function alibabaRows(result,{quantity,postalCode},now){
  const catalog=result?.alibaba
  if(!postalCode||!validCount(quantity)||catalog?.postalCode!==postalCode||
    (catalog.quantity??1)!==quantity||!Array.isArray(catalog.offers))return []
  return catalog.offers.filter(r=>{
    if(!active(r)||!requested(result,r)||r.available!==true||r.shipsFrom!=='CN'||r.currency!=='USD'||
      r.postalCode!==postalCode||r.quantity!==quantity||!validCount(r.moq)||r.moq>quantity||
      !text(r.unit)||!current(r,now,60)||!(Date.parse(r.expiresAt)>now)||
      (r.shippingPostalCode!=null&&r.shippingPostalCode!==postalCode)||
      !Number.isFinite(r.unitPrice)||r.unitPrice<=0||!amount(r.goodsTotal)||r.goodsTotal<=0)return false
    const item=alibabaId(r.url)
    return item && item===String(r.listingId) &&
      new Decimal(r.unitPrice).times(quantity).toDecimalPlaces(2,Decimal.ROUND_HALF_UP).eq(r.goodsTotal)
  })
}

function makerBundle(r,now){
  const binding=r.bundleBinding
  if(!binding||r.sourceMethod!=='Manufacturer catalog'||r.checkoutVerified||r.shipsFrom!=='CN'||
    r.originCountry!=='CN'||!r.sku||!r.seller||!r.postalCode||r.shippingPostalCode!==r.postalCode||
    !/^https:\/\//i.test(r.referenceUrl)||alibabaId(r.url)!==String(r.listingId)||
    !['url','sku','variant','seller','quantity','unit','goodsTotal','total','postalCode','checkedAt','referenceUrl']
      .every(k=>binding[k]===r[k]))return false
  return [r.priceEvidence,r.moqEvidence,...r.deliveryEvidence].every(e=>e?.url===r.referenceUrl&&
    text(e.locator)&&e.checkedAt===r.checkedAt&&current(e,now,30))
}

function complete(r,now){
  if(r.scope!=='delivered'||!text(r.variant)||r.conflictingFreight!=null||!amount(r.total))return false
  if(r.checkoutVerified===true&&!receiptMatches(r,now))return false
  if(r.shippingIncluded){
    // Bundled charges are covered by the stated total. Do not infer
    // zero-priced individual services or re-add the goods subtotal.
    return r.shippingIncluded===true&&r.taxIncluded===true&&r.dutyIncluded===true&&
      !r.dutyExcluded&&r.shipping==null&&(r.tax==null||r.tax===0)&&(r.duty==null||r.duty===0)&&
      r.total>=r.goodsTotal&&Array.isArray(r.deliveryEvidence)&&r.deliveryEvidence.length===4&&
      (r.deliveryEvidence.every(e=>text(e?.locator)&&current(e,now,60)&&alibabaId(e.url)===String(r.listingId))||
        makerBundle(r,now))
  }
  if(!amount(r.shipping)||!amount(r.tax)||r.taxIncluded&&r.tax!==0)return false
  if(r.dutyIncluded===true?(r.dutyExcluded||r.duty!=null&&r.duty!==0):!amount(r.duty))return false
  return cents(r.total)===cents(r.goodsTotal)+cents(r.shipping)+cents(r.tax)+(r.dutyIncluded?0:cents(r.duty))
}

// The shared AliExpress ranking already joins seller and SKU evidence and
// rejects mixed selections. Check freshness and order scope at display time.
function aliDelivery(prices,{quantity,postalCode},now){
  const d=prices?.delivery
  if(!postalCode||!validCount(quantity)||!active(d)||!aliExpressItem(d.url)||
    d.quantity!==quantity||d.postalCode!==postalCode||d.shipsFromCountry!=='CN'||
    d.currency&&d.currency!=='USD'||d.shippingPostalCode&&d.shippingPostalCode!==postalCode||
    !current(d,now,d.kind==='checkout'?LIFETIME/60000:60)||!amount(d.price)||d.price<=0)return null
  const selectors=[...new URL(d.url).searchParams].filter(([k])=>/^sku_?id$/i.test(k))
  if(selectors.length>1||selectors.some(([,v])=>!d.sku||v!==String(d.sku)))return null
  return d
}

// A tariff badge, a US rate or a checkout with import fees billed separately
// cannot supply the seller-paid winner. Revalidate evidence on restored chats.
function paidOrder(options,quotes,scope,now){
  const eligible=r=>r.dutyIncluded===true&&!r.dutyExcluded&&!r.dutyConflict&&
    (r.duty==null||r.duty===0)&&r.conflictingFreight==null&&text(r.variant)&&
    (!r.expiresAt||Date.parse(r.expiresAt)>now)
  const a=options.find(r=>eligible(r)&&
    (r.kind==='checkout'?!!r.sku&&current(r,now,LIFETIME/60000):reconciles(r,scope,now)))
  const b=quotes.find(r=>{
    if(!eligible(r)||r.shippingPostalCode!==scope.postalCode||!Array.isArray(r.deliveryEvidence))return false
    const checkout=verifiedCheckout(r,now)
    const required=checkout?1:r.shippingIncluded?4:3
    return (!checkout||!!r.sku)&&r.deliveryEvidence.length===required&&
      r.deliveryEvidence.every(e=>text(e?.locator)&&/^https:\/\//i.test(e.url)&&
        current(e,now,checkout?LIFETIME/60000:60)&&(!checkout||alibabaId(e.url)===String(r.listingId)))
  })
  if(!a&&!b)return null
  return a&&(!b||a.total<=b.total)?{market:'AliExpress',offer:a}:{market:'Alibaba.com',offer:b}
}

function paired(options,quotes,source){
  // Each pair must be the same selection. A different color with a lower
  // item price elsewhere in the results cannot supply either side.
  const pairs=options.map(a=>({a,b:quotes.find(r=>sameProduct(a,r,source))}))
    .filter(pair=>pair.b).sort((x,y)=>Math.min(x.a.total,x.b.total)-Math.min(y.a.total,y.b.total))
  const lowest={ali:options[0]||null,alibaba:quotes[0]||null}
  if(!pairs.length)return {...lowest,lowest,winner:null,savings:null}
  const {a:ali,b:alibaba}=pairs[0]
  const difference=cents(ali.total)-cents(alibaba.total)
  return {ali,alibaba,lowest,winner:difference>0?'Alibaba.com':difference<0?'AliExpress':'Tie',
    savings:Math.abs(difference)/100}
}

// A seller registered outside mainland China may still dispatch from
// China. Rebuild the eligible quotes from the same live SKU and receipt
// checks as the dropdown. Never admit ads or promote a store to a factory.
function dispatchedComparisons(result,prices,scope,now){
  const stores=prices?.deliveryOptions?.filter(r=>r.mainland===false&&r.comparisonOnly===true&&
    r.tier===0&&r.sourceMethod==='Omkar'&&r.shipsFrom==='China'&&r.quantity===scope.quantity&&
    r.postalCode===scope.postalCode&&current(r,now,60)&&confirmedZip(r,scope.postalCode))||[]
  if(!stores.length||!result.supplier?.liveOptions?.length)return []
  const targets=checkoutTargets(result.supplier,scope,now,{includeStores:true}).filter(t=>t.comparison)
  const {entries}=checkoutComparison(targets,result.customs,now)
  return entries.flatMap(({confirmed:d,target})=>{
    if(!d||!aliDelivery({delivery:d},scope,now)||!requested(result,d))return []
    const store=stores.find(r=>r.sellerCountry===target.sellerCountry&&r.value===d.total&&
      ['seller','url','variant','sku','price'].every(k=>r[k]===d[k]))
    if(!store)return []
    return [{...d,dispatchComparison:true,sellerCountry:target.sellerCountry}]
  })
}

export function wholesaleComparison(result,aliPrices,now=Date.now()){
  const scope=order(result)
  const d=aliDelivery(aliPrices,scope,now)
  const direct=d&&confirmedZip({...d,tier:0,value:d.total,delivery:d},scope.postalCode)?d:null
  const options=(aliPrices?.deliveryOptions||[]).filter(r=>active(r)&&r.mainland===true&&
    r.quantity===scope.quantity&&r.postalCode===scope.postalCode&&r.url===r.delivery?.url&&
    confirmedZip(r,scope.postalCode)&&aliDelivery(r,scope,now)&&requested(result,r.delivery)).map(r=>r.delivery)
  if(direct&&requested(result,direct))options.push(direct)
  options.push(...dispatchedComparisons(result,aliPrices,scope,now))
  options.sort((a,b)=>a.total-b.total)
  const quotes=alibabaRows(result,scope,now).filter(r=>complete(r,now)).sort((a,b)=>a.total-b.total)
  const source=selection(result)
  const checked=r=>verifiedCheckout(r,now)
  const checkout=paired(options.filter(checked),quotes.filter(checked),source)
  const count=rows=>new Set(rows.map(r=>text(r.seller).replace(/[^\p{L}\p{N}]+/gu,''))).size
  const verifiedStores={ali:count(options),alibaba:count(quotes)}
  const dutyPaid=paidOrder(options,quotes,scope,now)
  const comparison={...scope,...paired(options,quotes,source),checkout,verifiedStores,dutyPaid}
  const {ali,alibaba,winner}=comparison
  if(!scope.postalCode)return {...comparison,reason:'A delivery ZIP is needed to compare the two orders.'}
  if(winner)return {...comparison,reason:'Both totals cover the same variant, quantity and ZIP.'}
  if(ali&&alibaba)return {...comparison,reason:'The offers differ in model, variant or pack. Each total applies only to its own listing.'}
  const missing=ali?'Alibaba.com':alibaba?'AliExpress':'either marketplace'
  return {...comparison,reason:'No confirmed total including shipping, tax and duty from '+missing+' for this order.'}
}

// These country rates can illustrate a scenario only. Keep them out of the
// verified cost and margin paths, including when all components are present.
export function wholesaleEstimates(result,aliPrices,now=Date.now()){
  const scope=order(result)
  const d=aliDelivery(aliPrices,scope,now)
  if(!d||!requested(result,d)||scope.quantity!==1||scope.postalCode!=='97201'||!['estimate','subtotal'].includes(d.kind)||
    !(d.until>now)||!amount(d.shippingEstimate)||d.salesTax!==0||!stateTaxEvidence(d.taxEvidence,d.postalCode,now))return null
  const conditional=d.kind==='subtotal'
  const charges=conditional?d.ifDutyExtra:d
  if(!charges||!amount(charges.duty)||!amount(charges.total)||d.dutyIncluded&&charges.duty!==0||
    conditional&&(d.dutyIncluded||d.dutyExcluded)||!d.dutyIncluded&&
      !/^https:\/\/hts\.usitc\.gov\/search\?query=\d{4}\.\d{2}\.\d{2}(?:\.\d{2})?$/.test(d.lineUrl)||
    cents(charges.total)!==cents(d.price)+cents(d.shippingEstimate)+cents(charges.duty))return null
  const b=alibabaRows(result,scope,now).filter(r=>['tier','item'].includes(r.scope)&&
    r.freightQuantity===scope.quantity&&r.freightUnit===r.unit&&amount(r.countryFreight)&&r.tax===0&&
    text(r.taxUrl)===text(d.taxEvidence.recordUrl)&&r.tariffFlag===true&&amount(r.estimatedTotal)&&
    cents(r.estimatedTotal)===cents(r.goodsTotal)+cents(r.countryFreight)&&sameProduct(d,r,selection(result)))
    .sort((a,b)=>a.estimatedTotal-b.estimatedTotal)[0]
  if(!b)return null
  const ali={...d,estimatedTotal:charges.total,assumption:'AliExpress uses US shipping and Oregon tax. '+
    (conditional?'This scenario adds duty only if billed separately.':d.dutyIncluded?
      'The seller indicates duty is included.':'Duty is estimated from the tariff schedule.')}
  const alibaba={...b,assumption:'Alibaba.com uses US shipping and Oregon tax and assumes the tariff flag covers duty.'}
  return {...scope,ali,alibaba,assumptions:[ali.assumption,alibaba.assumption]}
}
