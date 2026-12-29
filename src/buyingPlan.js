import {aliExpressItem, storeOffers} from './storeOffers.js'
import {retailGroups} from './retailSample.js'
import {mainlandBoard} from './priceBoard.js'
import {checkoutTargets} from './checkoutTargets.js'

const cents = n => Math.round(Number(n)*100)
const priced = n => Number(n)>0 && Number(n)<=1e9 && cents(n)>0
const live = (row,now) => row && !row.conflict && (!row.expiresAt || Date.parse(row.expiresAt)>now)
const byPrice = (a,b) => a.amount-b.amount
function fresh(stamp,now,minutes) {
  const age=now-Date.parse(stamp)
  return age>=-60000 && age<minutes*60000
}

// Each choice is a different purchase scenario. Item prices are never ranked
// against delivery totals. A promotion is not a repeatable sourcing option.
export function choicesFor(result, now=Date.now()) {
  const supplier=result.supplier || {}
  const board=mainlandBoard(supplier,now)
  if(board){
    const choices=board.offers.filter(r=>r.total==null||r.quantity===1).map(row=>({
      row,kind:row.total==null?'direct':'delivered',amount:row.total??row.price,
      key:JSON.stringify([row.url,row.sku,row.variant,row.shippingService,row.total!=null]),
    }))
    // A validated China-store SKU can support an item-only buying limit
    // before a delivery quote exists. Never cost a listing-wide ad.
    if(!choices.length&&board.quantity===1&&supplier.liveOptions?.length){
      for(const t of checkoutTargets(supplier,result.customs,now)){
        const r=t.expected
        if(t.quote||r.quantity!==1||!supplier.liveOptions.some(o=>o.sku===r.sku&&
          o.url===r.url.split('?')[0]&&o.store===r.seller&&o.price===r.price))continue
        const row={...r,role:'store',checkedAt:new Date(t.checked).toISOString(),currency:'USD'}
        choices.push({row,kind:'direct',amount:r.price,key:'direct'+r.url})
      }
      choices.sort(byPrice)
    }
    return choices
  }
  const checks=supplier.linkChecks || {}
  const valid=row=>row?.title && aliExpressItem(row.url) && priced(row.price) && live(row,now)
    && !row.newShopper && !row.onePerShopper && !row.conflict
    && !['dead','invalid'].includes(checks[row.url]?.linkStatus)
    && fresh(row.checkedAt || supplier.checkedAt,now,60)
  const regular=supplier.feed==='export'?[]:[...(supplier.manufacturerListings||[]),...(supplier.listings||[])]
  const catalog=(supplier.priceReferences||[]).filter(row=>row.referenceUrl && (row.priceDate||row.pageDate))
  const seen=new Set()
  const choices=[]
  for(const [kind,rows] of [['direct',regular],['tracked',catalog]]) {
    for(const row of rows.filter(valid).sort((a,b)=>a.price-b.price)) {
      if(seen.has(row.url)) continue
      seen.add(row.url)
      choices.push({row,kind,amount:Number(row.price),key:kind+row.url})
    }
  }
  const delivered=[], partial=[]
  for(const {offer:row,total,duty} of storeOffers(result,now)) {
    const kind=duty==='included'?'delivered':total!=null?'subtotal':'store'
    const group=kind==='delivered'?delivered:partial
    if(kind==='store' && seen.has(row.url)) continue
    group.push({row,kind,key:kind+row.url,amount:total??row.price})
  }
  const delivery=result.manufacturers?.delivery
  for(const row of delivery?.matches||[]) {
    const qty=row.quantity??delivery.quantity
    if(qty!==1 || !live(row,now) || !fresh(row.checkedAt,now,720) || !priced(row.totalAmount)
      || row.currency!=='USD' || !row.importEvidence?.url || !row.taxEvidence?.url || !row.freightEvidence?.url) continue
    delivered.push({row,kind:'factory',key:'factory'+row.url,amount:Number(row.totalAmount)})
  }
  const cn=[...delivered.sort(byPrice),...partial.filter(c=>c.kind==='subtotal').sort(byPrice),
    ...partial.filter(c=>c.kind==='store').sort(byPrice)]
  return [...choices,...cn]
}

export function saleEvidence(result,choice,plan,report,now=Date.now()){
  if(plan?.photoBasis || report?.investmentContext?.photoIdentification || Number(plan?.orderQuantity??1)!==1 ||
    report?.evidenceConflicts?.some(r=>r.material!==false && r.status==='unresolved') ||
    choice?.kind!=='delivered')return null
  const row=choice.row
  const link=result.resaleEvidence?.byOffer?.[row.url]
  if(!link || cents(link.landed)!==cents(choice.amount) || link.postalCode!==row.shippingPostalCode ||
    !live(row,now))return null
  const {sale,screen}=link
  if(sale && (!recentSale(sale,now) || sale.comparisonOnly || sale.saleState!=='completed' ||
    sale.priceRole!=='marketplace-completed-sale' || sale.saleMarketType!=='consumer-resale' ||
    !sale.transactionId || sale.quantity!==1 || sale.packQuantity!==row.packQuantity ||
    sale.country!=='US' || sale.priceBasis!=='item-only'))return null
  const currentScreen=screen && link.postalCode==='97201' && fresh(screen.schedule?.checkedAt,now,7*24*60) &&
    fresh(screen.postage?.checkedAt,now,120) ? screen:null
  const sampleSales=sale?(link.sampleSales || [sale]).filter(s=>recentSale(s,now) &&
    s.marketplace===sale.marketplace && s.packQuantity===sale.packQuantity && s.transactionId &&
    !s.comparisonOnly && s.saleState==='completed' && s.country==='US'):[]
  return {...link,screen:currentScreen,sampleSales}
}

