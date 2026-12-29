import test from 'node:test'
import assert from 'node:assert/strict'
import {retailPriceDisplay, retailSample, currentRetailEvidence, savedPriceDisplay, marketAnswer} from '../src/retailSample.js'
import {shoppingBoard} from '../src/priceBoard.js'
import {nextPriceCheck} from '../src/priceRefresh.js'
import {productMetricRows} from '../src/productMetricSummary.js'

const checkedAt='2026-12-28T18:48:12Z'
const now=Date.parse(checkedAt)
const catalog=(price,id,extra={})=>({price,checkedAt,seller:'Store '+id,comparisonOnly:true,
  title:'Moondrop Chu II',url:'https://example.com/products/chu?variant='+id,...extra})
const search=(listings=[],catalogReferences=[],extra=[])=>({
  query:'Moondrop Chu II',currency:'USD',supplier:{},
  competitors:[{name:'Shopify',status:listings.length?'results':'no match',listings,catalogReferences},...extra],
})

test('display includes the lowest unconfirmed US ad and a separate catalog low',()=>{
  const ad=catalog(15.32,1,{url:'https://www.ebay.com/itm/167676815382',seller:null,sourceMethod:'OneFindMe'})
  const result=search([catalog(33.13,2),catalog(28.40,3)],
    [catalog(22.99,4,{retailLinkStatus:'blocked'}),catalog(16.14,5,{retailLinkStatus:'unconfirmed'})],
    [{name:'eBay',status:'results',listings:[ad]}])
  const before=structuredClone(result)
  const {minima,sorted}=retailPriceDisplay(result,now)
  assert.deepEqual(minima.map(x=>[x.basis,x.price]),[['ad',15.32],['catalog',16.14]])
  assert.deepEqual(sorted.map(x=>x.price),[15.32,16.14,22.99,28.40,33.13])
  assert.equal(minima[0].url,ad.url)
  assert.equal(retailSample(result,null,now).count,0)
  assert.deepEqual(shoppingBoard(result,now).retail,[])
  assert.deepEqual(result,before)
})

test('live text and displayed low agree without changing the saved observation',()=>{
  const ad=catalog(15.32,1,{url:'https://www.ebay.com/itm/167676815382',seller:null,sourceMethod:'OneFindMe'})
  const result=search([], [catalog(22.99,2)], [{name:'eBay',status:'results',listings:[ad]}])
  const display=retailPriceDisplay(result,now)
  const note='The lowest Shop catalog price in this report was USD 22.99 from Store 2.'
  const report={direction:'CN_US',priceSearch:{query:result.query},productEvidence:{catalogSummary:note},
    answer:note+'\n\nShipping is unknown.'}
  const live=marketAnswer(report,result,display)
  assert.match(live,/USD 15\.32 from eBay/)
  assert.match(live,/not confirmed/)
  assert.ok(live.endsWith('Shipping is unknown.'))
  assert.ok(!live.includes('22.99'))
  assert.ok(report.answer.startsWith(note))
  const identity={...report,productOverview:{name:result.query},answer:'Seller price still needed.',
    productEvidence:{facts:[{priceRole:'merchant-product-identity'}]}}
  assert.match(marketAnswer(identity,result,display),/USD 15\.32 from eBay.*\n\nSeller price still needed\./)
  assert.match(marketAnswer({...identity,productEvidence:{facts:[],observations:[]}},result,display),/USD 15\.32 from eBay/)
  const international={...identity,answer:'Other store lists EGP 699.00.',productEvidence:{facts:[],
    observations:[{priceRole:'merchant-retail-ask',currency:'EGP'}]}}
  assert.match(marketAnswer(international,result,display),/USD 15\.32 from eBay.*\n\nOther store lists EGP 699\.00\./)
  assert.equal(marketAnswer(report,{...result,query:'Another model'},display),report.answer)
  assert.equal(marketAnswer(report,result,retailPriceDisplay(result,now+3600000)),report.answer)
  assert.equal(marketAnswer({...report,productQueryScope:{metric:'sales'}},result,display),report.answer)
  const zh='Shop 目录中的最低参考标价为 USD 22.99。'
  assert.match(marketAnswer({...report,answer:zh,productEvidence:{summary:[zh]}},result,display),/最低商品标价为 USD 15\.32/)
})

