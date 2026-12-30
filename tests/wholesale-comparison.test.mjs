import assert from 'node:assert/strict'
import test from 'node:test'
import {aliPriceHighlights,routeAgreement} from '../src/aliPriceHighlights.js'
import {checkoutTargets} from '../src/checkoutTargets.js'
import {rememberCheckout,forgetCheckout} from '../src/checkoutMemory.js'
import {alternativeServices,verifiedCheckout,wholesaleComparison,wholesaleEstimates,wholesaleGroups} from '../src/wholesaleComparison.js'

const now=Date.parse('2026-12-10T12:00:00Z')
const stamp=minutes=>new Date(now+minutes*60000).toISOString()
const scope={postalCode:'97201',quantity:1,offers:[]}
const timing={checkedAt:stamp(-1),expiresAt:stamp(59)}
const product={...timing,title:'Example XY-22A-B Tool',variant:'XY-22A-B / US plug',currency:'USD'}
const live={...product,sku:'1200000111122221',url:'https://www.aliexpress.us/item/3256801234567891.html',
  price:20,sourceMethod:'Omkar',store:'Store 1',sellerCountry:'CN',shipsFrom:'China',newShopper:false,
  priceBasis:'standard-sale',comparisonOnly:false}
const proof={recordUrl:'https://example.org/offer',recordLocator:'Seller and charges',checkedAt:stamp(-1)}
const quote={...live,priceBasis:'regular',seller:live.store,role:'store',
  storeLocation:{...proof,seller:live.store,country:'CN'},dispatchEvidence:proof,shipsFromCountry:'CN',
  shippingEstimate:2,shippingPostalCode:'97201',shippingLocator:'Checkout',quantity:1,
  duty:0,salesTax:0,dutyEvidence:proof,taxEvidence:proof,total:22}
const supplier={chinaSourcing:{...scope,offers:[quote]}}
const prices=aliPriceHighlights(supplier,now)

test('other US program routes keep the exact plug and remain outside paid totals',()=>{
  const result={query:'Example XY-22A-B US plug',supplier:{chinaSourcing:scope}}
  const base={...live,seller:live.store}
  const r={...base,variant:'XY-22A-B / 100V-240V US plug',tier:2,seller:'Other',price:28,
    url:'https://www.aliexpress.us/item/3256801234567892.html?sku_id=1200000111122221',
    shippingMethod:'Service',postalCode:'97201',quantity:1}
  const routePolicy={code:'OTHER_US',listed:true,recordUrl:routeAgreement,checkedAt:stamp(-10)}
  const check={...timing,sourceUrl:r.url,postalCode:r.postalCode,service:r.shippingMethod,shipping:0,
    variant:r.variant,seller:r.seller,sku:r.sku,price:r.price,routePolicy,status:'unknown'}
  const view=(change={},delta={})=>({storeOptions:[base],deliveryOptions:[{...r,...change,dutyReview:{...check,...delta}}]})
  assert.equal(alternativeServices(result,view(),now)[0].seller,'Other')
  assert.equal(wholesaleComparison(result,view(),now).dutyPaid,null)
  for(const change of [{variant:'XY-22A-B / EU plug'},{variant:'XY-22A-C / US plug'},
    {variant:'XY-22A-B / US plug / 2 pack'},{seller:base.seller},{newShopper:true},{tier:0}]){
    assert.deepEqual(alternativeServices(result,view(change,change),now),[])
  }
  for(const delta of [{postalCode:'97202'},{status:'conflict'},{sku:'other'},{shipping:null},
    {routePolicy:{...routePolicy,listed:false}},{routePolicy:{...routePolicy,checkedAt:stamp(-181)}}]){
    assert.deepEqual(alternativeServices(result,view({},delta),now),[])
  }
})
const offer={...product,postalCode:'97201',quantity:1,available:true,shipsFrom:'CN',listingId:'1601391640897',
  url:'https://www.alibaba.com/product-detail/Model-XY-22A-B_1601391640897.html',seller:'Factory',
  unit:'piece',packQuantity:1,moq:1,unitPrice:14,goodsTotal:14,shipping:4,tax:0,dutyIncluded:true,
  total:18,scope:'delivered'}
