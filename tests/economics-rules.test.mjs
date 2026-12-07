import assert from 'node:assert/strict';
import test from 'node:test';
import {activeInputs,assess,calculate,currencyText,editInput,testEconomics,verificationChecks,withScenario} from '../src/economics.js';
import {cash} from '../src/economicsRules.js';

const base=()=>({...testEconomics().scenarios.Base,quantity:10,freight:0,unitPrice:5,moq:1,entryDate:'2026-06-01',manufacture:'China',
  shippingOrigin:'Shanghai',classification:'Test line',channel:'Example marketplace',feeCategory:'Household',sellerPlan:'Individual',fulfillmentType:'Self'});
const duty={source:'Test ruling, line 2',country:'US',currency:'USD',origin:'China',classification:'Test line',checked:'2020-06-01',start:'2020-05-01',
  end:'2029-12-31',percent:5,perUnit:.5,unit:'purchased item',fixed:1,minimum:10,maximum:20};
const fee={source:'Test seller statement, section 4',country:'US',currency:'USD',marketplace:'Example marketplace',category:'Household',
  plan:'Individual',fulfillment:'Self',checked:'2020-06-01',start:'2020-05-01',end:'2029-12-31',fixed:.3,
  includeBuyerShipping:true,includeSalesTax:true,tierMode:'marginal',tiers:[{upTo:10,rate:10},{upTo:null,rate:5}]};
const run=(changes={})=>calculate({...base(),...changes});

test('compound, minimum and maximum duty apply only to the exact classification, direction, origin and entry date',()=>{
  const schedule=JSON.stringify(duty);
  assert.equal(run({customsSchedule:schedule,dutyRate:''}).cost.baseDuty,10);
  assert.equal(run({customsSchedule:schedule,quantity:25}).cost.baseDuty,19.75);
  assert.equal(run({customsSchedule:schedule,quantity:100}).cost.baseDuty,20);
  for(const changed of [{direction:'US_CN'},{manufacture:'Mexico'},{classification:'Other line'},{entryDate:'2030-01-01'},{currency:'CNY'}])
    assert.equal(run({...changed,customsSchedule:schedule}).upfront,null);
  assert.equal(run({customsSchedule:JSON.stringify({...duty,country:'CN',currency:'CNY',origin:'USA'}),direction:'US_CN',manufacture:'USA',currency:'CNY',supplierCurrency:'CNY'}).cost.baseDuty,10);
  assert.equal(run({customsSchedule:JSON.stringify({...duty,unit:'kilogram'})}).cost,null);
  assert.equal(run({customsSchedule:JSON.stringify({...duty,unit:'kilogram',percent:0,fixed:0,minimum:0,perUnit:2.5}),customsUnit:'kilogram',customsUnitsPerItem:0.75}).cost.baseDuty,18.75);
});
test('versioned marginal and whole-price selling schedules include the exact shipping and tax base',()=>{
  const order={saleDate:'2026-06-01',feeSchedule:JSON.stringify(fee),sellingPrice:15,buyerShipping:3,buyerTax:2,sellingFee:'',fulfillment:0};
  const market=run(order);
  assert.equal(market.sellerFeePerUnit,1.8);
  assert.equal(market.profitPerUnit,11.2);
  const whole=run({...order,feeSchedule:JSON.stringify({...fee,tierMode:'whole',minimum:1.5})});
  assert.equal(whole.sellerFeePerUnit,1.5);
  for(const changed of [{saleDate:'2040-01-01'},{saleDate:'2026-02-30'},{sellerPlan:'Enterprise'},{channel:'Other marketplace'},{buyerTax:''},{fulfillmentType:'Partner'}])
    assert.equal(run({...order,...changed}).orderProfit,null);
  for(const schedule of [fee,{...fee,tierMode:'whole'}]) {
    const offer={...order,feeSchedule:JSON.stringify(schedule),unitPrice:19};
    const price=run(offer).breakEven;
    assert.ok(run({...offer,sellingPrice:price}).profitPerUnit>=0);
    assert.ok(run({...offer,sellingPrice:price-.01}).profitPerUnit<0);
  }
});
test('decimal purchase cost, half-up bill rounding and currency-specific decimals',()=>{
  assert.equal(run({unitPrice:.1,quantity:3}).cost.goods,.3);
  assert.equal(currencyText(1.005),'$1.01');
  assert.equal(cash(2.5,'JPY').toNumber(),3);
  assert.equal(cash('2.5555','KWD').toNumber(),2.556);
});
test('cash, economic cost and unsold inventory stay separate from contribution and period net profit',()=>{
  const r=run({unitsSold:4,unitPrice:5,sellingPrice:10,sellingFee:0,fulfillment:1,taxRate:10,recoveryRate:100,recoveryEvidence:'Test recovery',expenses:5,incomeTax:2});
  assert.equal(r.cost.upfront,55);
  assert.equal(r.cost.economic,50);
  assert.equal(r.revenue,40);
  assert.equal(r.goodsSold,20);
  assert.equal(r.remainingInventory,6);
  assert.equal(r.grossProfit,20);
  assert.equal(r.orderProfit,16);
  assert.equal(r.breakEvenUnits,2);
  assert.equal(r.netProfit,9);
  assert.equal(r.cashRecovered,36);
  assert.equal(run().netProfit,null);
  assert.equal(run({unitsSold:12}).orderProfit,null);
  assert.equal(run({maxFreight:0,sellingPrice:10,sellingFee:0,fulfillment:1,target:20}).maxSupplierPrice,7);
});
test('a selected freight quote validates the actual shipment size, route, dates, service and origin each time',()=>{
  const e=testEconomics(),quote={cost:30,units:100,route:'Shanghai to LA',size:'4 cartons',currency:'USD',scope:'Door to door',source:'Carrier test 73',date:'2025-01-01',expiry:'2099-05-02'};
  e.scenarios.Base.freight=30;e.evidence.Base={freight:{value:30,source:quote.source,shipmentQuote:{...quote,service:'Air',origin:'',direction:'CN_US'}}};
  const report={economics:e,freightQuotes:{Air:quote}};
  assert.equal(calculate(activeInputs(report)).upfront,1030);
  assert.equal(calculate(activeInputs(editInput(report,'CN_US','quantity','150'))).upfront,null);
  for(const field of ['size','route','expiry','scope','source']) assert.equal(calculate(activeInputs({...report,freightQuotes:{Air:{...quote,[field]:'altered'}}})).upfront,null);
  assert.equal(calculate(activeInputs(report,'US_CN')).upfront,null);
  assert.equal(calculate(activeInputs(editInput(report,'CN_US','shippingOrigin','Guangzhou'))).upfront,null);
  e.evidence.Base.freight={source:quote.source,value:30,conditions:'Air, Shanghai to LA, 100 units, 4 cartons, Door to door'};
  assert.equal(calculate(activeInputs(editInput(report,'CN_US','quantity','50'))).upfront,null);
});
test('expired, forbidden, out-of-tier or stale scenario evidence suppresses financial results and a GO verdict',()=>{
  assert.equal(run({expiry:'2001-01-01'}).orderProfit,null);
  assert.equal(run({tierMax:9}).orderProfit,null);
  const e=testEconomics();e.testData=false;
  Object.assign(e.scenarios.Base,{quoteDate:'2025-01-01',entryDate:'2026-06-01',manufacture:'China',shippingOrigin:'Shenzhen'});
  e.checks=Object.fromEntries(verificationChecks.map(([key])=>[key,{reference:'Test report, page 23',finding:'Verified for this order',checkedAt:'2025-01-02',outcome:'confirmed',status:'user-provided'}]));
  e.scenarios.Low={...e.scenarios.Base,freight:95};
  e.evidence.Low={unitPrice:{value:10,validUntil:'2000-01-01'}};
  assert.equal(assess({economics:e}).verdict,'Test small');
  assert.equal(calculate(activeInputs(withScenario({economics:e},'CN_US','Low'))).upfront,null);
  e.evidence.Base={freight:{useForCost:false}};
  assert.equal(calculate(activeInputs({economics:e})).upfront,null);
});

