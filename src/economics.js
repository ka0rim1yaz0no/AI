import {currentRecordIssue,hasDocumentedReview,latestReferenceRecords,reportConflicts} from './referenceEvidence.js';

export const fieldNames = {
  currency: 'Analysis currency', supplierCurrency: 'Supplier currency', channel: 'Selling channel', manufacture: 'Country of manufacture', shippingOrigin: 'Shipping origin', quantity: 'Order quantity',
  sellable: 'Expected sellable units', lossRate: 'Expected loss rate', unitPrice: 'Supplier unit price', fx: 'Exchange rate',
  freight: 'Freight per shipment', insurance: 'Insurance per shipment', dutyRate: 'Base duty rate', additionalRate: 'Additional tariff rate',
  taxRate: 'Import tax rate', recoveryRate: 'Recoverable share of import tax', recoveryEvidence: 'Tax recovery evidence', fees: 'Other import fees',
  fulfillment: 'Fixed selling cost per unit', sellingPrice: 'Selling price per unit', sellingFee: 'Selling fee', moq: 'Supplier MOQ',
  budget: 'Cash budget', reserve: 'Cash reserve', target: 'Target profit margin', customsValue: 'Customs value per unit override',
  tierMin: 'Price tier minimum', tierMax: 'Price tier maximum', quoteDate: 'Supplier / freight quote date', expiry: 'Earliest quote expiry',
  entryDate: 'Intended entry date', includeFreight: 'Freight included', includeInsurance: 'Insurance included', includeDuty: 'Base duty included',
  includeAdditional: 'Additional tariff included', includeTax: 'Import tax included', includeFees: 'Other import fees included',
  freightInBasis: 'Include freight in customs value', insuranceInBasis: 'Include insurance in customs value', taxOnDuty: 'Include duties in tax base',
  taxBase: 'Import tax base override per shipment', recoveryAmount: 'Documented recoverable tax per shipment',
  entryChargeTotal: 'Total duties, taxes and entry fees', entryChargeQuantity: 'Units covered by the entry total',
};

export const verificationChecks = [
  ['supplier', 'Supplier identity, bank beneficiary and quantity-matched quote'],
  ['customs', 'Classification, manufacture, entry date and applicable charges'],
  ['freight', 'Shipment-specific freight, inclusions and insurance'],
  ['market', 'Comparable destination prices and evidence of demand'],
  ['compliance', 'Certification, restrictions and intellectual property checks'],
];

const reviewedBy = {
  unitPrice:'supplier', quantity:'supplier', moq:'supplier', tierMin:'supplier', tierMax:'supplier', quoteDate:'supplier', expiry:'supplier', supplierCurrency:'supplier',
  dutyRate:'customs', additionalRate:'customs', taxRate:'customs', recoveryRate:'customs', recoveryAmount:'customs', recoveryEvidence:'customs', fees:'customs', customsValue:'customs', taxBase:'customs', entryDate:'customs',
  freight:'freight', insurance:'freight', includeFreight:'freight', includeInsurance:'freight', freightInBasis:'customs', insuranceInBasis:'customs', includeDuty:'customs', includeAdditional:'customs', includeTax:'customs', includeFees:'customs', taxOnDuty:'customs',
  sellingPrice:'market', sellingFee:'market', fulfillment:'market', channel:'market', fx:'supplier',manufacture:'customs',shippingOrigin:'freight',
};

const decimal = value => {
  if (value === '' || value === undefined || value === null || typeof value === 'boolean') return null;
  const n = Number(value);
  return Number.isFinite(n) && n >= 0 ? n : null;
};
const integer = value => { const n = decimal(value); return Number.isInteger(n) ? n : null; };
const validPct = value => { const n = decimal(value); return n !== null && n <= 100 ? n : null; };
const missing = (...values) => values.some(value => value === null);
const today = () => new Date().toLocaleDateString('sv-SE');

