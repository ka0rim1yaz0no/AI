export function aliExpressItem(value) {
  try {
    const url = new URL(value)
    return url.origin.match(/^https:\/\/(?:www\.|m\.)?aliexpress\.(?:com|us)$/)
      && !url.username && !url.password && /^\/(?:item|i)\/\d{8,22}\.html\/?$/.test(url.pathname)
      ? url.href : null
  } catch {
    return null
  }
}

// A marketplace listing may contain several options with different prices.
// Keep listing-level observations out of the delivered-price ranking.
export function listingChecks(source) {
  return (source?.listingPriceChecks||[]).filter(row=>row.comparisonOnly===true &&
    row.sourceMethod==='DipScout' && /^https:\/\/dipscout\.com\//.test(row.referenceUrl) &&
    aliExpressItem(row.url) && !['dead','invalid'].includes(source.linkChecks?.[row.url]?.linkStatus) &&
    Number.isFinite(row.price) && row.price>0 && Number.isFinite(Date.parse(row.observedAt)))
}

// Seller identity comes from the listing. Never substitute the brand or an
// indexed page title for the store that actually made the offer.
export function storeName(offer, platform) {
  const name = typeof offer?.seller === 'string' ? offer.seller.trim() : ''
  if (name && !/^(?:unknown|n\/a|not (?:listed|provided)|null|undefined|[-—]+)$/i.test(name)) return name
  if (platform === 'AliExpress' && /^[1-9]\d{0,20}$/.test(offer?.shopId)) return 'Store ID ' + offer.shopId
  if (platform !== 'Shopify') return ''
  try {
    const host = new URL(offer.url).hostname.replace(/^www\./,'')
    if (host.includes('.') && !/(^|\.)(shop\.app|shopify\.com)$|^myshopify\.com$/i.test(host)) return host
  } catch { /* No public storefront domain. */ }
  return ''
}

// Only server-vetted mainland merchants qualify. Historic retail results and
// indexed marketplace links remain in the separate competitor view.
export function storeOffers(result, now = Date.now()) {
  const sample=result?.chinaStores
  const stores=[]
  const validLink=value=>{
    try {
      const url=new URL(value)
      return url.protocol==='https:' && !url.username && !url.password
    } catch { return false }
  }
  for (const offer of sample?.listings || []) {
    const proof=offer.storeLocation
    const platform=offer.marketplace
    if (!offer.title || !offer.seller || !Number.isFinite(offer.price) || offer.price<=0 ||
        !validLink(offer.url) || !(Date.parse(offer.expiresAt)>now) ||
        proof?.country!=='CN' || proof.seller!==offer.seller || !proof.recordLocator ||
        !validLink(proof.recordUrl) || !Number.isFinite(Date.parse(proof.checkedAt)) ||
        (platform==='AliExpress' && !aliExpressItem(offer.url))) continue
    const hasTotal = sample.quantity===1 && sample.postalCode && offer.shippingPostalCode===sample.postalCode &&
      offer.shippingLocator && offer.taxEvidence?.recordLocator && validLink(offer.taxEvidence.recordUrl) &&
      [offer.salesTax,offer.shippingEstimate,offer.priceWithTax].every(n=>Number.isFinite(n)&&n>=0) &&
      Math.round(offer.price*100)+Math.round(offer.shippingEstimate*100)+Math.round(offer.salesTax*100)===Math.round(offer.priceWithTax*100)
    const evidence=offer.dutyEvidence
    const policyTime=Date.parse(evidence?.checkedAt)
    const policy=hasTotal && evidence?.recordLocator && validLink(evidence.recordUrl) &&
      new URL(evidence.recordUrl).origin===new URL(offer.url).origin &&
      policyTime<=now && now-policyTime<86400000
    const delivered=policy && offer.dutyTreatment==='included' && offer.deliveredEstimate===offer.priceWithTax
    const domestic=policy && offer.dutyTreatment==='domestic-conditional' && validLink(evidence.stockUrl) &&
      new URL(evidence.stockUrl).origin===new URL(offer.url).origin
    const duty=delivered?'included':domestic?'domestic':policy&&offer.dutyTreatment==='checkout'?'checkout':'unknown'
    stores.push({store:offer.seller,platform,offer,total:hasTotal ? offer.priceWithTax : null,duty})
  }
  return stores.sort((a,b)=>Number(b.duty==='included')-Number(a.duty==='included') ||
    (a.total??Infinity)-(b.total??Infinity))
}
