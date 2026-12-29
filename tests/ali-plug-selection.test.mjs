import test from 'node:test'
import assert from 'node:assert/strict'
import {matchesVariant,selectionKey} from '../src/aliVariant.js'

const model='HS-02A-B'
const query='FNIRSI '+model
const option=plug=>model+(plug?' / '+plug:'')
const match=(plug,requested='',title=query)=>matchesVariant(
  {variantQuery:query+' '+requested},{variant:option(plug),title})

test('equivalent plug labels share one comparison group but an unspecified plug stays separate',()=>{
  const key=plug=>selectionKey({variant:option(plug)})
  for(const label of ['US plug','US-Plug','USPLUG','USA plug','US type plug','Plug: US','Plug type = US']){
    assert.equal(match(label),true,label)
    assert.equal(match(label,'US plug'),true,label)
    assert.equal(key(label),key('US plug'),label)
  }
  assert.notEqual(key('US plug'),key('EU plug'))
  assert.equal(key('US plug'),selectionKey({variant:model+'/Plug: US'}))
  assert.equal(key('US plug'),selectionKey({variant:model+', US-Plug'}))
  assert.notEqual(key('US plug'),key(''))
  assert.equal(match(''),true)
  assert.equal(match('','US plug',query+' US plug'),false)
  assert.equal(match('EU plug','Plug: EU'),true)
  assert.equal(match('no plug','without plug'),true)
})

test('mixed, contrary and plug-free kit options cannot silently answer a US request',()=>{
  for(const label of ['EU/US plug','US/EU plug','Plug: US/EU','UK or US plug','AU plug / US plug',
    'US plug / EU','US plug or EU','Plug: EU','UK plug','CN plug','EU','no plug','without plug',
    'no US plug','without USA-plug','not US plug']){
    assert.equal(match(label),false,label)
    assert.equal(match(label,'US plug'),false,label)
  }
  assert.equal(match('US plug','US/EU plug'),false)
  assert.equal(matchesVariant({}, {variant:option('EU plug')}),false)
  assert.equal(match('','',query+' EU plug'),false)
  assert.equal(match('US plug','',query+' UK plug'),false)
  assert.equal(match('','',query+' EU/US plug'),false)
  assert.equal(match('US plug','',query+' EU/US plug'),true)
})

test('non-plug products and model, pack and power checks remain independent',()=>{
  for(const [variantQuery,variant] of [['navy backpack','Navy'],['ceramic mugs','White'],
    ['US size 10 shoes','US 10'],['USB plug and play mouse','Black'],['spark plug','Metal']]){
    assert.ok(matchesVariant({variantQuery},{variant,title:variantQuery}))
  }
  for(const variant of ['HS-02A-C / US plug','HS-02A-B / 2pcs / US plug','HS-02A-B / US plug / 120W']){
    assert.equal(matchesVariant({variantQuery:query},{variant,title:query}),false)
  }
})
