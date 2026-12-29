// US product-prices competitors are asking prices. Public discovery pages,
// supplier references, shipping and completed sales have different bases.
const empty = () => ({count:0,low:null,median:null,high:null,rows:[]})
const text = value => typeof value==='string' ? value.trim() : ''
const key = value => text(value).normalize('NFKC').toLowerCase().replace(/[^\p{L}\d]/gu,'')
const shared = /(?:^|\.)(?:aliexpress\.(?:us|com)|amazon\.com|ebay\.com|etsy\.com|walmart\.com|tiktok\.com|shop\.app|shopify\.com)$/i
const unknown = /^(?:unknown|unnamed|na|none|null|undefined|unverified|undisclosed|not(?:stated|available|provided|listed|verified|disclosed|shown)|seller|store|marketplace|ebay)(?:store|seller)?$/i
const blocked = /^(?:blocked|invalid|dead|unverified|unavailable|expired|removed|error|soldout|outofstock|conflict|restricted)$/
const promotion = /\b(?:coupon|promo(?:tion(?:al)?)?|welcome[- ](?:deal|offer|discount)|first[- ](?:order|purchase)|members?[- ]only|new[- ](?:user|shopper|customer)s?|subscribe (?:and|&) save|conditional|affiliate export)\b/i
const kit = /\b(?:kits?|bundles?|sets?)\b/i
const optionFields=['color','capacity','size','style','material','fit','region','mount','edition',
  'modelYear','sizeSystem','sizeAudience','width','bundleKey']
const option=value=>String(value??'').normalize('NFKC').trim().toLowerCase().replace(/[‐‑‒–—−]/g,'-').replace(/\s+/g,' ')
const named=row=>Boolean(key(row.seller) && !unknown.test(key(row.seller)))

function direct(value) {
  try {
    const url=new URL(value)
    if (url.protocol!=='https:' || url.username || url.password || url.port ||
        !url.hostname.includes('.') || /(?:\.\d+|\.local|\.internal|\.localhost)$/.test(url.hostname) ||
        /^\/(?:$|search(?:\/|$)|checkout(?:\/|$)|cart(?:\/|$))/i.test(url.pathname)) return null
    // A different tracking tag or color is not another seller.
    const host=url.hostname.replace(/^www\./,'')
    const ebay=host==='ebay.com' && url.pathname.match(/^\/itm\/(?:[^/]+\/)?(\d{9,15})\/?$/i)
    const product=host+(ebay?'/itm/'+ebay[1]:url.pathname.replace(/\/+$/,''))
    const options=[...url.searchParams].filter(([k])=>!/^(?:utm_|ref$|tag$|gclid$|fbclid$)/i.test(k)
      && !(ebay && /^(?:_trk|_skw|itmmeta|itmprp|hash|mkevt|mkcid|campid|customid|toolid)/i.test(k)))
    return {host,product,variant:product+'?'+new URLSearchParams(options.sort())}
  } catch { return null }
}

function identities(row,link,market) {
  const keys=[]
  const seller=key(row.seller || row.storeLocation?.seller || row.storeName || row.supplier || row.store)
  if (seller && !unknown.test(seller)) keys.push('seller:'+seller.replace(/(?:officialstore|officialshop)$/,''))
  if (row.shopId && market) keys.push('shop:'+key(market)+':'+row.shopId)
  if (link) {
    keys.push('item:'+link.product)
    if (!shared.test(link.host)) keys.push('domain:'+link.host)
  }
  return keys
}

function models(title) {
  // Preserve the entire printed bundle identifier, e.g. AX-35A-B and
  // AX-35A-C share a family but may have very different prices.
  return (option(title).match(/\b(?:[a-z]{1,10}-?\d{2,10}[a-z\d]*(?:-[a-z\d]+)*|\d{3,7}-\d{2,5}|\d{2,7}[a-z]+\d[a-z\d-]*)\b/g)||[])
    .filter(m=>!/^(?:usb|hdmi|wifi|ip|rgb|smd|pack|set|pcs|ct)-?\d/.test(m))
    .map(key)
}

