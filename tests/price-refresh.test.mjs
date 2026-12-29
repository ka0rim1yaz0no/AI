import test from 'node:test'
import assert from 'node:assert/strict'
import {nextPriceCheck,retryPriceCheck,retainMarketListings,recentSellerItems,withRecentItems} from '../src/priceRefresh.js'
import {listingChecks} from '../src/storeOffers.js'
import {choicesFor} from '../src/buyingPlan.js'

const now=Date.parse('2026-06-01T12:00:00Z')
const iso=seconds=>new Date(now+seconds*1000).toISOString()

const ad={title:'Travel cubes',store:'Shop',seller:'Shop',price:5.45,currency:'USD',
  sourceMethod:'OneFindMe',priceBasis:'advertised',comparisonOnly:true,
  url:'https://www.aliexpress.us/item/3256801234567890.html',listingId:'3256801234567890',
  checkedAt:iso(-600),expiresAt:iso(300)}
const scheduled={scheduled:true,direction:'CN_US',supplierOnly:false}
const scope={postalCode:'97201',quantity:1,offers:[]}
const reply={query:'cubes',translatedQuery:'travel cubes',currency:'USD',market:'US',
  supplier:{name:'AliExpress',chinaSourcing:scope,listings:[]}}
const prior={...reply,competitors:[{name:'Old seller'}],
  supplier:{...reply.supplier,marketListings:[ad],liveOptions:[{price:1}],generalTax:{amount:0}}}

test('partial refresh keeps a prior matching seller as a dated item only until original expiry',()=>{
  const sku='12000011112222333',url=ad.url+'?sku_id='+sku
  const record={...ad,sku,sourceMethod:'Omkar',variant:'Blue',priceBasis:'regular',newShopper:false,
    shipsFrom:'China',sellerCountry:'CN',shippingMethod:'Air',countryShipping:2,dutyIncluded:true,total:7.45}
  const previous={...prior,supplier:{...prior.supplier,liveOptions:[record]}}
  const menu={deliveryOptions:[{url}]}
  const recent=recentSellerItems(previous,reply,menu,[],now)
  assert.equal(recent.length,1)
  assert.equal(recent[0].url,url)
  for(const name of ['total','countryShipping','dutyIncluded','shippingMethod'])assert.equal(name in recent[0],false)
  const original={pickerOptions:[{url:'other'}],deliveryOptions:[]}
  const merged=withRecentItems(original,recent,now)
  assert.equal(merged.pickerOptions.length,2)
  assert.deepEqual(merged.deliveryOptions,[])
  assert.equal(withRecentItems(menu,recent,now+300000),menu)
  assert.equal(withRecentItems(merged,recent,now),merged)
  assert.deepEqual(recentSellerItems(previous,reply,{},[],now),[])
  for(const change of [{liveOptions:[]},{liveOptions:[{...record,available:false}]},
    {variantChecks:[{...record,newShopper:true}]},{linkChecks:{[ad.url]:{linkStatus:'blocked'}}},
    {chinaSourcing:{...scope,postalCode:'10001'}},{chinaSourcing:{...scope,quantity:2}}]){
    assert.deepEqual(recentSellerItems(previous,{...reply,supplier:{...reply.supplier,...change}},menu,[],now),[])
  }
})

test('expiry of one live SKU or extra ad triggers a price recheck even without a server deadline',()=>{
  const row={checkedAt:iso(-100),expiresAt:iso(120)}
  for(const supplier of [{liveOptions:[row]},{variantChecks:[row]},{deliverySearch:{additionalAds:[row]}}]){
    assert.equal(nextPriceCheck({supplier},now),now+120000)
  }
})

test('early scheduled checks retain only unexpired on-demand ads and their original timestamps',()=>{
  const fresh=retainMarketListings(prior,reply,scheduled,now)
  assert.deepEqual(fresh,{...reply,supplier:{...reply.supplier,marketListings:[ad]}})
  assert.equal(reply.supplier.marketListings,undefined)
  assert.deepEqual(choicesFor(fresh,now),[])
  const again=retainMarketListings(fresh,reply,scheduled,now+299999)
  assert.equal(again.supplier.marketListings[0].checkedAt,ad.checkedAt)
  assert.equal(again.supplier.marketListings[0].expiresAt,ad.expiresAt)
  assert.equal(retainMarketListings(again,reply,scheduled,now+300000),reply)
})

