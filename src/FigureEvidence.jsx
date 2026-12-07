import React,{createContext,useContext,useState} from 'react';
import {activeInputs,calculate,economicsOf,fieldNames} from './economics';
import {calculationRows} from './calculationProof';
import {EvidenceRecord} from './EvidencePanel';

export const FinanceEvidence=createContext(null);
const cost=['itemizePurchase','sampleCost','labelCost','inspectionCost','classification','customsSchedule','customsUnit','customsUnitsPerItem','quantity','unitPrice','supplierCurrency','currency','fx','freight','insurance','customsValue','freightInBasis','insuranceInBasis','dutyRate','additionalRate','taxRate','taxOnDuty','taxBase','fees','includeFreight','includeInsurance','includeDuty','includeAdditional','includeTax','includeFees'];
const economic=[...cost,'recoveryRate','recoveryAmount','recoveryEvidence'];
const perUnit=[...economic,'sellable','lossRate'];
const profit=[...perUnit,'itemizeSales','fulfillmentUnit','storageUnit','adsUnit','packagingUnit','deliveryUnit','returnsUnit','paymentUnit','sellingPrice','fulfillment','sellingFee','feeSchedule','channel','feeCategory','sellerPlan','fulfillmentType','saleDate','buyerShipping','buyerTax','unitsSold','unitsPerOrder'];
const mapping={
  'Purchase cost':['Purchase cost',['quantity','unitPrice','currency','supplierCurrency','fx']],
  'Known goods and shipment charges':['Known goods and shipment charges',cost],
  ...Object.fromEntries(['Expected sales revenue','Marketplace fee per sale','Cost of goods sold','Gross profit','Markup on unit cost','Net profit after overhead and tax','Remaining sellable inventory','Break-even sales quantity','Net sale proceeds before landed costs'].map(label=>[label,[label,[...profit,'expenses','incomeTax']]])),
  'Maximum supplier price at target margin':['Maximum supplier price at target margin',[...profit,'target']],
  'Capital shortfall':['Capital shortfall',[...cost,'budget','reserve']],
  'Landed cost / unit':['Landed cost per sellable unit',perUnit], 'Upfront cash':['Cash required upfront',cost], 'Profit margin':['Profit margin',profit],
  'Break-even selling price':['Break-even selling price',profit], 'Profit per unit':['Profit per sellable unit',profit], 'Order profit':['Order profit',profit],
  'Return on invested cash':['Return on invested cash',profit], 'Recoverable tax':['Recoverable tax',economic], 'Economic landed cost':['Economic landed cost',economic],
  'Affordable order quantity':['Affordable order quantity',[...cost,'budget','reserve','tierMin','tierMax']], 'Cash remaining after reserve':['Cash remaining after reserve',[...cost,'budget','reserve']],
  'MOQ affordability':['Affordable order quantity',[...cost,'moq','budget','reserve','tierMin','tierMax']], 'Maximum freight at target margin':['Maximum freight at target margin',[...profit,'target']],
  'Cash budget':['Cash budget',['budget']], 'Cash available':['Cash available',['budget','reserve']], 'Goods at MOQ':['Goods at MOQ',['moq','unitPrice','supplierCurrency','fx','tierMin','tierMax']],
};
function dataFor(report,direction) {const i=activeInputs(report,direction);return {report:report||{},direction,i,r:calculate(i),e:economicsOf(report,direction)};}
function inputRecord(data,id) {
  const {i,e}=data, provenance=e.evidence?.[e.scenario]?.[id]||{}, value=i[id];
  if (['customsSchedule','feeSchedule'].includes(id) && typeof value==='string' && value) {
    try {
      const rule=JSON.parse(value);
      if (rule && typeof rule.source==='string') return {...provenance,source:rule.source,recordLocator:rule.source,
        currency:rule.currency,country:rule.country,effectiveDate:rule.start,expiry:rule.end,checkedAt:rule.checked,value,
        status:e.testData?'test data':'user-provided',conditions:'Schedule supplied for '+(rule.marketplace||rule.classification||'the order')};
    } catch { /* An incomplete schedule remains visible as the original input. */ }
  }
  const status=e.testData?'test data':provenance.status || (value==='' || value==null?'unverified':'estimated');
  const note=e.testData?'Labeled calculator acceptance fixture.':status==='estimated'?'Editable planning assumption. No external observation is attached.':undefined;
  const unit=['dutyRate','additionalRate','taxRate','sellingFee','target','lossRate','recoveryRate'].includes(id)?'%':id==='fx'?`${i.currency}/${i.supplierCurrency}`:['quantity','moq','sellable','tierMin','tierMax'].includes(id)?'units':undefined;
  return {source:e.testData?'Test fixture':undefined,unit,conditions:note,...provenance,value,status,observedValue:provenance?.evidence?.value??provenance.value};
}
function LazyEvidence({children}) {
  const [opened,setOpened]=useState(false);
  return <details className="ec-evidence-panel" onToggle={e=>setOpened(e.currentTarget.open)}><summary>View evidence</summary>{opened && children()}</details>;
}
export function InputEvidence({id}) {
  const data=useContext(FinanceEvidence);if(!data)return null;
  return <LazyEvidence>{()=>{const item=inputRecord(data,id),old=data.e.history?.[data.e.scenario]?.[id];return <><p>{fieldNames[id]} · {String(item.value??'')||'Unknown'}</p><EvidenceRecord item={item}/>{old&&<><h4>Original input</h4><p>{String(old.value??'')||'Unknown'}</p><EvidenceRecord item={old.evidence||{status:'unverified'}}/></>}</>;}}</LazyEvidence>;
}
export function FigureEvidence({name,report,direction}) {
  const context=useContext(FinanceEvidence),info=mapping[name];if(!info)return null;
  return <LazyEvidence>{()=>{
    const data=report?dataFor(report,direction):context;if(!data)return null;
    const {i,r,e}=data, [label,keys]=info;
    const rows=calculationRows(i,r),line=rows.find(([title])=>title===label);
    const alternative={'Cash budget':['Entered budget',`${i.budget} ${i.currency}`],'Cash available':['Budget − reserve',`${i.budget} − ${i.reserve} = ${r.available??'unknown'} ${i.currency}`],'Goods at MOQ':['MOQ × unit quote × exchange rate',`${r.moqUnits??'?'} × ${i.unitPrice||'?'} × ${i.currency===i.supplierCurrency?1:i.fx||'?'} = ${r.minimumGoods??'unknown'} ${i.currency}`]}[label];
    const reason=line?[line[1],line[2]]:alternative;
    return <><p><b>{e.testData?'Test calculation':'Calculated'} · {i.currency} · {e.scenario} scenario</b></p>{reason&&<><p>{reason[0]}</p><code>{reason[1]||'Awaiting applicable inputs'}</code></>}{name==='MOQ affordability'&&<p>Compare {r.affordableQuantity??'unknown'} affordable units against MOQ {r.moq??'unknown'}.</p>}
      <p>Destination {data.direction==='US_CN'?'China':'USA'}. Modeled order {i.quantity} units. Intended entry {i.entryDate||'unconfirmed'}.</p>
      {i.blockedFields?.length>0&&<p>Unresolved or unmatched records affect {i.blockedFields.map(k=>fieldNames[k]).join(', ')}.</p>}
      <h4>Operands and source records</h4>{[...new Set([...keys,...(keys.includes('dutyRate')&&i.entryChargeTotal!==''&&i.entryChargeTotal!=null?['entryChargeTotal','entryChargeQuantity']:[])])].map(key=>{const item=inputRecord(data,key);return <details className="ec-original" key={key}><summary>{fieldNames[key]} · {String(item.value??'')||'unknown'} · {item.status}</summary><EvidenceRecord item={item}/></details>;})}</>;
  }}</LazyEvidence>;
}