test('deal listings do not obscure the lowest non-deal catalog price',()=>{
  const data=search([], [catalog(0.99,1,{priceBasis:'deal-reference'}),catalog(9.56,2)])
  const display=retailPriceDisplay(data,now)
  assert.deepEqual(display.minima.map(r=>[r.basis,r.price]),[['deal',0.99],['catalog',9.56]])
  assert.equal(retailSample(data,null,now).count,0)
})

test('a catalog-only seller remains visible without stock or currency assumptions',()=>{
  const result=search([],[catalog(25.01,12,{retailLinkStatus:'currency-mismatch',sellerCurrency:'PKR',sellerAmount:8914.83})])
  assert.equal(retailPriceDisplay(result,now).minima[0].price,25.01)
  assert.deepEqual(shoppingBoard(result,now).zip,[])
  assert.equal(nextPriceCheck(result,now),now+600000)
  assert.deepEqual(retailPriceDisplay(result,now+600000).sorted,[])
})

test('seller-checked USD price takes precedence over an older lower catalog amount for that variant only',()=>{
  const item=catalog(9.99,111)
  const direct={...item,price:13,catalogPrice:item.price,comparisonOnly:false,retailLinkStatus:'responded',
    priceBasis:'seller-variant-ask',sellerCurrency:'USD',sellerAmount:13,url:item.url+'&_gsid=x&utm_source=shopify'}
  const display=retailPriceDisplay(search([direct,catalog(11.99,222)],[item]),now)
  assert.deepEqual(display.minima.map(x=>[x.price,x.basis]),[[11.99,'catalog'],[13,'seller']])
  const old={recordUrl:item.url,priceRole:'shop-catalog-price-reference'}
  const sibling={...old,recordUrl:catalog(11.99,222).url}
  assert.deepEqual(currentRetailEvidence([old,sibling],display),[sibling])
  const localized={...direct,catalogUrl:item.url,url:'https://example.com/en-us/products/chu?variant=111'}
  const revised=retailPriceDisplay(search([localized],[item]),now)
  assert.deepEqual(revised.sorted.map(row=>row.price),[13])
  assert.deepEqual(currentRetailEvidence([old,sibling],revised),[sibling])
  for(const mismatch of [{sellerCurrency:'GBP'},{sellerAmount:12.99}])
    assert.deepEqual(retailPriceDisplay(search([{...direct,...mismatch}]),now).minima,[])
})

test('disqualified and contradictory listings cannot set the display low',()=>{
  const bad=[{url:'javascript:bad()'},{currency:'CAD'},{price:0},{price:2.961},{condition:'Used'},
    {retailLinkStatus:'amount-unconfirmed'},{retailLinkStatus:'variant-unconfirmed'},{available:false},
    {priceConflict:true},{disputed:true},{matchScope:'family'},{promotion:true},{couponCode:'SALE'},
    {checkedAt:'bad-date'},{expiresAt:checkedAt}]
  const result=search([catalog(4,45),catalog(3,45),catalog(22.99,27)],
    bad.map((change,i)=>catalog(1,i,change)))
  assert.deepEqual(retailPriceDisplay(result,now).sorted.map(x=>x.price),[22.99])
})

test('saved product tables show dated reference lows independently of plans and completed transactions',()=>{
  const fact={priceRole:'shop-catalog-price-reference',country:'US',currency:'USD',variant:'Earphones',displayOnly:true,
    useForCost:false,actionablePrice:false,comparisonOnly:true,status:'sourced',quantity:1,amount:'16.14',seller:'Shop',
    checkedAt,recordUrl:catalog(16.14,1).url,recordLocator:'variant 1'}
  const valid={...fact,recordUrl:catalog(22.99,2).url,amount:'22.99'}
  const invalid=[{priceRole:'marketplace-completed-sale'},{currency:'CNY'},{quantity:2},{priceConflict:true},
    {actionablePrice:true},{available:false},{country:'CN'}]
  const rows=[valid,fact,...invalid.map(change=>({...fact,amount:'1.99',...change}))]
  const {minima}=savedPriceDisplay(rows,now+86400000)
  assert.deepEqual(minima.map(x=>[x.basis,x.price]),[['catalog',16.14]])
})

