import assert from 'node:assert/strict'
import test from 'node:test'
import {competitorSource,deliveryChecks,shoppingBoard,supplierBoard,mainlandBoard,regularItem} from '../src/priceBoard.js'
import {choicesFor,bestCostChoice} from '../src/buyingPlan.js'
import {nextPriceCheck} from '../src/priceRefresh.js'

const now=Date.parse('2026-12-10T12:00:00Z')
const stamp=minutes=>new Date(now+minutes*60000).toISOString()
const item=(n,price,extra={})=>({title:'Travel packing cubes',seller:'Store '+n,price,
  url:'https://www.aliexpress.us/item/325680123456789'+n+'.html',checkedAt:stamp(-3),sourceMethod:'OneFindMe',...extra})
const retail=(n,price,extra={})=>({...item(n,price),url:'https://www.ebay.com/itm/12345678912'+n,...extra})
const search=(...listings)=>({supplier:{},query:'packing cubes',analysis:{postalCode:'97201'},
  competitors:[{name:'eBay',status:'results',listings}]})

test('regular prices rank fresh selected options before unnamed products and reject welcome deals',()=>{
  const record={...item(1,15),store:'Example',sku:'12000011122233344',listingId:'1005001234567890',
    sourceMethod:'ChartBuy',trackedAt:stamp(-60),trackedUntil:'2026-12-12',currency:'USD',
    referenceUrl:'https://www.chartbuy.com/products/cubes-1005001234567890-12000011122233344',
    variant:'Travel set',trackedRegular:true,comparisonOnly:true}
  const family={...record,variant:undefined,matchScope:'family',price:1}
  const invalid=[{newShopper:true},{couponCode:'first'},{trackedAt:stamp(-10100)},{trackedUntil:'2026-12-09'},
    {sku:'12000011122233345'},{trackedRegular:false},{checkedAt:stamp(-61)},{promotion:true}]
    .map(change=>({...record,price:3,...change}))
  assert.equal(regularItem({skuChecks:invalid},now),undefined)
  assert.equal(regularItem({skuChecks:[{...record,price:23},record,...invalid],regularLeads:[family]},now),record)
  assert.equal(regularItem({regularLeads:[family]},now),family)
})

test('advertised ranking is per store, with expired, conditional, dead and conflicting prices removed',()=>{
  const marketListings=[item(1,3),item(2,7),item(3,5,{seller:'Store 2'}),item(4,1,{newShopper:true}),
    item(5,2,{checkedAt:stamp(-16)}),item(6,1),item(7,10),item(7,9)]
  const supplier={marketListings,linkChecks:{[item(6,1).url]:{linkStatus:'dead'}}}
  assert.deepEqual(supplierBoard(supplier,now).map(r=>r.price),[3,5])
  assert.deepEqual(supplierBoard(supplier,now+13*60000),[])
})
test('cheapest US asking price, country shipping and ZIP shipping stay independent',()=>{
  const data=search(retail(1,8,{shippingUS:9,priceWithUSShipping:17}),retail(2,7),
    retail(3,11,{shippingUS:0,priceWithUSShipping:11}),retail(4,10,{shippingEstimate:2,shippingPostalCode:'97201',
      shippingLocator:'Shipping field',priceWithShipping:12}),retail(5,9,{shippingUS:12,priceWithUSShipping:9}))
  const board=shoppingBoard(data,now)
  assert.equal(board.retail[0].price,7)
  assert.deepEqual(board.zip.map(r=>r.priceWithShipping),[12])
  assert.deepEqual(board.country.map(r=>r.priceWithUSShipping),[11,17])
  assert.equal(nextPriceCheck(data,now),Date.parse(stamp(12)))
})
test('similar family records cannot win against the selected variant',()=>{
  const data=search()
  data.competitors[0].similarListings=[retail(1,1,{comparisonOnly:true,matchScope:'family'})]
  const board=shoppingBoard(data,now)
  assert.equal(board.related.length,1)
  assert.deepEqual(board.retail,[])
  assert.deepEqual(shoppingBoard(data,now+13*60000).related,[])
})

const evidence={recordUrl:'https://example.org/listing',recordLocator:'Offer detail',checkedAt:stamp(-3)}
const eligible=(n,price,extra={})=>item(n,price,{marketplace:'AliExpress',currency:'USD',role:'store',
  storeLocation:{...evidence,seller:'Store '+n,country:'CN'},shipsFromCountry:'CN',dispatchEvidence:evidence,
  sku:'12345',variant:'Blue 6 pcs',taxEvidence:evidence,dutyEvidence:evidence,shippingLocator:'Checkout',
  quantity:1,shippingEstimate:2,duty:1,salesTax:0,total:price+3,shippingPostalCode:'97201',...extra})
const ranked=(...offers)=>({supplier:{chinaSourcing:{postalCode:'97201',quantity:1,offers,leads:[]},
  listings:[item(5,1)],marketListings:[item(6,2)]}})

