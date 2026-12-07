import {D,cash,customsCharge,fractionDigits,nonnegative,readRule,sellerFee,validDay} from './economicsRules.js';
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
  itemizePurchase:'Itemize additional acquisition expenses',sampleCost:'Samples for the order',labelCost:'Packaging and labeling for the order',inspectionCost:'Order inspection',
  itemizeSales:'Itemize variable selling expenses per sale',fulfillmentUnit:'Fulfillment per sale',storageUnit:'Storage allocated per sale',
  adsUnit:'Advertising per sale',packagingUnit:'Seller packaging per sale',deliveryUnit:'Delivery paid by seller per sale',returnsUnit:'Expected returns and refunds per sale',paymentUnit:'Other payment processing per sale',
  classification:'National tariff classification',customsUnit:'Tariff quantity unit',customsUnitsPerItem:'Tariff measurement per purchased item', customsSchedule:'Base duty schedule', feeSchedule:'Marketplace fee schedule', feeCategory:'Marketplace fee category',
  sellerPlan:'Selling plan', fulfillmentType:'Fulfillment method', saleDate:'Intended sale date',
  unitsPerOrder:'Items per buyer order', buyerShipping:'Shipping collected per sale', buyerTax:'Sales tax collected per sale', expenses:'Selling overhead for the period', incomeTax:'Income tax for the period', unitsSold:'Expected units sold',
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
  itemizePurchase:'supplier',sampleCost:'supplier',labelCost:'supplier',inspectionCost:'supplier',itemizeSales:'market',
  fulfillmentUnit:'market',storageUnit:'market',adsUnit:'market',packagingUnit:'market',deliveryUnit:'market',returnsUnit:'market',paymentUnit:'market',
  classification:'customs',customsUnit:'customs',customsUnitsPerItem:'customs',customsSchedule:'customs',feeSchedule:'market',feeCategory:'market',sellerPlan:'market',fulfillmentType:'market',saleDate:'market',buyerShipping:'market',buyerTax:'market',
  dutyRate:'customs', additionalRate:'customs', taxRate:'customs', recoveryRate:'customs', recoveryAmount:'customs', recoveryEvidence:'customs', fees:'customs', customsValue:'customs', taxBase:'customs', entryDate:'customs',
  freight:'freight', insurance:'freight', includeFreight:'freight', includeInsurance:'freight', freightInBasis:'customs', insuranceInBasis:'customs', includeDuty:'customs', includeAdditional:'customs', includeTax:'customs', includeFees:'customs', taxOnDuty:'customs',
  sellingPrice:'market', sellingFee:'market', fulfillment:'market', channel:'market', fx:'supplier',manufacture:'customs',shippingOrigin:'freight',
};

const decimal = nonnegative;
const integer = value => { const n = decimal(value); return Number.isSafeInteger(n) ? n : null; };
const validPct = value => { const n = decimal(value); return n !== null && n <= 100 ? n : null; };
const missing = (...values) => values.some(value => value === null);
const today = () => new Date().toLocaleDateString('sv-SE');