test('saved Chinese case results keep the selected model and ignore phone storage',()=>{
  const report={title:'苹果 iPhone 15 Pro 128GB 手机壳',direction:'CN_US'}
  const row={priceRole:'shop-catalog-price-reference',country:'US',displayOnly:true,comparisonOnly:true,
    useForCost:false,actionablePrice:false,status:'sourced',matchedProduct:'iPhone 15 Pro case',variant:'Clear case for iPhone 15 Pro'}
  const other={...row,matchedProduct:'iPhone 15 Pro Max case',variant:'Clear case for iPhone 15 Pro Max'}
  assert.deepEqual(productMetricRows([row,other],report),[row])
})

test('only an exact, unexpired one-unit merchant cart can accompany the catalog low',()=>{
  const item=catalog(13.49,111)
  const note={priceRole:'merchant-retail-ask',evidenceMode:'live-merchant-cart-quote',checkedAt,
    expiresAt:new Date(now+900000).toISOString(),status:'sourced',currency:'USD',amount:'13.49',quantity:1,
    seller:'Example',recordUrl:item.url.replace('/products/','/en-us/products/'),recordLocator:'Chosen variant cart',
    variant:item.title,condition:'new',country:'US',availabilityStatus:'reported-available',useForCost:false,
    evidenceScope:'destination-retail',comparisonOnly:false,displayOnly:true}
  const result=search([catalog(11.99,222),catalog(9.99,111)])
  const report={direction:'CN_US',priceSearch:{query:result.query},productEvidence:{observations:[note]}}
  const display=retailPriceDisplay(result,now,report)
  assert.deepEqual(display.minima.map(x=>[x.basis,x.price]),[['catalog',11.99],['seller',13.49]])
  assert.equal(savedPriceDisplay([note],now).minima.length,1)
  for(const change of [{comparisonOnly:true},{quantity:2},{evidenceScope:'retail-market-unconfirmed'},
    {expiresAt:null},{expiresAt:checkedAt},{expiresAt:new Date(now+900001).toISOString()},
    {condition:'used'},{evidenceMode:'reviewed-us-retail-quote'},{couponConditions:'Members only'}]){
    assert.deepEqual(savedPriceDisplay([{...note,...change}],now).minima,[])
  }
  const other={...report,priceSearch:{query:'Another item'}}
  assert.deepEqual(retailPriceDisplay(result,now,other).minima.map(x=>x.price),[9.99])
})

test('legacy condition grades and ungraded bulk options never become headline prices',()=>{
  const grade=['Grade A','Grade B','Defective','Not working'].map((selectedOption,i)=>catalog(3,i,{selectedOption}))
  const stores=[catalog(55,20,{seller:'Simple Cell Bulk',condition:'new'}),
    catalog(56,21,{url:'https://simplecellbulk.com/products/abc?variant=21'}),
    catalog(205,22,{seller:'Simple Cell Bulk',selectedOption:'New'})]
  const result=search([...grade,...stores,catalog(199,26)])
  assert.deepEqual(retailPriceDisplay(result,now).sorted.map(x=>x.price),[199,205])
  const report={title:result.query,direction:'CN_US'}
  const old={priceRole:'shop-catalog-price-reference',country:'US',displayOnly:true,comparisonOnly:true,
    useForCost:false,actionablePrice:false,status:'sourced',matchedProduct:result.query,variant:result.query}
  assert.deepEqual(productMetricRows([{...old,seller:'Simple Cell Bulk'},{...old,selectedOption:'Grade B'}],report),[])
})