const plugPattern=/\b(us|usa|eu|uk|au|cn)(?:[- ]+(?:type[- ]+)?)plug\b|\bplug(?: type)?\s*[:=-]?\s*(us|usa|eu|uk|au|cn)\b/g
function samePlug(base,label){
  const plugs=value=>[...option(value).matchAll(plugPattern)].map(m=>(m[1]||m[2]).replace(/^usa$/,'us'))
  const wanted=plugs(base)
  if(!wanted.length)return true
  const actual=plugs(label)
  return !/\b(?:us|usa|eu|uk|au|cn)\s*\/\s*(?:us|usa|eu|uk|au|cn)\b/i.test(label)
    && wanted.every(p=>actual.includes(p)) && actual.every(p=>wanted.includes(p))
}
const parts=/\b(?:replacement|spare|compatible with|empty (?:box|case)|(?:parts?|tips?|case|box|toolbox|bag|cables?|adapters?) only)\b/i
const accessories=/\b(?:cases?|covers?|toolbox(?:es)?|tips?|adapters?|cables?|stands?|keycaps?|holders?|accessor(?:y|ies))\b/i
const pack=/\b(?:([1-9]\d{0,4})\s*[- ]?\s*(pcs?|pieces?|counts?|ct|pk|packs?)|(?:pack|set|box|case|lot) of ([1-9]\d{0,4}))\b/g
const descriptive=/\b(?:red|orange|green|blue|purple|pink|black|white|gr[ea]y|brown|beige|teal|ceramic|plastic|glass|stainless steel|cotton|polyester|nylon|wired|wireless|manual|electric)\b/g
const measurement=/\b(\d+(?:\.\d+)?)\s*(ml|l|oz|kg|g|mm|cm|inches|gb|tb|mah|w|v)\b/g
const terms=label=>label.replace(pack,' ').replace(plugPattern,' ').replace(measurement,' ')
  .replace(/\bmake[- ]up\b/g,'makeup').match(/[a-z]{3,}/g)
  ?.filter(t=>!/^(?:the|for|with|plug|and|pack|piece|kit|bundle|set)$/.test(t))
  .map(t=>t.replace(/(?<!s)s$/,''))||[]

function counts(title,nouns) {
  const label=option(title).replace(/\b\d+(?:[.,]\d+)+\b/g,' ')
  const values=new Set([...label.matchAll(pack)].map(m=>Number(m[1]||m[3])))
  for(const [,number,word] of label.matchAll(/\b([1-9]\d{0,4}) ([a-z]{3,}s)\b/g)){
    if(nouns.has(word))values.add(Number(number))
  }
  return values
}

// Query constraints still apply when there is no supplier cost (for
// example, the only supplier offered a first-order promotion). A broad
// product query can legitimately include different pack sizes.
function requested(query,row) {
  if(!query)return true
  const primary=option(row.title).split(/\s+(?:with|includes?|including|\+)\s+/)[0]
  const label=option([row.title,row.variant,row.mpn,row.brand].join(' '))
  // Compare the named product, not a separate accessory that mentions the
  // product after "for" or "compatible with". Extra bundled accessories
  // after "with" are not the primary product.
  if(!parts.test(query) && parts.test(primary))return false
  if(!accessories.test(query) && accessories.test(primary))return false
  if(kit.test(query) && !kit.test(label))return false
  if(!models(query).length){
    const subject=terms(query.split(/\bfor\b/)[0].replace(descriptive,' ')).at(-1)
    if(subject && !terms(label).includes(subject))return false
  }
  const details=option([label,row.color,row.material,row.capacity].join(' ')).replace(/grey/g,'gray')
  const attributes=new Set(details.match(descriptive))
  if((query.replace(/grey/g,'gray').match(descriptive)||[]).some(word=>!attributes.has(word)))return false
  if(!samePlug(query,label))return false
  const nouns=new Set(query.match(/\b[a-z]{3,}s\b/g)?.filter(n=>!/^(?:kits|sets|packs|pieces|counts|pcs)$/.test(n)))
  const expected=counts(query,nouns)
  if(expected.size){
    const listed=counts(row.title,nouns)
    if(row.packQuantity!=null)listed.add(row.packQuantity)
    if(expected.size!==1 || listed.size!==1 || !listed.has([...expected][0]) ||
       /\b\d+\s*(?:[x×/~–—-]|or|to)\s*\d+[- ]?(?:packs?|pcs?|counts?|pieces?|ct|pk)\b/i.test(row.title))return false
  }
  const sizes=measurements(details)
  for(const [unit,n] of measurements(query))if(n!=null && sizes.get(unit)!==n)return false
  return variantMatches(query,label,row.selectedOption)
}

