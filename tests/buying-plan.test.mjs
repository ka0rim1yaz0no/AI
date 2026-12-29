import test from 'node:test'
import assert from 'node:assert/strict'
import {bestCostChoice,choicesFor,marginPlan,retailFor,saleEvidence,recentSale} from '../src/buyingPlan.js'
import {unitEconomics} from '../src/unitEconomics.js'

const time=Date.parse('2026-12-12T15:00:00Z')
const checkedAt=new Date(time).toISOString()
const offer=(n,price,extra={})=>({title:'Example '+n,url:'https://www.aliexpress.com/item/10050052524567'+n+'.html',checkedAt,price,...extra})
const tracked=offer(5,3.49,{referenceUrl:'https://tracker.example/offer',pageDate:'2026-12-10'})
const cn=offer(7,6,{storeLocation:{seller:'Supplier',country:'CN',recordUrl:'https://supplier.example/contact',recordLocator:'Address',checkedAt},
  marketplace:'Shopify',url:'https://supplier.example/items/set',seller:'Supplier',shippingPostalCode:'97201',shippingLocator:'Standard',
  taxEvidence:{recordLocator:'Domestic',recordUrl:'https://tax.example/rate'},salesTax:0,shippingEstimate:2,priceWithTax:8,
  dutyEvidence:{checkedAt,recordLocator:'Duty',recordUrl:'https://supplier.example/shipping'},dutyTreatment:'included',
  deliveredEstimate:8,expiresAt:new Date(time+600000).toISOString()})
test('Never turn promos, stale or conflicting price records into an order',()=>{
  const stale=offer(2,1,{expiresAt:checkedAt}), dead=offer(3,1)
  const supplier={listings:[offer(1,.5,{newShopper:true}),stale,dead],
    priceReferences:[tracked,offer(4,1,{...tracked,conflict:true})],linkChecks:{[dead.url]:{linkStatus:'dead'}}}
  assert.deepEqual(choicesFor({supplier},time).map(c=>c.amount),[3.49])
  assert.deepEqual(choicesFor({supplier},time+3600000),[])
  assert.deepEqual(choicesFor({supplier:{feed:'export',listings:[offer(1,1)]}},time),[])
})
test('Independent price bases, delivered status and price evidence',()=>{
  const result={supplier:{listings:[offer(3,8.75),offer(4,4.5)],priceReferences:[tracked]},chinaStores:{quantity:1,postalCode:'97201',listings:[cn]}}
  assert.deepEqual(choicesFor(result,time).map(c=>[c.kind,c.amount]),[['direct',4.5],['direct',8.75],['tracked',3.49],['delivered',8]])
  result.chinaStores.listings=[{...cn,deliveredEstimate:6}]
  assert.equal(choicesFor(result,time).at(-1).kind,'subtotal')
  assert.ok(!choicesFor(result,time+610000).some(c=>c.row.seller))
})

