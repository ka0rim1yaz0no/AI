import test from 'node:test'
import assert from 'node:assert/strict'
import {checkoutTargets} from '../src/checkoutTargets.js'
import {checkoutComparison,tiedCheckout} from '../src/checkoutComparison.js'
import {mainlandBoard} from '../src/priceBoard.js'
import {summary} from '../checkout-extension/guard.js'
import {rememberCheckout,recentCheckout,forgetCheckout} from '../src/checkoutMemory.js'
const now=Date.parse('2026-10-05T12:00Z')
test('an equally priced item from the same store cannot displace an active SKU on refresh',()=>{
  const expected={url:'a',sku:'first',price:12,quantity:1,postalCode:'97201',seller:'Same store',
    variant:'Blue',title:'Set of cups',shipsFromCountry:'CN'}
  const original={expected,route:'Postal',shipping:0,covered:false}
  const selected={target:original,group:'cups',tier:2,value:12}
  const other={...selected,target:{...original,expected:{...expected,url:'b',sku:'second'}}}
  assert.equal(tiedCheckout([other,selected],original),selected)
  assert.equal(tiedCheckout([other],original),undefined)
  for(const change of [{tier:0},{value:11},{group:'plates'}])
    assert.equal(tiedCheckout([{...other,...change},selected],original),undefined)
  for(const change of [{price:11},{seller:'Other'},{title:'Other'},{quantity:2},{postalCode:'01001'},{variant:'Blue large'}])
    assert.equal(tiedCheckout([other,selected],{...original,expected:{...expected,...change}}),undefined)
  for(const change of [{route:'Different'},{shipping:2},{covered:true},{excluded:true}])
    assert.equal(tiedCheckout([other,selected],{...original,...change}),undefined)
})
const row={sku:'12345678901234',store:'A store',variant:'Blue XL',title:'Travel mug',
  url:'https://www.aliexpress.com/item/12345678901234.html',price:5.17,
  checkedAt:new Date(now-5000).toISOString(),expiresAt:new Date(now+30000).toISOString(),
  priceBasis:'regular',sourceMethod:'Omkar',sellerCountry:'CN',newShopper:false,currency:'USD',shipsFrom:'China'}
const supplier={chinaSourcing:{quantity:1,postalCode:'97201'},liveOptions:[row]}
const valid=checkoutTargets(supplier,null,now)[0]?.expected

test('verified regular checkouts outrank cheaper subtotals, rerank on expiry and require tax evidence',()=>{
  const other={...row,sku:'12345678901239',store:'Second Store',price:7.5,
    url:'https://www.aliexpress.com/item/12345678901239.html'}
  const targets=checkoutTargets({...supplier,liveOptions:[row,other]},null,now)
  const [cheap,second]=targets
  const compare=(clock=now)=>checkoutComparison(targets,null,clock)
  const evidence={ok:true,method:'tab',quantity:1,postalCode:'97201',importIncluded:true,duty:null,
    shipping:1.50,item:7.50,total:9,tax:null}
  try{
    rememberCheckout(second,evidence,now)
    assert.equal(compare().complete,0,'absence of a tax line alone is insufficient')
    rememberCheckout(second,{...evidence,tax:0},now)
    assert.equal(compare().complete,1)
    assert.equal(compare().entries[0].target,second)
    rememberCheckout(cheap,{...evidence,item:5.17,tax:0,shipping:5,total:10.17},now)
    assert.equal(compare().complete,2)
    assert.equal(compare().entries[0].confirmed.total,9)
    second.expiry=now+5000
    assert.equal(compare().until,now+5000)
    assert.equal(compare(now+5001).entries[0].confirmed.total,10.17)
    assert.equal(compare(now+30001).entries.length,0)
  }finally{targets.forEach(forgetCheckout)}
})

