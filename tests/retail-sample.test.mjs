import test from 'node:test'
import assert from 'node:assert/strict'
import {retailSample} from '../src/retailSample.js'

const checkedAt='2026-12-15T04:00:00Z'
const time=Date.parse(checkedAt)
const offer=(seller,price,extra={})=>({seller,title:'Ceramic mug',price,checkedAt,
  url:'https://www.ebay.com/itm/'+seller, ...extra})
const market=(listings,extra={})=>({name:'eBay',status:'results',checkedAt,listings,...extra})
const sample=(listings,row,now=time)=>retailSample({market:'US',currency:'USD',
  competitors:[market(listings)]},row && {row},now)
const empty={count:0,low:null,median:null,high:null,rows:[]}

test('Uses one lowest asking price per independent store and preserves the actual evidence',()=>{
  const sale=offer('Sun',7.6,{recordLocator:'Published price',priceWithShipping:14})
  const result={competitors:[market([offer('Sun',10,{url:'https://www.ebay.com/itm/456'}),sale,offer('Moon',14),offer('Earth',5)]),
    market([offer('sun',19,{url:'https://sun.example/products/cup'})],{name:'Shopify'})]}
  const before=structuredClone(result)
  const {rows,...summary}=retailSample(result,null,time)
  assert.deepEqual(summary,{low:5,median:7.6,high:14,count:3})
  assert.deepEqual(rows[1],{...sale,marketplace:'eBay'})
  assert.deepEqual(result,before)
  assert.equal(sample([offer('Sun',1.01),offer('Earth',1.02)]).median,1.02)
})

test('A supplier cannot compete via variants, alternate names or another channel',()=>{
  const choice={row:offer('Sample Inc.',20,{url:'https://shop.example/products/blue?variant=3'})}
  const result={competitors:[market([offer('sample-inc',1),offer('Moon',10),offer('Sun',9)]),
    market([offer('Other',1,{url:'https://www.shop.example/products/blue?variant=4'}),
      offer('Sun',5,{url:'https://shop.example/products/green'}),
      offer('Moon',18,{url:'https://moon.example/products/blue'})],{name:'Shopify'})]}
  const rows=retailSample(result,choice,time).rows
  assert.deepEqual(rows.map(row=>row.seller),['Moon'])
  assert.equal(rows[0].price,10)
  assert.deepEqual(sample([offer('A',2,{url:'https://ebay.com/itm/X?utm_source=ad'})],offer('X',12)),empty)
})

test('Conflicting records for one option cannot crowd out a distinct priced variant',()=>{
  const link='https://www.ebay.com/itm/123'
  const rows=[offer('A',2,{url:link+'?variant=1'}),offer('A',4,{url:link+'?variant=1&utm_source=ad'}),
    offer('A',12,{url:link+'?variant=2'}),offer('A',9,{url:link+'?variant=3'})]
  assert.deepEqual(sample(rows).rows.map(row=>row.price),[9])
})

test('Rejects expired, future, stale, blocked and foreign records',()=>{
  const listings=[offer('Example',5,{checkedAt:undefined})]
  const result=extra=>({competitors:[market(listings,extra)]})
  assert.equal(retailSample(result({}),null,time).rows[0].checkedAt,checkedAt)
  assert.deepEqual(retailSample(result({name:'Shopify'}),null,time+600000),empty)
  assert.deepEqual(retailSample(result({}),null,time+3600000),empty)
  assert.deepEqual(retailSample(result({}),null,time-61000),empty)
  for (const extra of [{status:'blocked'},{feed:'export'},{market:'CA'},{currency:'EUR'},{expiresAt:checkedAt},
    {linkChecks:{[listings[0].url]:{linkStatus:'blocked'}}}]) {
    assert.deepEqual(retailSample(result(extra),null,time),empty)
  }
  for (const extra of [{market:'CN'},{currency:'CNY'}]) {
    assert.deepEqual(retailSample({...result({}),...extra},null,time),empty)
  }
})

test('Rejects missing identity, disused URLs, bad prices, conflicts and conditional prices',()=>{
  for (const detail of [{price:0},{price:NaN},{price:1.001},{price:Infinity},{price:'1'},{seller:''},
    {seller:'N/A'},{seller:'Unverified'},{sellerVerified:false},{seller:null},{linkStatus:'invalid'},
    {retailLinkStatus:'blocked'},{retailLinkStatus:'dead'},{available:false},{expiresAt:checkedAt},
    {currency:'GBP'},{conflict:true},{newShopper:true},{onePerShopper:true},{conditionalPrice:true},
    {priceBasis:'Coupon price'},{promotional:true},{title:'Special first order'},{condition:'used'},
    {url:'https://shop.example/'},{url:'https://user:pass@shop.example/item'},{url:'javascript:void(0)'}]) {
    assert.deepEqual(sample([offer('A',1,detail)]),empty,JSON.stringify(detail))
  }
  assert.deepEqual(retailSample({webOffers:[offer('A',1)]},null,time),empty)
  assert.deepEqual(retailSample(null,null,time),empty)
})

test('Preserves a known count basis, kit and exact model',()=>{
  const base=offer('A',3,{packQuantity:6,countBasis:'piece'})
  assert.deepEqual(sample([offer('B',1),offer('C',2,{packQuantity:3}),offer('D',3,{packQuantity:6,countBasis:'pack'})],base),empty)
  assert.equal(sample([offer('S',3,{packQuantity:6,countBasis:'piece'})],base).count,1)
  const choice=offer('A',3,{title:'FNIRSI HS-02A kit'})
  const rows=['FNIRSI HS-02B kit','FNIRSI HS-02A','HS-02A replacement kit','FNIRSI HS-02A HS-02B set',
    'FNIRSI HS02A kit'].map((title,i)=>offer('shop'+i,i+1,{title}))
  assert.deepEqual(sample(rows,choice).rows.map(row=>row.price),[5])
})
