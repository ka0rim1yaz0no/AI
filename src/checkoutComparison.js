import {recentCheckout,checkoutDutyConflict} from './checkoutMemory.js'
import {selectionKey} from './aliVariant.js'
import {amount,cents} from './aliMainland.js'

const day=86400000
const current=(stamp,now,lifetime)=>Date.parse(stamp)<=now+60000&&Date.parse(stamp)>now-lifetime

// A selected SKU, merchant, quantity, ZIP and shipping service must travel
// together. Prices with different coverage never compete in the same tier.
function publicEstimate(t,customs,now){
  const r=t.expected
  if(r.quantity!==1||!amount(t.shipping)||!t.tax||t.covered&&t.excluded)return
  const status=t.covered?'included':t.excluded?'separate':'unknown'
  const candidates=t.comparison?customs?.comparisonOffers||[]:[customs?.quote,...(customs?.otherOffers||[])]
  const matches=customs?.postalCode===r.postalCode&&customs.quantity===1&&
    current(customs.checkedAt,now,day)&&candidates.filter(q=>
      q?.scope==='country'&&q.sku===r.sku&&q.url===r.url.split('?')[0]&&q.option===r.variant&&
      (!t.comparison||q.comparisonOnly===true&&q.role==='comparison-store'&&q.sellerCountry===t.sellerCountry&&
        q.sourceMethod==='Omkar'&&q.priceBasis===t.priceBasis&&q.taxSource===t.tax.recordUrl)&&
      q.seller===r.seller&&q.price===r.price&&q.shipping===t.shipping&&q.tax===t.tax.amount&&
      (!q.service||q.service===t.route)&&q.dutyIncluded===t.covered&&!q.dutyConflict&&
      !!q.dutyExcluded===!!t.excluded&&(!q.dutyStatus||q.dutyStatus===status)&&
      current(q.checkedAt,now,3600000)&&Date.parse(q.expiresAt)>now&&
      amount(q.withDuty)&&amount(q.duty)&&
      cents(q.withDuty)===cents(r.price)+cents(q.shipping)+cents(q.tax)+cents(q.duty))
  const matched=matches?.length===1&&matches[0]
  if(!matched&&!t.covered)return
  const subtotal=cents(r.price)+cents(t.shipping)+cents(t.tax.amount)
  const base={...r,shippingEstimate:t.shipping,salesTax:t.tax.amount,dutyStatus:status,
    checkedAt:new Date(t.checked).toISOString(),taxEvidence:t.tax,
    ...(t.excluded?{dutyExcluded:true}:{}),...(t.dutyBasis?{dutyBasis:t.dutyBasis}:{}),
    ...(t.dutyEvidence?{dutyEvidence:t.dutyEvidence}:{}),
    lineUrl:matched?.lineUrl,hts:matched?.hts,originAssumed:matched?.originAssumed,
    subtotal:subtotal/100,
    until:matched?Math.min(Date.parse(matched.expiresAt),Date.parse(matched.checkedAt)+3600000,
      Date.parse(customs.checkedAt)+day):t.expiry}
  // Unspecified coverage is neither prepaid nor an outstanding charge.
  // A subtotal cannot be consumed as a delivered total by another panel.
  if(status==='unknown')return {...base,kind:'subtotal',
    ifDutyExtra:{duty:matched.duty,total:matched.withDuty}}
  const duty=t.covered?0:matched.duty
  return {...base,kind:'estimate',dutyIncluded:t.covered,duty,total:(subtotal+cents(duty))/100}
}

export function privateTotal(target,row){
  if(!row?.ok||!['helper','tab'].includes(row.method)||row.postalCode!==target.expected.postalCode||
    (row.tax==null&&!target.tax)||checkoutDutyConflict(target,row))return
  return {...target.expected,kind:'checkout',checkedAt:new Date(row.at).toISOString(),
    shippingEstimate:row.shipping,salesTax:row.tax??target.tax.amount,
    taxEvidence:row.tax==null?target.tax:null,dutyIncluded:row.importIncluded,duty:row.duty,total:row.total}
}

// A refresh may discover another listing from the same store at exactly
// the same price. Keep the connected option on a tie only. The previous
// checkout amounts never participate in this choice.
export function tiedCheckout(entries,prior){
  const first=entries[0]
  if(!first||!prior)return
  return entries.find(e=>e.tier===first.tier&&e.value===first.value&&e.group===first.group&&
    e.target.route===prior.route&&e.target.shipping===prior.shipping&&
    e.target.covered===prior.covered&&e.target.excluded===prior.excluded&&
    ['url','sku','seller','variant','title','price','quantity','postalCode','shipsFromCountry']
      .every(k=>e.target.expected[k]===prior.expected[k]))
}

export function checkoutComparison(targets,customs,now=Date.now()){
  const entries=[]
  let until=Infinity
  for(const target of targets){
    if(target.expiry<=now)continue
    const {expected:r,quote,shipping}=target
    const saved=!quote&&recentCheckout(target,now)
    const confirmed=quote?{...quote,...r,kind:'delivered'}:privateTotal(target,saved)
    const estimate=!confirmed&&publicEstimate(target,customs,now)
    const subtotal=amount(shipping)?(cents(r.price)*r.quantity+cents(shipping))/100:null
    const tier=confirmed?0:estimate?.kind==='subtotal'?2:estimate?1:subtotal!=null?3:4
    const value=confirmed?.total??estimate?.total??estimate?.subtotal??subtotal??cents(r.price)*r.quantity/100
    const group=selectionKey(r)
    until=Math.min(until,target.expiry,saved?.until??Infinity,estimate?.until??Infinity)
    entries.push({target,group,tier,value,confirmed,estimate,subtotal})
  }
  entries.sort((a,b)=>a.tier-b.tier||a.value-b.value||
    Number(b.target.primary)-Number(a.target.primary)||a.target.expected.url.localeCompare(b.target.expected.url))
  const first=entries[0]
  const sameOption=entries.filter(entry=>entry.group===first.group)
  const complete=sameOption.filter(entry=>entry.confirmed).length
  return {entries,until,complete,comparable:sameOption.length,mixed:sameOption.length!==entries.length}
}