test('the selected variant is reachable even without a tariff line or a shipping amount',()=>{
  assert.equal(valid.url,row.url+'?sku_id='+row.sku)
  assert.equal(valid.postalCode,'97201')
  assert.equal(valid.variant,row.variant)
  const other={...row,sku:'12345678901236',variant:'Green S',price:9.5}
  assert.deepEqual(checkoutTargets({...supplier,liveOptions:[row,other]},{quote:other},now).map(t=>t.expected.sku),[other.sku,row.sku])
})
test('expired, conflicting, promotional, non-China and unsafe targets cannot start a check',()=>{
  for(const bad of [{expiresAt:new Date(now).toISOString()},{store:''},{newShopper:true},{dutyConflict:true},
    {sellerCountry:'US'},{shipsFrom:'Japan'},{sku:'bad'},{priceBasis:'welcome'},{url:'https://other.example'},
    {url:row.url+'?sku_id=9999999999999'},{currency:'EUR'}]){
    assert.deepEqual(checkoutTargets({...supplier,liveOptions:[{...row,...bad}]},null,now),[])
  }
  assert.deepEqual(checkoutTargets(supplier,{postalCode:'10001'},now),[])
  assert.deepEqual(checkoutTargets({...supplier,liveOptions:[row,{...row,price:4.44}]},null,now),[])
})
test('a verified China storefront works independently of an API quota',()=>{
  const record={recordUrl:'https://example.org/seller',recordLocator:'Location',checkedAt:row.checkedAt}
  const offer={...row,sourceMethod:undefined,url:valid.url,seller:row.store,role:'store',shipsFromCountry:'CN',
    storeLocation:{...record,country:'CN',seller:row.store},dispatchEvidence:record}
  const targets=()=>checkoutTargets({chinaSourcing:{...supplier.chinaSourcing,offers:[offer]}},null,now)
  assert.deepEqual(targets()[0].expected,valid)
  offer.url=row.url+'?sku_id=1000000000000'
  assert.deepEqual(targets(),[])
  offer.url=valid.url
  delete offer.dispatchEvidence
  assert.deepEqual(targets(),[])
})

test('only reconciled numeric totals can return to the matching report',()=>{
  const result={ok:true,item:5.17,shipping:2.07,total:7.24,tax:null,duty:null,importIncluded:true,quantity:1,postalCode:null}
  assert.deepEqual(summary({...result,extra:'ignored'},valid),result)
  for(const conflict of [{shipping:null},{total:9},{postalCode:'12345'},{quantity:5},{importIncluded:false},{duty:0}]){
    assert.equal(summary({...result,...conflict},valid).ok,false)
  }
})

test('selects an available fresh ZIP delivery quote only for the matching SKU and seller',()=>{
  const proof={recordUrl:'https://example.org/sku',recordLocator:'shipping',checkedAt:row.checkedAt}
  const q={...row,seller:row.store,url:valid.url,role:'store',storeLocation:{...proof,seller:row.store,country:'CN'},
    shipsFromCountry:'CN',dispatchEvidence:proof,quantity:1,shippingPostalCode:'97201',shippingLocator:'shipping',
    taxEvidence:proof,freightEvidence:proof,dutyEvidence:proof,shippingEstimate:1.25,salesTax:0,duty:0.6,total:7.02}
  const test=change=>checkoutTargets({...supplier,chinaSourcing:{...supplier.chinaSourcing,offers:[{...q,...change}]}},null,now)[0]?.quote
  assert.equal(test({}).total,7.02)
  const published={dutyIncluded:true,duty:undefined,goodsEvidence:proof,publishedDelivery:true,variant:'SKU '+q.sku,total:6.42}
  assert.equal(test(published).total,6.42)
  assert.equal(test({dutyIncluded:true,duty:null,total:6.42}).total,6.42)
  assert.equal(test({dutyIncluded:true,duty:0,total:6.42}).total,6.42)
  for(const delta of [{shippingPostalCode:'97202'},{total:7.01},{sku:'1000000999999'},{seller:'Other'},{taxEvidence:null},
    {price:5.18},{quantity:2},{shippingEstimate:undefined},{...published,dutyEvidence:undefined},
    {dutyIncluded:true},{duty:null,total:6.42},{dutyConflict:true},{dutyIncluded:'false',duty:null,total:6.42},
    {...published,duty:0.6},{...published,dutyExcluded:true},{...published,dutyConflict:true}]){
    assert.equal(test(delta),undefined)
  }
})
test('checkout memory isolates changes in duty coverage and drops contradictory charges',()=>{
  const [unknown]=checkoutTargets(supplier,null,now)
  const included={...unknown,covered:true}
  const excluded={...unknown,excluded:true}
  const prepaid={ok:true,method:'tab',item:5.17,shipping:1.02,total:6.19,tax:0,importIncluded:true,
    duty:null,quantity:1,postalCode:'97201'}
  const charged={...prepaid,importIncluded:false,duty:2.10,total:8.29}
  try{
    rememberCheckout(unknown,prepaid,now)
    assert.equal(recentCheckout(unknown,now).total,6.19)
    assert.equal(recentCheckout(included,now),null)
    assert.equal(recentCheckout(excluded,now),null)
    rememberCheckout(included,prepaid,now)
    rememberCheckout(excluded,charged,now)
    assert.equal(recentCheckout(included,now).total,6.19)
    assert.equal(recentCheckout(excluded,now).total,8.29)
    rememberCheckout(included,charged,now)
    rememberCheckout(excluded,prepaid,now)
    assert.equal(recentCheckout(included,now),null)
    assert.equal(recentCheckout(excluded,now),null)
    assert.equal(recentCheckout(unknown,now).total,6.19)
  }finally{[unknown,included,excluded].forEach(forgetCheckout)}
})
test('recent tab results cannot cross seller, buyer ZIP, shipping, price, quantity or lifetime',()=>{
  const t={...checkoutTargets(supplier,null,now)[0],expiry:now+3600000}
  const r={ok:true,method:'tab',item:5.17,shipping:1.02,total:6.19,tax:null,importIncluded:true,duty:null,quantity:1,postalCode:'97201'}
  for(const change of [{method:'paste'},{postalCode:null},{postalCode:'97202'},{total:3.99}]){
    rememberCheckout(t,{...r,...change},now)
    assert.equal(recentCheckout(t,now),null)
  }
  rememberCheckout(t,{...r,notes:'ignore'},now)
  assert.equal(recentCheckout(t,now+1).total,6.19)
  assert.equal(recentCheckout(t,now+1).notes,undefined)
  for(const change of [{seller:'Store B'},{postalCode:'97202'},{price:10},{quantity:2}]){
    assert.equal(recentCheckout({...t,expected:{...t.expected,...change}},now),null)
  }
  assert.equal(recentCheckout({...t,shipping:0},now),null)
  assert.equal(recentCheckout(t,now+900000),null)
  forgetCheckout(t)
  assert.equal(recentCheckout(t,now+5),null)
})

