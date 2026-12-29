import {aliExpressItem} from './storeOffers.js'

const cents=n=>Math.round(Number(n)*100)
const amount=n=>/^\d{1,13}(?:\.\d{1,2}0*)?$/.test(String(n)) && Number.isSafeInteger(cents(n))
const live=(r,now)=>r && !r.conflict && !r.promotion && !r.newShopper && !r.conditionalPrice &&
  (!r.condition || r.condition==='new') && (!r.expiresAt || Date.parse(r.expiresAt)>now) &&
  Date.parse(r.checkedAt)>now-12*3600000 && Date.parse(r.checkedAt)<=now+60000
const link=s=>typeof s==='string' && /^https:\/\/[^/@\s]+(?:\/|$)/i.test(s)
const proof=(source,now)=>live(source,now) && link(source.url) && source.locator

// All limits are per sellable unit. A target margin reserves part of the
// selling price. The costs of the original supplier do not carry over.
export function replacementTarget(buying) {
  if(!buying?.calc || buying.plan?.supplierOnly || buying.plan?.direction==='US_CN')return null
  const {calc,inputs,plan,transaction,resale}=buying
  const quantity=Number(inputs.quantity)
  const explicit=amount(plan.deliveredLimit) && cents(plan.deliveredLimit)>0
  const caps=[]
  if(explicit)caps.push(cents(plan.deliveredLimit))
  if(calc.perUnit!=null)caps.push(cents(calc.perUnit))
  let proceeds=null
  if(calc.sale!=null) {
    if(transaction) {
      proceeds=cents(resale.projectedNet)+cents(calc.acquisition)
      caps.push(proceeds-(cents(calc.sale)-cents(calc.ceiling)))
    } else if(calc.maxDelivered!=null) {
      caps.push(cents(calc.maxDelivered))
      proceeds=cents(calc.sale)-cents(calc.ceiling)+cents(calc.maxDelivered)
    } else {
      // This upper bound must still cover any unknown selling expenses.
      caps.push(cents(calc.ceiling)-cents(calc.fee??0)-cents(calc.outbound??0)-cents(inputs.extras||0))
    }
  }
  if(!caps.length)return null
  const limit=Math.min(...caps)
  const cost=calc.acquisition==null?null:cents(calc.acquisition)
  const shortfall=cost==null?null:cost-limit
  const missingSelling=calc.sale!=null && proceeds==null
  const missed=shortfall>0 || (shortfall===0 && (!calc.hasInbound || !calc.complete)) ||
    (proceeds!=null && cost!=null && proceeds<=cost)
  if(!explicit && !missed && !(cost==null && calc.sale!=null))return null
  if(!Number.isSafeInteger(limit*quantity))return null
  return {limit,quantity,shortfall,proceeds,missingSelling,explicit,delivered:calc.delivered,
    possible:limit>0 && (transaction || !calc.blocked)}
}

// Sourcing is independent of the resale calculator. A product without a
// budget or selling price still needs a price for the requested quantity.
export function sourcingTarget(buying) {
  if(!buying?.plan?.query || buying.plan.supplierOnly || buying.plan.direction==='US_CN')return null
  const quantity=Number(buying.plan.orderQuantity??1)
  if(!Number.isSafeInteger(quantity) || quantity<1 || quantity>1000000)return null
  return replacementTarget(buying) || {automatic:true,quantity,limit:null,possible:true}
}

// A conditional promotion, another order tier or a store's mailing address
// by itself cannot establish the cost of an order from a Chinese factory.
function factoryQuote(row,target,now) {
  if(!live(row,now) || row.manufacturerStatus!=='manufacturer-declared' ||
    row.manufacturerAddressCountry!=='CN' || !link(row.manufacturerUrl) || !link(row.url) ||
    row.countryOfOrigin && row.countryOfOrigin!=='CN' || !row.supplier || !row.title ||
    row.quantity!==target.quantity || row.currency!=='USD' ||
    row.minOrderQuantity>row.quantity || row.tierMinQuantity>row.quantity || row.tierMaxQuantity<row.quantity ||
    ![row.freightEvidence,row.taxEvidence,row.importEvidence].every(e=>proof(e,now)) ||
    !amount(row.totalAmount) || cents(row.totalAmount)<=0)return null
  const total=cents(row.totalAmount)
  if(row.shippingIncluded) {
    if(!row.purchaseTaxIncluded || !proof(row.totalEvidence,now) ||
      row.goodsAmount!=null && (!amount(row.goodsAmount) || cents(row.goodsAmount)>total))return null
  } else if(!proof(row.goodsEvidence,now) || ![row.goodsAmount,row.shippingAmount,row.purchaseTaxAmount].every(amount)
    || cents(row.goodsAmount)<=0 || cents(row.goodsAmount)+cents(row.shippingAmount)+cents(row.purchaseTaxAmount)!==total)return null
  return {row,total,ali:Boolean(aliExpressItem(row.url))}
}