const result={supplier,alibaba:{...scope,offers:[offer]}}
const receipt={...offer,sku:'647512',shippingPostalCode:'97201',checkoutVerified:true,duty:0,expiresAt:stamp(14),
  deliveryEvidence:[{url:offer.url,locator:'Alibaba.com checkout · SKU 647512 · Parcel',checkedAt:stamp(-1)}]}
test('lowest duty-paid order survives a lower separate-duty invoice or a cheaper indication',()=>{
  const separate={...offer,shipping:1,dutyIncluded:false,duty:1,total:16}
  const paid={...prices.delivery,dutyIncluded:true}
  const data={...result,query:'Example XY-22A-B US plug',alibaba:{...scope,offers:[separate,receipt]}}
  const match=wholesaleComparison(data,{delivery:paid},now)
  assert.equal(match.lowest.alibaba.total,16)
  assert.equal(match.dutyPaid.market,'Alibaba.com')
  assert.equal(match.dutyPaid.offer.total,18)
  const preferred=wholesaleComparison({...data,alibaba:{...scope,offers:[{...receipt,shipping:8,total:22}]}},
    {delivery:paid},now)
  assert.equal(preferred.dutyPaid.market,'AliExpress')
  assert.equal(preferred.dutyPaid.offer.seller,live.store)
  const bare={...offer,tariffFlag:true}
  for(const row of [bare,separate,{...receipt,taxConflict:true},{...receipt,shippingConflict:true},
      {...receipt,quantity:2},{...receipt,shippingPostalCode:'97202'},{...receipt,scope:'reference'},
      {...receipt,variant:'XY-22A-C / US plug'},{...receipt,duty:1,total:19},
      {...receipt,deliveryEvidence:[{...receipt.deliveryEvidence[0],checkedAt:stamp(-17)}]},
      {...receipt,deliveryEvidence:[{...receipt.deliveryEvidence[0],url:offer.url.replace('0897','0898')}]}]){
    const view=wholesaleComparison({...data,alibaba:{...scope,offers:[row]}},{delivery:paid},now)
    assert.equal(view.dutyPaid.market,'AliExpress')
  }
})

test('duty-paid results retain the requested model, SKU and ZIP beyond the discovery query',()=>{
  const data={query:'Example XY-22A-B US plug',supplier:{...supplier,variantQuery:'Example US plug'}}
  const run=diff=>wholesaleComparison(data,{delivery:{...prices.delivery,dutyIncluded:true,...diff}},now)
  assert.equal(run({}).dutyPaid.offer.total,22)
  for(const change of [{variant:'XY-22A-C / US plug'},{url:live.url+'?sku_id=1200000999999999'},
    {url:live.url+'?skuId='+live.sku+'&sku_id='+live.sku},{dutyIncluded:false,duty:0},
    {shippingPostalCode:'10001'},{shippingConflict:true},{dutyEvidence:{...proof,checkedAt:stamp(-65)}},
    {dutyConflict:true},{kind:'estimate'}]){
    assert.equal(run(change).dutyPaid,null,JSON.stringify(change))
  }
  const published={...receipt,checkoutVerified:false,
    deliveryEvidence:['Shipping','Import','Sales tax'].map(locator=>({url:offer.url,locator,checkedAt:stamp(-5)}))}
  assert.equal(wholesaleComparison({...data,alibaba:{...scope,offers:[published]}},null,now).dutyPaid.offer.total,18)
})