test('Cost the actual delivery option, preserve the AliExpress price as a separate choice',()=>{
  const eligible={...cn,shipsFromCountry:'CN',dispatchEvidence:{recordLocator:'eligible CN dispatch'}}
  const other={...cn,price:4,priceWithTax:6,deliveredEstimate:6,url:'https://supplier.example/items/other'}
  const result={supplier:{priceReferences:[tracked]},chinaStores:{quantity:1,postalCode:'97201',listings:[eligible,other]},
    resaleEvidence:{byOffer:{}}}
  const choices=choicesFor(result,time)
  assert.equal(choices[0].amount,3.49)
  const choice=bestCostChoice(result,choices,{},null,time)
  assert.equal(choice.amount,8)
  assert.equal(bestCostChoice(result,choices,{photoBasis:true},null,time).kind,'tracked')
  const sale={priceRole:'marketplace-completed-sale',saleMarketType:'consumer-resale',transactionId:'test',
    quantity:1,packQuantity:1,country:'US',saleState:'completed',priceBasis:'item-only',amount:'13.00',currency:'USD',
    status:'sourced',recordUrl:'https://seller.example/sale',recordLocator:'sold',checkedAt,observationDate:'2026-12-08'}
  assert.equal(recentSale(sale,time),true)
  assert.equal(recentSale({...sale,observationDate:'2025-12-08'},time),false)
  const pair={sale,landed:'8.00',postalCode:'97201'}
  result.resaleEvidence.byOffer[cn.url]=pair
  const selected={...choice,row:{...choice.row,packQuantity:1}}
  assert.equal(saleEvidence(result,selected,{},null,time).sale.amount,'13.00')
  assert.equal(saleEvidence(result,selected,{photoBasis:true},null,time),null)
  assert.equal(saleEvidence(result,selected,{},null,time+600000),null)
  assert.equal(saleEvidence(result,selected,{},{evidenceConflicts:[{status:'unresolved'}]},time),null)
  pair.postalCode='90210'
  assert.equal(saleEvidence(result,selected,{},null,time),null)
  pair.postalCode='97201'
  pair.landed='7.99'
  assert.equal(saleEvidence(result,selected,{},null,time),null)
})

test('A margin target never becomes an expense and incomplete costs cannot create a net',()=>{
  const input={sale:25,margin:30,sellingFeePercent:12,otherCost:4,quantity:1}
  const cost={kind:'delivered',amount:35.99}
  const calc=unitEconomics(cost,input)
  assert.equal(calc.afterCharges,-17.99)
  assert.equal(calc.contribution,null)
  assert.equal(calc.room,-25.49)
  assert.equal(unitEconomics(cost,{...input,margin:10}).afterCharges,-17.99)
  assert.equal(unitEconomics(cost,{...input,otherCost:''}).afterCharges,null)
  assert.equal(unitEconomics({kind:'tracked',amount:3.49},input).afterCharges,null)
})
test('Use a matched package even when a cheaper unrelated product is listed',()=>{
  const result={competitors:[{name:'Shopify',status:'results',listings:[offer(1,2),offer(2,30)]}]}
  assert.equal(retailFor(result,{row:tracked},time).matched,false)
  const selected={row:tracked}
  result.retailMatches={[tracked.url]:offer(2,30).url}
  assert.equal(retailFor(result,selected,time).offer.price,30)
  assert.equal(retailFor(result,selected,time+600000).offer,undefined)
})
test('Costs are capped and minimum resale is rounded up, preserving missing inputs',()=>{
  assert.deepEqual(marginPlan(3.49,25,30,500,20),{minimum:4.99,ceiling:17.5,room:14.01,perUnit:25})
  assert.deepEqual(marginPlan(null,19.99,20,100,3),{minimum:null,ceiling:15.99,room:null,perUnit:33.33})
  assert.equal(marginPlan(29,'',0).minimum,29)
  assert.equal(marginPlan(29,'',0).room,null)
  assert.equal(marginPlan(29,20,50).room,-19)
  for (const value of [undefined,'',-1,100,'0.001']) assert.equal(marginPlan(30,20,value),null)
  assert.equal(marginPlan(1,'0',20),null)
})

test('Prefer similar packs and models without attributing a completed sale',()=>{
  for (const [base,wrong,near] of [
    ['Handheld manual coffee grinder','Electric coffee grinder','Travel manual coffee grinder'],
    ['Keyboard F75','Keyboard F87','New F75 gaming keyboard'],
    ['Ceramic cup','Plastic cup','Ceramic travel cup'],
  ]) {
    const choice={row:offer(0,12,{title:base})}
    const result={competitors:[{name:'Shopify',status:'results',listings:[offer(1,3,{title:wrong}),offer(2,38,{title:near})]}]}
    const selection=retailFor(result,choice,time)
    assert.equal(selection.offer.title,near)
    assert.equal(selection.matched,false)
  }
})