function aliQuotes(buying,postalCode) {
  if(buying.inputs.quantity!==1 || !postalCode)return []
  // A store checkout must be tied to the exact maker-backed listing, variant
  // and warehouse. A tracker has no standing as an AliExpress checkout.
  return buying.choices.flatMap(({row,amount:price,kind})=>{
    if(kind!=='delivered' || row.marketplace!=='AliExpress' || !aliExpressItem(row.url) ||
      row.shippingPostalCode!==postalCode || row.shipsFromCountry!=='CN' ||
      !row.dispatchEvidence?.recordLocator || row.conflict || row.promotion || row.newShopper)return []
    const listing=buying.choices.find(c=>c.kind==='direct' && c.row.url===row.url && c.row.title===row.title &&
      c.row.packQuantity===row.packQuantity && c.row.shopId && c.row.shopId===row.shopId && cents(c.amount)===cents(row.price))
    const ref=listing?.row.manufacturerEvidence
    if(!ref || ref.manufacturerAddressCountry!=='CN' || !link(ref.recordUrl) || !live(ref,buying.now))return []
    return [{row:{...row,supplier:ref.manufacturer,manufacturerUrl:ref.recordUrl,shippingAmount:row.shippingEstimate,
      purchaseTaxAmount:row.salesTax,goodsAmount:row.price,importEvidence:{url:row.dutyEvidence.recordUrl},
      taxEvidence:{url:row.taxEvidence.recordUrl}},total:cents(price),ali:true}]
  })
}