const us='https://www.aliexpress.us/item/3256801234567890.html'
const globalItem='https://www.aliexpress.com/item/1005001234567890.html'
const live={...row,url:us,globalUrl:globalItem,shippingCountry:'US',countryShipping:1.46}
const record={checkedAt:row.checkedAt,recordUrl:'https://example.org/merchant',recordLocator:'SKU delivery'}
function offer(change={}){
  return {title:'Travel mug family',sku:row.sku,variant:'SKU '+row.sku,url:globalItem+'?sku_id='+row.sku,
    storeLocation:{...record,seller:row.store,country:'CN'},seller:row.store,role:'store',shipsFromCountry:'CN',
    priceBasis:'regular',currency:'USD',price:row.price,quantity:1,shippingPostalCode:'97201',checkedAt:row.checkedAt,
    publishedDelivery:true,dutyIncluded:true,salesTax:0,shippingEstimate:1.25,total:6.42,shippingLocator:'Rate for 97201',
    dutyEvidence:record,taxEvidence:record,goodsEvidence:record,freightEvidence:record,dispatchEvidence:record,...change}
}
const find=(offers,liveOptions=[],extra={})=>checkoutTargets({
  chinaSourcing:{postalCode:'97201',quantity:1,offers},liveOptions,...extra
},null,now)

test('standalone seller-published SKU terms work without the live option feed',()=>{
  const q=offer({freightEvidence:{...record,expiresAt:new Date(now+20000).toISOString()}})
  const [t]=find([q])
  assert.equal(t.publishedOnly,true)
  assert.equal(t.expected.url,q.url)
  assert.equal(t.expected.variant,'SKU '+row.sku)
  assert.equal(t.quote,q)
  assert.equal(t.expiry,now+20000)
  for(const bad of [
    {sku:''},{url:globalItem},{url:q.url+'&seller=another'},{url:globalItem+'?sku_id=12345678901231'},
    {variant:'SKU 12345678901231'},{total:null},{shippingPostalCode:'97202'},{quantity:2},{dutyIncluded:false},
    {freightEvidence:null},{goodsEvidence:null},{checkedAt:new Date(now-3600000).toISOString()},
    {dutyEvidence:{...record,expiresAt:new Date(now-100).toISOString()}}
  ])assert.deepEqual(find([offer(bad)]),[])
})