function variantMatches(base,label,selectedOption) {
  // Keep the printed generation and edition, e.g. "Phone 15 Pro"
  // must not return the less expensive base model or a different year.
  const edition=/\b([a-z]{3,}) (\d{1,4})\b(?!\s*(?:ml|l|oz|kg|g|mm|cm|inches|gb|tb|mah|w|v)\b)((?:[ -]+(?:pro|max|plus|ultra|mini|lite)\b){0,2})/g
  for(const [,name,version,suffix] of option(base).replace(pack,' ').matchAll(edition)){
    const listed=[...label.matchAll(edition)].filter(m=>m[1]===name)
    if(listed.some(m=>m[2]!==version || key(m[3])!==key(suffix)))return false
  }
  const expected=models(base)
  if(!expected.length)return true
  const actual=models(label)
  const family=m=>m.match(/^[a-z]+\d+/)?.[0]||m
  // A parent title can name the family while an ID-bound Shopify option
  // identifies the model. Never waive an actual sibling suffix or a list.
  const selected=models(selectedOption)
  const hasSelection=expected.length===1 && selected.length===1 && selected[0]===expected[0] &&
    label.includes(option(selectedOption)) && !/[/|]/.test(selectedOption)
  const parent=hasSelection?family(expected[0]):null
  return expected.every(code=>actual.includes(code)) &&
    !actual.some(code=>code!==parent && !expected.includes(code) && expected.some(m=>family(m)===family(code))) &&
    !/\b[a-z]+-?\d{2,}[\da-z-]*\s*\/\s*[a-z]\b/i.test(label)
}

// Compare only explicit, like-unit specifications. A second dimension in
// the same title makes that unit ambiguous, so leave it out of this test.
function measurements(title) {
  const values=new Map()
  for (const [,n,unit] of text(title).toLowerCase().matchAll(measurement)) {
    if (!values.has(unit)) values.set(unit,Number(n))
    else if (values.get(unit)!==Number(n)) values.set(unit,null)
  }
  return values
}

function comparable(base,row) {
  if (base.packQuantity!=null && (base.packQuantity!==row.packQuantity ||
      (base.countBasis && base.countBasis!==row.countBasis))) return false
  if (base.title && base.packQuantity==null && row.packQuantity>1) return false
  if (optionFields.some(k=>option(base[k]) && option(row[k]) && option(base[k])!==option(row[k]))) return false
  if (!base.title) return true
  if (kit.test(base.title)!==kit.test(row.title)) return false
  const sizes=measurements(row.title)
  for (const [unit,n] of measurements(base.title)) {
    if (n!=null && sizes.get(unit)!=null && n!==sizes.get(unit)) return false
  }
  const label=option(row.title)+' '+option(row.variant)
  if(!samePlug(base.title+' '+option(base.variant),label))return false
  return variantMatches(base.title,label,row.selectedOption) && (parts.test(base.title)||!parts.test(row.title))
}

// A comparison across competing products can be informative without
// establishing a resale price for the actual item in the shopping plan.
function exact(base,row) {
  if (!base.title || !named(row) ||
      optionFields.some(k=>option(base[k])!==option(row[k])) ||
      ['brand','mpn','gtin'].some(k=>option(base[k]) && option(row[k]) && option(base[k])!==option(row[k])) ||
      (base.packQuantity??null)!==(row.packQuantity??null) || (base.countBasis??null)!==(row.countBasis??null) ||
      (base.condition && key(base.condition)!=='new')) return false
  const sameBarcode=option(base.gtin) && option(base.gtin)===option(row.gtin)
  if (sameBarcode) return true
  return Number.isInteger(base.packQuantity) && base.packQuantity>0 && base.countBasis!=='component' &&
    !base.gtin && !row.gtin && option(base.title)===option(row.title)
}

export function uncertainRetailCondition(row){
  const description=[row.title,row.variant,row.selectedOption].filter(Boolean).join(' · ')
  const bulk=key(row.seller)==='simplecellbulk'||/^https:\/\/(?:www\.)?simplecellbulk\.com\//i.test(row.url||row.recordUrl)
  return /\b(?:defective|non[ -]?functional|not[ -]working|for (?:parts|repair) only|parts only|grade[ -]?[abc]|refurbished|pre[ -]?owned|renewed|open[ -]?box)\b/i.test(description) ||
    bulk && !/(?:^|[·|,/])\s*(?:brand[ -])?new\s*(?:$|[·|,/])/i.test(description)
}

function liveCart(row,now){
  const checked=Date.parse(row.checkedAt),expires=Date.parse(row.expiresAt)
  return row.evidenceMode==='live-merchant-cart-quote' && row.priceRole==='merchant-retail-ask' &&
    row.comparisonOnly===false && row.displayOnly===true && row.useForCost===false &&
    row.evidenceScope==='destination-retail' && row.condition==='new' && row.availabilityStatus==='reported-available' &&
    !row.couponConditions && !row.appliedDiscount && checked<=now && now<expires && expires-checked<=900000
}