export function recentSale(row,now,context=false) {
  const day=Date.parse(row?.observationDate), checked=Date.parse(row?.checkedAt)
  const currency=row?.currency==='USD' || context && row?.specialistSale===true && row.comparisonOnly && /^[A-Z]{3}$/.test(row.currency)
  return row?.status==='sourced' && currency && !row.conflict && !row.disputed &&
    priced(row.amount) && row.recordUrl && row.recordLocator && day<=checked && checked<=now+60000 &&
    day<=now && now-day<90*86400000
}

// Preserve AliExpress as the first item search. For costing, a quoted
// delivered order takes precedence over an unpriced shipping leg.
export function bestCostChoice(result,choices,plan,report,now) {
  if(result?.supplier?.chinaSourcing)return choices.find(c=>c.kind==='delivered')||choices[0]
  if(!result?.resaleEvidence || plan?.photoBasis || Number(plan?.orderQuantity??1)!==1)return choices[0]
  const delivered=choices.filter(c=>['factory','delivered'].includes(c.kind))
  const rated=delivered.map(c=>({c,match:saleEvidence(result,c,plan,report,now)}))
  const exact=rated.filter(o=>o.match?.sale)
  const pool=exact.length?exact:rated
  const routed=pool.filter(({c})=>c.row.shipsFromCountry==='CN' && c.row.dispatchEvidence?.recordLocator)
  return (routed.length?routed:pool)[0]?.c || choices[0]
}

// Rank nearby alternatives by product characteristics, never by the size
// of an apparent profit. This cannot certify an identical sellable unit.
function similarity(base,other) {
  const tokens=row=>new Set((row.title||'').toLowerCase().match(/[\p{L}\d]+/gu)||[])
  const a=tokens(base), b=tokens(other)
  const models=set=>[...set].filter(word=>/^[a-z]{1,8}\d+[a-z\d]*$/.test(word) && !/^usb\d/.test(word))
  const left=models(a), right=models(b)
  let score=0
  if(left.length && right.length) score+=left.some(key=>b.has(key))?10:-8
  if(base.packQuantity && other.packQuantity && base.countBasis===other.countBasis) {
    score+=base.packQuantity===other.packQuantity?4:-5
  }
  for(const terms of [['manual','electric'],['wired','wireless'],['ceramic','plastic','glass'],['cotton','polyester','nylon']]) {
    const attrs=terms.filter(key=>a.has(key))
    if(attrs.length && terms.some(key=>b.has(key))) score+=attrs.some(key=>b.has(key))?3:-5
  }
  return score+[...a].filter(word=>word.length>2 && b.has(word)).length/Math.max(a.size,b.size,1)
}

export function retailFor(result,choice,now=Date.now()) {
  // An anonymous ask remains context only. With no supplier selected the
  // chosen ask seeds the scenario, so require a named seller in that case.
  const retail=retailGroups(result,choice,now).flat().filter(entry=>entry.named || choice)
  const suggested=result?.retailMatches?.[choice?.row.url]
  const ranked=retail.map(entry=>({...entry,score:choice?similarity(choice.row,entry.row):0}))
  ranked.sort((a,b)=>Number(b.matched)-Number(a.matched) || Number(b.comparable)-Number(a.comparable) ||
    b.score-a.score || Number(b.named)-Number(a.named) ||
    Number(b.row.url===suggested)-Number(a.row.url===suggested) || a.row.price-b.row.price)
  const top=ranked[0]
  return {offer:top?.row,matched:Boolean(top?.matched),count:retail.length,
    ...(choice && top && !top.matched && {different:!top.comparable || top.score<0})}
}

// Round a spend ceiling down and a required resale price up. Never count
// unspecified costs as zero or return an apparent net profit.
export function marginPlan(cost,sale,percent,budget,qty=1) {
  const count=Number(qty)
  const margin=Number(percent)
  if (!/^\d{1,2}(?:\.\d{1,2})?$/.test(String(percent)) || margin>=100 ||
      !Number.isInteger(count) || count<1 || count>1e6 ||
      (sale!=='' && sale!=null && (!priced(sale) || !/^\d+(?:\.\d{1,2})?$/.test(String(sale))))) return null
  const ratio=10000-Math.round(margin*100)
  const known=priced(cost)?cents(cost):null
  const ceiling=priced(sale)?Math.floor(cents(sale)*ratio/10000):null
  const minimum=known!=null?Math.ceil(known*10000/ratio):null
  const room=ceiling!=null && known!=null ? (ceiling-known)/100 : null
  const perUnit=priced(budget)?Math.floor(cents(budget)/count)/100:null
  return {minimum:minimum==null?null:minimum/100,ceiling:ceiling==null?null:ceiling/100,room,perUnit}
}
