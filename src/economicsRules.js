import Decimal from 'decimal.js';

export const D = value => new Decimal(value);
export const nonnegative = value => {
  if ((typeof value !== 'number' && typeof value !== 'string') || !String(value).trim() || String(value).length > 48) return null;
  const text = String(value).trim();
  if (!/^(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d{1,2})?$/i.test(text)) return null;
  const number = Number(text);
  return Number.isFinite(number) && number <= Number.MAX_SAFE_INTEGER ? number : null;
};
const currencyPrecision=new Map();
export function fractionDigits(currency) {
  if (!currencyPrecision.has(currency)) currencyPrecision.set(currency,new Intl.NumberFormat('en',{style:'currency',currency}).resolvedOptions().maximumFractionDigits);
  return currencyPrecision.get(currency);
}
export const cash=(amount,currency)=>D(amount).toDecimalPlaces(fractionDigits(currency),Decimal.ROUND_HALF_UP);

const same = (left,right) => typeof left === 'string' && left.trim() && left.trim().toLowerCase() === String(right ?? '').trim().toLowerCase();
export function validDay(text) {
  if (typeof text !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(text)) return false;
  const instant=Date.parse(text);
  return Number.isFinite(instant) && new Date(instant).toISOString().slice(0,10)===text;
}

// Each schedule applies to one known scope. All rates, tier ends and units come from the supplied record.
export function readRule(text,kind,inputs,asOf) {
  if (text == null || text === '') return {};
  const fail=message=>({error:message});
  let rule;
  try { rule=typeof text==='string' && text.length<=8000 ? JSON.parse(text) : null; }
  catch { return fail('Enter valid JSON for the charge schedule.'); }
  if (!rule || typeof rule !== 'object' || Array.isArray(rule)) return fail('Use one source-backed charge schedule per field.');
  const sale=kind==='fee';
  const scope=sale ? {marketplace:inputs.channel,category:inputs.feeCategory,plan:inputs.sellerPlan,fulfillment:inputs.fulfillmentType} :
    {origin:inputs.manufacture,classification:inputs.classification};
  const market=inputs.direction==='US_CN'?'CN':'US';
  if (!same(rule.country,market) || !same(rule.currency,inputs.currency) || Object.entries(scope).some(([key,value])=>!same(rule[key],value)))
    return fail('The schedule must match the destination, currency and all selected order details.');
  const allowed=new Set(['source','country','currency','checked','start','end','fixed','minimum','maximum',...Object.keys(scope),
    ...(sale?['tiers','tierMode','includeBuyerShipping','includeSalesTax','fixedPerOrder']:['perUnit','percent','unit'])]);
  if (Object.keys(rule).some(key=>!allowed.has(key))) return fail('An unrecognized schedule field needs review before calculating the charge.');
  if (typeof rule.source!=='string' || rule.source.trim().length<6 || !validDay(rule.checked) || rule.checked>asOf || !validDay(rule.start) ||
      (rule.end!=null && (!validDay(rule.end) || rule.end<rule.start))) return fail('Record the exact source, check date and valid effective dates for this schedule.');
  const date=sale ? inputs.saleDate || asOf : inputs.entryDate;
  if (!validDay(date) || date<rule.start || (rule.end && date>rule.end)) return fail('The schedule does not cover the intended transaction date.');
  const nums=sale ? ['fixed','fixedPerOrder','minimum','maximum'] : ['percent','perUnit','fixed','minimum','maximum'];
  if (nums.some(key=>key in rule && nonnegative(rule[key])===null) || ('minimum' in rule && 'maximum' in rule && D(rule.minimum).gt(rule.maximum)))
    return fail('Check the numeric amounts and limits in the charge schedule.');
  if (!sale) {
    if (!['fixed','percent','perUnit'].some(key=>key in rule)) return fail('Supply a fixed, percentage or per-unit customs charge.');
    if ('perUnit' in rule && rule.unit!=='purchased item' && (!same(rule.unit,inputs.customsUnit) || !(nonnegative(inputs.customsUnitsPerItem)>0)))
      return fail('Match the legal quantity unit and its documented amount per purchased item before applying this charge.');
  } else {
    if (rule.fixedPerOrder!=null && !(Number.isSafeInteger(nonnegative(inputs.unitsPerOrder)) && Number(inputs.unitsPerOrder)>0))
      return fail('A fixed transaction charge needs the number of items in each buyer order.');
    if (!Array.isArray(rule.tiers) || !rule.tiers.length || rule.tiers.length>40 || !['marginal','whole'].includes(rule.tierMode) ||
      typeof rule.includeBuyerShipping!=='boolean' || typeof rule.includeSalesTax!=='boolean')
      return fail('Supply the fee tiers, tier method and treatment of shipping and sales tax.');
    if (rule.includeBuyerShipping && nonnegative(inputs.buyerShipping)===null || rule.includeSalesTax && nonnegative(inputs.buyerTax)===null)
      return fail('The fee basis requires the buyer-paid shipping or collected tax per sale.');
    let edge=D(0);
    for (const [index,tier] of rule.tiers.entries()) {
      if (!tier || Object.keys(tier).some(key=>!['upTo','rate'].includes(key)) || nonnegative(tier.rate)===null || D(tier.rate).gte(100) || (index===rule.tiers.length-1 ? tier.upTo!==null :
          nonnegative(tier.upTo)===null || D(tier.upTo).lte(edge))) return fail('Supply ordered positive tier ends and a final open-ended tier with rates below 100%.');
      if (tier.upTo!==null) edge=D(tier.upTo);
    }
  }
  return {rule};
}

