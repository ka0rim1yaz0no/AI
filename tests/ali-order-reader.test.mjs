import test from 'node:test'
import assert from 'node:assert/strict'
import {readAliOrder} from '../src/aliOrderReader.js'

const expected={seller:'Happy Life Decorations Store',
  title:'FNIRSI HS-02A HS-02B Smart Soldering Iron 100W Mini Electric Solder Pen 0.96" IPS Display PD QC Fast Heating Temperature Control',
  variant:'HS-02A-B',quantity:1,price:44.99,postalCode:'97201',sku:'12000059582743501'}
// Visible order lines with the payment and contact sections omitted.
const preview=[expected.seller,expected.title,expected.variant,'$44.99',
  'Import charges included','Shipping: $16.27','Delivery: Dec. 28 - Jan. 04',
  'Summary','Subtotal','$44.99','Promo codes','Enter','Shipping fee','$16.27','Total','$61.26'].join('\n')
const address='Shipping address\nExample Buyer\n123 Example Street\nPortland, Oregon, 97201-1234, United States\nPayment method\n'
const order=address+preview+'\nPlace order\nNotice\n$1.00 coupon code if delayed'
const read=(text,change={},context={})=>readAliOrder(text,{...expected,...change},context)

test('US checkout includes duty, without claiming a separate amount or a buyer ZIP',()=>{
  const summary={ok:true,item:44.99,shipping:16.27,tax:null,duty:null,total:61.26,
    importIncluded:true,postalCode:null,quantity:1}
  assert.deepEqual(read(preview),summary)
  assert.deepEqual(read('Shipping address\nAdd new address\nPayment methods\n4 interest-free payments of $15.32.\n'+preview),summary)
  assert.deepEqual(read(preview.replaceAll('\n','\r\n').replace('Shipping: ','Shipping:   '),
    {title:expected.title+' · '+expected.variant},{currency:'USD',quantity:'1'}),summary)
  assert.deepEqual(read(order),{...summary,postalCode:'97201'})
  assert.deepEqual(read(order,{}, {addressConfirmed:false}),summary)
})

test('ZIP is bound to a US shipping address or a confirmed destination supplied by the reader',()=>{
  assert.equal(read(preview,{}, {postalCode:'97201'}).postalCode,null)
  assert.equal(read(preview,{}, {postalCode:'97201',addressConfirmed:true}).postalCode,'97201')
  assert.equal(read('Payment method\nUSA 97201\n'+preview).postalCode,null)
  assert.equal(read(order.replace('United States','')).postalCode,null)
  assert.equal(read('Shipping address\n97201 Main Street\nUnited States\nPayment method\n'+preview).postalCode,null)
  assert.equal(read('Shipping address\nPortland, Oregon, United States, 97201\nPayment method\n'+preview).postalCode,'97201')
  assert.equal(read(order.replace('Example Buyer','Add new address')).postalCode,null)
  assert.equal(read(order.replace('97201','97202')).ok,false)
  assert.equal(read(order.replace('97201','97202'),{}, {postalCode:'97201',addressConfirmed:true}).ok,false)
  assert.equal(read(order,{postalCode:'02138'}).ok,false)
  assert.equal(read(order,{}, {postalCode:'02138',addressConfirmed:true}).ok,false)
  assert.equal(read(order.replace('97201-1234','97201 or 97202')).ok,false)
})

test('no private data or merchant text appears in a success or a failure',()=>{
  for(const suffix of ['', 'test']){
    const result=read(order.replace('Example Buyer','Example Buyer\nContact me at sensitive@example.invalid')
      .replace('$61.26','$61.26'+suffix))
    assert.equal(result.ok,!suffix)
    assert.doesNotMatch(JSON.stringify(result),/Example Buyer|Street|1234|@|Happy Life|FNIRSI|sensitive/)
  }
})

test('single seller, exact SKU labels and item price must match',()=>{
  const wrong=[{seller:'Other'},{title:'Soldering Iron'},{variant:'HS-02A-B-100W US'},
    {quantity:2},{price:45},{price:'44.99'},{price:44.992},{price:0},{price:NaN},{quantity:0},
    {currency:'CAD'},{quantity:1.2},{quantity:true}]
  for(const change of wrong)assert.equal(read(preview,change).ok,false)
  for(const text of [
    preview.replace(expected.variant,'HS-02A-B-100W EU'),
    preview.replace(expected.title,'FNIRSI HS-02'),
    preview.replace('$44.99','$31.69'),
    preview.replace('Shipping: $16.27','Shipping: $12.05'),
    preview.replace(expected.variant,expected.variant+'\nAccessory only'),
    preview.replace('Summary','Other Store\nCable\nBlack\n$0.00\nSummary'),
    'Other Store\nCable\nBlue\n$1.00\n'+preview,
    preview+'\n'+preview,
    preview.replace('Import charges included','Qty: 2\nImport charges included')
  ])assert.equal(read(text).ok,false)
  assert.equal(read(preview,{}, {quantity:'2'}).ok,false)
  assert.equal(read(preview,{}, {currency:'CNY'}).ok,false)
  assert.equal(read(preview.replace('HS-02A-B',' hS-02a-B '),{seller:'Happy  LIFE decorations STORE'}).ok,true)
})