test('seller skuId and sku_id selectors match the same exact SKU, including the regional alias',()=>{
  const url=globalItem+'?skuId='+row.sku
  const linked=offer({url})
  const direct=offer().url
  assert.equal(find([linked])[0].expected.url,direct)
  assert.equal(find([linked],[live])[0].quote,linked)
  for(const bad of [url+'&sku_id='+row.sku,url+'0',url+'#other',url+'&other=2']){
    assert.deepEqual(find([offer({url:bad})]),[])
  }
  for(const blocked of [direct,url,globalItem]){
    assert.deepEqual(find([linked],[],{linkChecks:{[blocked]:{linkStatus:'blocked'}}}),[])
  }
})

test('quantity-specific published tiers cannot be carried to a different order',()=>{
  const q=offer({quantity:3,priceBasis:undefined,total:16.76})
  const findTier=qty=>checkoutTargets({chinaSourcing:{postalCode:'97201',quantity:qty,offers:[q]}},null,now)
  const [t]=findTier(3)
  assert.equal(t.publishedOnly,true)
  assert.equal(t.expected.quantity,3)
  assert.equal(t.quote,q)
  assert.deepEqual(findTier(1),[])
  q.priceBasis='welcome'
  assert.deepEqual(findTier(3),[])
})

test('a verified US/global pair binds the published charges to the exact live option',()=>{
  const q=offer()
  const [t,...others]=find([q],[live])
  assert.deepEqual(others,[])
  assert.equal(t.expected.url,us+'?sku_id='+row.sku)
  assert.equal(t.expected.variant,row.variant)
  assert.equal(t.expected.title,row.title)
  assert.equal(t.quote,q)
  assert.equal(t.quote.shippingEstimate,1.25)
  assert.equal(t.shipping,1.46,'US-wide and ZIP shipping remain separate')
  assert.equal(t.expiry,Date.parse(row.expiresAt))
  assert.ok(!t.publishedOnly)
})

test('no alias inference, seller substitution, sibling option, or incompatible price',()=>{
  const otherSku='12345678901232'
  const sibling=offer({url:globalItem+'?sku_id='+otherSku,sku:otherSku,variant:'SKU '+otherSku})
  const otherStore=offer({seller:'B store',storeLocation:{...record,seller:'B store',country:'CN'}})
  for(const q of [sibling,otherStore,offer({price:6.17,total:7.42}),offer({variant:'Green'}),
    offer({quantity:2,total:11.59}),offer({shippingPostalCode:'10001'})]){
    assert.ok(!find([q],[live]).some(t=>t.quote))
  }
  const noAlias=find([offer()],[{...live,globalUrl:undefined}])
  assert.equal(noAlias.find(t=>t.expected.url.startsWith(us)).quote,undefined)
  assert.equal(noAlias.find(t=>t.expected.url.startsWith(globalItem)).publishedOnly,true)
  const expired=find([offer()],[{...live,expiresAt:new Date(now-500).toISOString()}])
  assert.equal(expired.length,1)
  assert.equal(expired[0].publishedOnly,true)
  assert.equal(expired[0].expected.url,offer().url)
  const blocked={linkChecks:{[globalItem]:{linkStatus:'blocked'}}}
  assert.ok(!find([offer()],[live],blocked).some(t=>t.quote))
})

test('conflicting seller charges or a non-unique alias cannot establish a total',()=>{
  const unknown=offer({shippingEstimate:2.25,total:7.42})
  assert.deepEqual(find([offer(),unknown]),[])
  assert.equal(find([offer(),unknown],[live])[0].quote,undefined)
  const otherUs={...live,url:'https://www.aliexpress.us/item/3256801234567891.html'}
  const otherGlobal={...live,globalUrl:'https://www.aliexpress.com/item/1005001234567891.html'}
  assert.ok(!find([offer()],[live,otherUs]).some(t=>t.quote))
  assert.ok(!find([offer()],[live,otherGlobal]).some(t=>t.quote))
})

test('ambiguous live services cannot win on source order, distinct verified ZIP services can compete',()=>{
  const cheaper={...live,countryShipping:0}
  for(const rows of [[live,cheaper],[cheaper,live]]){
    assert.equal(find([],rows).length,0)
    assert.equal(find([offer()],rows)[0].quote.total,6.42)
  }
  const standard=offer({shippingService:'Standard'})
  const fast=offer({shippingService:'Express',shippingEstimate:5,total:10.17})
  assert.equal(find([fast,standard],[live])[0].quote,standard)
  assert.equal(find([fast,{...standard,shippingService:'Express'}],[live])[0].quote,undefined)
})

