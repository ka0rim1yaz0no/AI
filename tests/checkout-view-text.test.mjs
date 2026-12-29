import {test} from 'node:test'
import assert from 'node:assert/strict'
import {readCheckoutView} from '../src/checkoutViewText.js'
import {matchingSummary} from '../src/checkoutTab.js'
import {readAliOrder} from '../src/aliOrderReader.js'
import {summary} from '../checkout-extension/guard.js'
import {recentCheckout,rememberCheckout} from '../src/checkoutMemory.js'

const expected={seller:'Happy Life Decorations Store',
  title:'FNIRSI HS-02A HS-02B Smart Soldering Iron 100W Mini Electric Solder Pen 0.96" IPS Display PD QC Fast Heating Temperature Control',
  variant:'HS-02A-B',quantity:1,price:44.99,postalCode:'97201',sku:'12000059582743501'}
const product=[expected.seller,'FNIRSI HS-02A HS-02B Smart Soldering Iron 100W Mini Electric Solder Pen 0.96…',
  'HS-02A-B','$44.99','Import charges included','Shipping: $16.27 Delivery: Dec. 28 - Jan. 04']
const totals=['Summary','Subtotal $44.99','Promo codes Enter','Shipping fee $16.27','Total $61.26','Place order']
const header=['AliExpress','Shipping address','Add new address','Payment methods','4 interest-free payments of $15.32.']
const screen=[...header,...product,...totals,'$1.00 coupon code if delayed'].join('\n')
const read=(text,options)=>readCheckoutView(text,{...expected,...options})
const result={ok:true,item:44.99,shipping:16.27,tax:null,duty:null,total:61.26,importIncluded:true,postalCode:null,quantity:1}
const invalid=(...texts)=>texts.forEach(text=>assert.equal(read(text).ok,false,String(text)))

test('a cheaper checkout with included charges explains a mismatch without verifying the regular offer',()=>{
  const offer={seller:'Example Home Store',title:'Ceramic Mug Pair',variant:'Blue',price:16.99,quantity:1,postalCode:'97201'}
  const visible=['Shipping address','Add new address','Payment Methods View more',
    offer.seller,offer.title,offer.variant,'$11.99','Import charges included','Shipping: Free shipping',
    'Delivery: Dec. 28 - Jan. 07','Summary','Subtotal','$11.99','Promo codes','Enter','Shipping fee','Free',
    'Total','$11.99','Place order'].join('\n')
  const target={expected:offer,expiry:Date.now()+50000}
  for(const read of [readAliOrder,matchingSummary]){
    const mismatch=read(visible,offer)
    assert.equal(mismatch.ok,false)
    assert.equal(mismatch.includedAtOtherPrice,11.99)
    const safe=summary({...mismatch,address:'private',postalCode:'10001',total:16.99},offer)
    assert.deepEqual(Object.keys(safe).sort(),['includedAtOtherPrice','ok','reason'])
    assert.deepEqual(summary(safe,offer),safe)
    rememberCheckout(target,{...safe,method:'helper'})
    assert.equal(recentCheckout(target),null)
    for(const invalid of [visible.replace('Blue','Red'),visible.replace('Mug Pair','Mug'),
      visible.replace('Add new address','Portland 97202, USA'),visible.replace('Subtotal\n$11.99','Subtotal\n$16.99'),
      visible.replace('Total\n$11.99','Total\n$12.99'),visible.replace('charges included','charges may apply')]){
      assert.equal(read(invalid,offer).includedAtOtherPrice,undefined)
    }
    const regular=visible.replaceAll('$11.99','$16.99')
    assert.equal(read(regular,offer).postalCode,null)
    const verified=read(regular.replace('Add new address','Portland, OR 97201, United States'),offer)
    assert.equal(verified.postalCode,'97201')
    assert.equal(verified.total,16.99)
    assert.equal(verified.importIncluded,true)
  }
})

