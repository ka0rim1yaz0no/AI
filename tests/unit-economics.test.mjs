import test from 'node:test'
import assert from 'node:assert/strict'
import {unitEconomics} from '../src/unitEconomics.js'

const tracker={kind:'tracked',amount:3.49}
const delivery={kind:'delivered',amount:16.25}
const target={sale:25,margin:30}
const selling={...target,otherCost:2,extras:0,sellingFeePercent:10}
test('A charge stays unknown until it has a value, including explicit zero',()=>{
  const plan=unitEconomics(tracker,target)
  assert.equal(plan.room,14.01)
  assert.equal(plan.minimum,4.99)
  assert.equal(plan.contribution,null)
  assert.deepEqual(plan.stress.map(row=>row.room),[12.26,14.01,15.76])
  assert.equal(plan.missing.length,4)
  assert.equal(unitEconomics(tracker,selling).complete,false)
  assert.equal(unitEconomics(tracker,{...selling,inbound:'0'}).complete,true)
  assert.equal(unitEconomics(null,{...selling,inbound:'0'}).complete,false)
})
test('Delivery already covers inbound charges and contribution is distinct from target surplus',()=>{
  const plan=unitEconomics(delivery,{...selling,inbound:100})
  assert.equal(plan.contribution,4.25)
  assert.equal(plan.contributionMargin,17)
  assert.equal(plan.breakEven,20.28)
  assert.equal(plan.minimum,30.43)
  assert.equal(unitEconomics(delivery,{...selling,sale:30.42}).room,-.01)
  assert.equal(unitEconomics(delivery,{...selling,sale:30.43}).room,0)
  assert.equal(plan.room,-3.25)
  assert.deepEqual(plan.stress.map(row=>row.contribution),[2,4.25,6.5])
  assert.deepEqual(plan.missing,[])
})
test('Budget at order level, price cut protection, no fees or sales invented',()=>{
  const plan=unitEconomics(tracker,{margin:20,quantity:7,budget:25})
  assert.equal(plan.orderCost,24.43)
  assert.equal(plan.perUnit,3.57)
  assert.equal(plan.minimum,4.37)
  assert.equal(plan.markdownFloor,4.86)
  assert.equal(plan.room,null)
  assert.equal(plan.stress.length,0)
  assert.equal(plan.breakEven,null)
  assert.equal(plan.complete,false)
})
test('Conservative fee rounding and impossible targets',()=>{
  const plan=unitEconomics(delivery,{...selling,sale:19.99,sellingFeePercent:12.5})
  assert.equal(plan.fee,2.5)
  assert.equal(plan.contribution,-.76)
  assert.equal(plan.ceiling,13.99)
  const blocked=unitEconomics(delivery,{...selling, margin:90})
  assert.equal(blocked.blocked,true)
  assert.equal(blocked.minimum,null)
  for(const field of ['margin','sellingFeePercent','inbound','otherCost','extras']){
    assert.equal(unitEconomics(tracker,{...selling,[field]:-1}),null)
  }
})