test('editing quantity rechecks the selected supplier tier, whole packs and MOQ before using the original unit price',()=>{
  const e=testEconomics(); e.scenarios.Base.quantity=24;
  e.evidence.Base={unitPrice:{source:'Supplier quote 23',packMultiple:6,priceTier:'10–30 units',moq:'10'}};
  const report={economics:e};
  const get=qty=>calculate(activeInputs(editInput(report,'CN_US','quantity',qty)));
  assert.equal(get(24).cost.goods,240);
  assert.equal(get(24).affordableQuantity,30);
  assert.equal(get(24).minimumGoods,120);
  for (const qty of [6,19,36]) assert.equal(get(qty).upfront,null);
  e.evidence.Base.unitPrice.priceTier='24';
  assert.equal(get(18).upfront,null);
  e.evidence.Base.unitPrice.priceTier='10+ pcs';
  assert.ok(get(36).upfront>0);
  e.evidence.Base.unitPrice.priceTier='unclear';
  assert.equal(get(24).upfront,null);
});

test('incomplete orders expose only the specified purchase and shipment charges',()=>{
  const data=run({freight:12,taxRate:'',insurance:''});
  assert.equal(data.purchaseCost,50);
  assert.equal(data.knownSubtotal,62);
  assert.equal(data.upfront,null);
  assert.equal(data.orderProfit,null);
});

test('a transaction charge is allocated across items in matching buyer orders',()=>{
  const rule=JSON.stringify({...fee,includeBuyerShipping:false,includeSalesTax:false,fixed:0,fixedPerOrder:.40,tiers:[{rate:0,upTo:null}]});
  const inputs={saleDate:'2026-06-01',feeSchedule:rule,unitsPerOrder:2,unitsSold:8};
  assert.equal(run(inputs).sellerFeePerUnit,.20);
  assert.equal(run({...inputs,unitsSold:7}).orderProfit,null);
  assert.equal(run({...inputs,unitsPerOrder:''}).orderProfit,null);
});

test('itemized acquisition and selling expenses update both cash and contribution exactly once',()=>{
  const fields={itemizePurchase:true,sampleCost:3,labelCost:2,inspectionCost:5,itemizeSales:true,
    fulfillmentUnit:.2,storageUnit:.1,adsUnit:.3,packagingUnit:.1,deliveryUnit:1,returnsUnit:.2,paymentUnit:.1,
    sellingPrice:10,sellingFee:0,fulfillment:999};
  const model=run(fields);
  assert.equal(model.upfront,60);
  assert.equal(model.fixed,2);
  assert.equal(model.orderProfit,20);
  assert.equal(run({...fields,sampleCost:''}).upfront,null);
  assert.equal(run({...fields,storageUnit:''}).orderProfit,null);
});
