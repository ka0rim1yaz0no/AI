import test from 'node:test'
import assert from 'node:assert/strict'
import {storeName,storeOffers} from '../src/storeOffers.js'

const item = (seller,price,id,extra={})=>({seller,price,title:'Desk fan',url:'https://fans.example/products/'+id,...extra})
const market = (listings,name='Shopify')=>({name,status:'results',listings})
const ali=item('Fan World',12,1,{url:'https://www.aliexpress.com/item/10050123456789.html'})

test('unknown sellers use only actual store identities and never a guessed brand',()=>{
  assert.equal(storeName({...ali,seller:null,shopId:321},'AliExpress'),'Store ID 321')
  assert.equal(storeName(item('',2,3),'Shopify'),'fans.example')
  assert.equal(storeName({url:'https://shop.app/products/34',brand:'FavCo'},'Shopify'),'')
  assert.equal(storeName({url:'https://www.amazon.com/dp/B0EXAMPLE1',brand:'FavCo'},'Amazon'),'')
})

const now=Date.parse('2026-12-15T08:00:00Z')
const proof={country:'CN',seller:'Fan World',recordUrl:'https://fans.example/contact',recordLocator:'Business address',checkedAt:'2026-12-15T07:50:00Z'}
const candidate={...ali,storeLocation:proof,marketplace:'AliExpress',expiresAt:'2026-12-15T09:00:00Z'}
const offer={...candidate,shippingPostalCode:'97201',shippingEstimate:2,shippingLocator:'UPS',salesTax:0,priceWithTax:14,
  taxEvidence:{recordLocator:'General sales tax',recordUrl:'https://www.oregon.gov/dor'}}
const sample={quantity:1,postalCode:'97201',listings:[offer]}
test('only an in-price duty commitment for this seller qualifies for a delivered estimate',()=>{
  const dutyEvidence={recordUrl:'https://www.aliexpress.com/policy',recordLocator:'Import duties included in price',checkedAt:proof.checkedAt}
  const complete={...offer,dutyEvidence,dutyTreatment:'included',deliveredEstimate:14}
  const duty=change=>storeOffers({chinaStores:{...sample,listings:[{...complete,...change}]}},now)[0].duty
  assert.equal(duty({}),'included')
  assert.equal(duty({dutyTreatment:'checkout'}),'checkout')
  for(const change of [{deliveredEstimate:15},{dutyEvidence:null},{dutyEvidence:{...dutyEvidence,recordUrl:'https://wrong.example/policy'}},
    {dutyEvidence:{...dutyEvidence,checkedAt:'2025-01-01'}},{shippingPostalCode:'90001'},{dutyTreatment:'domestic-conditional'}]){
    assert.equal(duty(change),'unknown')
  }
})
test('require a current merchant address regardless of store name or platform',()=>{
  assert.deepEqual(storeOffers({supplier:market([ali],'AliExpress')},now),[])
  for(const change of [{storeLocation:null},{storeLocation:{...proof,country:'HK'}},{seller:'Other seller'},
    {expiresAt:'2026-12-14T08:00:00Z'},{url:'https://www.aliexpress.com/store/123'}]){
    assert.deepEqual(storeOffers({chinaStores:{...sample,listings:[{...offer,...change}]}},now),[])
  }
})
test('the exact ZIP, quantity, charges and evidence must reconcile with the displayed estimate',()=>{
  assert.equal(storeOffers({chinaStores:sample},now)[0].total,14)
  for(const change of [{salesTax:null},{priceWithTax:15},{taxEvidence:null},{shippingLocator:null},{shippingPostalCode:'90001'}]){
    assert.equal(storeOffers({chinaStores:{...sample,listings:[{...offer,...change}]}},now)[0].total,null)
  }
  assert.equal(storeOffers({chinaStores:{...sample,quantity:5}},now)[0].total,null)
})
