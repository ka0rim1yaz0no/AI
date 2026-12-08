import test from 'node:test';
import assert from 'node:assert/strict';
import {calculateLane,editLaneInput,initialLaneInputs} from '../src/tradeLaneMath.js';

const draft = (values = {},direction = 'CN_US') => ({
  ...initialLaneInputs(direction,null,'2026-12-09'),quantity:2,unitPrice:10,freightMode:'total',freight:6,
  insurance:0,brokerFee:0,deliveryFee:0,otherImportFees:0,dutyRate:5,section301:10,otherDutyRate:0,
  entryType:'informal',sellingPrice:30,marketplaceRate:10,adRate:2,sellerShipping:2,fixedSellingFee:.5,
  saleTaxBasis:1,consumptionRate:0,specificTax:0,vatRate:13,...values,
});
const row = (result,label) => result.rows.find(([name]) => name === label)?.[1];

test('US order contains both percentage duties, the chosen entry fee, domestic postage and all selling charges', () => {
  const r=calculateLane(draft());
  assert.equal(r.landed,31.77);
  assert.equal(r.sellingCosts,12.4);
  assert.equal(r.profit,15.83);
  assert.equal(r.breakEven,21.01);
  assert.equal(r.ceiling,23.8);
  assert.ok(Math.abs(r.margin-15.83/60*100)<.000001);
  assert.ok(Math.abs(r.roi-15.83/31.77*100)<.000001);
});
test('US fee table starts and ends with fiscal 2027, and harbor tax applies to ocean only', () => {
  for (const [unitPrice,want] of [[10,34.58],[5000,34.64],[200000,670.86]]) {
    const r=calculateLane(draft({unitPrice,entryType:'formal',method:'fcl'}));
    assert.equal(row(r,'Customs processing'),want);
    assert.equal(row(r,'Harbor maintenance'),Math.round(unitPrice*.0025*100)/100);
  }
  assert.equal(row(calculateLane(draft()),'Harbor maintenance'),0);
  for (const date of ['2026-09-30','2027-10-01','2027-02-31']) {
    assert.equal(calculateLane(draft({entryDate:date})).landed,null);
    assert.equal(row(calculateLane(draft({entryDate:date,entryType:'custom',processingFee:4})),'Customs processing'),4);
  }
});
test('freight uses the greater billing weight, LCL minimum and whole containers', () => {
  for (const [method,kg,expected] of [
    ['express',.1,48],['air',.1,40],['air',80,160],['lcl',.1,1],['lcl',1600,3.2],['fcl',80,3],
  ]) {
    const r=calculateLane(draft({method,freightMode:'rate',weightKg:kg,lengthCm:120,widthCm:50,heightCm:20,freightRate:1,containers:3}));
    assert.equal(row(r,'International freight'),expected);
  }
  assert.equal(row(calculateLane(draft({method:'fcl',freightMode:'rate',freightRate:1000,containers:1.5})),'International freight'),null);
});
test('China general trade taxes the CIF basis and grosses up specific and percentage consumption tax', () => {
  const r=calculateLane(draft({unitPrice:40,freight:15,insurance:5,consumptionRate:10,specificTax:3,dutyRate:5,otherDutyRate:3},'US_CN'));
  assert.equal(row(r,'Import duty'),8);
  assert.equal(row(r,'Consumption tax'),15.33);
  assert.equal(row(r,'Import VAT'),16.03);
  assert.equal(r.landed,139.36);
  const compound=calculateLane(draft({unitPrice:40,freight:15,insurance:5,dutyBasis:'compound',specificDuty:4,
    consumptionRate:0,specificTax:0,dutyRate:5,otherDutyRate:3},'US_CN'));
  assert.equal(row(compound,'Import duty'),12);
  assert.equal(row(compound,'Import VAT'),14.56);
});
test('consumer retail uses actual transaction value and enforces single-order and annual eligibility', () => {
  const form=draft({regime:'cbec',consumerValue:100,fx:7,annualSpend:25000,approvedConsumer:true},'US_CN');
  const r=calculateLane(form);
  assert.equal(row(r,'Import duty'),0);
  assert.equal(row(r,'Import VAT'),9.1);
  assert.equal(r.landed,35.1);
  assert.ok(r.breakEven>0 && r.breakEven<30);
  const revised=price=>calculateLane({...form,sellingPrice:price,consumerValue:40+price*2}).profit;
  assert.ok(revised(r.breakEven)>=0);
  assert.ok(revised(r.breakEven-.01)<0);
  assert.equal(calculateLane({...form,approvedConsumer:false}).landed,null);
  assert.equal(calculateLane({...form,annualSpend:25700}).landed,null);
  assert.equal(calculateLane({...form,consumerValue:800,annualSpend:0}).landed,null);
  const full=calculateLane({...form,consumerValue:800,quantity:1,annualSpend:0});
  assert.equal(row(full,'Import duty'),40);
  assert.equal(row(full,'Import VAT'),109.2);
});
test('parcel uses the assessed value, tax threshold and indivisible exception, with no commercial profit', () => {
  const form=draft({regime:'parcel',approvedConsumer:true,parcelValue:50,fx:5,parcelRate:20},'US_CN');
  assert.equal(row(calculateLane(form),'Personal parcel tax'),0);
  assert.equal(row(calculateLane({...form,parcelValue:51}),'Personal parcel tax'),10.2);
  assert.equal(calculateLane({...form,parcelValue:401}).landed,null);
  const single=calculateLane({...form,parcelValue:401,indivisible:true,quantity:1});
  assert.equal(row(single,'Personal parcel tax'),80.2);
  assert.equal(single.profit,null);
});
test('unconfirmed inputs preserve known subtotals and thresholds without filling unknown charges', () => {
  const r=calculateLane(draft({brokerFee:''}));
  assert.equal(r.landed,null);
  assert.equal(r.profit,null);
  assert.equal(r.ceiling,23.8);
  assert.equal(row(r,'Goods value'),20);
  assert.equal(calculateLane(draft({marketplaceRate:''})).profit,null);
  assert.ok(calculateLane(draft({marketplaceRate:90,adRate:20})).profit<0);
  assert.equal(calculateLane(draft({marketplaceRate:90,adRate:20})).breakEven,null);
  assert.equal(calculateLane(draft({quantity:1.5})).unit,null);
  assert.equal(calculateLane(draft({consumptionRate:100},'US_CN')).landed,null);
});
test('a complete duty-paid quote bypasses itemized charges exactly once', () => {
  const r=calculateLane(draft({landedMode:'total',landedTotal:30}));
  assert.deepEqual(r.rows,[['Delivered duty-paid order total',30]]);
  assert.equal(r.profit,17.6);
  assert.equal(calculateLane(draft({taxMode:'total',importChargeTotal:10})).landed,36);
});
test('calculator transfer retains measured zeroes and filters currency or lane mismatches', () => {
  const seed={name:'Test product',quantity:1,currency:'USD',direction:'CN_US',landedTotal:23.45,freight:0,importChargeTotal:0};
  const form=initialLaneInputs('CN_US',seed);
  assert.equal(form.freight,'0');
  assert.equal(form.landedMode,'total');
  assert.equal(initialLaneInputs('US_CN',seed).landedTotal,'');
  assert.equal(initialLaneInputs('CN_US',{...seed,currency:'CNY'}).landedTotal,'');
  assert.equal(initialLaneInputs('CN_US',null).quantity,'1');
});