test('another matching seller needs one exact variant and a confirmed checkout ZIP',()=>{
  const other={...expected,url:'https://www.aliexpress.us/item/3256801234567890.html?sku_id='+expected.sku}
  const first={...expected,seller:'Other seller'}
  const selected=screen.replace('Add new address','Sample Buyer\n123 Example Street\nPortland, OR 97201, United States')
  const matched=matchingSummary(selected,first,[other])
  assert.equal(matched.total,61.26)
  assert.equal(matched.matchedLink,other.url)
  assert.equal(matchingSummary(screen,first,[other]).ok,false)
  assert.equal(matchingSummary(selected,first,[other,other]).ok,false)
  assert.equal(matchingSummary(selected,expected,[other]).ok,false)
  for(const mismatch of [{price:30},{quantity:2},{postalCode:'10001'},{variant:'HS-02A'}]){
    assert.equal(matchingSummary(selected,first,[{...other,...mismatch}]).ok,false)
  }
})
test('a different price can only flag the listing whose title matches the private preview',()=>{
  const linked={...expected,url:'https://www.aliexpress.us/item/3256801234567890.html?sku_id='+expected.sku,price:55}
  const first={...linked,title:'Different product title from the same store',sku:'12000059582743502'}
  const note=matchingSummary(screen,first,[linked])
  assert.equal(note.matchedLink,linked.url)
  assert.equal(note.includedAtOtherPrice,44.99)
  assert.equal(note.ok,false)
  assert.equal(note.total,undefined)
  const ambiguous=matchingSummary(screen,linked,[{...linked,sku:first.sku}])
  assert.equal(ambiguous.includedAtOtherPrice,undefined)
  assert.equal(ambiguous.ok,false)
})
test('reconciles single-frame checks with alternate column order and truncated titles',()=>{
  assert.deepEqual(read(screen),result)
  assert.deepEqual(read([...totals,...header,...product].join('\n')),result)
  assert.deepEqual(read(product.map((line,i)=>line+'   '+totals[i]).join('\n')),result)
  assert.deepEqual(read(screen.replace(product[1],expected.title).replace('$44.99','$44.99 - 1 +')),result)
  assert.deepEqual(read(screen.replace('HS-02A-B\n$44.99','Color: HS-02A-B  $44.99 1')),result)
  assert.deepEqual(read(screen.replace(/\n/g,'\r\n').replace('Total $61.26','Total\r\nUS $61.26')),result)
})

test('screen selection retains the observed dispatch and plug for independent comparison',()=>{
  const selected=screen.replace('HS-02A-B\n','Color: HS-02A-B,US,China Mainland\n')
  const bound={variant:'HS-02A-B / US plug',shipsFromCountry:'CN'}
  assert.deepEqual(read(selected,bound),result)
  assert.equal(read(selected,{variant:bound.variant}).ok,false)
  assert.equal(read(selected.replace(',US,',',EU,'),bound).ok,false)
  assert.equal(read(selected.replace('Mainland','HK'),bound).ok,false)
  assert.equal(read(selected.replace('HS-02A-B,','HS-02A-B-100W,'),bound).ok,false)
})

test('binds ZIP only to an explicit US shipping address and never returns private text',()=>{
  const selected=screen.replace('Add new address','Sample Buyer\n123 Example Street\nPortland, OR 97201-1234, United States')
  assert.deepEqual(read(selected),{...result,postalCode:'97201'})
  assert.equal(read(selected.replace(', United States','')).postalCode,null)
  assert.equal(read(screen.replace('Payment methods','Payment methods\nUSA 97201')).postalCode,null)
  invalid(selected.replace('97201','97202'))
  for(const text of [selected,selected.replace('97201','99999')])
    assert.doesNotMatch(JSON.stringify(read(text)),/Sample Buyer|Street|1234|99999|Happy Life|FNIRSI/)
})

