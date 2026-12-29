import assert from 'node:assert/strict'
import test from 'node:test'
import {createSession} from '../src/checkoutSession.js'
import {checkoutTargets} from '../src/checkoutTargets.js'
import {LIFETIME} from '../checkout-extension/guard.js'

function tab(surface='browser'){
  const track=Object.assign(new EventTarget(),{
    readyState:'live',enabled:true,
    getSettings:()=>({displaySurface:surface}),
    stop(){this.readyState='ended'}
  })
  return {getTracks:()=>[track],getVideoTracks:()=>[track],track}
}
test('share is disabled between checks, exclusive, and stopped on navigation',()=>{
  global.window=new EventTarget()
  const link=createSession(),stream=tab(),track=stream.track
  try{
    assert.equal(link.connect(stream),true)
    const session=link.snapshot()
    assert.equal(session.until,undefined)
    assert.equal(track.enabled,false)
    const first=new AbortController()
    const release=link.acquire(session,first)
    assert.equal(track.enabled,true)
    assert.equal(link.acquire(session,new AbortController()),false)
    first.abort()
    assert.equal(track.enabled,false)
    const second=new AbortController()
    assert.ok(link.acquire(session,second))
    release()
    assert.equal(track.enabled,true)
    window.dispatchEvent(new Event('pagehide'))
    assert.equal(second.signal.aborted,true)
    assert.equal(link.snapshot(),null)
    assert.equal(track.readyState,'ended')
  }finally{link.disconnect();delete global.window}
})
test('one opt-in survives multiple 15 minute quote expirations while the same tab stays open',t=>{
  global.window=new EventTarget()
  const link=createSession(),stream=tab(),start=Date.now()
  t.mock.timers.enable({apis:['Date','setTimeout'],now:start})
  try{
    assert.ok(link.connect(stream))
    const session=link.snapshot()
    for(const elapsed of [LIFETIME,2*LIFETIME,6*LIFETIME]){
      t.mock.timers.tick(elapsed)
      assert.equal(link.snapshot(),session)
      assert.equal(stream.track.enabled,false)
      const release=link.acquire(session,new AbortController())
      assert.equal(stream.track.enabled,true)
      release()
    }
    link.disconnect()
    assert.equal(link.acquire(session,new AbortController()),false)
    assert.equal(stream.track.readyState,'ended')
  }finally{link.disconnect();delete global.window}
})
test('refuse desktop, window, extra tracks, changed surfaces and stale controls',()=>{
  global.window=new EventTarget()
  const link=createSession()
  try{
    for(const surface of ['monitor','window','']){
      const invalid=tab(surface)
      assert.equal(link.connect(invalid),false)
      assert.equal(invalid.track.readyState,'ended')
    }
    const extra=tab()
    extra.getTracks=()=>[extra.track,tab().track]
    assert.equal(link.connect(extra),false)
    const a=tab(),b=tab()
    link.connect(a)
    const old=link.snapshot()
    link.connect(b)
    assert.equal(a.track.readyState,'ended')
    assert.equal(link.acquire(old,new AbortController()),false)
    b.track.getSettings=()=>({displaySurface:'monitor'})
    assert.equal(link.acquire(link.snapshot(),new AbortController()),false)
    assert.equal(link.snapshot(),null)
    assert.equal(b.track.readyState,'ended')
    const last=tab()
    link.connect(last)
    last.track.dispatchEvent(new Event('ended'))
    assert.equal(link.snapshot(),null)
  }finally{link.disconnect();delete global.window}
})
test('public automatic view only attributes matching, current official state evidence',()=>{
  const now=Date.now()
  const rule={postalCode:'97201',amount:0,sourceName:'Oregon Department of Revenue',
    recordUrl:'https://www.oregon.gov/dor/programs/businesses/pages/sales-tax.aspx',checkedAt:new Date(now-500).toISOString()}
  function matched(overrides={}){
    const row={sku:'12345678901234',store:'Demo store',variant:'Red',title:'Canvas bag',price:3.17,
      url:'https://www.aliexpress.com/item/12345678901234.html',stateTaxRule:{...rule,...overrides},
      checkedAt:new Date(now-1000).toISOString(),expiresAt:new Date(now+120000).toISOString(),
      priceBasis:'regular',sourceMethod:'Omkar',sellerCountry:'CN',newShopper:false,currency:'USD',shipsFrom:'China',
      shippingCountry:'US',countryShipping:1.03}
    return checkoutTargets({chinaSourcing:{quantity:1,postalCode:'97201'},liveOptions:[row]},null,now)[0]
  }
  assert.deepEqual(matched().tax,rule)
  assert.equal(matched().shipping,1.03)
  for(const mismatch of [{amount:1},{checkedAt:new Date(now-86400000).toISOString()},
    {postalCode:'01001'},{recordUrl:'https://other.example'},{sourceName:'Marketplace'}]){
    assert.equal(matched(mismatch).tax,undefined)
  }
})