export function createEconomics(direction = 'CN_US') {
  return {scenario:'Base',scenarios:{Base: {
    direction, currency:'USD',supplierCurrency:'USD',channel:'Direct retail',manufacture:'',shippingOrigin:'',quantity:100,sellable:'',lossRate:0,unitPrice:'',fx:1,
    freight:'',insurance:'',dutyRate:'',additionalRate:'',taxRate:'',recoveryRate:0,recoveryEvidence:'',fees:'',fulfillment:'',sellingPrice:'',sellingFee:'',
    moq:'',budget:2000,reserve:0,target:20,customsValue:'',tierMin:1,tierMax:'',quoteDate:'',expiry:'',entryDate:'',
    includeFreight:false,includeInsurance:false,includeDuty:false,includeAdditional:false,includeTax:false,includeFees:false,
    freightInBasis:false,insuranceInBasis:false,taxOnDuty:true,taxBase:'',recoveryAmount:'',
  }},history:{},evidence:{},checks:{},testData:false};
}

export function economicsOf(report = {}, direction = 'CN_US') {
  const state = createEconomics(direction);
  if (report?.economics?.scenarios?.Base) return {...state,...report.economics};
  const imported = Object.fromEntries(Object.entries(report?.economicInputs || {}).filter(([key]) => key in fieldNames));
  if (report?.investmentContext) Object.assign(state.scenarios.Base,{quantity:'',lossRate:'',budget:'',reserve:'',target:''});
  Object.assign(state.scenarios.Base, imported);
  (report?.sections || []).forEach((section,g)=>(section.items || []).forEach((original,j)=>{
    const item=report.details?.[`${g}.${j}`] || original;
    const field={'Country of manufacture':'manufacture','Shipping origin':'shippingOrigin'}[item.label];
    if(field && ['sourced','user-provided'].includes(item.status)) state.scenarios.Base[field]=String(item.value || '');
  }));
  if (imported.supplierCurrency && imported.supplierCurrency !== state.scenarios.Base.currency && imported.fx == null) state.scenarios.Base.fx = '';
  if (Number(report?.budget) > 0 && imported.budget == null) state.scenarios.Base.budget = Number(report.budget);
  state.evidence.Base = {...report?.inputSources};
  return state;
}
export function activeInputs(report, direction = 'CN_US') {
  const state = economicsOf(report,direction);
  const conflicts=reportConflicts(report||{});
  const blockedFields=conflicts.filter(c=>c.status!=='Resolved' && c.material!==false && c.metric in fieldNames).map(c=>c.metric);
  const selected=state.scenarios[state.scenario] || state.scenarios.Base;
  for (const [field,claim] of Object.entries(state.evidence?.[state.scenario]||{}))
    if (claim && currentRecordIssue(claim,selected.entryDate,new Date(),field)) blockedFields.push(field);
  for(const [field,claim] of Object.entries(state.evidence?.[state.scenario]||{})) if(claim?.resolutionId && !conflicts.some(c=>c.id===claim.resolutionId && c.status==='Resolved'))blockedFields.push(field);
  return {...createEconomics(direction).scenarios.Base,...state.scenarios.Base,...state.scenarios[state.scenario],blockedFields};
}
export function withScenario(report,direction,name) {
  const state = economicsOf(report,direction);
  return {...report,economics:{...state,scenario:name,scenarios:{...state.scenarios,[name]:state.scenarios[name] || {...state.scenarios.Base}},
    evidence:{...state.evidence,[name]:state.evidence[name] || {...state.evidence.Base}}}};
}
export function editInput(report,direction,key,value) {
  const state = economicsOf(report,direction), name = state.scenario, inputs = activeInputs(report,direction);
  delete inputs.blockedFields;
  if (inputs[key] === value) return report;
  const original = state.history?.[name] || {};
  const evidence = {...state.evidence?.[name]};
  const changes = {[key]:value};
  if (key==='entryChargeTotal') changes.entryChargeQuantity=inputs.quantity;
  if (['dutyRate','additionalRate','taxRate','fees','includeDuty','includeAdditional','includeTax','includeFees','customsValue','taxBase'].includes(key) && inputs.entryChargeTotal!=null && inputs.entryChargeTotal!=='') changes.entryChargeTotal='';
  if (key === 'currency' || key === 'supplierCurrency') {
    const after = {...inputs,...changes};
    changes.fx = after.currency === after.supplierCurrency ? 1 : '';
    if (key === 'currency') {
      for (const field of ['freight','insurance','fees','fulfillment','sellingPrice','budget','reserve','customsValue','recoveryAmount','taxBase','entryChargeTotal']) changes[field] = '';
    } else changes.unitPrice = '';
  }
  const history = {...original};
  for (const [field,newValue] of Object.entries(changes)) {
    if (!(field in history)) history[field] = {value:inputs[field],evidence:evidence[field] || null};
    evidence[field] = {value:newValue,status:'user-provided',source:'Calculator entry',checkedAt:today()};
  }
  const checks={...state.checks};
  if(name==='Base') for(const field of Object.keys(changes)) {
    const category=reviewedBy[field];
    if(checks[category]?.reference) checks[category]={...checks[category],reviewRequired:true};
  }
  const next={...report,economics:{...state,checks,scenarios:{...state.scenarios,[name]:{...inputs,...changes}},history:{...state.history,[name]:history},evidence:{...state.evidence,[name]:evidence}}};
  if(report?.evidenceResolutions && ['quantity','channel','currency','supplierCurrency','entryDate','manufacture','shippingOrigin','tierMin','tierMax'].includes(key)) {
    next.evidenceResolutions=Object.fromEntries(Object.entries(report.evidenceResolutions).map(([id,record])=>[id,{...record,reviewRequired:true}]));
  }
  return next;
}

