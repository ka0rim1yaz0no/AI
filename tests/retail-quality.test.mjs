import test from 'node:test'
import assert from 'node:assert/strict'
import {retailFor} from '../src/buyingPlan.js'
import {retailBoard,retailSample} from '../src/retailSample.js'

const checkedAt='2026-12-15T04:00:00Z'
const now=Date.parse(checkedAt)
const product={title:'Travel bag B29',packQuantity:1,countBasis:'pack',brand:'Travel',color:'Blue',condition:'new'}
const source={row:{...product,price:30,url:'https://maker.example/products/bag?variant=10',seller:'Maker'}}
const offer=(extra={})=>({...product,checkedAt,seller:'Independent',url:'https://shop.example/products/bag',price:42,...extra})
const market=(listings,extra={})=>({
  competitors:[{name:'Shopify',status:'results',listings,...extra}],
  retailMatches:{[source.row.url]:listings[0].url},
})

test('Only a fresh independent ask may populate the buying plan and seller sample',()=>{
  const alt=offer({seller:'Another',price:45,url:'https://another.example/item/42'})
  for (const bad of [
    {seller:'Maker Official Store'},{url:'https://www.maker.example/products/bag?variant=11'},
    {retailLinkStatus:'blocked'},{retailLinkStatus:'invalid'},{retailLinkStatus:'dead'},
    {couponRequired:true},{available:false},{expiresAt:checkedAt},{conflict:true},{disputed:true},
    {currency:'CNY'},{market:'CA'},{price:1.001},{title:'Travel bag B29 first order'},{condition:'used'},
  ]) {
    const input=market([offer(bad),alt])
    const {offer:row,matched}=retailFor(input,source,now)
    assert.equal(row?.url,alt.url,JSON.stringify(bad))
    assert.equal(matched,false)
    assert.deepEqual(retailSample(input,source,now).rows.map(r=>r.url),[alt.url])
  }
  for (const extra of [{linkChecks:{[offer().url]:{linkStatus:'blocked'}}},{feed:'export'},{currency:'CAD'}]) {
    assert.equal(retailFor(market([offer()],extra),source,now).offer,undefined)
  }
  assert.equal(retailFor(market([offer()]),source,now+600000).offer,undefined)
})

test('Variant conflicts can provide context but cannot auto-fill a resale price',()=>{
  for (const change of [
    {color:'red'},{color:null},{brand:'Other'},{countBasis:'piece'},{packQuantity:2},
    {size:'6.5'},{bundleKey:'bag-and-cables'},{gtin:'1234567890123'},{title:'Travel bag B28'},
  ]) {
    const {offer:row,matched}=retailFor(market([offer(change)]),source,now)
    assert.equal(matched,false,JSON.stringify(change))
    assert.equal(row?.price,42)
  }
  const input=market([offer({seller:''})])
  assert.equal(retailFor(input,source,now).matched,false)
  assert.equal(retailFor(input,null,now).offer,undefined)
  assert.equal(retailSample(input,source,now).count,0)
})

test('One seller can have many variants without losing the eligible exact ask',()=>{
  const input=market([offer(),offer({price:18,url:'https://shop.example/products/bag?variant=11',color:'Red'})])
  const initial=structuredClone(input)
  const {matched,offer:row}=retailFor(input,source,now)
  assert.equal(matched,true)
  assert.equal(row.price,42)
  assert.equal(retailSample(input,source,now).median,42)
  assert.deepEqual(input,initial)
})

test('Distinct printed capacities and bundle types cannot skew a comparable price range',()=>{
  const bag={row:{...source.row,title:'B29 travel bag 22 L'}}
  const input=market([
    offer({title:'B29 travel bag 12L',price:9}),
    offer({title:'B29 travel bag 22L bundle',price:11,url:'https://shop.example/products/combo'}),
    offer({title:'B29 travel bag 22.0L',price:20,url:'https://shop.example/products/regular'}),
  ])
  assert.equal(retailFor(input,bag,now).offer.price,20)
  assert.equal(retailSample(input,bag,now).median,20)
  const alt=retailFor(market([offer({title:'B29 travel bag 12L'})]),bag,now)
  assert.equal(alt.matched,false)
  assert.equal(alt.different,true)
})

test('A conflicting price or an alias of the supplier cannot reappear as a comparable',()=>{
  const conflict=market([offer(),offer({url:offer().url+'?utm_source=alternate',price:30})])
  const alias=market([offer(),offer({url:'https://maker.example/products/green',color:'Green'})])
  for (const input of [conflict,alias]) {
    assert.equal(retailFor(input,source,now).offer,undefined)
    assert.equal(retailSample(input,source,now).count,0)
  }
})

const ebay=(n,title,price,fields={})=>({title,price,checkedAt,url:'https://www.ebay.com/itm/'+(987600000000+n),...fields})
const lookup=(query,listings)=>({query,competitors:[{name:'eBay',status:'results',checkedAt,listings}]})