function eligible(record,now,reference=false) {
  return !record.conflict && !record.disputed && !record.priceConflict && !record.blocked && !record.invalid && record.available!==false &&
    !uncertainRetailCondition(record) && (reference || (!record.comparisonOnly && (!record.displayOnly || liveCart(record,now)) &&
      (!record.sellerCurrency || record.sellerCurrency==='USD') &&
      (record.sellerAmount==null || record.price==null || record.sellerAmount===record.price) &&
      (!record.retailLinkStatus || record.retailLinkStatus==='responded'))) && record.matchScope!=='family' &&
    record.sellerVerified!==false && !record.conditionalPrice && !record.newShopper &&
    !record.onePerShopper && !record.promotion && !record.promotional && !record.conditional && !record.couponRequired &&
    !record.couponCode && !record.memberOnly && record.inStock!==false && record.stock!==0 &&
    !promotion.test(record.priceBasis) && (!record.expiresAt || Date.parse(record.expiresAt)>now) &&
    (!record.market || record.market==='US') && (!record.currency || record.currency==='USD') &&
    ![reference ? null : record.retailLinkStatus,record.linkStatus,record.status,record.sellerStatus].some(v=>blocked.test(key(v)))
}

const priceOrder=(a,b)=>a.price-b.price || Number(a.comparisonOnly===true)-Number(b.comparisonOnly===true) ||
  Number(b.named)-Number(a.named) || a.url.localeCompare(b.url)
const checkedSeller=row=>!row.comparisonOnly && row.retailLinkStatus==='responded' &&
  row.sellerCurrency==='USD' && row.sellerAmount===row.price

// The headline answers "what is the lowest amount shown?" independently of
// the much narrower seller sample used for margins and shipping calculations.
// Retain a separate minimum for each evidence type. A low ad must not conceal
// a confirmed regular seller price or become the input for a buying decision.
export function retailPriceDisplay(result,now=Date.now(),report){
  const valid=result && eligible(result,now) && Array.isArray(result.competitors)
  const rows=valid ? retailBoard(result,now).map(row=>({...row,basis:checkedSeller(row)?'seller':'listing'})) : []
  if(valid)for(const source of result.competitors){
    if(!source?.name || source.feed==='export' || !eligible(source,now))continue
    const listed=source.status==='results' ? source.listings||[] : []
    for(const row of [...listed,...(source.catalogReferences||[])]){
      const link=direct(row.url)
      const ad=row.sourceMethod==='OneFindMe' && source.name==='eBay'
      const checkedAt=row.checkedAt || source.checkedAt
      const age=now-Date.parse(checkedAt)
      // An exact server-bound SKU may be absent from the public product title.
      // Its seller result is displayable even when the text-only sample omits it.
      const seller=source.name==='Shopify' && checkedSeller(row)
      if(!link || !(seller || row.comparisonOnly && (ad || source.name==='Shopify')) || !text(row.title) ||
        !eligible(row,now,!seller) || !eligible(source.linkChecks?.[row.url]||{},now) ||
        (row.retailLinkStatus && !['responded','blocked','unconfirmed','currency-mismatch'].includes(row.retailLinkStatus)) ||
        (row.condition && key(row.condition)!=='new') || promotion.test(row.title) ||
        !(age>=-60000 && age<(ad?15:10)*60000) || !validAmount(row.price))continue
      const deal=row.priceBasis==='deal-reference'
      rows.push({...row,checkedAt,marketplace:source.name,basis:seller?'seller':ad?'ad':deal?'deal':'catalog',named:named(row)})
    }
  }
  const evidence=report?.productEvidence || report?.investmentContext?.dossier
  if(valid && report?.direction==='CN_US' && !report.productQueryScope && !report.priceSearch?.supplierOnly &&
    option(report.priceSearch?.query || evidence?.subject)===option(result.query)){
    const carts=[...evidence?.observations||[],...evidence?.facts||[]].filter(row=>liveCart(row,now))
    rows.push(...savedPriceDisplay(carts,now).sorted)
  }
  return displayRows(rows)
}