test('truncated desktop OCR with destination, financing, and fine print after the button',()=>{
  const frame=[
    'Shipping address','Example Buyer','123 Example Street','Portland, Oregon 97201','United States',
    'Payment methods','4 interest-free payments of $15.32.',
    ...product.map(line=>line.replace('…','...')),'','Summary','',...totals.slice(1),
    'By placing your order, you agree to the Terms of Use and Privacy Policy.',
    'Buyer protection','$1.00 coupon code if delayed'
  ].join('\n')
  assert.deepEqual(read(frame),{...result,postalCode:'97201'})
  invalid(frame.replace('97201','10001'),frame.replace('HS-02A-B','HS-02B-B'),
    frame.replace('Import charges included',''),frame+'\nAdditional taxes may apply')
})

test('never repairs the seller, model, quantity, price or option to pass a check',()=>{
  invalid(screen.replace('Happy Life','Happy Lite'),screen.replace('HS-02B','HS-01B'),
    screen.replace(product[1],'FNIRSI HS-02A HS-02B'),screen.replace('HS-02A-B','HS-02A-C'),
    screen.replace('HS-02A-B','HS-02A-B EU'),screen.replace('HS-02A-B','HS-02A-B\nAccessory only'),
    screen.replace('$44.99','$44.98'),screen.replace('$44.99','$44.99 Qty 2'),
    screen.replace('$44.99','$44.99 - 2 +'),screen.replace('$44.99','$44.99 2'),
    screen.replace('Subtotal $44.99','Subtotal $44.98'),screen.replace('Shipping: $16.27','Shipping: $12.00'),
    screen.replace('Import charges included','Other Store\nCable\n$1.00\nImport charges included'))
  const two=screen.replace('Subtotal $44.99','Subtotal $89.98').replace('Total $61.26','Total $106.25')
  assert.equal(read(two,{quantity:2}).ok,false)
  assert.deepEqual(read(two.replace('$44.99','$44.99 × 2'),{quantity:2}),{...result,item:89.98,total:106.25,quantity:2})
})

test('incomplete, conflicting, discounted and ambiguous checkout views fail closed',()=>{
  invalid('',null,false,{},'x'.repeat(24001),screen+screen,
    ...['','Import charges may apply','Import charges included if eligible','Import charges included for some buyers',
      'Import charges included\nCustoms due on delivery','Import charges included\nDuty: $0.00']
      .map(label=>screen.replace('Import charges included',label)),
    ...['Coupon applied','Estimated total','Tax: $0.05','Extra fee','Duties payable','Discount -$3.00','Unknown $0.00']
      .map(label=>screen.replace('Promo codes Enter',label)),
    screen.replace('Shipping fee $16.27',''),screen.replace('Shipping: $16.27','Free shipping'),
    screen.replace('Summary',''),screen.replace('Subtotal $44.99',''),
    screen.replace('$61.26','$61.260'),screen.replace('$61.26','CAD $61.26'),screen.replace('$61.26','$61.28'),
    screen.replace('Total $61.26','Total -$61.26'),screen.replaceAll('$','€'))
})

test('other products support separate duty, tax, and explicit free shipping',()=>{
  const offer={seller:'Keyboard Shop',title:'Example MK300 Mechanical Keyboard',variant:'Black / US',price:88.75,quantity:1}
  const text=[offer.seller,offer.title,offer.variant,'US $88.75','Shipping: Free','Order summary',
    'Subtotal $88.75','Shipping fee $0.00','Import duty $1.25','Sales tax USD 0.50','Total $90.50'].join('\n')
  assert.deepEqual(read(text,offer),{ok:true,item:88.75,quantity:1,shipping:0,duty:1.25,tax:0.5,total:90.5,importIncluded:false,postalCode:null})
  assert.equal(read(text.replace('Sales tax','Estimated sales tax'),offer).ok,false)
  const confirmed=['Shipping address','Example Buyer','Portland, Oregon, United States, 97201',
    'Payment methods','4 interest-free payments of $22.63.',text,'Place order',
    'By placing your order, you agree to the Terms of Use.'].join('\n')
  assert.equal(read(confirmed,offer).postalCode,'97201')
  assert.equal(read(confirmed.replace('MK300','MK301'),offer).ok,false)
})