test('completed-sale seed transfers shipping revenue and observed fee to the documented acquisition ceiling', () => {
  const seed={name:'Test card',sellingPrice:36,buyerShipping:1.35,totalSellingFee:3.18,sellerShipping:1.31};
  const form=initialLaneInputs('CN_US',seed);
  const partial=calculateLane(form);
  assert.equal(form.marketFeeMode,'total');
  assert.equal(partial.transactionBalance,32.86);
  assert.equal(partial.profit,null);
  const priced={...form,landedMode:'total',landedTotal:25,adRate:0,otherSellingCosts:0,marketplaceRate:90,fixedSellingFee:5};
  const full=calculateLane(priced);
  assert.equal(full.profit,7.86);
  assert.equal(full.ceiling,32.86);
  assert.equal(full.breakEven,null);
  for(const [key,value] of [['sellingPrice',37],['buyerShipping',2],['quantity',2],['name','Different card'],['saleTaxBasis',2],['marketFeeMode','rate']]){
    const revised=editLaneInput(priced,key,value,seed);
    assert.equal(revised.totalSellingFee,'');
    assert.equal(calculateLane(revised).transactionBalance,null);
  }
  assert.equal(editLaneInput(priced,'sellerShipping',2,seed).totalSellingFee,'3.18');
  assert.equal(initialLaneInputs('CN_US',{sellingPrice:36,totalSellingFee:3.18}).buyerShipping,'');
});

test('manual percentage schedule charges commission on separately collected shipping and excludes buyer tax from revenue', () => {
  const form=draft({quantity:1,landedMode:'total',landedTotal:20,sellingPrice:30,buyerShipping:5,sellerShipping:4,
    marketplaceRate:10,saleTaxBasis:2,adRate:0,fixedSellingFee:0});
  const result=calculateLane(form);
  assert.equal(result.sellingCosts,7.7);
  assert.equal(result.profit,7.3);
  assert.equal(result.ceiling,27.3);
  assert.equal(result.breakEven,21.89);
});