// The background report and live marketplace lookup finish independently.
// Only update the generated catalog paragraph for the same product. Keep
// the saved evidence and all cost, sales and delivery conclusions intact.
export function marketAnswer(report,result,display){
  const answer=report?.answer
  const low=display?.minima?.[0]
  if(!answer || !low || !result?.query || report.direction!=='CN_US' || report.productQueryScope ||
    report.priceSearch?.supplierOnly || option(report.priceSearch?.query)!==option(result.query))return answer
  const evidence=report.productEvidence || report.investmentContext?.dossier
  const note=evidence?.catalogSummary || evidence?.summary?.find(s=>
    /^(?:The (?:\d+ matching|lowest) Shop catalog (?:listings|price)|Shop 目录中)/.test(s))
  const replace=note && answer.includes(note)
  if(!replace && (!evidence || !Array.isArray(evidence.facts) || option(report.productOverview?.name)!==option(result.query) ||
    evidence.observations?.some(r=>r.priceRole==='merchant-retail-ask' && r.currency==='USD' && r.country==='US')))return answer
  const zh=note?.startsWith('Shop 目录') || /^\p{Script=Han}/u.test(answer)
  const amount=row=>'USD '+row.price.toFixed(2)
  const source=row=>row.seller || row.marketplace
  const checked=display.minima.find(r=>r.basis==='seller')
  const lines=[zh ? '本次搜索的最低商品标价为 '+amount(low)+'，来自 '+source(low)+'，未含运费和税费。'
    : 'The lowest advertised item price in this search is '+amount(low)+' from '+source(low)+', before shipping and tax.']
  if(low.comparisonOnly){
    lines.push(zh ? '卖家尚未确认该价格和库存。' : 'The seller has not confirmed this price or availability.')
  }
  if(checked && checked!==low){
    lines.push(zh ? '卖家确认的最低标价为 '+amount(checked)+'，来自 '+source(checked)+'。'
      : 'The lowest seller-checked price is '+amount(checked)+' from '+source(checked)+'.')
  }
  const paragraph=lines.join(zh?'':' ')
  return replace ? answer.replace(note,()=>paragraph) : paragraph+'\n\n'+answer
}

function validAmount(price){
  return Number.isFinite(price) && price>0 && price<=1e9 && Math.round(price*100)/100===price
}