test('A full model and plug remain required without an active supplier quote',()=>{
  const query='Acme AX-35A-B US plug'
  const selected={row:{title:query,url:'https://maker.example/products/kit'}}
  const right=ebay(1,'Acme AX35A-B / Plug Type: US',34,{seller:'Verified seller'})
  const wrong=['Acme AX-35A-B case only US plug','Acme AX-35A-B US plug replacement','Acme AX-35A-B EU plug',
    'Acme AX-35A-C US plug','Acme AX-35A-B-100W US plug','Acme AX-35A-B / AX-35A-C US plug',
    'Acme AX-35A-B US plug or EU plug','Acme AX-35A-B EU/US plug','Acme AX-35A-B','Acme AX-35A US plug'].map((title,i)=>ebay(10+i,title,1,{seller:'More'}))
  const data=lookup(query,[...wrong,right])
  for(const base of [selected,null]){
    assert.equal(retailFor(data,base,now).offer?.price,34)
    assert.equal(retailSample(data,base,now).low,34)
  }
  assert.deepEqual(retailBoard(data,now).map(r=>r.price),[34])
  assert.equal(retailSample(lookup('',[...wrong,right]),selected,now).low,34)
})

test('The listing board keeps independent pack choices visible until the query names a pack',()=>{
  const offers=[ebay(1,'Coffee mugs set of 6',20,{packQuantity:6}),ebay(2,'Coffee mugs 3-pack',12,{packQuantity:3}),
    ebay(3,'Coffee mugs single',7,{packQuantity:1})]
  assert.deepEqual(retailBoard(lookup('coffee mugs',offers),now).map(r=>r.price),[7,12,20])
  const bad=[ebay(4,'Coffee mugs 3-6 pack',3),ebay(5,'Coffee mugs 3-pack',4,{packQuantity:6})]
  assert.deepEqual(retailBoard(lookup('6 Coffee mugs set of 6',[...offers,...bad]),now).map(r=>r.price),[20])
  const wipes=[ebay(1,'Make up remover 30 wipes',6),ebay(2,'Makeup remover 15 wipes',3)]
  assert.deepEqual(retailBoard(lookup('makeup remover 30 wipes',wipes),now).map(r=>r.price),[6])
})

test('Unnamed merchant listings remain separate from independent seller counts and exact resale matches',()=>{
  const first=ebay(1,'Packing cubes',13)
  const second=ebay(2,'Packing cubes',7,{seller:'eBay'})
  const tracked={...first,url:first.url+'?mkevt=1&campid=123456789012'}
  const selected=lookup('packing cubes',[first,second,tracked,ebay(3,'Packing cubes',5,{seller:'Store A'})])
  selected.competitors.push({name:'Shopify',status:'results',checkedAt,listings:[
    offer({title:'Packing cubes',price:6,seller:'Store A'}),offer({title:'Packing cubes',price:8,url:'https://second.example/product/3'})]})
  const before=structuredClone(selected)
  assert.deepEqual(retailBoard(selected,now).map(r=>[r.price,r.marketplace,r.named]),
    [[5,'eBay',true],[6,'Shopify',true],[7,'eBay',false],[8,'Shopify',true],[13,'eBay',false]])
  assert.equal(retailSample(selected,null,now).count,2)
  assert.deepEqual(selected,before)
  const conflicting=lookup('packing cubes',[first,{...tracked,price:8},second])
  assert.deepEqual(retailBoard(conflicting,now).map(r=>r.price),[7])
  assert.equal(retailFor(conflicting,null,now).offer,undefined)
})

test('A low price must be current, regular, in stock and for the requested product',()=>{
  const valid=ebay(1,'White ceramic mug 12oz',10,{expiresAt:new Date(now+90000).toISOString()})
  const rejected=[{title:'White ceramic mug replacement'},{title:'White ceramic mug 6oz'},{title:'White glass mug 12 oz'},
    {title:'Red ceramic mug 12oz'},{title:'White ceramic plate 12 oz'},{priceBasis:'new-shopper'},
    {couponCode:'ABC'},{stock:0},{inStock:false},{comparisonOnly:true},{matchScope:'family'},
    {expiresAt:checkedAt},{checkedAt:new Date(now-3600000).toISOString()},{currency:'CAD'},{status:'conflict'}]
  const data=lookup('white ceramic mug 12oz',[valid,...rejected.map((flags,n)=>ebay(n+2,valid.title,1,flags))])
  assert.deepEqual(retailBoard(data,now).map(r=>r.price),[10])
  assert.deepEqual(retailBoard(data,now+90001),[])
})

test('Edition and generation changes are distinct from the requested device',()=>{
  const rows=['Device 15 Pro Max','Device 14 Pro','Device 15','Device 15 Pro'].map((title,i)=>ebay(i,title,i+1))
  assert.deepEqual(retailBoard(lookup('Device 15 Pro',rows),now).map(r=>r.price),[4])
  assert.deepEqual(retailBoard(lookup('Device 15',rows),now).map(r=>r.price),[3])
})

test('A selected variant can qualify a family title without admitting a sibling model',()=>{
  const selectedOption='AX-35A-B standard'
  const exact=offer({title:'Acme AX-35 100W tool · '+selectedOption,selectedOption,price:30,
    url:'https://shop.example/products/tool?variant=1001'})
  const other=offer({title:'Acme AX-35A-C tool · '+selectedOption,selectedOption,price:5})
  const data={...market([exact,other]),query:'Acme AX-35A-B'}
  assert.deepEqual(retailBoard(data,now).map(r=>r.price),[30])
  for(const change of [undefined,'AX-35A-C','AX-35A-B / C','AX-35A-B other']){
    exact.selectedOption=change
    assert.deepEqual(retailBoard(data,now),[])
  }
})