export function compareFactories(result,buying,target,extra) {
  const {now,plan}=buying
  const postalCode=result.analysis?.postalCode || result.manufacturers?.delivery?.postalCode
  const sources=[result.manufacturers,extra].filter(Boolean)
  const quotes=aliQuotes(buying,postalCode)
  for(const source of sources) {
    const summary=target.quantity===1 && source.singleDelivery || source.delivery
    if(!postalCode || summary?.postalCode!==postalCode)continue
    for(const row of summary.matches||[]){
        if(result.supplier?.chinaSourcing && (row.shipsFromCountry!=='CN' || !row.dispatchEvidence?.recordLocator))continue
      const quote=factoryQuote(row,target,now)
      if(quote)quotes.push(quote)
    }
  }
  // Conflicting observations for one SKU, pack and service are never averaged.
  const byKey=new Map()
  for(const quote of quotes){
    const r=quote.row
    const key=JSON.stringify([r.url,r.supplier,r.title,r.variant,r.packQuantity,r.unit,r.shippingName])
    if(!byKey.has(key))byKey.set(key,quote)
    else if(byKey.get(key)?.total!==quote.total)byKey.set(key,null)
  }
  const ordered=[...byKey.values()].filter(Boolean).sort((a,b)=>a.total-b.total || Number(b.ali)-Number(a.ali))
  const best=ordered[0]
  const room=best && target.limit!=null?target.limit*target.quantity-best.total:null
  const eligible=Boolean(target.possible && room!=null && room>=0 && !plan.photoBasis)
  const leads=[], seen=new Set(ordered.map(q=>q.row.url))
  function lead(row,low,high,role,qty){
    if(!row?.title || seen.has(row.url) || !link(row.url) || !live(row,now) || row.currency!=='USD' ||
      row.publishedDate && !(Date.parse(row.publishedDate)>now-90*86400000 && Date.parse(row.publishedDate)<=now+86400000) ||
      !amount(low) || !amount(high) || cents(low)<=0 || cents(high)<cents(low) ||
      target.limit!=null && cents(low)>target.limit)return
    seen.add(row.url)
    leads.push({row,low:cents(low),high:cents(high),role,qty})
  }
  for(const item of buying.choices) {
    if(!['tracked','direct'].includes(item.kind) || item.row.promotion || item.row.onePerShopper)continue
    const r=item.row
    if(item.kind==='tracked' && !(Date.parse(r.priceDate || r.pageDate)>now-90*86400000 &&
       Date.parse(r.priceDate || r.pageDate)<=now+86400000))continue
    lead({...r,checkedAt:r.checkedAt || result.supplier.checkedAt},item.amount,item.amount,
      item.kind==='tracked'?'AliExpress tracker':r.manufacturerEvidence?'AliExpress manufacturer':'AliExpress item',null)
  }
  for(const source of sources){
    for(const row of source.directPricing?.offers||[]) {
      if(row.manufacturerAddressCountry==='CN' && link(row.manufacturerUrl) && row.manufacturerStatus==='manufacturer-declared')
        lead(row,row.priceLow,row.priceHigh,'Factory item',row.quantity)
    }
    for(const row of [...(source.directPricing?.guides||[]),...(source.priceGuides||[])]) {
      if(row.recordLocator && row.minOrderQuantity)lead(row,row.priceLow,row.priceHigh,'Price guide',row.minOrderQuantity)
    }
  }
  const ali=leads.filter(l=>l.role.startsWith('AliExpress')).sort((a,b)=>
    Number(!a.row.manufacturerEvidence)-Number(!b.row.manufacturerEvidence) ||
    Number(Boolean(a.row.referenceUrl))-Number(Boolean(b.row.referenceUrl)) || a.low-b.low)
  const direct=leads.filter(l=>!l.role.startsWith('AliExpress')).sort((a,b)=>
    Number(a.qty!==target.quantity)-Number(b.qty!==target.quantity) || Number(a.role==='Price guide')-Number(b.role==='Price guide') || a.high-b.high)
  const pages=sources.flatMap(s=>s.checkedCatalogs||[]).filter(r=>link(r.url) && r.title &&
    live(r,now) && !seen.has(r.url) && seen.add(r.url)).sort((a,b)=>Number(!a.minimumNote)-Number(!b.minimumNote))
  const shops=sources.flatMap(s=>s.aliexpressReferences||[]).filter(r=>(!result.supplier?.chinaSourcing ||
    result.supplier.chinaSourcing.offers.some(o=>o.url===r.url && o.role==='manufacturer')) && r.sellerDeclared && r.manufacturerAddressCountry==='CN'
    && r.countryOfOrigin==='CN' && r.manufacturer && aliExpressItem(r.url) && link(r.recordUrl) && live(r,now)
    && !['invalid','dead'].includes(result.supplier?.linkChecks?.[r.url]?.linkStatus) && !seen.has(r.url) && seen.add(r.url))
  return {postalCode,eligible,room,best,ordered,leads:[...ali.slice(0,1),...direct.slice(0,2)],pages:pages.slice(0,3),shops:shops.slice(0,2)}
}

// Preserve the regular MOQ comparison, which can have a different order
// quantity. The extra delivery evidence is evaluated separately above.
export function combinedCatalog(first,extra) {
  if(!extra || !first)return first
  const combine=(a=[],b=[])=>{
    const seen=new Set()
    return [...a,...b].filter(r=>{
      const key=JSON.stringify([r.url,r.variant,r.supplier,r.unit,r.currency,r.packQuantity,r.quantity,
        r.minOrderQuantity,r.tierMinQuantity,r.tierMaxQuantity,r.priceLow,r.priceHigh,r.price])
      if(seen.has(key))return false
      seen.add(key)
      return true
    })
  }
  const offers=combine(first.offers,extra.offers)
  const priceGuides=combine(first.priceGuides,extra.priceGuides)
  const directPricing={offers:combine(first.directPricing?.offers,extra.directPricing?.offers),
    guides:combine(first.directPricing?.guides,extra.directPricing?.guides)}
  const priced=new Set([...offers,...priceGuides].map(r=>r.url))
  return {...first,offers,priceGuides,directPricing,
    status:priced.size?'results':first.status,
    leads:combine(first.leads,extra.checkedCatalogs).filter(r=>!priced.has(r.url))}
}
