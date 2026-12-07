import test from 'node:test';
import assert from 'node:assert/strict';
import {activeInputs,assess,calculate,createEconomics,editInput,economicsOf,normalizedSummary,testEconomics,verificationChecks,withScenario} from '../src/economics.js';
import {checkedTransfer,currentRecordIssue,recordSignature,reportConflicts} from '../src/referenceEvidence.js';

test('a contextual import estimate preserves its quoted shipment quantity and leaves unspecified assumptions blank',()=>{
  const model={investmentContext:{},economicInputs:{quantity:40,sellable:40,unitPrice:2.5,sellingPrice:6,freight:20,insurance:0,entryChargeTotal:8,entryChargeQuantity:40,sellingFee:0,fulfillment:0.5}};
  const result=calculate(activeInputs(model));
  assert.equal(result.upfront,128);
  assert.equal(result.orderProfit,92);
  assert.equal(result.affordableQuantity,null);
  assert.equal(calculate(activeInputs(editInput(model,'CN_US','quantity',80))).upfront,null);
  const empty=calculate(activeInputs({investmentContext:{},economicInputs:{}}));
  assert.equal(empty.quantity,null);assert.equal(empty.sellable,null);assert.equal(empty.budget,null);
});

test('only current eligible records can feed a new cost calculation',()=>{
  const day=new Date('2026-12-07T12:00:00Z');
  assert.match(currentRecordIssue({validUntil:'2026-12-06'},'',day),/renewed quote/);
  assert.match(currentRecordIssue({validFrom:'2026-12-08'},'',day),/future/);
  assert.equal(currentRecordIssue({validUntil:'2026-12-07'},'',day),'');
  assert.match(currentRecordIssue({validUntil:'2026-12-07'},'2026-12-09',day),/renewed quote/);
  assert.match(currentRecordIssue({quality:{status:'historical',detail:'Historical observation.'}},'',day),/Historical/);
  assert.match(currentRecordIssue({actionablePrice:false},'',day),/availability/);
  assert.match(currentRecordIssue({quality:{availabilityStatus:'reported-unavailable'}},'',day),/availability/);
  assert.match(currentRecordIssue({validUntil:'unknown'},'',day),/validity dates/);
  assert.match(currentRecordIssue({quality:{status:'dated',effectiveDate:'2026-11-29'}},'',day,'fx'),/seven days/);
  assert.equal(currentRecordIssue({quality:{status:'dated',effectiveDate:'2026-11-30'}},'',day,'fx'),'');
  assert.match(currentRecordIssue({quality:{status:'observed',checkedAt:'2026-12-06T11:59:59Z'}},'',day,'sellingPrice'),/Reopen the listing/);
});

const inputs=()=>({...testEconomics().scenarios.Base});
const close=(actual,expected)=>assert.ok(Math.abs(actual-expected)<1e-8,`${actual} differs from ${expected}`);

