import {test} from 'node:test'
import assert from 'node:assert/strict'
import {readFile} from 'node:fs/promises'
import {APP,LIFETIME,merchant,request,summary} from '../checkout-extension/guard.js'

const sku='1234567890123456'
const url='https://www.aliexpress.us/item/9876543212345.html?sku_id='+sku
const expected={url,sku,title:'Examples',seller:'Sample',variant:'Blue',quantity:3,price:2.07,postalCode:'97201'}
const parse=data=>request({id:'a-1',expected:{...expected,...data}})
const prices={ok:true,item:6.21,shipping:1.29,tax:0,duty:1,total:8.5,importIncluded:false,quantity:3,postalCode:'97201'}

test('helper permits only app and order review scripts and a temporary session',async()=>{
  const manifest=JSON.parse(await readFile(new URL('../checkout-extension/manifest.json',import.meta.url),'utf8'))
  assert.equal(manifest.manifest_version,3)
  assert.equal(manifest.host_permissions,undefined)
  assert.equal(manifest.externally_connectable,undefined)
  assert.deepEqual(manifest.permissions,['storage','alarms'])
  assert.deepEqual(manifest.content_scripts.flatMap(script=>script.matches),[
    APP+'/*','https://www.aliexpress.com/p/trade/confirm.html*','https://www.aliexpress.us/p/trade/confirm.html*'
  ])
  assert.ok(LIFETIME<=900000)
})

test('start accepts only the intended HTTPS product and SKU with a single parameter',()=>{
  assert.deepEqual(parse({notes:'Private'}),{id:'a-1',expected})
  assert.deepEqual(parse({shipsFromCountry:'CN'}),{id:'a-1',expected:{...expected,shipsFromCountry:'CN'}})
  assert.equal(parse({shipsFromCountry:'HK'}),null)
  assert.ok(parse({url:url.replace('.us/','.com/')}))
  for(const change of [
    {url:url.replace('.us/','.us.example/')},{url:url.replace('https:','http:')},
    {url:url+'&other=1'},{url:url+'#details'},{url:'data:,checkout'},{url:url.replace('item/','cart/')},
    {sku:sku+'1'},{postalCode:97201},{price:'2.07'},{price:1.025},{variant:''},{quantity:0}
  ])assert.equal(parse(change),null)
  assert.equal(request({id:' ',expected}),null)
})

test('the reader runs only on the exact order confirmation path',()=>{
  const path='https://www.aliexpress.com/p/trade/confirm.html'
  assert.ok(merchant(path+'?sample=1'))
  for(const value of [url,path+'123',path+'/more',path.replace('.com/','.net/'),null])assert.equal(merchant(value),false)
})

test('bridge drops personal data and requires exact quantity and price arithmetic',()=>{
  assert.deepEqual(summary({...prices,rawText:'private',address:'hidden'},expected),prices)
  const included={...prices,importIncluded:true,duty:null,total:7.5,postalCode:null,tax:null}
  assert.deepEqual(summary(included,expected),included)
  for(const change of [
    {ok:false,reason:'private'},{quantity:1},{item:6.20,total:8.49},{total:8.51},
    {tax:-1},{duty:null},{importIncluded:true},{postalCode:'10001'},
    {shipping:'1.29'},{tax:NaN},{shipping:1.294}
  ]){
    const row=summary({...prices,...change},expected)
    assert.equal(row.ok,false)
    assert.doesNotMatch(JSON.stringify(row),/private|10001/)
  }
})