test('manual, restricted and different searches cannot restore another AliExpress sample',()=>{
  for(const opt of [{scheduled:false},{supplierOnly:true},{direction:'US_CN'}]){
    assert.equal(retainMarketListings(prior,reply,{...scheduled,...opt},now),reply)
  }
  for(const diff of [{query:'shoe'},{translatedQuery:'shoes'},{currency:'CNY'},{market:'CN'}]){
    const current={...reply,...diff}
    assert.equal(retainMarketListings(prior,current,scheduled,now),current)
  }
  for(const diff of [{name:'Other'},{chinaSourcing:{...scope,postalCode:'10001'}},
    {chinaSourcing:{...scope,quantity:2}},{marketListings:[]},{marketListings:[{...ad,price:8}]},
    {listings:[{url:ad.url}]},{storefrontOffers:[{url:ad.url+'?sku_id=98765',newShopper:true}]},
    ...['invalid','dead','blocked'].map(linkStatus=>({linkChecks:{[ad.url]:{linkStatus}}}))]){
    const current={...reply,supplier:{...reply.supplier,...diff}}
    assert.equal(retainMarketListings(prior,current,scheduled,now),current)
  }
})

test('market carryover rejects conflicting, ineligible, undated or unsafe advertisements',()=>{
  const check=marketListings=>retainMarketListings({...prior,supplier:{...prior.supplier,marketListings}},reply,scheduled,now)
  assert.equal(check([ad,{...ad,price:0.65}]),reply)
  for(const diff of [{price:0},{price:1.001},{priceBasis:'new-shopper'},{available:false},{newShopper:true},{conditionalPrice:true},{promotion:true},
    {conflict:true},{sourceMethod:'Other'},{currency:'CNY'},{url:'https://example.org/item/3256801234567890.html'},
    {checkedAt:iso(20)},{expiresAt:iso(301)},{expiresAt:null},{comparisonOnly:false}]){
    assert.equal(check([{...ad,...diff}]),reply)
  }
})

test('server schedule and individual expiry use the first deadline for the whole comparison',()=>{
  const body={nextRefreshAt:iso(300),supplier:{expiresAt:iso(420),
    storefrontOffers:[{expiresAt:iso(120)},{expiresAt:iso(210)}],
    listings:[{expiresAt:iso(600)}]},chinaStores:{listings:[{expiresAt:iso(180)}]}}
  assert.equal(nextPriceCheck(body,now),now+120000)
  body.supplier.storefrontOffers=[]
  assert.equal(nextPriceCheck(body,now),now+180000)
  body.nextRefreshAt=iso(90)
  assert.equal(nextPriceCheck(body,now),now+90000)
})

test('past promotions do not force immediate refresh of historical observations',()=>{
  const supplier={refreshStatus:'expired',expiresAt:iso(-5),lastObservedOffers:[{expiresAt:iso(-5)}]}
  assert.equal(nextPriceCheck({supplier,nextRefreshAt:iso(600)},now),now+600000)
  assert.equal(nextPriceCheck({supplier:{}},now),now+3600000)
  assert.equal(nextPriceCheck({supplier:{expiresAt:iso(-1)}},now),now-1000)
})

test('transient errors retry with backoff and respect longer server delays',()=>{
  assert.equal(retryPriceCheck({status:503},0,now),now+60000)
  assert.equal(retryPriceCheck({status:429,retryAfter:400},1,now),now+400000)
  assert.equal(retryPriceCheck({},100,now),now+900000)
  assert.equal(retryPriceCheck({status:403},0,now),null)
})

test('listing-level and expired prices cannot become an exact cost or profit',()=>{
  const row={url:'https://www.aliexpress.us/item/3256806549491565.html',observedAt:iso(-60),
    sourceMethod:'DipScout',referenceUrl:'https://dipscout.com/product/3256806549491565',
    comparisonOnly:true,price:24}
  const supplier={listingPriceChecks:[row,{...row,url:'https://example.com/item/12345'},
    {...row,referenceUrl:'https://dipscout.com.invalid/product/1'},{...row,comparisonOnly:false},
    {...row,observedAt:null}],lastObservedOffers:[{...row,price:10,expiresAt:iso(-30)}],listings:[]}
  assert.deepEqual(listingChecks(supplier),[row])
  assert.deepEqual(choicesFor({supplier},now),[])
})