test('rank the requested order before bulk and isolate wrong, expired and unavailable variants',()=>{
  const item={...offer,scope:'tier'}
  const cheaper={...item,unitPrice:11,goodsTotal:11}
  const bulk={...item,quantity:500,moq:500,unitPrice:1,goodsTotal:500}
  const unavailable={...item,available:false}
  const wrong={...item,variant:'XY-22A-C / US plug'}
  const expired={...item,expiresAt:stamp(-1)}
  const offers=[bulk,wrong,item,expired,unavailable,cheaper,offer]
  const data={...result,query:'Example XY-22A-B US plug',alibaba:{...scope,offers}}
  assert.deepEqual(wholesaleGroups(data,now),{order:[offer,cheaper,item],bulk:[bulk],
    reference:[wrong,expired],unavailable:[unavailable]})
})
test('a matching multi-piece set is one purchase and a different pack does not qualify',()=>{
  const set={...offer,scope:'tier',title:'Travel packing cubes',variant:'7 pieces',unit:'set',packQuantity:7}
  const other={...set,variant:'6 pieces',packQuantity:6}
  const data={query:'7 piece packing cubes',alibaba:{...scope,offers:[other,set]}}
  assert.deepEqual(wholesaleGroups(data,now).order,[set])
  const spelled={...set,variant:'Seven-piece black'}
  const conflict={...set,variant:'Six-piece black'}
  const restored={...data,alibaba:{...scope,offers:[conflict,spelled]}}
  assert.deepEqual(wholesaleGroups(restored,now).order,[spelled])
  assert.deepEqual(wholesaleGroups({...restored,query:'six-piece packing cubes'},now).order,[])
})
test('volume pricing can use fractions of a cent while the order subtotal must reconcile',()=>{
  const item={...offer,scope:'tier',moq:100,quantity:100,unitPrice:.045,goodsTotal:4.50}
  const data={alibaba:{...scope,offers:[item,{...item,goodsTotal:4}]}}
  assert.deepEqual(wholesaleGroups(data,now).bulk,[item])
})
test('matches an eligible AliExpress checkout even when the default has a different variant',()=>{
  const second={...prices.delivery}
  const row={...second,mainland:true,delivery:second,tier:0,value:second.total}
  const input={delivery:{...second,variant:'XY-22A-C / US plug'},deliveryOptions:[row]}
  assert.equal(wholesaleComparison(result,input,now).winner,'Alibaba.com')
  for(const change of [{seller:'Other'},{mainland:false},{quantity:2},{value:1},{postalCode:'10001'}]){
    assert.equal(wholesaleComparison(result,{...input,deliveryOptions:[{...row,...change}]},now).winner,null)
  }
})
test('an explicitly selected model can have a shorter family title and a different plug field order',()=>{
  const data={...result,query:'Example XY-22A-B US plug'}
  const match=(title,variant='US plug / XY-22A-B')=>wholesaleComparison({
    ...data,alibaba:{...scope,offers:[{...offer,title,variant}]}
  },prices,now)
  assert.equal(match('Example XY-22A tool').winner,'Alibaba.com')
  assert.equal(match('Example XY-22 tool').winner,'Alibaba.com')
  assert.equal(match('Example XY-22A-C tool').winner,null)
  assert.equal(match('Example XY-22 tool','EU plug / XY-22A-B').winner,null)
  assert.equal(match('Example XY-22 tool','XY-22A-B').winner,null)
})
test('a verified seller after the first five listings can win even at a higher item price',()=>{
  const cheaper=[...Array(8)].map((_,i)=>({...offer,scope:'tier',unitPrice:1+i,goodsTotal:1+i,total:null}))
  const comparison=wholesaleComparison({...result,alibaba:{...scope,offers:[...cheaper,offer]}},prices,now)
  assert.equal(comparison.winner,'Alibaba.com')
  assert.equal(comparison.alibaba.total,18)
})
const compare=(row={},ali={})=>wholesaleComparison({...result,alibaba:{...scope,offers:[{...offer,...row}]}},
  {delivery:{...prices.delivery,...ali}},now)