test('Keyless seller checks keep other ads separate and expire them without changing the duty field',()=>{
  const input=ranked()
  const ad={currency:'USD',comparisonOnly:true,expiresAt:stamp(12)}
  const extra=[item(6,2,ad),item(7,9,ad),item(8,5,{...ad,expiresAt:stamp(-1)})]
  const tax={...evidence,amount:0,sourceName:'Oregon Department of Revenue',
    recordUrl:'https://www.oregon.gov/dor/programs/businesses/Pages/Sales-Tax.aspx'}
  const source=input.supplier
  source.generalTax=tax
  source.deliverySearch={checkedAt:stamp(-1),additionalAds:extra}
  const board=mainlandBoard(source,now)
  const data=deliveryChecks(source,board,now)
  assert.equal(data.state,tax)
  assert.deepEqual(data.additional,[extra[1]])
  assert.deepEqual(choicesFor(input,now),[])
  assert.equal(deliveryChecks(source,{...board,postalCode:'98101'},now).state,null)
  assert.deepEqual(deliveryChecks(source,board,now+13*60000).additional,[])
})

test('Mainland maker priority and lowest fully delivered cost answer separate questions',()=>{
  const input=ranked(eligible(1,4),eligible(2,9,{role:'manufacturer',
    manufacturerEvidence:{...evidence,manufacturer:'Store 2',manufacturerAddressCountry:'CN',countryOfOrigin:'CN'}}))
  const board=mainlandBoard(input.supplier,now)
  assert.equal(board.preferred.seller,'Store 2')
  assert.equal(board.cheapest.total,7)
  const choices=choicesFor(input,now)
  assert.deepEqual(choices.map(c=>c.amount),[12,7])
  assert.equal(bestCostChoice(input,choices).amount,12)
  assert.deepEqual(supplierBoard(input.supplier,now).map(r=>r.price),[1,2])
})
test('a broad query keeps each delivered quote without naming a winner across different packs',()=>{
  const first=eligible(1,9)
  const second=eligible(2,4,{sku:'55444',variant:'Blue 3 pcs'})
  const broad={...ranked(first,second).supplier,variantQuery:'packing cubes'}
  const board=mainlandBoard(broad,now)
  assert.equal(board.offers.length,2)
  assert.equal(board.multipleVariants,true)
  assert.equal(board.cheapest,undefined)
  assert.equal(mainlandBoard({...broad,variantQuery:'6 pcs blue packing cubes'},now).cheapest.total,12)
  const same=ranked(first,{...second,variant:'BLUE 6pcs'}).supplier
  assert.equal(mainlandBoard(same,now).cheapest.total,7)
})
test('Competitors exclude promoted suppliers and duplicate ads but preserve different SKUs',()=>{
  const src=ranked(eligible(1,8)).supplier
  const same=eligible(1,8),other=eligible(1,4,{sku:'55444'})
  src.manufacturerListings=[same]
  src.marketListings.push({...item(1,3),url:same.url+'?sku_id=12345'})
  src.storefrontOffers=[same,other]
  src.alternativeSellers={groups:[{original:same,offers:[same,other]}]}
  const filtered=competitorSource(src,mainlandBoard(src,now))
  assert.deepEqual(filtered.manufacturerListings,[])
  assert.deepEqual(filtered.storefrontOffers,[other])
  assert.deepEqual(filtered.alternativeSellers.groups,[{original:null,offers:[other]}])
  assert.deepEqual(supplierBoard(src,now).map(r=>r.price),[1,2])
  assert.equal(src.storefrontOffers.length,2)
})
test('Unverified dispatch, wrong ZIP, missing charges and conditional discounts cannot set the import cost',()=>{
  for(const flags of [{role:'manufacturer'},{storeLocation:undefined},{shipsFromCountry:'US'},{dispatchEvidence:null},
    {newShopper:true},{expiresAt:stamp(-1)},{quantity:5},{shippingPostalCode:'98101'},{shippingEstimate:null},
    {duty:null},{salesTax:undefined},{total:1},{conditionalPrice:true}]){
    assert.deepEqual(choicesFor(ranked(eligible(1,3,flags)),now),[],JSON.stringify(flags))
  }
})
test('Publisher duty-paid order totals use the covered quantity and stay out of single-unit profit',()=>{
  const input=ranked(eligible(1,2,{publishedDelivery:true,goodsEvidence:evidence,freightEvidence:evidence,
    taxIncluded:true,salesTax:undefined,dutyIncluded:true,duty:undefined,quantity:10,total:22}))
  input.supplier.chinaSourcing.quantity=10
  assert.equal(mainlandBoard(input.supplier,now).cheapest.total,22)
  assert.deepEqual(choicesFor(input,now),[])
  input.supplier.chinaSourcing.offers[0].dutyIncluded=false
  assert.equal(mainlandBoard(input.supplier,now).cheapest,undefined)
})
