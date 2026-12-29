import assert from 'node:assert/strict'
import test from 'node:test'
import {analystTopic,rememberTopic,rememberOffer,clearAnalystTopic} from '../src/analystTopic.js'

test('only a session job ID, timestamp and matching public item URL survive a reload',t=>{
  let saved=null
  globalThis.sessionStorage={getItem:()=>saved,setItem:(k,value)=>saved=value,removeItem:()=>saved=null}
  t.after(()=>{delete globalThis.sessionStorage})
  const url='https://www.aliexpress.us/item/3256801234567891.html?sku_id=12000011112222333'
  rememberTopic('id-abc')
  rememberOffer('other',url)
  assert.equal(analystTopic().offer,null)
  rememberOffer('id-abc',url)
  assert.equal(analystTopic().offer,url)
  assert.deepEqual(Object.keys(JSON.parse(saved)).sort(),['at','id','offer'])
  rememberOffer('id-abc',url+'&address=private')
  assert.equal(analystTopic().offer,null)
  saved=JSON.stringify({...analystTopic(),at:Date.now()-3600001})
  assert.equal(analystTopic(),null)
  rememberTopic('another')
  clearAnalystTopic()
  assert.equal(analystTopic(),null)
  delete globalThis.sessionStorage
  assert.doesNotThrow(()=>rememberTopic('id-abc'))
  assert.equal(analystTopic(),null)
})
