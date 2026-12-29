import test from 'node:test'
import assert from 'node:assert/strict'
import {unitEconomics} from '../src/unitEconomics.js'
import {recentSale} from '../src/buyingPlan.js'

const delivery={kind:'delivered',amount:35.99}
const rates={schedule:{recordUrl:'https://example.org/fees',marketplace:'ebay-us',generalReference:true,
  status:'sourced',currency:'USD',plan:'no-store',rateTiers:[{through:'7500',percent:'13.6'},{through:null,percent:'2.35'}],
  orderFeeTiers:[{through:'10',amount:'0.30'},{through:null,amount:'0.40'}]},
  postage:{recordUrl:'https://example.org/postage',currency:'USD',status:'sourced',amount:'10.05'}}
const calc=(input,choice=delivery,model=rates)=>unitEconomics(choice,{margin:'30',...input},model)

test('The supplier cap and sale thresholds cover selling expenses only once',()=>{
  const input={sale:'25',sellingFeePercent:'12',otherCost:'4'}
  const c=calc(input)
  assert.equal(c.estimates,false)
  assert.equal(c.covered,45.45)
  assert.equal(c.minimum,68.96)
  assert.equal(c.afterCharges,-17.99)
  assert.equal(c.maxDelivered,10.5)
  assert.equal(c.ceiling,17.5)
  assert.equal(c.room,-25.49)
  assert.equal(calc({...input,sale:'68.95'}).room,-.01)
  assert.equal(calc({...input,sale:'68.96'}).room,0)
  assert.equal(calc({...input,extras:1}).maxDelivered,9.50)
  assert.equal(calc({...input,sale:1}).maxDelivered,-3.42)
  assert.equal(calc({...input},{kind:'tracked',amount:3.49}).afterCharges,null)
})

test('Only blanks receive disclosed estimates, and they can be turned off',()=>{
  const c=calc({sale:25})
  assert.equal(c.estimates,true)
  assert.equal(c.contribution,null)
  assert.equal(c.afterCharges,-24.84)
  assert.equal(c.fee,3.80)
  assert.equal(c.maxDelivered,3.65)
  assert.equal(c.covered,53.75)
  assert.equal(calc({sale:25,sellingFeePercent:0}).afterCharges,-21.04)
  assert.equal(calc({sale:25,otherCost:0}).afterCharges,-14.79)
  assert.equal(calc({sale:25,useEstimate:false}).afterCharges,null)
  assert.equal(calc({sale:25,quantity:2}).afterCharges,null)
  assert.equal(calc({sale:25},delivery,{...rates,schedule:{...rates.schedule,rateTiers:[]}}).afterCharges,null)
  assert.equal(calc({sale:25},delivery,{...rates,postage:null}).afterCharges,null)
})

test('Published fee boundaries and cent rounding match the server schedule',()=>{
  for(const [sale,fee] of [[10,1.66],[10.01,1.76],[7500,1020.40],[7600,1022.75]]){
    assert.equal(calc({sale}).fee,fee)
  }
  for(const amount of [0.01,3.49,35.99,104.99,7000,7499,8200]){
    for(const margin of [0,10,20,30,50]){
      const choice={kind:'delivered',amount}
      const c=calc({margin},choice)
      assert.ok(calc({sale:c.minimum,margin},choice).room>=0)
      assert.ok(calc({sale:(c.minimum-.01).toFixed(2),margin},choice).room<0)
      assert.ok(calc({sale:c.covered,margin},choice).afterCharges>=0)
      assert.ok(calc({sale:(c.covered-.01).toFixed(2),margin},choice).afterCharges<0)
    }
  }
})

test('Foreign reference currencies can appear only as dated comparison records',()=>{
  const now=Date.parse('2026-12-15T12:00Z')
  const sale={currency:'GBP',specialistSale:true,comparisonOnly:true,amount:699,checkedAt:'2026-12-15',
    observationDate:'2026-11-05',recordLocator:'record',recordUrl:'https://example.org/456',status:'sourced'}
  assert.ok(recentSale(sale,now,true))
  assert.equal(recentSale(sale,now),false)
  assert.ok(!recentSale({...sale,comparisonOnly:false},now,true))
  assert.ok(!recentSale({...sale,observationDate:'2026-01-01'},now,true))
})
