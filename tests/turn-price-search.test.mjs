import test from 'node:test'
import assert from 'node:assert/strict'
import {restoredPriceSearch,turnPriceSearch} from '../src/marketplacePriceState.js'

const early={jobId:'price-A',query:'Wireless keyboard',deliveryDestination:'Portland 97201',orderQuantity:1}
const lookup=(report,ack=early)=>turnPriceSearch(ack,report,'CN_US','price-A')

test('only a completed same-product analyst job can restore the early price search on reload',()=>{
  const job={id:'price-A',status:'done',tradelane:true,priceSearch:{query:early.query},
    result:{direction:'CN_US',report:{direction:'CN_US',kind:'general'}}}
  assert.deepEqual(restoredPriceSearch(job,job.id),{jobId:job.id,query:early.query})
  assert.equal(restoredPriceSearch(job,'price-B'),null)
  for(const changes of [{status:'stopped'},{tradelane:false},{priceSearch:null},
    {result:{direction:'US_CN'}},{result:{direction:'CN_US',report:{productOverview:{name:'Other'}}}}]){
    assert.equal(restoredPriceSearch({...job,...changes},job.id),null)
  }
})

test('the same job keeps its independent price panel after a general answer or a missing final query',()=>{
  assert.equal(lookup(null),early)
  assert.equal(lookup({kind:'general',direction:'CN_US'}),early)
  assert.equal(lookup({priceSearch:{},productOverview:{name:'Wireless  Keyboard'}}),early)
  const final={query:'Mechanical keyboard',orderQuantity:2}
  assert.equal(lookup({priceSearch:final}),final)
})

test('a new job, changed product, restricted answer or different route cannot reuse an early search',()=>{
  assert.equal(turnPriceSearch(early,null,'CN_US','price-B'),null)
  assert.equal(turnPriceSearch(early,null,'US_CN','price-A'),null)
  const reverse={jobId:'price-B',query:'Wireless keyboard',direction:'US_CN'}
  assert.equal(turnPriceSearch(reverse,{direction:'US_CN'},'US_CN','price-B'),reverse)
  for(const report of [
    {direction:'US_CN'},{suppressDiscovery:true},{categoryShortlist:{}},{productReports:[{}]},
    {trendRoundup:{}},{launchResearch:{}},{marketplace:{categoryRanking:{}}},
    {productQueryScope:{scope:'seller markets checked',metric:'completed'}},
    {investmentContext:{candidates:[{name:'Travel mug'}],selected:0}},
    {investmentContext:{candidates:[{name:'A'},{name:'B'}]}},
    {productOverview:{name:'Wired keyboard'}},{sourceScope:'aliexpress-only'},
  ])assert.equal(lookup(report),null)
  const scoped={...early,supplierOnly:true}
  assert.equal(lookup({sourceScope:'aliexpress-only'},scoped),scoped)
  assert.equal(lookup({title:'Product research'},null),null)
})