test('compares delivered totals with regular AliExpress ZIP quotes, included duty and explicit duties',()=>{
  assert.equal(prices.delivery.kind,'delivered')
  const comparison=wholesaleComparison(result,prices,now)
  assert.equal(comparison.ali?.total,22)
  assert.equal(comparison.alibaba?.total,18)
  assert.equal(comparison.winner,'Alibaba.com')
  assert.equal(comparison.savings,4)
  const charged=compare({dutyIncluded:false,duty:3.25,tax:1.15,total:22.40})
  assert.equal(charged.winner,'AliExpress')
  assert.equal(charged.savings,0.4)
  const even=compare({url:'https://www.alibaba.com/product-detail/_1601391640897.html',shipping:8,total:22})
  assert.equal(even.winner,'Tie')
  assert.equal(even.savings,0)
})

test('a current AliExpress checkout qualifies until its private receipt expires',()=>{
  const src={chinaSourcing:scope,liveOptions:[{...live,shippingCountry:'US',countryShipping:8,shippingMethod:'Standard'}]}
  const [target]=checkoutTargets(src,null,now)
  try {
    rememberCheckout(target,{ok:true,method:'tab',quantity:1,postalCode:'97201',item:20,tax:0,shipping:1,
      importIncluded:false,duty:1,total:22},now)
    const paid=aliPriceHighlights(src,now)
    assert.equal(paid.delivery.kind,'checkout')
    assert.equal(wholesaleComparison(result,paid,now).winner,'Alibaba.com')
    assert.equal(wholesaleComparison(result,paid,now+16*60000).ali,null)
  } finally {forgetCheckout(target)}
})

test('refuses unsupported scope, arithmetic, evidence and contrary shipping terms',()=>{
  for(const change of [{scope:'item'},{scope:'range'},{scope:'tier'},{scope:'reference'},{shipping:null},
    {tax:null},{dutyIncluded:false},{duty:4},{dutyExcluded:true},{total:20},{unitPrice:20},{moq:2},
    {postalCode:'97202'},{quantity:2},{shipsFrom:'US'},{available:false},{sample:true},{promotion:true},
    {expiresAt:stamp(0)},{checkedAt:stamp(-61)},{currency:'CAD'},{listingId:'1601391640898'},
    {url:'https://www.alibaba.com/search?product=1601391640897'}]){
    assert.equal(compare(change).alibaba,null,JSON.stringify(change))
  }
  for(const change of [{kind:'subtotal'},{kind:'estimate'},{shipsFromCountry:'US'},{postalCode:'97202'},
    {shippingEstimate:null},{newShopper:true},{priceBasis:'new-shopper'},{salesTax:null},{duty:null},
    {quantity:3},{comparisonOnly:true},{available:false},{expiresAt:stamp(0)},{currency:'CAD'}]){
    assert.equal(compare({},change).ali,null,JSON.stringify(change))
  }
})

test('matches variant and pack across independent SKU IDs, never generic color or size alone',()=>{
  const generic={title:'Blue storage bags IP67',variant:'Blue',sku:'1200000111122221'}
  assert.equal(compare(generic,generic).winner,null)
  const identified={...generic,gtin:'012345678905'}
  assert.equal(compare({...identified,sku:'other'},identified).winner,'Alibaba.com')
  const invalid={...generic,gtin:'012345678906'}
  assert.equal(compare(invalid,invalid).winner,null)
  for(const diff of [{variant:'XY-22A-C / US plug'},{variant:'XY-22A-B / EU plug'},
    {unit:'set'},{packQuantity:5},{variant:''},{title:'Tool XY-22A-C'}]){
    assert.equal(compare(diff).winner,null,JSON.stringify(diff))
  }
  const other={...offer,variant:'Blue',shipping:0,total:14,seller:'Other'}
  const high={...offer,shipping:5,total:19,seller:'High'}
  const multi={...result,alibaba:{...scope,offers:[other,high,offer]}}
  assert.equal(wholesaleComparison(multi,prices,now).alibaba.seller,'Factory')
})