function charge(amount,rule) {
  const subtotal=amount.plus(rule.fixed??0);
  const afterMin=Decimal.max(subtotal,rule.minimum??0);
  return cash(rule.maximum==null?afterMin:Decimal.min(afterMin,rule.maximum),rule.currency);
}
export function customsCharge(rule,value,quantity,inputs) {
  const measure=rule.perUnit==null || rule.unit==='purchased item' ? 1 : inputs.customsUnitsPerItem;
  return charge(D(value).times(rule.percent??0).div(100).plus(D(quantity).times(measure).times(rule.perUnit??0)),rule);
}
export function sellerFee(rule,price,inputs,proof) {
  const basis=D(price).plus(rule.includeBuyerShipping?inputs.buyerShipping:0).plus(rule.includeSalesTax?inputs.buyerTax:0);
  let amount=D(0),from=D(0);
  for (const tier of rule.tiers) {
    const top=tier.upTo==null ? basis : Decimal.min(basis,tier.upTo);
    if (rule.tierMode==='marginal') {
      const portion=top.minus(from);
      amount=amount.plus(portion.times(tier.rate).div(100));
      if(proof) proof.tiers.push({basis:portion.toNumber(),rate:Number(tier.rate)});
    }
    if (top.eq(basis)) {
      if (rule.tierMode==='whole') {
        amount=basis.times(tier.rate).div(100);
        if(proof) proof.tiers.push({basis:basis.toNumber(),rate:Number(tier.rate)});
      }
      break;
    }
    from=top;
  }
  if(proof) Object.assign(proof,{basis:basis.toNumber(),shipping:rule.includeBuyerShipping?Number(inputs.buyerShipping):null,
    collectedTax:rule.includeSalesTax?Number(inputs.buyerTax):null,perItemFixed:rule.fixed??0,perOrderFixed:rule.fixedPerOrder??null,unitsPerOrder:inputs.unitsPerOrder,
    minimum:rule.minimum??null,maximum:rule.maximum??null,source:rule.source,start:rule.start,end:rule.end,checked:rule.checked});
  const perItem=charge(amount,rule);
  return rule.fixedPerOrder==null?perItem:perItem.plus(cash(rule.fixedPerOrder,rule.currency).div(inputs.unitsPerOrder));
}
