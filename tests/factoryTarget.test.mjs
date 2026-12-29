import assert from 'node:assert/strict'
import test from 'node:test'
import {combinedCatalog,replacementTarget,compareFactories,sourcingTarget} from '../src/factoryTarget.js'
import {unitEconomics} from '../src/unitEconomics.js'

const now=Date.now(),checkedAt=new Date(now).toISOString()
const url='https://maker.example/item/37',proof={checkedAt,locator:'product.shippingDetails',url}
const row={title:'Compression set',supplier:'Factory',url,currency:'USD',manufacturerAddressCountry:'CN',
  manufacturerStatus:'manufacturer-declared',manufacturerUrl:'https://maker.example',quantity:1,checkedAt,
  shippingAmount:'2.30',goodsAmount:'8.20',purchaseTaxAmount:'0',totalAmount:'10.50',goodsEvidence:proof,
  freightEvidence:proof,taxEvidence:proof,importEvidence:proof}
const result={supplier:{},analysis:{postalCode:'97201'}}
function scenario(overrides={},inputs={},plan={}) {
  const choice={kind:'delivered',amount:35.99,row:{},...overrides}
  const terms={sale:'25',sellingFeePercent:'12',otherCost:'4',extras:'',quantity:1,margin:'30',...inputs}
  return {choice,choices:[choice],inputs:terms,now,plan,calc:unitEconomics(choice,terms)}
}
const base=scenario()
test('a name or photo starts sourcing with no target or resale assumptions and respects scope',()=>{
  for(const plan of [{query:'travel organizer'},{query:'wireless headphones',photoBasis:'visual category'}]){
    const buying=scenario({}, {sale:'',otherCost:'',sellingFeePercent:''},plan)
    const target=sourcingTarget(buying)
    assert.deepEqual(target,{automatic:true,quantity:1,possible:true,limit:null})
    const found=compareFactories(result,buying,target,{delivery:{postalCode:'97201',matches:[row]}})
    assert.equal(found.best.total,1050)
    assert.equal(found.eligible,false)
    assert.equal(found.room,null)
    assert.equal(sourcingTarget({...buying,plan:{...plan,direction:'US_CN'}}),null)
    assert.equal(sourcingTarget({...buying,plan:{...plan,supplierOnly:true}}),null)
    assert.equal(sourcingTarget({...buying,plan:{...plan,orderQuantity:32}}).quantity,32)
  }
  assert.equal(sourcingTarget(null),null)
})
test('automatic catalog results preserve MOQ and keep supplemental evidence scoped to this lookup',()=>{
  const primary={offers:[],delivery:{mode:'minimum-order',quantity:null},leads:[{url:row.url}]}
  const extra={offers:[row],delivery:{mode:'requested-quantity',quantity:1},directPricing:{offers:[row]}}
  const joined=combinedCatalog(primary,extra)
  assert.equal(joined.delivery.mode,'minimum-order')
  assert.equal(joined.directPricing.offers[0].url,row.url)
  assert.equal(joined.leads.length,0)
  assert.equal(combinedCatalog(joined,extra).offers.length,1)
  assert.equal(primary.offers.length,0)
  assert.equal(primary.leads.length,1)
})
test('AliExpress manufacturer and direct items stay ahead of a cheaper tracker, independent of margin',()=>{
  const track={kind:'tracked',amount:1,row:{url:'https://www.aliexpress.com/item/1234567891.html',
    title:'Press',referenceUrl:'https://tracker.example/item',checkedAt,pageDate:checkedAt.slice(0,10),currency:'USD'}}
  const direct={kind:'direct',amount:6,row:{title:'Press',url:'https://www.aliexpress.com/item/1234567890.html',checkedAt,currency:'USD'}}
  const buying={...base,plan:{query:'press'},choices:[track,direct]}
  assert.equal(compareFactories(result,buying,sourcingTarget(buying)).leads[0].row.url,direct.row.url)
})
const compare=(rows,plan=base,postalCode='97201')=>compareFactories(result,plan,replacementTarget(plan),
  {delivery:{postalCode,matches:rows}})