test('matches the selected order count and extends fractional unit prices before rounding',()=>{
  const bulk={...offer,quantity:10,moq:10,unitPrice:0.235,goodsTotal:2.35,total:6.35}
  const data={supplier:{chinaSourcing:{...scope,quantity:10}},
    alibaba:{...scope,quantity:10,offers:[bulk]}}
  const full={delivery:{...prices.delivery,quantity:10,total:202}}
  assert.equal(wholesaleComparison(data,full,now).savings,195.65)
  assert.equal(wholesaleComparison(data,prices,now).winner,null)
  assert.equal(wholesaleComparison({...data,supplier},full,now).winner,null)
  assert.equal(wholesaleComparison({},null,now).quantity,1)
})

test('keeps the lowest verified total for each platform alongside any comparable pair',()=>{
  const other={...offer,variant:'XY-22A-B / Blue / US plug',seller:'Blue seller',shipping:0,total:14}
  const cheaper={...prices.delivery,variant:'XY-22A-B / Black / US plug',seller:'Black seller',
    shippingEstimate:0,total:20}
  const input={...prices,deliveryOptions:[{...cheaper,mainland:true,tier:0,value:20,delivery:cheaper}]}
  const both=wholesaleComparison({...result,alibaba:{...scope,offers:[other,offer]}},input,now)
  assert.equal(both.lowest.ali.seller,'Black seller')
  assert.equal(both.lowest.alibaba.seller,'Blue seller')
  assert.equal(both.ali.total,22)
  assert.equal(both.alibaba.total,18)
  assert.equal(both.checkout.winner,null)
  const single=wholesaleComparison({...result,alibaba:scope},input,now)
  assert.equal(single.ali.total,20)
  assert.equal(single.alibaba,null)
  assert.equal(single.winner,null)
  const one=wholesaleComparison(result,{},now)
  assert.equal(one.alibaba.total,18)
  assert.equal(one.ali,null)
  assert.equal(one.checkout.winner,null)
})

test('a checkout winner requires checkouts on both sides, separate from published delivery',()=>{
  const checked={...receipt,shipping:10,total:24}
  const aliCheckout={...prices.delivery,kind:'checkout'}
  const both=wholesaleComparison({...result,alibaba:{...scope,offers:[checked,offer]}},{delivery:aliCheckout},now)
  assert.equal(both.checkout.winner,'AliExpress')
  assert.equal(both.checkout.savings,2)
  assert.equal(both.checkout.alibaba.total,24)
  assert.equal(both.lowest.alibaba.total,18)
  assert.equal(compare({checkoutVerified:true}).checkout.winner,null)
  assert.equal(compare({},{kind:'checkout'}).checkout.winner,null)
  assert.equal(compare(receipt,{kind:'checkout',checkedAt:stamp(-16)}).checkout.winner,null)
})

