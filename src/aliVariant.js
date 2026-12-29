import {aliExpressItem} from './storeOffers.js'

// The server matches the product name. Recheck explicit selectors at the
// point of comparison because a single item page can sell several options.
const countWords='two three four five six seven eight nine ten eleven twelve'.split(' ')
const spelledCount=new RegExp('\\b(?:'+countWords.join('|')+')\\b(?=[ -]+(?:pieces?|packs?|pcs|counts?)\\b)','g')
const clean=value=>String(value??'').normalize('NFKC').toLowerCase().replace(/[‐‑‒–—−]/g,'-')
  .replace(spelledCount,word=>String(2+countWords.indexOf(word)))
const models=/\b(?:[a-z]{1,10}-?\d{2,10}[a-z0-9]*(?:-[a-z0-9]+)*|\d{3,7}-\d{2,5}|\d{2,7}[a-z]+\d[a-z0-9-]*)\b/g
const measurements=/\b\d+(?:\.\d+)?[ -]*(?:tips?|w(?:atts?)?|gb|tb|mah|ml|l|fl oz|oz|cm|mm|kg)\b/g
const colors=/\b(?:navy|red|yellow|orange|green|blue|purple|pink|black|white|gr[ea]y|brown|beige|teal|silver|gold)\b/g
const sizes=/\b(?:xxs|xs|xl|xxl|xxxl|[2-6]xl)\b/g
const plugPhrase=/\b(usa?|uk|eu|au|cn|no|without)[ -]*(?:type[ -]+)?plugs?\b|\bplug(?:[ -]+type)?\s*[:=-]?\s*(usa?|uk|eu|au|cn|none)\b/g
const plugRegion=s=>s==='usa'?'us':s==='without'||s==='none'?'no':s
const normalizePlugs=value=>value.replace(plugPhrase,(_,before,after)=>plugRegion(before||after)+' plug')
  .replace(/[/,]\s*(?=(?:us|uk|eu|au|cn|no) plug\b)/g,' ')

function plugChoices(value){
  const regions=new Set([...value.matchAll(plugPhrase)].map(m=>plugRegion(m[1]||m[2])))
  // A shared "EU/US plug" label names two choices even though only one
  // region is adjacent to the word "plug".
  if(regions.size){
    for(const m of value.matchAll(/\b(usa?|uk|eu|au|cn)\b(?:[ -]+plugs?)?\s*(?:[/,+|&-]|\bor\b|\band\b|\s)\s*(usa?|uk|eu|au|cn)\b/g)){
      regions.add(plugRegion(m[1]))
      regions.add(plugRegion(m[2]))
    }
  }
  return regions
}

function matchesPlug(query,selected,title){
  const requested=plugChoices(query), chosen=plugChoices(selected)
  if(requested.size>1||chosen.size>1)return false
  const negated=/\b(?:no|without|not|except)\s+(?:us|uk|eu|au|cn) plug\b/
  if([query,selected,title].some(value=>negated.test(normalizePlugs(value))))return false
  // A bare regional model option is not proof of its plug. Never read
  // destination text, clothing sizes or a model suffix as a plug selector.
  if(codes(selected).size&&selected.split(/[/,|+]/).some(part=>/^(?:eu|uk|cn|au)$/.test(part.trim())))return false
  const wanted=requested.size?[...requested][0]:'us'
  if(requested.size&&!chosen.size)return false
  if(chosen.size&&!chosen.has(wanted))return false
  const listed=plugChoices(title)
  return !listed.size||listed.has(wanted)&&(chosen.size===1||listed.size===1)
}
const packs=/\b(?:(\d+)\s*[- ]?\s*(?:pcs?|pieces?|counts?|ct|pk|packs?)|(?:pack|set|box|case|lot) of (\d+))\b/g
const packRange=/\b\d+\s*(?:[\/~×x–—-]|to|or)\s*\d+\s*[- ]?(?:pcs?|pieces?|counts?|ct|pk|packs?)\b/
const options=(value,pattern)=>new Set((value.match(pattern)||[]).map(v=>
  v.replace(/[ -]/g,'').replace('grey','gray').replace(/watts?$/,'w').replace(/tips$/,'tip')))
const counts=value=>new Set([...value.matchAll(packs)].map(m=>Number(m[1]||m[2])))
const countBasis=value=>/\b\d+\s*[- ]?\s*(?:pk|packs?)\b/.test(value)?'pack':
  /\b(?:kit|bundle)\b/.test(value)?'component':'piece'
const same=(a,b)=>a.size===b.size&&[...a].every(x=>b.has(x))
const modelKey=code=>code.replace(/^([a-z]+)-(?=\d)/,'$1')
const voltage=/\b(?:\d{1,4}\s*v?\s*-\s*)?\d{1,4}\s*v\b/g
const codes=value=>new Set((value.replace(voltage,' ').replace(measurements,' ').match(models)||[]).map(modelKey))

export function comparisonVariant(source,row){
  const query=clean(source?.variantQuery||source?.translatedQuery||source?.query)
  // A universal voltage annotation is additional information for a US
  // plug search. Explicit voltage requests always keep the full rating.
  return query.match(voltage)?row.variant:row.variant.replace(/\b100v?\s*[-–]\s*240v\s+(?=us[ -]*plug\b)/i,'')
}

