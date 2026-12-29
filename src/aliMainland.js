import {candidateOption} from './aliVariant.js'

export const cents=n=>Math.round(n*100)
export const amount=n=>Number.isFinite(n) && n>=0 && cents(n)/100===n
export const current=(r,now,minutes)=>Date.parse(r.checkedAt)<=now+60000 &&
  now-Date.parse(r.checkedAt)<minutes*60000 && (!r.expiresAt||Date.parse(r.expiresAt)>now)

export const record=(r,now,minutes)=>r?.recordLocator && /^https:\/\//.test(r.recordUrl) && current(r,now,minutes)
function conflictingDuty(r){
  // An inclusive charge can be itemized as zero, never billed a second time.
  return r.dutyConflict || (r.dutyIncluded!=null&&typeof r.dutyIncluded!=='boolean') ||
    (r.dutyExcluded!=null&&typeof r.dutyExcluded!=='boolean') ||
    (r.dutyIncluded&&(r.dutyExcluded||(r.duty!=null&&r.duty!==0)))
}
export function reconciles(r,scope,now){
  if(conflictingDuty(r) || !amount(r.total) || r.total<=0 || !Number.isSafeInteger(scope.quantity) || scope.quantity<1 ||
    r.quantity!==scope.quantity || !scope.postalCode || r.shippingPostalCode!==scope.postalCode || !r.shippingLocator ||
      !record(r.taxEvidence,now,r.taxBasis==='state-rule'?1440:60) || !record(r.dutyEvidence,now,60))return false
  if(r.taxBasis==='state-rule' && (!r.publishedDelivery || r.salesTax!==0 || r.taxIncluded ||
    scope.postalCode!=='97201' || r.taxEvidence.sourceName!=='Oregon Department of Revenue' ||
    r.taxEvidence.recordUrl.toLowerCase()!=='https://www.oregon.gov/dor/programs/businesses/pages/sales-tax.aspx'))return false
  const goods=cents(r.price)*r.quantity
  if(r.publishedDelivery){
    if(!r.dutyIncluded || !record(r.goodsEvidence,now,60) || !record(r.freightEvidence,now,60))return false
    if(r.shippingIncluded)return r.taxIncluded && record(r.totalEvidence,now,60) && cents(r.total)>=goods
    if(!amount(r.shippingEstimate) || (!r.taxIncluded && !amount(r.salesTax)))return false
    return goods+cents(r.shippingEstimate)+(r.taxIncluded?0:cents(r.salesTax))===cents(r.total)
  }
  const separateDuty=r.dutyIncluded?0:r.duty
  return r.sku && r.variant && r.quantity===1 && [r.shippingEstimate,r.salesTax,separateDuty].every(amount) &&
    goods+cents(r.shippingEstimate)+cents(r.salesTax)+cents(separateDuty)===cents(r.total)
}

export function mainlandCandidates(source,now=Date.now()){
  const scope=source?.chinaSourcing
  if(!scope)return []
  const offers=[]
  for(const r of scope.offers||[]){
    const store=r.storeLocation, maker=r.manufacturerEvidence
    if(!candidateOption(source,r) || conflictingDuty(r) || !r.title || !r.seller || r.currency!=='USD' || !amount(r.price) || r.price<=0 ||
      !current(r,now,60) || !['manufacturer','store'].includes(r.role) ||
      [r.url,r.url.split('?')[0]].some(url=>['dead','invalid','blocked'].includes(source.linkChecks?.[url]?.linkStatus)) ||
      !record(store,now,1440) || store.country!=='CN' || store.seller!==r.seller ||
      r.shipsFromCountry!=='CN' || !record(r.dispatchEvidence,now,60))continue
    if(r.role==='manufacturer' && (!record(maker,now,1440) || !maker.manufacturer ||
      maker.manufacturerAddressCountry!=='CN' || maker.countryOfOrigin!=='CN'))continue
    if(r.total!=null && !reconciles(r,scope,now))continue
    offers.push(r)
  }
  return offers
}