test('seller may append a verified warehouse without a plug field',()=>{
  const selected=order.replace(expected.variant,expected.variant+',China Mainland')
  assert.deepEqual(read(selected,{shipsFromCountry:'CN'}),read(order))
  assert.equal(read(selected).ok,false)
  assert.equal(read(selected.replace(',China Mainland',',HK'),{shipsFromCountry:'CN'}).ok,false)
  assert.equal(read(selected,{shipsFromCountry:'CN',variant:'HS-02A-C'}).ok,false)
})

test('comma-separated checkout selection requires the exact plug, model and verified mainland dispatch',()=>{
  const bound={variant:'HS-02A-B / US plug',shipsFromCountry:'CN'}
  const seen=label=>order.replace(expected.variant,label)
  const actual=seen('HS-02A-B,US,China Mainland')
  assert.deepEqual(read(actual,bound),read(order))
  assert.deepEqual(read(seen('HS-02A-B, US, China Mainland'),bound),read(order))
  for(const change of [{shipsFromCountry:undefined},{shipsFromCountry:'US'},
      {variant:'HS-02A-B / EU plug'},{variant:expected.variant},{variant:'HS-02A-B-100W / US plug'}]){
    assert.equal(read(actual,{...bound,...change}).ok,false)
  }
  for(const label of ['HS-02A-C,US,China Mainland','HS-02A-B,EU,China Mainland',
      'HS-02A-B,US,United States','HS-02A-B,US,Hong Kong','HS-02A-B,US',
      'HS-02A-B,China Mainland','HS-02A-B,US,China Mainland,extras',
      'HS-02A-B,US,EU,China Mainland','HS-02A-B,US,China Mainland only']){
    assert.equal(read(seen(label),bound).ok,false,label)
  }
  assert.equal(read(actual.replace('97201','97202'),bound).ok,false)
  assert.equal(read(actual.replace('$61.26','$61.27'),bound).ok,false)
})

test('a missing, contradictory, estimated or promotional charge never verifies a total',()=>{
  for(const line of ['', 'Import charges may apply', 'Import charges excluded', 'Duty payable on delivery',
    'Import charges included if eligible','Import charges included\nCustoms fees may apply',
    'Import charges included\nShipping: $16.27','Import charges included\nImport charges included'])
    assert.equal(read(preview.replace('Import charges included',line)).ok,false,line)
  for(const text of [
    'Import fees may apply on delivery\n'+preview, 'Coupon applied\n'+preview,
    preview.replace('Subtotal','Estimated subtotal'),preview.replace('Total','Grand total'),
    preview.replace('Enter','Applied'),preview.replace('Promo codes','Member discount'),
    preview.replace('Summary','Coupon applied\nSummary'),preview.replace('Summary','Estimated rates\nSummary'),
    preview.replace('Total','Import duties\n$0.00\nTotal'),preview.replace('Total','Unknown charge\n$0.00\nTotal'),
    preview.replace('Shipping fee\n$16.27',''),preview.replace('Subtotal\n$44.99',''),
    preview.replace('$61.26','$61.27'),preview.replace('$61.26','CAD $61.26'),
    preview.replace('$61.26','$61.260'),preview.replace('$61.26','-$61.26'),
    preview.replaceAll('$','€'),preview+'\nFee not included',preview+'\nTotal: $61.26',
    preview.replace('Total','Tax: $0.01\nTotal'),preview.replace('Total','Tax: $0.00\nTax: $0.00\nTotal')
  ])assert.equal(read(text).ok,false)
})

test('multi-unit orders require visible quantity and a reconciled extended subtotal',()=>{
  const multi=preview.replace('Subtotal\n$44.99','Subtotal\n$89.98').replace('$61.26','$106.25')
  assert.equal(read(multi,{quantity:2}).ok,false)
  assert.equal(read(multi,{quantity:2},{quantity:1}).ok,false)
  assert.deepEqual(read(multi,{quantity:2},{quantity:2}),{ok:true,item:89.98,shipping:16.27,tax:null,duty:null,
    total:106.25,importIncluded:true,postalCode:null,quantity:2})
})

