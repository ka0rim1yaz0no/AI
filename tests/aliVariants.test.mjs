import test from 'node:test'
import assert from 'node:assert/strict'
import {aliVariants,regularComparison} from '../src/aliVariants.js'

const now=Date.parse('2026-08-22T03:00:00Z')
const item={url:'https://www.aliexpress.us/item/3256809876543210.html',sku:'12000123456789012',
  store:'Sample store',variant:'XY-32A / US plug',shipping:0,price:7.51,newShopper:true,
  checkedAt:'2026-08-21T19:00:00Z',expiresAt:'2026-08-21T20:00:00Z'}
const option={url:item.url,store:item.store,price:12.98,priceDate:'2026-08-22',comparisonOnly:true,
  sourceMethod:'Melovo',priceBasis:'published',referenceUrl:'https://melovo.shop/catalog/example/',
  optionValues:{Color:'XY-32A','Plug Type':'US','Ships From':'China Mainland'},
  variant:'Color: XY-32A / Plug Type: US / Ships From: China Mainland'}
const get=(...optionRecords)=>aliVariants({lastObservedOffers:[item],optionRecords},now).rows

test('returning buyer ranks current exact checkout totals and rejects an expired, promo or inconsistent quote',()=>{
  const quote={...item,checkedAt:new Date(now-1e4).toISOString(),expiresAt:new Date(now+1e4).toISOString(),
    state:'delivered',price:12,shipping:1,tax:0,duty:4,total:17,postalCode:'97201',newShopper:false}
  const source={alternativeSellers:{postalCode:'97201',quantity:1,groups:[{variant:item.variant,offers:[
    {...quote,state:'promotion',price:2,total:7},{...quote,price:10,total:15,postalCode:'10001'},
    {...quote,total:16},{...quote,duty:undefined},{...quote,price:11,shipping:7,total:22},quote,
  ]}]}}
  assert.equal(regularComparison(source,now).best,quote)
  assert.equal(regularComparison(source,now+10001).best,undefined)
  source.alternativeSellers.groups.push({variant:'Other',offers:[quote]})
  assert.equal(regularComparison(source,now).best,null)
})

test('newer exact option replaces the promo for comparison without inheriting free freight or duty',()=>{
  const rows=get(option)
  assert.equal(rows.length,1)
  assert.equal(rows[0].display.price,12.98)
  assert.equal(rows[0].display.shipping,undefined)
  assert.equal(rows[0].display.checkout,undefined)
})
test('same-day ambiguities, conflicting records and list prices cannot replace a promotion',()=>{
  for(const field of [{priceDate:'2026-08-21'},{priceDate:'2026-08-23'},{newShopper:true,listPrice:88}]){
    assert.equal(get({...option,...field})[0].display,undefined)
  }
  assert.equal(get(option,{...option,price:11.46})[0].display,undefined)
})
test('SKU, seller and destination option cannot be silently swapped',()=>{
  for(const field of [{sku:'12000123456789013'},{store:'Another store'},
    {optionValues:{...option.optionValues,'Plug Type':'EU'}}]){
    assert.equal(get({...option,...field}).length,2)
    assert.equal(get({...option,...field}).find(r=>r.item===item).display,undefined)
  }
})
test('sort complete checkouts by delivered price and drop expired and blocked results',()=>{
  const current={...item,expiresAt:'2026-08-22T03:10:00Z',checkout:{total:20},newShopper:false}
  const cheaper={...current,price:11,variant:'Blue',checkout:{total:15}}
  const source={storefrontOffers:[current,cheaper]}
  assert.equal(aliVariants(source,now).rows[0].display,cheaper)
  assert.equal(aliVariants(source,now+620000).items.length,0)
  source.linkChecks={[item.url]:{linkStatus:'dead'}}
  assert.equal(aliVariants(source,now).rows.length,0)
})

test('a regular price on a different numeric SKU with the same label cannot replace a selected option',()=>{
  const skuCheck={...option,sourceMethod:'ChartBuy',variant:item.variant,sku:'12000123456789013'}
  const {rows}=aliVariants({lastObservedOffers:[item],skuChecks:[skuCheck]},now)
  assert.equal(rows.length,1)
  assert.equal(rows[0].display,undefined)
})
