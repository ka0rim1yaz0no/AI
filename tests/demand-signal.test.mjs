import test from 'node:test'
import assert from 'node:assert/strict'
import {demandSignal} from '../src/demandSignal.js'

const checkedAt = '2026-04-21T10:00:00Z'
const now = Date.parse(checkedAt)+30000
const product = 'Brand Model XT45'
const sale = {
  status:'sourced', checkedAt, observationDate:'2026-04-20', priceRole:'marketplace-completed-sale',
  recordUrl:'https://market.example/itm/abcd',recordLocator:'Sold record abcd',sourceName:'Seller archive',
  transactionId:'abcd',saleState:'completed',saleMarketType:'consumer-resale',priceBasis:'item-only',
  country:'US',market:'United States',marketplace:'example-us',condition:'Open box',
  variant:product,amount:'34.95',currency:'USD',
}
const count = {
  status:'sourced', checkedAt, periodStart:'2026-04-01',periodEnd:'2026-04-19',
  recordUrl:'https://merchant.example/product/XT45',recordLocator:'Units sold',country:'US',
  variant:product,priceRole:'merchant-reported-sold-units',quantity:42,unit:'units sold',
}
const tracked = {
  kind:'tracked', row:{checkedAt, title:'Brand Model XT48', sourceMethod:'Kubabu',
    listingId:'1005001234567890',url:'https://www.aliexpress.com/item/1005001234567890.html',
    referenceUrl:'https://kubabu.com/item/1005001234567890/keyboard/',pageDate:'2026-04-17',
    reportedOrders:1320,reportedRating:4.9},
}
const report = (...items) => ({title:product, checkedAt, direction:'CN_US', sections:[{items}]})

test('use the latest completed sale for the report product, independent of selected listing',()=>{
  const older = {...sale,transactionId:'older',observationDate:'2026-04-16',amount:60}
  const result = demandSignal(report(older,sale,count),tracked,now)
  assert.deepEqual(result,{kind:'sale',scope:'report',value:'USD 34.95',label:'Completed resale',
    detail:'Report product · Brand Model XT45 · Open box · United States · 2026-04-20',
    url:sale.recordUrl,source:'Seller archive',date:'2026-04-20'})
})

test('decline wrong variants, conflicting transactions, expired, unsupported or future observations',()=>{
  for(const change of [
    {variant:'Brand Model XT48'},{country:'CN'},{observationDate:'2025-12-16'},
    {quality:{status:'unverified'}},{observationDate:'2026-04-22'},{observationDate:'2026-02-31'},
    {recordLocator:null},{recordUrl:'https://market.example/'},{recordUrl:'javascript:alert(1)'},
    {priceRole:'merchant-retail-ask'},{priceRole:'marketplace-comparable-sale'},
    {saleState:'unpaid'},{priceBasis:'hammer'},{status:'estimated'},{comparisonOnly:true},
  ]) assert.equal(demandSignal(report({...sale,...change}),null,now),null,JSON.stringify(change))
  assert.equal(demandSignal(report(sale,{...sale,amount:3}),null,now),null)
  assert.equal(demandSignal({...report(sale),investmentContext:{photoIdentification:{}}},null,now),null)
  assert.equal(demandSignal({...report(sale),productOverview:{name:product,condition:'New'}},null,now),null)
  assert.equal(demandSignal({...report(sale),productOverview:{name:product,size:'XL'}},null,now),null)
})

test('use only the destination volume with a known date range and unit',()=>{
  const result = demandSignal({...report(),productEvidence:{facts:[count]}},null,now)
  assert.equal(result.kind,'volume')
  assert.equal(result.scope,'report')
  assert.equal(result.value,'42 units')
  assert.match(result.detail,/US · 2026-04-01 to 2026-04-19/)
  for (const change of [{country:null},{periodEnd:null},{periodStart:'2026-04-20'},{quantity:-1},
    {quantity:null},{periodEnd:'2026-05-10'},{periodStart:'invalid'}])
    assert.equal(demandSignal(report({...count,...change}),null,now),null,JSON.stringify(change))
  const cases = {...count,quantity:'45.33',market:'Montgomery County, Maryland',
    priceRole:'county-reported-sold-units',label:'Montgomery County retail cases sold'}
  assert.equal(demandSignal(report(cases),null,now).value,'45.33 cases')
  const china = {...report({...count,country:'CN'}),direction:'US_CN'}
  assert.match(demandSignal(china,null,now).detail,/CN · 2026/)
})

test('a calculated sale sample requires distinct cited transactions',()=>{
  const sample = {...count,status:'calculated',priceRole:'documented-completed-sales',marketplace:sale.marketplace,
    periodEnd:sale.observationDate,amount:'2',calculationInputs:[sale,{...sale,transactionId:'next'}]}
  assert.equal(demandSignal(report(sample),null,now).label,'Documented sample')
  assert.equal(demandSignal(report({...sample,calculationInputs:[sale,sale]}),null,now),null)
  assert.equal(demandSignal(report({...sample,calculationInputs:[]}),null,now),null)
})

test('tracker orders remain tied to one listing with unknown geography and period',()=>{
  const signal=demandSignal(report(),tracked,now)
  assert.deepEqual(signal,{kind:'orders',scope:'listing',label:'Reported orders',value:'1,320',
    detail:'Selected listing · Period unspecified · Market unspecified · Checked 2026-04-21 · 4.9/5 rating',
    date:'2026-04-21',source:'Kubabu',url:tracked.row.referenceUrl})
  for (const change of [{reportedOrders:undefined},{reportedOrders:12.2},{reportedOrders:-1},
    {referenceUrl:'https://kubabu.com/item/1005001234567899/keyboard/'},{listingId:'9999'},
    {sourceMethod:'ChartBuy'},{conflict:true},{pageDate:'2026-04-22'},{pageDate:'2026-02-14'}])
    assert.equal(demandSignal(report(),{...tracked,row:{...tracked.row,...change}},now),null,JSON.stringify(change))
  assert.equal(demandSignal(report(),tracked,now+3600000),null)
  assert.equal(demandSignal(null,null,now),null)
})

test('direct sales count is publisher-reported activity, never a completed transaction',()=>{
  const offer = {kind:'direct',row:{url:tracked.row.url,title:product,checkedAt,recentSales:80,recentSalesPeriod:'Last 30 days'}}
  const signal = demandSignal(null,offer,now)
  assert.equal(signal.kind,'orders')
  assert.equal(signal.label,'Reported sales')
  assert.match(signal.detail,/Last 30 days · Market unspecified/)
  assert.equal(signal.url,tracked.row.url)
})