export function createEconomics(direction = 'CN_US') {
  return {scenario:'Base',scenarios:{Base: {
    direction, currency:'USD',supplierCurrency:'USD',channel:'Direct retail',manufacture:'',shippingOrigin:'',quantity:100,sellable:'',lossRate:0,unitPrice:'',fx:1,
    freight:'',insurance:'',dutyRate:'',additionalRate:'',taxRate:'',recoveryRate:0,recoveryEvidence:'',fees:'',fulfillment:'',sellingPrice:'',sellingFee:'',
    moq:'',budget:2000,reserve:0,target:20,customsValue:'',tierMin:1,tierMax:'',quoteDate:'',expiry:'',entryDate:'',classification:'',customsUnit:'',customsUnitsPerItem:'',customsSchedule:'',feeSchedule:'',feeCategory:'',sellerPlan:'',fulfillmentType:'',saleDate:'',unitsPerOrder:'',buyerShipping:'',buyerTax:'',expenses:'',incomeTax:'',unitsSold:'',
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
export function activeInputs(report, direction = 'CN_US', scenario) {
  const state = economicsOf(report,direction);
  const conflicts=reportConflicts(report||{});
  const blockedFields=conflicts.filter(c=>c.status!=='Resolved' && c.material!==false && c.metric in fieldNames).map(c=>c.metric);
  const name=scenario || state.scenario;
  const selected={...createEconomics(direction).scenarios.Base,...state.scenarios.Base,...state.scenarios[name]};
  const records=state.evidence?.[name] || (name!=='Base' ? state.evidence?.Base : {}) || {};
  const limits=supplierLimits(records.unitPrice);
  const order=integer(selected.quantity);
  if (limits && (limits.invalid || order==null || order<limits.min || order>limits.max || order % limits.pack)) blockedFields.push('unitPrice');
  let shipmentQuantity=null;
  for (const field of ['freight','insurance','fees']) {
    const claim=records[field];
    if (!claim) continue;
    let capture=claim.shipmentQuote;
    // Older copies identify the chosen quote with its original conditions text.
    if (!capture && field==='freight') {
      for (const [service,quoted] of Object.entries(report?.freightQuotes || {})) {
        if (claim.source!==quoted.source || Number(quoted.cost)!==Number(claim.value)) continue;
        const old=[service,quoted.route,quoted.units+' units',quoted.size,quoted.scope].join(', ');
        if (claim.conditions===old) capture={...quoted,service,direction,origin:selected.shippingOrigin};
        else if (String(claim.conditions??'').startsWith(service+', ')) blockedFields.push(field);
      }
    }
    const quantity=capture?.units ?? claim.orderQuantity ?? report?.investmentContext?.fields?.[field]?.orderQuantity;
    if (quantity!=null && integer(quantity)!==integer(selected.quantity)) blockedFields.push(field);
    if (capture && (!sameShipment(report?.freightQuotes?.[capture.service],capture) || capture.direction!==direction || capture.origin!==selected.shippingOrigin)) blockedFields.push(field);
    if (quantity!=null && !selected[{freight:'includeFreight',insurance:'includeInsurance',fees:'includeFees'}[field]]) shipmentQuantity=integer(quantity);
  }
  for (const [field,claim] of Object.entries(records))
    if (claim && currentRecordIssue(claim,['feeSchedule','sellingPrice','sellingFee'].includes(field)?selected.saleDate:selected.entryDate,new Date(),field)) blockedFields.push(field);
  for(const [field,claim] of Object.entries(records)) if(claim?.resolutionId && !conflicts.some(c=>c.id===claim.resolutionId && c.status==='Resolved'))blockedFields.push(field);
  return {...selected,shipmentQuantity,supplierLimits:limits,blockedFields:[...new Set(blockedFields)]};
}
function supplierLimits(claim) {
  if (!claim || !(claim.moq || claim.packMultiple || claim.priceTier)) return null;
  const pack=integer(claim.packMultiple??1), moq=integer(claim.moq??1);
  if (!(pack>0 && moq>0)) return {invalid:true};
  const tier=String(claim.priceTier||'').trim().replace(/\s*(?:units?|pieces?|pcs?)$/i,'').trim().replace(/,/g,'');
  const match=tier.match(/^(\d+)\s*(?:(\+)|[-\u2013\u2014]\s*(\d+))?$/);
  if (tier && (!match || !integer(match[1]) || (match[3] && (!integer(match[3]) || Number(match[3])<Number(match[1]))))) return {invalid:true};
  const min=Math.max(moq,match?Number(match[1]):1);
  const max=!match || match[2]?Number.MAX_SAFE_INTEGER:Number(match[3]||match[1]);
  return {min,max,pack,invalid:max<min};
}
const shipmentFields=['route','units','size','scope','currency','cost','date','expiry','exclusions','source','ruleSignature'];
function sameShipment(quote,capture) {
  return !!quote && shipmentFields.every(key=>String(quote[key]??'')===String(capture[key]??''));
}
export function withScenario(report,direction,name) {
  const state = economicsOf(report,direction);
  return {...report,economics:{...state,scenario:name,scenarioChecks:{...state.scenarioChecks,[name]:state.scenarioChecks?.[name] || {...state.checks}},scenarios:{...state.scenarios,[name]:state.scenarios[name] || {...state.scenarios.Base}},
    evidence:{...state.evidence,[name]:state.evidence[name] || {...state.evidence.Base}}}};
}
export function editInput(report,direction,key,value) {
  const state = economicsOf(report,direction), name = state.scenario, inputs = activeInputs(report,direction);
  delete inputs.blockedFields;
  delete inputs.shipmentQuantity;
  delete inputs.supplierLimits;
  if (inputs[key] === value && !activeInputs(report,direction).blockedFields.includes(key)) return report;
  const original = state.history?.[name] || {};
  const evidence = {...state.evidence?.[name]};
  const changes = {[key]:value};
  if (key==='entryChargeTotal') changes.entryChargeQuantity=inputs.quantity;
  if (['customsSchedule','classification','customsUnit','customsUnitsPerItem','dutyRate','additionalRate','taxRate','fees','includeDuty','includeAdditional','includeTax','includeFees','customsValue','taxBase'].includes(key) && inputs.entryChargeTotal!=null && inputs.entryChargeTotal!=='') changes.entryChargeTotal='';
  if (key === 'currency' || key === 'supplierCurrency') {
    const after = {...inputs,...changes};
    changes.fx = after.currency === after.supplierCurrency ? 1 : '';
    if (key === 'currency') {
      for (const field of ['freight','insurance','fees','fulfillment','sellingPrice','budget','reserve','customsValue','recoveryAmount','taxBase','entryChargeTotal','buyerShipping','buyerTax','expenses','incomeTax',...purchaseFields,...saleFields]) changes[field] = '';
    } else changes.unitPrice = '';
  }
  const history = {...original};
  for (const [field,newValue] of Object.entries(changes)) {
    if (!(field in history)) history[field] = {value:inputs[field],evidence:evidence[field] || null};
    evidence[field] = {value:newValue,status:'user-provided',source:'Calculator entry',checkedAt:today(),...(['freight','insurance','fees'].includes(field) && !state.testData && newValue!=='' && integer(inputs.quantity)>0 ? {orderQuantity:integer(inputs.quantity)} : {})};
  }
  const checks={...(name==='Base'?state.checks:state.scenarioChecks?.[name] || state.checks)};
  for(const field of Object.keys(changes)) {
    const category=reviewedBy[field];
    if(checks[category]?.reference) checks[category]={...checks[category],reviewRequired:true};
  }
  const next={...report,economics:{...state,checks:name==='Base'?checks:state.checks,scenarioChecks:{...state.scenarioChecks,[name]:checks},scenarios:{...state.scenarios,[name]:{...inputs,...changes}},history:{...state.history,[name]:history},evidence:{...state.evidence,[name]:evidence}}};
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
  if(i.purchaseExpenses===null) return null;
  const acquisition=i.purchaseExpenses??0;
  const price = decimal(i.unitPrice), fx = i.currency === i.supplierCurrency ? 1 : decimal(i.fx);
  const floorTier=integer(i.tierMin), ceilTier=integer(i.tierMax);
  const limits=i.supplierLimits;
  if (limits && (limits.invalid || q<limits.min || q>limits.max || q%limits.pack!==0)) return null;
  if (!q || (i.shipmentQuantity!=null && i.shipmentQuantity!==q) || (floorTier && q<floorTier) || (ceilTier!=null && q>ceilTier)) return null;
  const freight = i.includeFreight ? 0 : decimal(freightOverride ?? i.freight), insurance = i.includeInsurance ? 0 : decimal(i.insurance);
  const fees = i.includeFees ? 0 : decimal(i.fees), duty = decimal(i.dutyRate), additional = decimal(i.additionalRate), tax = decimal(i.taxRate);
  const combined=decimal(i.entryChargeTotal);
  if (combined===null && (i.includeDuty || i.includeAdditional || i.includeTax) && decimal(i.customsValue)===null) return null;
  if (combined!==null) {
    if (missing(price,fx,freight,insurance) || !fx || !q || integer(i.entryChargeQuantity)!==q) return null;
    const goods=cash(D(price).times(q).times(fx),i.currency), upfront=goods.plus(acquisition).plus(freight).plus(insurance).plus(combined);
    // An aggregate never establishes the included tax amount on its own.
    const amount=decimal(i.recoveryAmount);
    const recoverable=i.recoveryEvidence?.trim() && amount!=null && amount<=combined ? amount : 0;
    return {goods:goods.toNumber(),acquisition,freight,insurance,combined,fx,upfront:upfront.toNumber(),recoverable,economic:upfront.minus(recoverable).toNumber()};
  }
  if (missing(price,fx,freight,insurance,fees,additional,tax) || (!i.dutyRule && duty===null) || fx===0) return null;
  const goods=cash(D(price).times(q).times(fx),i.currency), override=decimal(i.customsValue), taxOverride=decimal(i.taxBase);
  const customs=override===null ? goods.plus(i.freightInBasis?freight:0).plus(i.insuranceInBasis?insurance:0) : D(q).times(override);
  const baseDuty=i.dutyRule ? customsCharge(i.dutyRule,customs,q,i) : customs.times(duty).div(100);
  const extraDuty=customs.times(additional).div(100);
  const taxBase=taxOverride===null ? customs.plus(i.taxOnDuty?baseDuty.plus(extraDuty):0) : D(taxOverride);
  const assessedTax=taxBase.times(tax).div(100);
  const dutyPaid=i.includeDuty?D(0):baseDuty, additionalPaid=i.includeAdditional?D(0):extraDuty, taxPaid=i.includeTax?D(0):assessedTax;
  const upfront=goods.plus(acquisition).plus(freight).plus(insurance).plus(fees).plus(dutyPaid).plus(additionalPaid).plus(taxPaid);
  const pct=validPct(i.recoveryRate), overrideRecovery=decimal(i.recoveryAmount);
  if (pct===null) return null;
  const requested=overrideRecovery===null ? assessedTax.times(pct).div(100) : D(overrideRecovery);
  const recoverable=i.recoveryEvidence?.trim() && assessedTax.gt(requested) ? requested : i.recoveryEvidence?.trim() ? assessedTax : D(0);
  return {goods:goods.toNumber(),acquisition,freight,insurance,fees,customs:customs.toNumber(),baseDuty:baseDuty.toNumber(),extraDuty:extraDuty.toNumber(),
    taxBase:taxBase.toNumber(),assessedTax:assessedTax.toNumber(),dutyPaid:dutyPaid.toNumber(),additionalPaid:additionalPaid.toNumber(),
    taxPaid:taxPaid.toNumber(),upfront:upfront.toNumber(),recoverable:recoverable.toNumber(),economic:upfront.minus(recoverable).toNumber(),fx};
}

function capacity(i,available) {
  if (available===null || i.shipmentQuantity!=null || decimal(i.entryChargeTotal)!==null) return null;
  const pack=i.supplierLimits?.pack??1;
  const lower=Math.ceil(Math.max(integer(i.tierMin)??1,i.supplierLimits?.min??1)/pack);
  const upper=Math.floor(Math.min(integer(i.tierMax)??Number.MAX_SAFE_INTEGER,i.supplierLimits?.max??Number.MAX_SAFE_INTEGER)/pack);
  const at=n=>orderCost(i,n*pack)?.upfront;
  const first=at(lower);
  if (first==null || upper<lower) return null;
  if (first>available) return 0;
  let low=lower,high=lower;
  while (high<upper && at(high)<=available) {low=high;high=Math.min(upper,high*2);}
  if (at(high)<=available) return high===Math.floor(Number.MAX_SAFE_INTEGER/pack) ? null : high*pack;
  while (high-low>1) {
    const mid=low+Math.floor((high-low)/2);
    if (at(mid)<=available) low=mid; else high=mid;
  }
  return low*pack;
}

const purchaseFields=['sampleCost','labelCost','inspectionCost'];
const saleFields=['fulfillmentUnit','storageUnit','adsUnit','packagingUnit','deliveryUnit','returnsUnit','paymentUnit'];
function totalEntered(inputs,fields) {
  if (fields.some(field=>decimal(inputs[field])===null)) return null;
  return fields.reduce((sum,field)=>sum.plus(inputs[field]),D(0)).toNumber();
}

export function calculate(i) {
  const issues=[];
  const day=today(), entry=i.entryDate||day;
  const invalidDates=[i.quoteDate,i.expiry,i.entryDate].some(value=>value && !validDay(value));
  const expired=i.expiry && (i.expiry<day || i.expiry<entry);
  const invalidQuote=invalidDates || expired || (i.quoteDate && (i.quoteDate>day || i.expiry && i.expiry<i.quoteDate));
  if (invalidDates) issues.push('Confirm the calendar dates for this quote and intended entry.');
  if (i.blockedFields?.length) issues.push('Recheck the evidence or shipment coverage for '+i.blockedFields.map(key=>fieldNames[key]||key).join(', ')+'.');
  const blockedRules=(i.blockedFields||[]).filter(key=>key==='customsSchedule' || key==='feeSchedule');
  if (i.blockedFields?.length) i={...i,...Object.fromEntries(i.blockedFields.map(field=>[field,'']))};
  const dutySchedule=blockedRules.includes('customsSchedule') ? {error:'The base duty schedule needs current evidence.'} : readRule(i.customsSchedule,'duty',i,day);
  const feeSchedule=blockedRules.includes('feeSchedule') ? {error:'The selling fee schedule needs current evidence.'} : readRule(i.feeSchedule,'fee',i,day);
  if(dutySchedule.error) issues.push(dutySchedule.error);
  if(feeSchedule.error) issues.push(feeSchedule.error);
  i={...i,dutyRule:dutySchedule.rule,...(invalidQuote?{unitPrice:'',freight:'',insurance:'',fees:'',entryChargeTotal:''}:{}),...(dutySchedule.error?{dutyRate:'',entryChargeTotal:''}:{})};
  const feesRule=feeSchedule.rule;
  const purchaseExpenses=i.itemizePurchase?totalEntered(i,purchaseFields):0;
  if (purchaseExpenses===null) issues.push('Complete each enabled acquisition expense or enter a documented zero.');
  i={...i,purchaseExpenses};
  const q = integer(i.quantity), loss = validPct(i.lossRate), moq = integer(i.moq), budget = decimal(i.budget), reserve = decimal(i.reserve);
  const sellable = i.sellable === '' || i.sellable == null ? (q !== null && loss !== null ? Math.floor(q*(100-loss)/100) : null) : integer(i.sellable);
  const fixed = i.itemizeSales ? totalEntered(i,saleFields) : decimal(i.fulfillment), price = decimal(i.sellingPrice), fee = validPct(i.sellingFee), target = validPct(i.target);
  const cost = orderCost(i,q), available = missing(budget,reserve) ? null : D(budget).minus(reserve).toNumber();
  if (q === null || q < 1) issues.push('Enter a positive whole order quantity.');
  if (sellable === null || sellable < 1 || sellable > q) issues.push('Expected sellable units must be between one and the order quantity.');
  const combined=decimal(i.entryChargeTotal);
  const needed = ['unitPrice',...(!i.includeFreight?['freight']:[]),...(!i.includeInsurance?['insurance']:[]),...(combined!==null?[]:[...(i.dutyRule?[]:['dutyRate']),'additionalRate','taxRate',...(!i.includeFees?['fees']:[])])];
  if (combined!==null && integer(i.entryChargeQuantity)!==q) issues.push('Confirm a new total for duties, taxes and entry fees at this order quantity.');
  for (const field of needed) if (decimal(i[field]) === null) issues.push(`Verify ${fieldNames[field].toLowerCase()}.`);
  if (i.currency !== i.supplierCurrency && !(decimal(i.fx)>0)) issues.push('Provide a positive currency conversion quote.');
  if (moq === null || moq < 1) issues.push('Verify the supplier MOQ.');
  if (missing(budget,reserve,target)) issues.push('Enter the budget, reserve and target margin.');
  if (missing(fixed,price) || (!feesRule && (fee===null || fee===100)) || price === 0) issues.push('Enter the selling price, fixed selling cost and a fee below 100%.');
  if (validPct(i.recoveryRate) === null) issues.push('Recoverable share must be between 0% and 100%.');
  if ((decimal(i.recoveryRate)>0 || decimal(i.recoveryAmount)>0) && !i.recoveryEvidence?.trim()) issues.push('Document the legal basis for recovering the tax.');
  if (combined!==null && decimal(i.recoveryRate)>0 && decimal(i.recoveryAmount)===null) issues.push('A combined entry total needs the documented recoverable amount.');
  if (cost && decimal(i.recoveryAmount) > (cost.assessedTax ?? cost.combined)) issues.push('Recoverable tax exceeds the assessed tax.');
  if ((i.includeDuty || i.includeAdditional || i.includeTax) && !String(i.customsValue ?? '').trim()) issues.push('Verify customs value separately for the duty- or tax-inclusive quote.');
  if (i.expiry && i.expiry < [today(),i.entryDate || ''].sort().at(-1)) issues.push('Quote expired before today or the intended entry date. Request a new dated quote.');
  if (i.quoteDate && i.quoteDate > today()) issues.push('Quote date is in the future. Verify the quote.');
  if (i.quoteDate && i.expiry && i.expiry < i.quoteDate) issues.push('Quote expiry is earlier than its issue date.');
  const tierMin = integer(i.tierMin),tierMax = integer(i.tierMax);
  for(const key of ['customsValue','taxBase','recoveryAmount']) if(String(i[key]??'')!=='' && decimal(i[key])===null) issues.push(`Enter a nonnegative ${fieldNames[key].toLowerCase()}.`);
  if (tierMin === null || tierMin < 1 || (String(i.tierMax??'')!=='' && (tierMax === null || tierMax<tierMin))) issues.push('Check the quantity limits for this price tier.');
  if (q && ((tierMin !== null && q<tierMin) || (tierMax !== null && q>tierMax))) issues.push('The supplier price tier does not cover this order size.');
  const eligible = sellable>0 && sellable<=q;
  const landedPerUnit = cost && eligible ? D(cost.economic).div(sellable).toNumber() : null;
  const unitsSold=i.unitsSold==null || i.unitsSold==='' ? sellable : integer(i.unitsSold);
  const groupsValid=!feesRule?.fixedPerOrder || unitsSold!=null && unitsSold%Number(i.unitsPerOrder)===0;
  if (!groupsValid) issues.push('The expected units sold must fit complete buyer orders for this fixed per-order fee.');
  const salesValid=eligible && unitsSold!==null && unitsSold<=sellable && groupsValid;
  if (!salesValid && i.unitsSold!=='' && i.unitsSold!=null) issues.push('Expected unit sales must fit the sellable inventory.');
  const retainedShipping=decimal(i.buyerShipping)??0;
  const saleFeeAt=amount=>feesRule ? sellerFee(feesRule,amount,i) : D(amount).times(fee).div(100);
  const proceedsAt=amount=>D(amount).plus(retainedShipping).minus(saleFeeAt(amount)).minus(fixed);
  const feeKnown=!feeSchedule.error && (!!feesRule || (fee!==null && fee<100));
  const sellingReady=feeKnown && fixed!==null;
  const proceeds=price!==null && sellingReady ? proceedsAt(price) : null;
  const profitPerUnit=proceeds!==null && landedPerUnit!==null ? proceeds.minus(landedPerUnit).toNumber() : null;
  let breakEven=null;
  if (landedPerUnit!==null && sellingReady) {
    if (!feesRule) breakEven=Math.max(0,D(landedPerUnit).plus(fixed).minus(retainedShipping).div(D(1).minus(D(fee).div(100))).toNumber());
    else {
      // A whole-price tier can jump at the threshold. Search each monotone interval separately.
      const minor=10**fractionDigits(i.currency);
      const covers=units=>proceedsAt(D(units).div(minor)).gte(landedPerUnit);
      const extras=D(feesRule.includeBuyerShipping?i.buyerShipping:0).plus(feesRule.includeSalesTax?i.buyerTax:0);
      const boundaries=feesRule.tierMode==='whole' ? feesRule.tiers.filter(t=>t.upTo!=null).map(t=>D(t.upTo).minus(extras).times(minor).floor().toNumber()) : [];
      let start=0;
      for(const end of [...boundaries,Infinity]) {
        if(end<start) continue;
        let high=Number.isFinite(end)?end:Math.max(start,1),low=start-1;
        if (!Number.isFinite(end)) while(high<1e14 && !covers(high)) high*=2;
        if(covers(high)) {
          while(high-low>1) {const mid=low+Math.floor((high-low)/2); if(covers(mid)) high=mid; else low=mid;}
          breakEven=high/minor;
          break;
        }
        start=end+1;
      }
    }
  }
  const orderProfit=profitPerUnit===null || !salesValid ? null : D(profitPerUnit).times(unitsSold).toNumber();
  const unitRevenue=price===null ? null : D(price).plus(retainedShipping);
  const revenue=unitRevenue && salesValid ? unitRevenue.times(unitsSold).toNumber() : null;
  const margin=profitPerUnit===null || !unitRevenue?.gt(0) ? null : D(profitPerUnit).div(unitRevenue).times(100).toNumber();
  const roi=orderProfit===null || !cost?.upfront ? null : D(orderProfit).div(cost.upfront).times(100).toNumber();
  const markup=profitPerUnit===null || !(landedPerUnit>0) ? null : D(profitPerUnit).div(landedPerUnit).times(100).toNumber();
  const goodsSold=landedPerUnit===null || !salesValid ? null : D(landedPerUnit).times(unitsSold).toNumber();
  const grossProfit=missing(revenue,goodsSold)?null:D(revenue).minus(goodsSold).toNumber();
  const expenses=decimal(i.expenses),incomeTax=decimal(i.incomeTax);
  const netProfit=missing(orderProfit,expenses,incomeTax)?null:D(orderProfit).minus(expenses).minus(incomeTax).toNumber();
  const remainingInventory=salesValid ? sellable-unitsSold : null;
  const breakEvenUnits=expenses!==null && profitPerUnit>0 ? D(expenses).div(profitPerUnit).ceil().toNumber() : null;
  const cashRecovered=proceeds && salesValid ? proceeds.times(unitsSold).toNumber() : null;
  const affordableQuantity=capacity(i,available), remaining=cost && available!==null?D(available).minus(cost.upfront).toNumber():null;
  const pack=i.supplierLimits?.pack??1;
  const moqUnits=moq>0?Math.ceil(Math.max(moq,i.supplierLimits?.min??1)/pack)*pack:null;
  const validMinimum=moqUnits!==null && moqUnits>=tierMin && (tierMax===null || moqUnits<=tierMax) && (!i.supplierLimits || (!i.supplierLimits.invalid && moqUnits<=i.supplierLimits.max));
  const minCost=validMinimum ? orderCost(i,moqUnits)?.upfront ?? null : null;
  const unitPrice=decimal(i.unitPrice),fx=i.currency===i.supplierCurrency?1:decimal(i.fx);
  const minimumGoods=validMinimum && fx>0 && unitPrice!==null ? cash(D(moqUnits).times(fx).times(unitPrice),i.currency).toNumber() : null;
  const goodsExceedBudget=!missing(minimumGoods,available) && minimumGoods>available;
  const meetsMOQ = goodsExceedBudget?false:affordableQuantity!==null && moq!==null ? affordableQuantity>=moq :
    cost && available!==null && q>=moq && moq>0 && cost.upfront<=available ? true : null;
  const noFreight = orderCost(i,q,0), oneFreight = orderCost(i,q,1);
  let maxFreight = null, maxFreightDetail = null;
  if (combined===null && !i.includeFreight && noFreight && oneFreight && eligible && !i.dutyRule && proceeds!==null && salesValid && unitsSold===sellable && target!==null) {
    const allowed=proceeds.minus(unitRevenue.times(target).div(100)).times(sellable).toNumber();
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
  let maxSupplierPrice=null;
  if (combined===null && !invalidQuote && !dutySchedule.error && !(i.blockedFields||[]).some(key=>key!=='unitPrice') &&
      !i.includeDuty && !i.includeAdditional && !i.includeTax && proceeds!==null && target!==null &&
      salesValid && unitsSold===sellable && q>0 && fx>0) {
    const limit=proceeds.minus(unitRevenue.times(target).div(100)).times(sellable);
    const minor=10**fractionDigits(i.supplierCurrency);
    const fits=units=>{
      const modeled=orderCost({...i,unitPrice:D(units).div(minor).toNumber()},q);
      return modeled!=null && limit.gte(modeled.economic);
    };
    if(fits(0)) {
      let low=0,high=1;
      while(high<1e14 && fits(high)) {low=high;high*=2;}
      if(!fits(high)) {
        while(high-low>1) {const mid=low+Math.floor((high-low)/2); if(fits(mid)) low=mid; else high=mid;}
        maxSupplierPrice=low/minor;
      }
    }
  }
  const matchingTier=q>0 && q>=tierMin && (tierMax===null || q<=tierMax);
  const purchase=matchingTier && unitPrice!==null && fx>0 ? cash(D(q).times(unitPrice).times(fx),i.currency) : null;
  const subtotalInputs=purchase ? [{label:'Goods',value:purchase.toNumber()}] : [];
  if (i.itemizePurchase) for(const field of purchaseFields) {
    if(decimal(i[field])!==null) subtotalInputs.push({label:fieldNames[field],value:decimal(i[field])});
  }
  for (const [field,included] of [['freight','includeFreight'],['insurance','includeInsurance'],['fees','includeFees']]) {
    if (field==='fees' && combined!==null || i[included] || decimal(i[field])===null ||
        i.blockedFields?.includes(field) || i.shipmentQuantity!=null && i.shipmentQuantity!==q) continue;
    subtotalInputs.push({label:fieldNames[field],value:decimal(i[field])});
  }
  if (combined!==null && integer(i.entryChargeQuantity)===q) subtotalInputs.push({label:'Entry charges',value:combined});
  const knownSubtotal=subtotalInputs.length?subtotalInputs.reduce((v,item)=>v.plus(item.value),D(0)).toNumber():null;
  const feeProof=feesRule && price!==null?{tiers:[]}:null;
  const sellerFeePerUnit=feeProof?sellerFee(feesRule,price,i,feeProof).toNumber():price!==null && feeKnown?saleFeeAt(price).toNumber():null;
  return {feeProof,purchaseCost:purchase?.toNumber()??null,knownSubtotal,subtotalInputs,moqUnits,maxSupplierPrice,unitsSold,revenue,markup,grossProfit,goodsSold,netProfit,remainingInventory,breakEvenUnits,cashRecovered,
    capitalShortfall:remaining===null?null:Math.max(0,-remaining),sellerFeePerUnit,cost,issues,quantity:q,moq,sellable,loss,fixed,price,fee,target,budget,reserve,available,upfront:cost?.upfront ?? null,landedPerUnit,breakEven,profitPerUnit,orderProfit,margin,roi,affordableQuantity,remaining,minCost,minimumGoods,goodsExceedBudget,meetsMOQ,maxFreight,maxFreightDetail};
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
  const unverified = verificationChecks.find(([key])=>!hasDocumentedReview((e.scenario==='Base'?e.checks:e.scenarioChecks?.[e.scenario] || e.checks)?.[key],report?.referenceChecks));
  if (unverified || !i.quoteDate || !i.entryDate) return pending('The model is complete, but material evidence is still missing.',unverified?.[1] || 'Quote and entry dates are incomplete.',unverified ? `Record the evidence for ${unverified[1].toLowerCase()}.` : 'Enter a current quote date and an intended entry date.');
  if(!i.manufacture?.trim() || !i.shippingOrigin?.trim()) return pending('Manufacture and shipping origin must be established separately.','A route alone cannot establish customs origin.','Record the manufacturing country and ship-from location from the supplier documents.');
  if (r.meetsMOQ===false || r.remaining<0 || r.quantity<r.moq) return {verdict:'Avoid',reason:r.meetsMOQ===false?'Available cash cannot fund the supplier MOQ.':r.quantity<r.moq?'The proposed order is below the supplier MOQ.':'The proposed order uses more cash than is available after the reserve.',risk:'The quoted order cannot be funded as entered.',next:'Request a smaller MOQ or a revised price tier and freight quote.'};
  if (r.orderProfit<=0 || r.profitPerUnit<=0 || r.margin<r.target) return {verdict:'Avoid',reason:r.profitPerUnit<=0?'This scenario produces zero or negative unit profit.':'The modeled margin falls below your target.',risk:'Quoted costs exceed the available selling margin.',next:'Recheck the selling price and negotiate the largest cost.'};
  const scenarioReady=name=>{
    const checks=name==='Base'?e.checks:e.scenarioChecks?.[name] || e.checks;
    if (!verificationChecks.every(([key])=>hasDocumentedReview(checks?.[key],report?.referenceChecks))) return null;
    const scoped=activeInputs(report,direction,name);
    if (!scoped.quoteDate || !scoped.entryDate || !scoped.shippingOrigin?.trim() || !scoped.manufacture?.trim()) return null;
    const values=calculate(scoped);
    return !values.issues.length && values.margin!=null && values.margin>=values.target && values.meetsMOQ===true &&
      values.remaining!=null && values.remaining>=0 && values.quantity>=values.moq ? values : null;
  };
  const downside=e.scenarios.Low ? scenarioReady('Low') : null;
  const base=scenarioReady('Base');
  if (base && downside && downside.margin<base.margin && r.margin>=r.target) return {verdict:'Go',reason:'The active, base and lower-margin scenarios meet the margin, cash and MOQ targets with the recorded checks.',risk:'Demand and quotes can change before entry.',next:'Reconfirm the binding order and shipping terms before payment.'};
  return {verdict:'Test small',reason:'The active order clears the margin and cash targets with the recorded checks.',risk:'A weaker selling price or higher cost can erase the margin.',next:'Validate a downside scenario and confirm a paid sample before increasing the order.'};
}
export function normalizedSummary(report,direction='CN_US') {
  const i = activeInputs(report,direction);
  return {...calculate(i),currency:i.currency,channel:i.channel,verdict:assess(report,direction).verdict};
}
export const currencyText = (n,currency='USD') => n==null || !Number.isFinite(n) ? 'Quote needed' : new Intl.NumberFormat('en-US',{style:'currency',currency}).format(cash(n,currency).toNumber());