export function testEconomics(direction = 'CN_US') {
  const state = createEconomics(direction);
  Object.assign(state.scenarios.Base,{unitPrice:10,freight:80,insurance:0,dutyRate:0,additionalRate:0,taxRate:0,fees:0,fulfillment:2.70,sellingPrice:20,sellingFee:10,moq:10});
  state.testData = true;
  return state;
}

// Order totals are evaluated for a fixed quantity and quote. Affordability and freight sensitivity reuse this same calculation.
function orderCost(i,q,freightOverride) {
  const price = decimal(i.unitPrice), fx = i.currency === i.supplierCurrency ? 1 : decimal(i.fx);
  const freight = i.includeFreight ? 0 : decimal(freightOverride ?? i.freight), insurance = i.includeInsurance ? 0 : decimal(i.insurance);
  const fees = i.includeFees ? 0 : decimal(i.fees), duty = decimal(i.dutyRate), additional = decimal(i.additionalRate), tax = decimal(i.taxRate);
  const combined=decimal(i.entryChargeTotal);
  if (combined!==null) {
    if (missing(price,fx,freight,insurance) || !fx || !q || integer(i.entryChargeQuantity)!==q) return null;
    const goods=q*price*fx, upfront=goods+freight+insurance+combined;
    return {goods,freight,insurance,combined,fx,upfront,recoverable:0,economic:upfront};
  }
  if (missing(price,fx,freight,insurance,fees,duty,additional,tax) || fx === 0 || !q) return null;
  const goods = q * price * fx, override = decimal(i.customsValue), taxOverride = decimal(i.taxBase);
  const customs = override === null ? goods + (i.freightInBasis ? freight : 0) + (i.insuranceInBasis ? insurance : 0) : q * override;
  const baseDuty = customs * duty / 100, extraDuty = customs * additional / 100;
  const taxBase = taxOverride ?? (customs + (i.taxOnDuty ? baseDuty + extraDuty : 0));
  const assessedTax = taxBase * tax / 100;
  const dutyPaid = i.includeDuty ? 0 : baseDuty, additionalPaid = i.includeAdditional ? 0 : extraDuty, taxPaid = i.includeTax ? 0 : assessedTax;
  const upfront = goods + freight + insurance + fees + dutyPaid + additionalPaid + taxPaid;
  const recoverablePct = validPct(i.recoveryRate), recoveryOverride = decimal(i.recoveryAmount);
  if (recoverablePct === null) return null;
  const recoveryRequested = recoveryOverride ?? assessedTax * recoverablePct / 100;
  const recoverable = i.recoveryEvidence?.trim() ? Math.min(assessedTax,recoveryRequested) : 0;
  return {goods,freight,insurance,fees,customs,baseDuty,extraDuty,taxBase,assessedTax,dutyPaid,additionalPaid,taxPaid,upfront,recoverable,economic:upfront-recoverable,fx};
}

function capacity(i,available) {
  // Within a quoted tier upfront cash is affine in quantity. Floor at both the cash limit and any quoted tier ceiling.
  if (available === null) return null;
  const one = orderCost(i,1), two = orderCost(i,2);
  if (!one || !two) return null;
  const variable = two.upfront - one.upfront, fixed = one.upfront - variable;
  const tierMax = integer(i.tierMax);
  if (variable <= 0 && tierMax === null) return null;
  const theoretical = variable <= 0 ? (available >= fixed ? tierMax : 0) : Math.floor((available-fixed)/variable+1e-9);
  const limit = Math.max(0,Math.min(theoretical,tierMax ?? Number.MAX_SAFE_INTEGER));
  return limit < (integer(i.tierMin) ?? 1) ? 0 : limit;
}