test('restored Alibaba checkouts require fresh evidence for the same SKU, listing and destination in every ranking',()=>{
  const [ev]=receipt.deliveryEvidence
  const view=row=>({...result,alibaba:{...scope,offers:[row]}})
  const ali={delivery:{...prices.delivery,kind:'checkout'}}
  const record=diff=>({deliveryEvidence:[{...ev,...diff}]})
  const valid=wholesaleComparison(view(receipt),ali,now)
  assert.equal(valid.checkout.winner,'Alibaba.com')
  assert.equal(valid.verifiedStores.alibaba,1)
  assert.equal(valid.dutyPaid.offer,receipt)
  assert.equal(verifiedCheckout(receipt,now),true)
  for(const change of [{deliveryEvidence:undefined},{deliveryEvidence:[ev,ev]},{deliveryEvidence:[null]},
      {sku:null},{sku:'64751'},{shippingPostalCode:undefined},{shippingPostalCode:'97202'},
      {duty:undefined},{dutyIncluded:undefined},{total:8},{tariffFlag:true,dutyIncluded:false,duty:1,total:19},
      {checkedAt:stamp(-15),expiresAt:stamp(59),...record({checkedAt:stamp(-15)})},
      {checkedAt:stamp(0.5),...record({checkedAt:stamp(0.5)})},
      record({checkedAt:stamp(-16)}),record({checkedAt:stamp(-2)}),record({locator:''}),
      record({locator:'Alibaba.com checkout · SKU 647512 · '}),
      record({url:offer.url.replace('0897','0898')}),record({url:'https://third-party.example/'})]){
    const row={...receipt,...change}
    const data=view(row),match=wholesaleComparison(data,ali,now)
    assert.equal(verifiedCheckout(row,now),false,JSON.stringify(change))
    assert.equal(match.winner,null)
    assert.equal(match.checkout.winner,null)
    assert.equal(match.lowest.alibaba,null)
    assert.equal(match.verifiedStores.alibaba,0)
    assert.equal(match.dutyPaid,null)
    assert.deepEqual(wholesaleGroups(data,now).reference,[row])
  }
  const separate={...receipt,dutyIncluded:false,duty:1,total:19}
  const checked=wholesaleComparison(view(separate),ali,now)
  assert.equal(checked.checkout.winner,'Alibaba.com')
  assert.equal(checked.dutyPaid,null)
  const moved={...receipt,postalCode:'97202',shippingPostalCode:'97202'}
  assert.deepEqual(wholesaleGroups(view(moved),now).reference,[moved])
})

test('a requested plug must be selected explicitly, even when discovery used just a model',()=>{
  const data={...result,query:'Example XY-22A-B US plug',translatedQuery:'Example XY-22A-B',
    supplier:{...supplier,variantQuery:'Example XY-22A-B'}}
  for(const variant of ['XY-22A-B','XY-22A-B / US','XY-22A-B / EU plug','XY-22A-B / EU/US plug']){
    const wrong={...offer,title:offer.title+' US plug',variant,checkoutVerified:true}
    const other={...prices.delivery,kind:'checkout',variant}
    const c=wholesaleComparison({...data,alibaba:{...scope,offers:[wrong]}},{delivery:other},now)
    assert.equal(c.lowest.ali,null)
    assert.equal(c.lowest.alibaba,null)
    assert.equal(c.checkout.winner,null)
  }
  assert.equal(compare({matchIssue:'Plug not specified by this seller'}).alibaba,null)
  assert.equal(wholesaleComparison(data,prices,now).winner,'Alibaba.com')
})

test('a manufacturer bundle remains bound to the selected Alibaba offer after reload',()=>{
  const referenceUrl='https://example.org/products/tool'
  const evidence={url:referenceUrl,locator:'pricing',checkedAt:timing.checkedAt}
  const row={...receipt,shippingIncluded:true,shipping:null,taxIncluded:true,originCountry:'CN',
    checkoutVerified:false,sourceMethod:'Manufacturer catalog',referenceUrl,
    priceEvidence:evidence,moqEvidence:{...evidence,locator:'minimum'},
    deliveryEvidence:['freight','import','tax','total'].map(locator=>({...evidence,locator}))}
  row.bundleBinding=Object.fromEntries(['url','sku','variant','seller','quantity','unit','goodsTotal','total',
    'postalCode','checkedAt','referenceUrl'].map(k=>[k,row[k]]))
  const compare=(changes={})=>wholesaleComparison({...result,query:'Example XY-22A-B US plug',
    alibaba:{...scope,offers:[JSON.parse(JSON.stringify({...row,...changes}))]}},null,now)
  assert.equal(compare().dutyPaid.offer.total,18)
  assert.equal(compare().checkout.alibaba,null)
  for(const change of [{bundleBinding:undefined},{sku:'647513'},{total:15},{seller:'Other Store'},
    {referenceUrl:'https://other.example/product'},{shippingPostalCode:'97202'},{variant:'XY-22A-B EU plug'},
    {priceEvidence:{...evidence,url:offer.url}},{moqEvidence:null},{checkoutVerified:true},
    {deliveryEvidence:[...row.deliveryEvidence.slice(0,3),{...evidence,url:offer.url}]}]){
    assert.equal(compare(change).dutyPaid,null,JSON.stringify(change))
  }
})