test('a loss or a positive contribution below target triggers a new search with a conservative unit cap',()=>{
  assert.equal(replacementTarget(base).limit,1050)
  assert.equal(replacementTarget(base).shortfall,2549)
  assert.equal(replacementTarget(base).proceeds,1800)
  assert.equal(replacementTarget(scenario({amount:11})).shortfall,50)
  assert.equal(replacementTarget(scenario({amount:10},{extras:'0'})),null)
  assert.equal(replacementTarget(scenario({amount:10},{extras:'1.11'})).limit,939)
  assert.equal(replacementTarget(scenario({}, {sellingFeePercent:'72'})).possible,false)
  assert.equal(replacementTarget(scenario({}, {},{supplierOnly:true})),null)
  assert.equal(replacementTarget(scenario({}, {},{direction:'US_CN'})),null)
  const sale={...base,transaction:true,resale:{projectedNet:-16.25}}
  assert.equal(replacementTarget(sale).limit,1224)
})
test('a standalone ceiling, a smaller budget and partially known costs are handled separately',()=>{
  assert.equal(replacementTarget(scenario({}, {sale:''},{deliveredLimit:10.50})).limit,1050)
  assert.equal(replacementTarget(scenario({}, {quantity:3,budget:25},{deliveredLimit:10.50})).limit,833)
  assert.equal(replacementTarget(scenario({}, {},{deliveredLimit:11})).limit,1050)
  assert.equal(replacementTarget(scenario({}, {sellingFeePercent:''})).missingSelling,true)
  assert.equal(replacementTarget(scenario({}, {sellingFeePercent:''})).limit,1350)
})
test('only same-ZIP China factory totals qualify, down to the cent',()=>{
  assert.equal(compare([row]).eligible,true)
  assert.equal(compare([row]).room,0)
  const more={...row,shippingAmount:'2.31',totalAmount:'10.51'}
  assert.equal(compare([more]).eligible,false)
  assert.equal(compare([row,more]).best,undefined)
  assert.equal(compare([row],base,'10001').eligible,false)
  for(const changes of [{taxEvidence:null},{purchaseTaxAmount:null},{importEvidence:null},{freightEvidence:null},
    {minOrderQuantity:2},{quantity:2},{currency:'CNY'},{promotion:true},{manufacturerAddressCountry:null,countryOfOrigin:'CN'},
    {manufacturerStatus:'factory-unconfirmed'},{shippingAmount:'0'},{expiresAt:checkedAt},{conflict:true},
    {goodsEvidence:null},{checkedAt:new Date(now-13*3600000).toISOString()}]){
    assert.equal(compare([{...row,...changes}]).best,undefined,JSON.stringify(changes))
  }
  assert.equal(compare([row],scenario({}, {},{photoBasis:'visual category'})).eligible,false)
})
test('a bundled quote needs evidence of included charges and a total for the full order',()=>{
  const bundle={...row,quantity:3,shippingIncluded:true,purchaseTaxIncluded:true,shippingAmount:null,
    totalEvidence:proof,goodsAmount:'28',totalAmount:'31.50'}
  const plan=scenario({}, {quantity:3})
  assert.equal(compare([bundle],plan).eligible,true)
  assert.equal(compare([{...bundle,totalEvidence:null}],plan).eligible,false)
  assert.equal(compare([{...bundle,totalAmount:'31.51'}],plan).eligible,false)
  assert.equal(compare([{...bundle,purchaseTaxIncluded:false}],plan).eligible,false)
})
test('item trackers and wholesale tiers can only appear as leads',()=>{
  const item={kind:'tracked',amount:3.49,row:{checkedAt,title:'Travel cubes',url:'https://www.aliexpress.com/item/1234567890.html',
    pageDate:checkedAt.slice(0,10),currency:'USD',referenceUrl:'https://tracker.example/item'}}
  const b={...base,choices:[item]}
  const r=compareFactories(result,b,replacementTarget(b),{priceGuides:[{url,title:'Cubes',recordLocator:'FOB',priceLow:2.2,
    priceHigh:6.8,checkedAt,minOrderQuantity:500,currency:'USD'}]})
  assert.equal(r.eligible,false)
  assert.equal(r.leads[0].role,'AliExpress tracker')
  assert.equal(replacementTarget(b).limit-r.leads[0].low,701)
  assert.equal(r.leads[1].qty,500)
})