test('specified test data and freight sensitivity',()=>{
  const i=inputs(), base=calculate(i);
  close(base.landedPerUnit,10.8); close(base.breakEven,15);close(base.profitPerUnit,4.5);close(base.margin,22.5);
  close(base.upfront,1080);close(base.orderProfit,450);close(base.roi,450/1080*100);close(base.maxFreight,130);
  const raised=calculate({...i,freight:180});close(raised.upfront,1180);close(raised.landedPerUnit,11.8);close(raised.margin,17.5);close(raised.orderProfit,350);close(raised.breakEven,14.5/.9);assert.ok(raised.affordableQuantity<base.affordableQuantity);
});
test('equal numbers in different currencies and scales require distinct records and documented conversions',()=>{
  const left={id:'left',direction:'CN_US',metric:'unitPrice',value:10,currency:'USD',unit:'per box',packSize:'5'},right={...left,id:'right',currency:'CNY',unit:'per item',packSize:'1'};
  const report={direction:'CN_US',referenceEvidence:{quotes:[left,right]}};
  const [conflict]=reportConflicts(report);assert.ok(conflict.differences.includes('currency'));assert.ok(conflict.differences.includes('unit'));assert.equal(conflict.status,'Different scope');
  const i=activeInputs(report);assert.ok(checkedTransfer('unitPrice',left,i,'10').error);assert.ok(checkedTransfer('unitPrice',right,i,'10').error);
  const conversion={enabled:true,numerator:'1',denominator:'5',date:'2026-12-01',source:'Test carton specification 25',reason:'5 separate sellable items per priced box'};
  const usd=checkedTransfer('unitPrice',left,i,'10',conversion);assert.equal(usd.value,2);assert.match(usd.conversion.formula,/10 × 1 × 1 ÷ 5 = 2/);
  assert.ok(checkedTransfer('unitPrice',left,i,'10',{...conversion,denominator:1}).error);
  assert.ok(checkedTransfer('unitPrice',right,i,'10',{...conversion,denominator:1}).error);
  const cny=checkedTransfer('unitPrice',right,i,'10',{...conversion,denominator:1,fx:0.14});close(cny.value,1.4);
});
test('unknown duty, zero duty, and a fully included freight charge stay distinct',()=>{
  const i=inputs();assert.equal(calculate({...i,dutyRate:''}).upfront,null);assert.equal(calculate({...i,includeDuty:true,dutyRate:''}).upfront,null);
  const included=calculate({...i,includeFreight:true,freight:999});close(included.upfront,1000);close(included.landedPerUnit,10);assert.equal(included.maxFreight,null);assert.equal(calculate(i).issues.length,0);
});
test('MOQ and budget after reserve, eligibility by quantity tier',()=>{
  const base=inputs();const r=calculate({...base,moq:300,budget:2000,reserve:100});assert.equal(r.affordableQuantity,182);assert.equal(r.meetsMOQ,false);close(r.remaining,820);close(r.minCost,3080);
  assert.equal(calculate({...base,tierMax:135}).affordableQuantity,135);assert.equal(calculate({...base,tierMin:250}).affordableQuantity,0);assert.ok(calculate({...base,tierMin:250}).issues.some(s=>s.includes('tier')));
});
test('recovery requires documentation and affects economic cost only',()=>{
  const i={...inputs(),taxRate:10,recoveryRate:50};const unsupported=calculate(i);assert.equal(unsupported.cost.recoverable,0);assert.ok(unsupported.issues.some(s=>s.includes('recovering')));
  const supported=calculate({...i,recoveryEvidence:'Verified eligibility, test only'});close(supported.upfront,1180);close(supported.cost.recoverable,50);close(supported.cost.economic,1130);
  const capped={...i,recoveryAmount:105,freightInBasis:true,recoveryEvidence:'Example capped recovery'};
  const threshold=calculate(capped).maxFreight;close(threshold,50+80/1.1);close(calculate({...capped,freight:threshold}).margin,20);
});
test('sellable units and currency-specific conversions',()=>{
  const i={...inputs(),supplierCurrency:'CNY',unitPrice:70,fx:1/7,lossRate:12};let r=calculate(i);assert.equal(r.sellable,88);close(r.upfront,1080);close(r.landedPerUnit,1080/88);
  assert.equal(calculate({...i,sellable:95}).sellable,95);assert.equal(calculate({...i,fx:''}).landedPerUnit,null);assert.ok(calculate({...i,sellable:101}).issues.length);
});
test('quote expiration and downside gate',()=>{
  const e=testEconomics();e.testData=false;e.scenarios.Base.expiry='2000-01-01';assert.equal(assess({economics:e}).verdict,'Pending verification');assert.match(assess({economics:e}).next,/expired/);
  e.scenarios.Base.expiry='';e.scenarios.Base.quoteDate='2025-02-01';e.scenarios.Base.entryDate='2099-01-01';e.scenarios.Base.manufacture='Test country';e.scenarios.Base.shippingOrigin='Test port';assert.equal(assess({economics:e}).verdict,'Pending verification');
  e.checks=Object.fromEntries(verificationChecks.map(([key])=>[key,{reference:'https://example.org/'}]));assert.equal(assess({economics:e}).verdict,'Pending verification');
  e.checks=Object.fromEntries(verificationChecks.map(([key])=>[key,{reference:'Test report 103, page 2',finding:'Applies to the order model and its stated terms',checkedAt:'2025-01-02',outcome:'confirmed',status:'user-provided'}]));assert.equal(assess({economics:e}).verdict,'Test small');
  e.scenarios.Low={...e.scenarios.Base};assert.equal(assess({economics:e}).verdict,'Test small');e.scenarios.Low.freight=95;assert.equal(assess({economics:e}).verdict,'Go');e.scenarios.Base.moq=300;assert.equal(assess({economics:e}).verdict,'Avoid');
});
test('conflicting values are quarantined; changing source evidence invalidates an old explicit selection',()=>{
  const a={value:'USD 8',unit:'unit',currency:'USD',recordLocator:'Record A'},b={...a,value:'USD 12',recordLocator:'Record B'};
  const base={title:'Test stand',direction:'CN_US',economicInputs:{unitPrice:10},evidenceConflicts:[{id:'a',field:'unitPrice',status:'unresolved',material:true,records:[a,b]}]};
  assert.equal(assess(base).verdict,'Pending verification');assert.ok(activeInputs(base).blockedFields.includes('unitPrice'));
  const chosen={...base,evidenceResolutions:{a:{record:a,records:[a,b],signature:recordSignature([a,b]),reason:'Matched exact variant',direction:'CN_US'}}};assert.equal(reportConflicts(chosen)[0].status,'Resolved');
  const changed={...chosen,evidenceConflicts:[{...base.evidenceConflicts[0],records:[a,{...b,value:'USD 13'}]}]};assert.equal(reportConflicts(changed)[0].status,'Unresolved');assert.ok(activeInputs(changed).blockedFields.includes('unitPrice'));
  const manual={title:'Test',direction:'CN_US',referenceEvidence:{sample:[{id:'a',direction:'CN_US',metric:'sellingPrice',value:20,currency:'USD',variant:'red'},{id:'b',direction:'CN_US',metric:'sellingPrice',value:25,currency:'USD',variant:'blue'}]}};assert.equal(reportConflicts(manual)[0].status,'Different scope');assert.ok(activeInputs(manual).blockedFields.includes('sellingPrice'));
});
test('market intent, bound on MOQ goods, and independent customs origin fields',()=>{
  const trend={intent:'trends',decision:{reason:'Dated launches needed',risk:'An asking price cannot establish adoption.',next:'Confirm the launch announcement.'}};
  assert.equal(assess(trend).next,trend.decision.next);
  const budget={intent:'budget',economicInputs:{moq:250,unitPrice:10,budget:2000}};
  assert.equal(assess(budget).verdict,'Avoid');assert.match(assess(budget).reason,/\$2,500.00/);assert.equal(calculate(activeInputs(budget)).meetsMOQ,false);
  const cheaper=editInput(budget,'CN_US','unitPrice',5);assert.equal(assess(cheaper).verdict,'Pending verification');
  for(const route of ['CN_US','US_CN']) {const i=activeInputs({},route);assert.equal(i.manufacture,'');assert.equal(i.shippingOrigin,'');assert.equal(i.entryDate,'');}
  const actual=activeInputs({sections:[{items:[{label:'Country of manufacture',value:'Vietnam',status:'user-provided'},{label:'Shipping origin',value:'China',status:'user-provided'}]}]},'CN_US');assert.equal(actual.manufacture,'Vietnam');assert.equal(actual.shippingOrigin,'China');
});
test('scenarios, imported evidence and overrides remain independent',()=>{
  const raw={title:'Sample',direction:'CN_US',economicInputs:{unitPrice:'70',supplierCurrency:'CNY'},inputSources:{unitPrice:{source:'Original quote'}}};assert.equal(activeInputs(raw).fx,'');
  const adjusted=editInput(raw,'CN_US','unitPrice','80');assert.equal(economicsOf(adjusted).history.Base.unitPrice.evidence.source,'Original quote');assert.equal(raw.economicInputs.unitPrice,'70');
  const high=editInput(withScenario(adjusted,'CN_US','High'),'CN_US','unitPrice','90');assert.equal(activeInputs(high).unitPrice,'90');assert.equal(economicsOf(high).scenarios.Base.unitPrice,'80');
  const switched=editInput(high,'CN_US','currency','CNY');assert.equal(activeInputs(switched).budget,'');assert.equal(activeInputs(switched).fx,1);
  assert.equal(normalizedSummary({economics:testEconomics()}).verdict,'Pending verification');assert.ok(createEconomics('US_CN').scenarios.Base.direction==='US_CN');
});