export function calculate(i) {
  if(i.blockedFields?.length) i={...i,...Object.fromEntries(i.blockedFields.map(field=>[field,'']))};
  const q = integer(i.quantity), loss = validPct(i.lossRate), moq = integer(i.moq), budget = decimal(i.budget), reserve = decimal(i.reserve);
  const sellable = i.sellable === '' || i.sellable == null ? (q !== null && loss !== null ? Math.floor(q*(100-loss)/100) : null) : integer(i.sellable);
  const fixed = decimal(i.fulfillment), price = decimal(i.sellingPrice), fee = validPct(i.sellingFee), target = validPct(i.target);
  const issues = [], cost = orderCost(i,q), available = missing(budget,reserve) ? null : budget-reserve;
  if (q === null || q < 1) issues.push('Enter a positive whole order quantity.');
  if (sellable === null || sellable < 1 || sellable > q) issues.push('Expected sellable units must be between one and the order quantity.');
  const combined=decimal(i.entryChargeTotal);
  const needed = ['unitPrice',...(!i.includeFreight?['freight']:[]),...(!i.includeInsurance?['insurance']:[]),...(combined!==null?[]:['dutyRate','additionalRate','taxRate',...(!i.includeFees?['fees']:[])])];
  if (combined!==null && integer(i.entryChargeQuantity)!==q) issues.push('Confirm a new total for duties, taxes and entry fees at this order quantity.');
  for (const field of needed) if (decimal(i[field]) === null) issues.push(`Verify ${fieldNames[field].toLowerCase()}.`);
  if (i.currency !== i.supplierCurrency && !(decimal(i.fx)>0)) issues.push('Provide a positive currency conversion quote.');
  if (moq === null || moq < 1) issues.push('Verify the supplier MOQ.');
  if (missing(budget,reserve,target)) issues.push('Enter the budget, reserve and target margin.');
  if (missing(fixed,price,fee) || price === 0 || fee === 100) issues.push('Enter the selling price, fixed selling cost and a fee below 100%.');
  if (validPct(i.recoveryRate) === null) issues.push('Recoverable share must be between 0% and 100%.');
  if ((decimal(i.recoveryRate)>0 || decimal(i.recoveryAmount)>0) && !i.recoveryEvidence?.trim()) issues.push('Document the legal basis for recovering the tax.');
  if (cost && decimal(i.recoveryAmount) > cost.assessedTax) issues.push('Recoverable tax exceeds the assessed tax.');
  if ((i.includeDuty || i.includeAdditional || i.includeTax) && !String(i.customsValue ?? '').trim()) issues.push('Verify customs value separately for the duty- or tax-inclusive quote.');
  if (i.expiry && i.expiry < [today(),i.entryDate || ''].sort().at(-1)) issues.push('Quote expired before today or the intended entry date. Request a new dated quote.');
  if (i.quoteDate && i.quoteDate > today()) issues.push('Quote date is in the future. Verify the quote.');
  if (i.quoteDate && i.expiry && i.expiry < i.quoteDate) issues.push('Quote expiry is earlier than its issue date.');
  const tierMin = integer(i.tierMin),tierMax = integer(i.tierMax);
  for(const key of ['customsValue','taxBase','recoveryAmount']) if(String(i[key]??'')!=='' && decimal(i[key])===null) issues.push(`Enter a nonnegative ${fieldNames[key].toLowerCase()}.`);
  if (tierMin === null || tierMin < 1 || (String(i.tierMax??'')!=='' && (tierMax === null || tierMax<tierMin))) issues.push('Check the quantity limits for this price tier.');
  if (q && ((tierMin !== null && q<tierMin) || (tierMax !== null && q>tierMax))) issues.push('The supplier price tier does not cover this order size.');
  const eligible = sellable>0 && sellable<=q;
  const landedPerUnit = cost && eligible ? cost.economic/sellable : null;
  const breakEven = missing(landedPerUnit,fixed,fee) || fee>=100 ? null : (landedPerUnit+fixed)/(1-fee/100);
  const profitPerUnit = missing(price,fee,landedPerUnit,fixed) ? null : price*(1-fee/100)-landedPerUnit-fixed;
  const orderProfit = profitPerUnit === null ? null : profitPerUnit*sellable;
  const margin = profitPerUnit === null || !(price>0) ? null : profitPerUnit/price*100;
  const roi = orderProfit === null || !cost?.upfront ? null : orderProfit/cost.upfront*100;
  const affordableQuantity = capacity(i,available), remaining = cost && available!==null ? available-cost.upfront : null;
  const minCost = moq>0 && moq>=tierMin && (tierMax===null || moq<=tierMax) ? orderCost(i,moq)?.upfront ?? null : null;
  const unitPrice=decimal(i.unitPrice),fx=i.currency===i.supplierCurrency?1:decimal(i.fx);
  const minimumGoods=moq>0 && moq>=tierMin && (tierMax===null || moq<=tierMax) && fx>0 && unitPrice!==null ? moq*fx*unitPrice : null;
  const goodsExceedBudget=!missing(minimumGoods,available) && minimumGoods>available;
  const meetsMOQ = goodsExceedBudget?false:affordableQuantity===null || moq===null ? null : affordableQuantity>=moq;
  const noFreight = orderCost(i,q,0), oneFreight = orderCost(i,q,1);
  let maxFreight = null, maxFreightDetail = null;
  if (!i.includeFreight && noFreight && oneFreight && eligible && !missing(price,fee,fixed,target)) {
    const allowed=sellable*(price*(1-(fee+target)/100)-fixed);
    let pivot=0, costAtPivot=noFreight.economic,slope=oneFreight.economic-noFreight.economic;
    const cap=i.recoveryEvidence?.trim()?decimal(i.recoveryAmount):null;
    const taxPerFreight=oneFreight.assessedTax-noFreight.assessedTax;
    if(cap!==null && cap>noFreight.assessedTax && taxPerFreight>0) {
      const threshold=(cap-noFreight.assessedTax)/taxPerFreight;
      const atThreshold=orderCost(i,q,threshold).economic;
      if(allowed>=atThreshold) {
        pivot=threshold;costAtPivot=atThreshold;slope=oneFreight.upfront-noFreight.upfront;
      } else slope=(atThreshold-noFreight.economic)/threshold;
    }
    if (slope>0) {
      maxFreight=pivot+(allowed-costAtPivot)/slope;
      maxFreightDetail={allowed,pivot,costAtPivot,slope};
    }
  }
  return {cost,issues,quantity:q,moq,sellable,loss,fixed,price,fee,target,budget,reserve,available,upfront:cost?.upfront ?? null,landedPerUnit,breakEven,profitPerUnit,orderProfit,margin,roi,affordableQuantity,remaining,minCost,minimumGoods,goodsExceedBudget,meetsMOQ,maxFreight,maxFreightDetail};
}