function offerKey(url){
  const link=direct(url)
  if(!link)return null
  const u=new URL(url)
  u.pathname=u.pathname.replace(/^\/en-us\/products\//i,'/products/')
  for(const param of [...u.searchParams.keys()])if(/^(?:utm_|_gsid$)/i.test(param))u.searchParams.delete(param)
  return direct(u.href)?.variant
}

export function currentRetailEvidence(rows,display){
  const sellers=new Set(display?.sorted.filter(r=>r.basis==='seller').flatMap(r=>[offerKey(r.url),offerKey(r.catalogUrl)]))
  for(const row of rows){
    if(row.priceRole==='merchant-retail-ask' && row.status==='sourced' && !row.comparisonOnly && !row.priceConflict)
      sellers.add(offerKey(row.recordUrl))
  }
  sellers.delete(null)
  if(!sellers.size)return rows
  return rows.filter(row=>row.priceRole!=='shop-catalog-price-reference'||!sellers.has(offerKey(row.recordUrl)))
}

function displayRows(rows){
  const offers=new Map()
  const matched=new Set(rows.filter(r=>r.basis==='seller').flatMap(r=>[offerKey(r.url),offerKey(r.catalogUrl)]))
  for(const row of rows){
    const id=offerKey(row.url)
    if(row.basis==='catalog' && matched.has(id))continue
    const prior=offers.get(id)
    if(!offers.has(id))offers.set(id,row)
    else if(prior && prior.price!==row.price)offers.set(id,null)
  }
  const sorted=[...offers.values()].filter(Boolean).sort(priceOrder)
  const minima=sorted.filter((row,i)=>sorted.findIndex(other=>other.basis===row.basis)===i)
  return {sorted,minima}
}

// Only use the selected report's explicit one-package retail evidence when
// the live lookup isn't available. Retain the check date in the saved view.
export function savedPriceDisplay(rows,now=Date.now()){
  const candidates=[]
  for(const row of rows){
    const catalog=row.priceRole==='shop-catalog-price-reference'
    const price=Number(row.amount)
    if(!(catalog || row.priceRole==='merchant-retail-ask') || row.currency!=='USD' || row.country!=='US' ||
        row.status!=='sourced' || Number(row.quantity)!==1 || row.crossBorderOffer || row.alternativeBundle ||
        !row.recordLocator || !row.variant || !direct(row.recordUrl) || !validAmount(price) ||
        !(Date.parse(row.checkedAt)<=now+60000) || !eligible(row,now,catalog) ||
        (catalog && (!row.displayOnly || row.useForCost || row.actionablePrice)) ||
        (!catalog && !['reported-orderable','reported-available'].includes(row.availabilityStatus)) ||
        ['unverified','conflicting','expired','future'].includes(row.quality?.status))continue
    candidates.push({...row,url:row.recordUrl,title:row.variant,price,comparisonOnly:catalog,
      seller:row.seller || row.sourceName,marketplace:catalog?'Shop catalog':'Seller',basis:catalog?'catalog':'seller'})
  }
  return displayRows(candidates)
}

// Apply the same source, price, recency and seller checks to the comparison
// panel and the seller sample. Retain alternate SKUs for context only.
export function retailGroups(result,choice,now=Date.now()) {
  if (!result || !eligible(result,now) || !Array.isArray(result.competitors)) return []
  const query=option(result.translatedQuery || result.query)
  const base=choice?.row||{}
  const seen=new Set(identities(base,direct(base.url),base.marketplace || result.supplier?.name))
  const candidates=[]
  const prices=new Map()
  for (const source of result.competitors) {
    const marketplace=text(source?.name)
    if (!marketplace || source.status!=='results' || source.feed==='export' ||
        !eligible(source,now) || !Array.isArray(source.listings)) continue
    const ttl=(key(marketplace)==='shopify'?10:60)*60000
    for (const row of source.listings) {
      const seller=text(row?.seller)
      const link=direct(row?.url)
      if (!link || !text(row.title) || !requested(query,row) ||
          !eligible(row,now) || !eligible(source.linkChecks?.[row.url]||{},now) ||
          promotion.test(row.title) || (row.condition && key(row.condition)!=='new') ||
          !validAmount(row.price)) continue
      const checkedAt=row.checkedAt || source.checkedAt
      const age=now-Date.parse(checkedAt)
      if (!(age>=-60000 && age<(row.sourceMethod==='OneFindMe'?900000:ttl))) continue
      const variant=link.variant
      if (!prices.has(variant)) prices.set(variant,row.price)
      else if (prices.get(variant)!==row.price) prices.set(variant,null)
      candidates.push({row:{...row,seller,marketplace,checkedAt},ids:identities(row,link,marketplace),variant})
    }
  }
  // Merge connected aliases first so a second store name cannot reintroduce
  // a merchant (including the selected supplier) via another marketplace.
  const groups=[]
  for (const {row,ids,variant} of candidates) {
    if (prices.get(variant)==null) continue
    const group={ids:new Set(ids),rows:[row]}
    for (let i=groups.length-1;i>=0;i--) {
      const other=groups[i]
      if (!ids.some(id=>other.ids.has(id))) continue
      other.ids.forEach(id=>group.ids.add(id))
      group.rows.push(...other.rows)
      groups.splice(i,1)
    }
    groups.push(group)
  }
  const match=result.retailMatches?.[base.url]
  return groups.filter(group=>![...group.ids].some(id=>seen.has(id)))
    .map(group=>group.rows.sort((a,b)=>a.price-b.price).map(row=>{
      const similar=comparable(base,row)
      return {row,named:named(row),comparable:similar,matched:similar && row.url===match && exact(base,row)}
    }))
}

export function retailSample(result,choice,now=Date.now()) {
  const rows=retailGroups(result,choice,now)
    .map(group=>group.find(entry=>entry.named && entry.comparable)?.row)
    .filter(Boolean).sort((a,b)=>a.price-b.price)
  const count=rows.length
  if (!count) return empty()
  const lower=rows[Math.floor((count-1)/2)].price
  const upper=rows[Math.floor(count/2)].price
  const median=Math.round((Math.round(lower*100)+Math.round(upper*100))/2)/100
  return {count,low:rows[0].price,median,high:rows[count-1].price,rows}
}

// Individual asking prices, including listings where the marketplace
// withholds the merchant. Only retailSample counts named independent sellers.
export function retailBoard(result,now=Date.now()) {
  const entries=retailGroups(result,null,now).flat().filter(e=>e.comparable)
    .sort((a,b)=>a.row.price-b.row.price || Number(b.named)-Number(a.named) || a.row.url.localeCompare(b.row.url))
  const seen=new Set()
  return entries.flatMap(({row,named})=>{
    const {variant}=direct(row.url)
    if(seen.has(variant))return []
    seen.add(variant)
    return [{...row,named}]
  })
}