test('unrelated products, explicit duty charges, money grouping and free shipping',()=>{
  const alt={seller:'Workroom Goods',title:'Portable Keyboard',variant:'Black / US',price:1299.99,
    quantity:1,postalCode:'02138'}
  const detail='Workroom Goods\nPortable Keyboard\nBlack / US\nUS $1,299.99\nShipping: Free\nOrder summary\n'+
    'Subtotal: $1,299.99\nShipping fee: $0.00\nImport charges: US$31.35\nSales tax\nUSD 0.00\nTotal $1,331.34'
  assert.deepEqual(read(detail,alt),{ok:true,item:1299.99,shipping:0,tax:0,duty:31.35,total:1331.34,
    importIncluded:false,postalCode:null,quantity:1})
  assert.equal(read(detail.replace('US$31.35','US$31.36'),alt).ok,false)
  assert.equal(read(detail.replace('Shipping: Free','Free shipping'),alt).shipping,0)
  assert.equal(read(detail.replace('US$31.35','TBD'),alt).ok,false)
  assert.equal(read(detail.replace('Sales tax','Estimated sales tax'),alt).ok,false)
})

test('bounded invalid inputs fail safely',()=>{
  for(const text of [null,'',{},123,true,'x'.repeat(100001)]) assert.equal(read(text).ok,false)
  assert.equal(readAliOrder(preview,null).ok,false)
  assert.equal(readAliOrder(preview,expected,null).ok,false)
})

// Synthetic amounts and address. The compact layout alone is not evidence
// of a seller's actual regular price or eligibility for duty inclusion.
const compactOffer={variant:'HS-02A-B / US plug',price:29.99,shipsFromCountry:'CN'}
const compact=[expected.seller,expected.title+' HS-02A-B,US,China Mainland',
  '$ 2 9 . 9 9','Import charges included','Shipping: Free shipping Delivery: Dec. 28 - Jan. 07',
  'Summary','Subtotal $29.99','Shipping fee Free shipping','Tax: $0.00','Total $29.99','Place order'].join('\n')

test('inline title and selection, glyph amounts and delivery dates retain duty and ZIP checks',()=>{
  const result={ok:true,item:29.99,shipping:0,tax:0,duty:null,total:29.99,
    importIncluded:true,postalCode:'97201',quantity:1}
  assert.deepEqual(read(address+compact,compactOffer,{quantity:'1'}),result)
  assert.deepEqual(read(address+compact.replaceAll('$29.99','US $ 2 9 . 9 9'),compactOffer),result)
  assert.deepEqual(read(address+compact.replace('Control HS-','Control\nHS-'),compactOffer),result)
  assert.deepEqual(read('Shipping address\nAdd new address\n'+compact,compactOffer),{...result,postalCode:null})
  assert.equal(read(address.replace('97201','97202')+compact,compactOffer).ok,false)
  assert.equal(read(address+compact,compactOffer,{quantity:'2'}).ok,false)
})

test('merged checkout lines never absorb mismatched selectors, prices, conditions or extra charges',()=>{
  for(const text of [
    compact.replace(expected.seller,'Alternate Store'),compact.replace('Control HS-','Control Edition HS-'),
    compact.replace('Control HS-','ControlHS-'),compact.replace('HS-02A-B,','HS-02A-C,'),
    compact.replace(',US,',',EU,'),compact.replace('China Mainland','Hong Kong'),
    ...['$ 2 3 . 9 9','2 9 . 9 9','CA $ 2 9 . 9 9','$ 2 $ 9 . 9 9','$ 2 9 . 9 9 0','$ 2 9 . 9 9 1',
      '$ 2 9 . 9 9 x2'].map(v=>compact.replace('$ 2 9 . 9 9',v)),
    'Welcome deal\n'+compact,compact+'\nImport duties payable upon delivery',compact+'\nDuty: $3.00',
    compact.replace('Jan. 07','Jan. 07 + charge'),compact.replace('Jan. 07','Jan. 07 duty not included'),
    compact.replace('Jan. 07','Jan. 07 $0.00'),compact.replace('Shipping: Free shipping','Shipping: $2.00'),
    compact.replace('Import charges included',''),compact.replace('Tax:','Duty: $0.00\nTax:'),
    compact.replace('Total $29.99','Total $35.50')
  ])assert.equal(read(address+text,compactOffer).ok,false,text)
})

test('inline checkout on another product handles separate tax and duty exactly once',()=>{
  const offer={seller:'Example Store',title:'Heavy Duty Extra Large Packing Cubes',variant:'Blue set',price:12.05}
  const sample=[offer.seller,offer.title+' Blue set','US $ 1 2 . 0 5',
    'Shipping: $ 2 . 0 0 Delivery: Mar 4 – Mar 7','Summary','Subtotal: $12.05','Shipping: $2.00',
    'Tax: $0.15','Duty: $1.20','Total: $15.40'].join('\n')
  assert.deepEqual(read(address+sample,offer),{ok:true,item:12.05,shipping:2,tax:0.15,duty:1.2,
    total:15.4,importIncluded:false,postalCode:'97201',quantity:1})
  assert.equal(read(address+sample.replace('Summary','Duties included\nSummary'),offer).ok,false)
})