export function assess(report,direction='CN_US') {
  const e = economicsOf(report,direction), i = activeInputs(report,direction), r = calculate(i);
  const pending = (reason,risk,next) => ({verdict:'Pending verification',reason,risk,next});
  if (e.testData) return pending('This scenario uses demonstration figures.','A test fixture cannot support a purchase.','Enter current product-specific evidence in a live report.');
  const conflict=reportConflicts(report||{}).find(c=>c.status!=='Resolved' && c.material!==false);
  if(conflict) return pending('Material evidence has no confirmed applicable value.',conflict.reason || `${fieldNames[conflict.metric]||conflict.label||conflict.metric} has competing records.`,conflict.next || 'Compare the source records and document which applies to this order.');
  const openFinding=latestReferenceRecords(report||{}).find(r=>['Unresolved','Adverse'].includes(r.outcome) && r.direction===direction);
  if(openFinding)return pending(`A product-specific check remains ${openFinding.outcome.toLowerCase()}.`,openFinding.finding,'Obtain a resolution or revised evidence before making a purchase.');
  const noPurchaseInputs=['unitPrice','moq','freight','sellingPrice'].every(key=>decimal(i[key])===null);
  if(report?.marketplace && noPurchaseInputs && report.decision?.reason)
    return pending(report.decision.reason,report.decision.risk,report.decision.next);
  if(report?.intent==='trends' && noPurchaseInputs) return pending(report.decision?.reason || 'A market conclusion requires comparable dated evidence.',report.decision?.risk || 'Search interest and units sold measure different things.',report.decision?.next || 'Confirm the geography, time window and underlying market measure.');
  const dateIssue=r.issues.find(issue=>issue.includes('expired') || issue.includes('Quote date') || issue.includes('Quote expiry'));
  if(dateIssue) return pending(dateIssue,'The entered price or terms may no longer apply.','Request a dated quote valid for the intended entry. '+dateIssue);
  if(r.goodsExceedBudget) {
    const reason=`The MOQ goods alone cost ${currencyText(r.minimumGoods,i.currency)}, above the ${currencyText(r.available,i.currency)} available after reserve.`;
    const risk='Freight and import charges can only increase the upfront cash requirement.';
    const next='Request a smaller MOQ or a lower unit price in a dated, quantity-matched quote.';
    const estimated=['unitPrice','fx','moq'].some(key=>e.evidence?.[e.scenario]?.[key]?.status==='estimated');
    return {verdict:estimated?'Pending verification':'Avoid',reason,risk,next};
  }
  if(report?.intent==='budget' && noPurchaseInputs) return pending(`Screen each candidate against ${currencyText(r.available,i.currency)} available after reserve.`,'An unknown MOQ or price tier can put the first order over budget.','Obtain a dated MOQ, unit price at that quantity, and freight quote for one candidate.');
  if (r.issues.length) return pending(r.issues[0],report?.decision?.risk || 'Unverified costs can change affordability and margin.',r.issues[0]);
  const unverified = verificationChecks.find(([key])=>!hasDocumentedReview(e.checks?.[key],report?.referenceChecks));
  if (unverified || !i.quoteDate || !i.entryDate) return pending('The model is complete, but material evidence is still missing.',unverified?.[1] || 'Quote and entry dates are incomplete.',unverified ? `Record the evidence for ${unverified[1].toLowerCase()}.` : 'Enter a current quote date and an intended entry date.');
  if(!i.manufacture?.trim() || !i.shippingOrigin?.trim()) return pending('Manufacture and shipping origin must be established separately.','A route alone cannot establish customs origin.','Record the manufacturing country and ship-from location from the supplier documents.');
  if (r.meetsMOQ===false || r.remaining<0 || r.quantity<r.moq) return {verdict:'Avoid',reason:r.meetsMOQ===false?'Available cash cannot fund the supplier MOQ.':r.quantity<r.moq?'The proposed order is below the supplier MOQ.':'The proposed order uses more cash than is available after the reserve.',risk:'The quoted order cannot be funded as entered.',next:'Request a smaller MOQ or a revised price tier and freight quote.'};
  if (r.profitPerUnit<=0 || r.margin<r.target) return {verdict:'Avoid',reason:r.profitPerUnit<=0?'This scenario produces zero or negative unit profit.':'The modeled margin falls below your target.',risk:'Quoted costs exceed the available selling margin.',next:'Recheck the selling price and negotiate the largest cost.'};
  const downside = e.scenarios.Low ? calculate({...i,...e.scenarios.Low}) : null;
  const base = calculate(e.scenarios.Base);
  if (downside && !base.issues.length && base.margin>=r.target && base.remaining>=0 && downside.margin<base.margin && !downside.issues.length && downside.margin>=r.target && downside.remaining>=0 && downside.meetsMOQ && downside.quantity>=downside.moq && r.margin>=r.target) return {verdict:'Go',reason:'The active, base and lower-margin scenarios meet the margin, cash and MOQ targets with the recorded checks.',risk:'Demand and quotes can change before entry.',next:'Reconfirm the binding order and shipping terms before payment.'};
  return {verdict:'Test small',reason:'The active order clears the margin and cash targets with the recorded checks.',risk:'A weaker selling price or higher cost can erase the margin.',next:'Validate a downside scenario and confirm a paid sample before increasing the order.'};
}
export function normalizedSummary(report,direction='CN_US') {
  const i = activeInputs(report,direction);
  return {...calculate(i),currency:i.currency,channel:i.channel,verdict:assess(report,direction).verdict};
}
export const currencyText = (n,currency='USD') => n==null || !Number.isFinite(n) ? 'Quote needed' : new Intl.NumberFormat('en-US',{style:'currency',currency}).format(n);