// Different merchants can assign unrelated SKU numbers to the same option.
// Only compare their readable selections, keeping pack, size and suffix.
export function selectionKey(row){
  const label=clean(row.variant).trim()
  if(!label||/^sku \d+$/.test(label))return JSON.stringify([row.url,row.sku])
  let ordered=normalizePlugs(label)
  // A plug and model may appear in either property order. Do not reorder
  // other options or turn a list of possible plug types into a selection.
  const plugs=ordered.match(plugPhrase)
  if(plugs?.length===1)ordered=ordered.replace(plugPhrase,' ').replace(/^[ /,|]+|[ /,|]+$/g,'')+' '+plugs[0]
  const text=ordered.replace(models,modelKey)
    .replace(measurements,m=>m.replace(/[ -]/g,'')).replace(packs,' ')
    .replace(/\bgrey\b/g,'gray').replace(/\s+\/\s+|\s+/g,' ').trim()
  const packsKnown=counts(label)
  if(row.packQuantity!=null)packsKnown.add(Number(row.packQuantity))
  return JSON.stringify([text,packsKnown.size?(row.countBasis||countBasis(label)):null,...packsKnown])
}

export function matchesVariant(source,row){
  if(!row||row.matchScope==='family')return false
  const query=clean(source?.variantQuery||source?.translatedQuery||source?.query)
  const label=clean(row.variant).trim()
  const title=clean(row.title)
  const selected=/^sku \d+$/.test(label)?'':label
  if(!matchesPlug(query,selected,title))return false
  if(!query)return true
  if(query.match(voltage)&&!same(options(query,voltage),options(selected,voltage)))return false
  const wanted=codes(query)
  if(wanted.size){
    const chosen=codes(selected)
    const bundle=/\b[a-z]{1,10}-?\d{2,10}[a-z]?-[a-z0-9-]+\b/.test(query)
    // A family title cannot rescue a cheaper sibling or accessory SKU.
    if(!selected||!same(wanted,chosen.size?chosen:codes(title))||
      (bundle&&(!chosen.size||!same(options(query,measurements),options(selected,measurements))))||
      /\b(?:only|replacement|spare|compatible|barebones)\b/.test(selected))return false
  }
  for(const pattern of [colors,sizes,measurements]){
    const requested=options(query,pattern), chosen=options(selected,pattern)
    if(!requested.size)continue
    // Colors and clothing sizes may be fixed for the entire listing.
    const fixed=(pattern===colors||pattern===sizes)&&selected&&!chosen.size
    if(!same(requested,fixed?options(title,pattern):chosen))return false
  }
  const count=counts(query)
  if((count.size||wanted.size)&&packRange.test(selected))return false
  if(count.size){
    const selectedCounts=counts(selected)
    if(row.packQuantity!=null)selectedCounts.add(Number(row.packQuantity))
    if(count.size!==1||!same(count,selectedCounts)||countBasis(query)!==(row.countBasis||countBasis(selected)))return false
  }else if(wanted.size){
    // One requested device is not an unrequested multipack. A listing
    // title is only the fallback when the selection omits the pack count.
    const explicit=counts(selected)
    const known=explicit.size?explicit:counts(title)
    if(row.packQuantity!=null)known.add(Number(row.packQuantity))
    if(!explicit.size&&packRange.test(title)||known.size&&(known.size!==1||!known.has(1)))return false
  }
  return true
}

// Shared guards for seller evidence, live options and item-only offers.
// A published numeric SKU can still be joined to a live option by the
// checkout code, so test the variant after that join for published rows.
function regularOption(source,row){
  const scope=source?.chinaSourcing
  const url=aliExpressItem(row?.url)
  if(!url||row.conflict||row.dutyConflict||row.comparisonOnly||row.matchScope==='family'||row.available===false||
    row.inStock===false||row.stock===0||row.usedPrice||(row.condition&&row.condition!=='new')||
    row.newShopper||row.onePerShopper||row.promotion||row.couponCode||row.conditionalPrice||
    (row.priceBasis!=null&&!['regular','standard-sale'].includes(row.priceBasis))||
    (row.shippingCountry!=null&&row.shippingCountry!=='US')||
    (scope?.postalCode&&row.shippingPostalCode!=null&&row.shippingPostalCode!==scope.postalCode)||
    (scope?.quantity&&row.quantity!=null&&row.quantity!==scope.quantity))return false
  const link=new URL(url)
  if(link.hash||link.search&&(!row.sku||!['?sku_id='+row.sku,'?skuId='+row.sku].includes(link.search)))return false
  return true
}

const mainland=value=>/^(?:cn|china|mainland china|china mainland|china \(mainland\)|people's republic of china|中国|中国大陆|中国内地)$/i.test(String(value).trim())
export function candidateOption(source,row){
  return regularOption(source,row)&&['sellerCountry','shipsFrom','shipsFromCountry','originCountry','countryOfOrigin']
    .every(key=>row[key]==null||mainland(row[key]))
}

// A shop based elsewhere can dispatch from China. It is an item-price
// comparison only. Checkout and costing still require a mainland seller.
export function comparisonStore(source,row){
  return regularOption(source,row)&&row.sourceMethod==='Omkar'&&row.sellerCountry!=='CN'&&
    row.shipsFrom==='China'&&(row.shipsFromCountry==null||mainland(row.shipsFromCountry))&&
    row.newShopper===false&&['regular','standard-sale'].includes(row.priceBasis)&&matchesVariant(source,row)
}

export const eligibleOption=(source,row)=>candidateOption(source,row)&&matchesVariant(source,row)