test('bundled Alibaba delivery requires current proof for all four charges on the same listing',()=>{
  const evidence=['freight','import','tax','total'].map(locator=>({locator,url:offer.url,checkedAt:stamp(-1)}))
  const bundled={shippingIncluded:true,taxIncluded:true,shipping:null,tax:null,duty:null,deliveryEvidence:evidence}
  assert.equal(compare(bundled).alibaba.total,18)
  assert.equal(compare({...bundled,tax:0,duty:0}).alibaba.total,18)
  for(const change of [{tax:1},{shipping:4},{total:13},{duty:1},{taxIncluded:false},{dutyIncluded:false},
    {deliveryEvidence:evidence.slice(1)},{deliveryEvidence:evidence.map(e=>({...e,url:'https://example.com/'}))},
    {deliveryEvidence:evidence.map(e=>({...e,checkedAt:stamp(-61)}))},
    {deliveryEvidence:evidence.map(e=>({...e,url:e.url.replace(offer.listingId,'1601391640898')}))}]){
    assert.equal(compare({...bundled,...change}).alibaba,null)
  }
})

test('country freight, Oregon tax and a tariff flag are labeled scenarios only',()=>{
  const taxUrl='https://www.oregon.gov/dor/programs/businesses/Pages/sales-tax.aspx'
  const taxEvidence={postalCode:'97201',sourceName:'Oregon Department of Revenue',amount:0,
    recordUrl:taxUrl,checkedAt:stamp(-5)}
  const b={...offer,scope:'tier',countryFreight:5,freightUnit:'piece',freightQuantity:1,
    taxUrl,tariffFlag:true,estimatedTotal:19,total:null}
  const d={...prices.delivery,kind:'subtotal',total:null,subtotal:22,until:now+600000,taxEvidence,
    ifDutyExtra:{duty:3,total:25},lineUrl:'https://hts.usitc.gov/search?query=8515.11.00.00'}
  const data={...result,alibaba:{...scope,offers:[b]}}
  const scenario=(row={},ali={})=>wholesaleEstimates({...data,alibaba:{...scope,offers:[{...b,...row}]}},
    {delivery:{...d,...ali}},now)
  assert.equal(wholesaleComparison(data,{delivery:d},now).winner,null)
  assert.equal(scenario()?.ali.estimatedTotal,25)
  assert.equal(scenario()?.alibaba.estimatedTotal,19)
  assert.equal(scenario()?.winner,undefined)
  assert.match(scenario()?.ali.assumption,/if billed separately/)
  const included=aliPriceHighlights({chinaSourcing:scope,liveOptions:[{...live,shippingCountry:'US',
    countryShipping:2,dutyIncluded:true,dutyBasis:'Seller declaration',stateTaxRule:taxEvidence}]},now)
  assert.equal(wholesaleEstimates(data,included,now)?.ali.estimatedTotal,22)
  for(const change of [{tariffFlag:false},{countryFreight:null},{estimatedTotal:17},{freightUnit:'set'},
    {variant:'Red'},{freightQuantity:10},{taxUrl:null}])assert.equal(scenario(change),null)
  for(const change of [{taxEvidence:null},{until:now},{ifDutyExtra:null},{lineUrl:null}])
    assert.equal(scenario({},change),null)
})
