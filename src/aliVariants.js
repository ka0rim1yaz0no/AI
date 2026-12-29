import {aliExpressItem} from './storeOffers.js'

// Revalidate saved results when a user returns to a report. A catalog
// shipping banner has no bearing on the checkout ranking.
export function regularComparison(source,now=Date.now()) {
  const data=source?.alternativeSellers
  if(!data?.groups?.length)return null
  const valid=r=>aliExpressItem(r.url) && r.store &&
    !['dead','invalid'].includes(source.linkChecks?.[r.url]?.linkStatus)
  const amount=n=>Number.isFinite(n) && n>=0
  const groups=data.groups.map(group=>{
    const candidates=group.original?.state==='promotion'?[...group.offers,group.original]:group.offers
    const order={delivered:0,regular:1,promotion:2,unconfirmed:3}
    const offers=candidates.filter(r=>valid(r) && r.variant && r.price>0 && amount(r.price)
      && Date.parse(r.checkedAt)<=now && now-Date.parse(r.checkedAt)<3600000 && Date.parse(r.expiresAt)>now)
      .filter(r=>r.state!=='delivered' || (r.sku && data.quantity===1 && data.postalCode && r.postalCode===data.postalCode
        && [r.shipping,r.tax,r.duty,r.total].every(amount)
        && Math.round(r.total*100)===Math.round((r.price+r.shipping+r.tax+r.duty)*100)))
      .sort((a,b)=>order[a.state]-order[b.state] || (a.total??a.price)-(b.total??b.price))
    const delivered=offers.filter(r=>r.state==='delivered').sort((a,b)=>a.total-b.total)[0]
    const regular=offers.filter(r=>['delivered','regular'].includes(r.state)).sort((a,b)=>a.price-b.price)[0]
    return {...group,offers,delivered,regular}
  })
  return {...data,groups,additional:(data.additional||[]).filter(valid),
    best:groups.length===1?(groups[0].delivered||groups[0].regular):null}
}

// Only join the exact option tuple at the same seller. Preserve punctuation
// and units in model names. Two rows with ambiguous labels stay separate.
function optionKey(row) {
  const values=row.optionValues
    ? Object.entries(row.optionValues).filter(([k])=>!/^ships from$/i.test(k))
      .map(([k,v])=>/plug/i.test(k)&&!/plug/i.test(v)?v+' plug':v)
    : row.variant.split(' / ')
  return JSON.stringify([row.url,row.store?.trim().toLowerCase(),
    ...values.map(v=>String(v).trim().toLowerCase().replace(/\s+/g,' '))])
}

export function aliVariants(source,now=Date.now()) {
  const allowed=r=>aliExpressItem(r.url) && r.variant && Number.isFinite(r.price) && r.price>0 &&
    !['dead','invalid'].includes(source?.linkChecks?.[r.url]?.linkStatus)
  const observations=[...(source?.storefrontOffers||[]),...(source?.lastObservedOffers||[])]
    .filter(r=>allowed(r) && Number.isFinite(r.shipping) && r.shipping>=0 &&
      Date.parse(r.checkedAt)>now-86400000 && Date.parse(r.checkedAt)<=now)
  const items=observations.filter(r=>Date.parse(r.expiresAt)>now)
  const past=observations.filter(r=>Date.parse(r.expiresAt)<=now)
  const sources=[...(source?.skuChecks||[]),...(source?.optionRecords||[])]
    .filter(r=>allowed(r) && r.comparisonOnly && r.priceDate && r.referenceUrl)
  const rows=observations.map(r=>({item:r,active:items.includes(r),records:[]}))
  for(const r of sources) {
    const candidates=rows.filter(o=>optionKey(o.item)===optionKey(r) &&
      (!r.sku || r.sku===o.item.sku))
    if(candidates.length===1)candidates[0].records.push(r)
    else if(!r.sku || !observations.some(o=>o.url===r.url && o.variant===r.variant))
      rows.push({item:r,active:false,records:[r]})
  }
  for(const row of rows) {
    const {item,records,active}=row
    const dated=records.filter(r=>!r.newShopper && r.priceBasis!=='new-shopper' &&
      (r.sourceMethod==='ChartBuy' || r.priceBasis==='published') &&
      Date.parse(r.priceDate)<=now && now-Date.parse(r.priceDate)<2*86400000 &&
      // A date alone cannot establish which side of a same-day expiry an observation fell on.
      (!item.expiresAt || Date.parse(r.priceDate)>Date.parse(item.expiresAt)))
    const latest=dated.sort((a,b)=>b.priceDate.localeCompare(a.priceDate))[0]
    if(!active && latest && !dated.some(r=>r.priceDate===latest.priceDate && r.price!==latest.price))
      row.recheck=latest
    row.display=active?item:row.recheck
  }
  const rank=r=>r.active && r.item.checkout?0:r.active?1:r.recheck?2:r.item.expiresAt?3:4
  const amount=r=>r.active?r.item.checkout?.total??r.item.price+r.item.shipping:r.recheck?.price??Infinity
  rows.sort((a,b)=>rank(a)-rank(b) ||
    Number(!!a.item.newShopper)-Number(!!b.item.newShopper) ||
    amount(a)-amount(b))
  return {items,past,rows}
}