test('a cheaper sibling in a shared listing cannot answer an explicit variant request',()=>{
  for(const [query,title,exact,wrong] of [
    ['FNIRSI HS-02A-B','FNIRSI HS-02A-B HS-02A-C','HS02A-B / US plug','HS-02A-C / US plug'],
    ['Example XY-22A-B','Example XY-22A-B','XY-22A-B','XY-22A-B-100W'],
    ['Example XY-22A-B','Example XY-22A-B','XY-22A-B','XY-22A-B EU plug'],
    ['Example XY-22A-B','Example XY-22A-B','XY-22A-B','XY-22A-B / XY-22A-C'],
    ['Backpack Navy 35L','Backpack Navy 35L / Red 15L','Navy 35 L','Red 15 L'],
    ['Blue 6 pcs packing cubes','Blue packing cubes','6pcs Blue','Blue 3pcs'],
    ['Blue 6 pcs packing cubes','Blue packing cubes','6pcs Blue','Blue 6 packs'],
    ['64GB memory card','Memory card 64 GB or 128 GB','64 GB','128GB'],
    ['Grey shirt XL','Grey shirt XL or XXL','Gray XL','Gray XXL']
  ]){
    const rows=[{...live,title,variant:wrong,price:1,sku:'12345678901231'},{...live,title,variant:exact}]
    const targets=find([],rows,{variantQuery:query})
    assert.deepEqual(targets.map(t=>t.expected.variant),[exact],query+' vs '+wrong)
  }
})

test('published SKU placeholders need a corroborated selection for an exact bundle',()=>{
  const selected={...live,title:'Example XY-22A kit',variant:'XY-22A-B / US plug'}
  const q=offer({title:'Example XY-22A kit'})
  const source={variantQuery:'Example XY-22A-B',chinaSourcing:{postalCode:'97201',quantity:1,offers:[q]}}
  const board=(...liveOptions)=>mainlandBoard({...source,liveOptions},now)
  assert.equal(board().cheapest,undefined)
  assert.equal(board({...selected,variant:'XY-22A-C'}).cheapest,undefined)
  assert.equal(board({...selected,price:1}).cheapest,undefined)
  assert.equal(board(selected).cheapest.variant,selected.variant)
  assert.equal(board(selected).cheapest.total,q.total)
  assert.equal(board(selected).cheapest.url,us+'?sku_id='+row.sku)
})

test('delivered ranking cannot resurrect a conflicting, out-of-stock or wrong-SKU quote',()=>{
  const board=(...offers)=>mainlandBoard({chinaSourcing:{postalCode:'97201',quantity:1,offers}},now)
  for(const delta of [{dutyConflict:true},{inStock:false},{stock:0},{condition:'used'},{sellerCountry:'HK'},
    {shippingCountry:'GB'},{originCountry:'US'},{priceBasis:'welcome'},{matchScope:'family'},
    {url:globalItem+'?sku_id=12345678901231'},{url:offer().url+'&skuId='+row.sku}]){
    assert.equal(board(offer(delta)).cheapest,undefined,JSON.stringify(delta))
  }
  assert.equal(board(offer(),offer({shippingEstimate:2.25,total:7.42})).cheapest,undefined)
})

test('full ZIP totals precede item plus US shipping, then items lacking shipping',()=>{
  const unavailable={...live,price:1,countryShipping:undefined,sku:'12345678901232'}
  const highFreight={...live,price:2,countryShipping:5,sku:'12345678901233'}
  const lowFreight={...live,price:3,countryShipping:0,sku:'12345678901234'}
  const exact={...live,sku:'12345678901235'}
  const q=offer({sku:exact.sku,variant:'SKU '+exact.sku,url:globalItem+'?sku_id='+exact.sku})
  const rows=find([q],[unavailable,highFreight,lowFreight,exact])
  assert.deepEqual(rows.map(t=>t.expected.sku),[exact.sku,lowFreight.sku,highFreight.sku,unavailable.sku])
  assert.equal(rows[0].quote,q)
  assert.ok(rows.slice(1).every(t=>!t.quote))
})
