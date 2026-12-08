import Decimal from 'decimal.js';
import {D, cash, nonnegative, validDay} from './economicsRules.js';

// Static legal references carry their actual review date. The annual US fee
// table is also bounded by entry date so the next fiscal year cannot inherit it.
const checked = '2026-12-09';
export const laneRules = {
  mpf: {title: 'CBP FY 2027 notice, table 2', url: 'https://www.govinfo.gov/content/pkg/FR-2026-07-31/html/2026-15530.htm', date: '2026-07-31', checked},
  harbor: {title: '26 USC § 4461(b), harbor maintenance tax', url: 'https://uscode.house.gov/us/usc/119-149/t26/s4461/', date: '1991-01-01', checked},
  general: {title: 'China Customs Order 272, article 17', url: 'https://www.mofcom.gov.cn/zcfb/zgdwjjmywg/art/2025/art_68923263bddd4e95b6b5d98a93987be2.html', date: '2024-12-01', checked},
  cbec: {title: 'China retail e-commerce eligibility and limits', url: 'https://swt.fujian.gov.cn/xxgk/jgzn/jgcs/dzswhxxhc/gzdt_598/202306/t20230628_6194207.htm', date: '2023-06-28', checked},
  cbecBasis: {title: 'Ministry of Finance, actual retail transaction tax base', url: 'https://gss.mof.gov.cn/jytafwgk_8284/2021jytafwgk_1/rddbjyfwgk/202108/t20210827_3748777.htm', date: '2021-08-27', checked},
  parcel: {title: 'China Tariff Commission Notice 11, articles 6–14', url: 'https://gss.mof.gov.cn/gzdt/zhengcefabu/202411/P020241129682518318359.pdf', date: '2024-12-01', checked},
};

export const amountFields = [
  'quantity','unitPrice','sellingPrice','weightKg','lengthCm','widthCm','heightCm','freightRate','freight',
  'containers','insurance','brokerFee','deliveryFee','otherImportFees','dutyRate','section301','otherDutyRate',
  'harborRate','processingFee','importChargeTotal','landedTotal','consumptionRate','vatRate','specificTax','specificDuty',
  'consumerValue','fx','annualSpend','parcelRate','parcelValue','marketplaceRate','adRate','sellerShipping',
  'fixedSellingFee','saleTaxBasis','buyerShipping','totalSellingFee','otherSellingCosts',
];
export const chargeFields = ['insurance','brokerFee','deliveryFee','otherImportFees','adRate','sellerShipping','fixedSellingFee','saleTaxBasis','otherSellingCosts'];
const usd = amount => cash(amount, 'USD');
const present = (...values) => values.every(value => value != null);
const decimal = raw => nonnegative(raw) === null ? null : D(String(raw).trim());
const positive = raw => { const n = decimal(raw); return n?.gt(0) ? n : null; };
const integer = raw => { const n = positive(raw); return n?.isInteger() ? n : null; };
const pct = (amount, rate) => present(amount, rate) ? usd(amount.times(rate).div(100)) : null;
const sum = (...amounts) => present(...amounts) ? amounts.reduce((a,b) => a.plus(b), D(0)) : null;
const product = (a,b) => present(a,b) ? a.times(b) : null;

export function initialLaneInputs(direction, seed = {}, today = new Date().toLocaleDateString('sv-SE')) {
  const initial = {...Object.fromEntries(amountFields.map(key => [key, ''])), name:'', quantity:'1', containers:'1',
    direction, entryDate:today, method:'express', freightMode:'rate', landedMode:'itemized', taxMode:'itemized', marketFeeMode:'rate',
    buyerShipping:'0', edited:[],
    entryType:'', regime:'general', dutyBasis:'percent', harborRate:'0.125', approvedConsumer:false, indivisible:false};
  if (!seed || typeof seed !== 'object' || (seed.direction && seed.direction !== direction) || (seed.currency && seed.currency !== 'USD')) return initial;
  for (const key of amountFields) if (nonnegative(seed[key]) !== null) initial[key] = String(seed[key]);
  if ((seed.sellingPrice != null || seed.totalSellingFee != null) && nonnegative(seed.buyerShipping) === null) initial.buyerShipping='';
  if (initial.totalSellingFee !== '') initial.marketFeeMode='total';
  initial.name = typeof seed.name === 'string' ? seed.name.slice(0,200) : '';
  if (initial.freight !== '') initial.freightMode = 'total';
  if (initial.importChargeTotal !== '') initial.taxMode = 'total';
  if (initial.landedTotal !== '') initial.landedMode = 'total';
  if (initial.specificDuty !== '') initial.dutyBasis = 'compound';
  return initial;
}

export function editLaneInput(prev, name, value, seed) {
  if (String(prev[name])===String(value)) return prev;
  const next = {...prev,[name]:value};
  const invalidated = new Set([...(prev.edited || []),name]);
  const clear = key => {next[key]='';invalidated.add(key);};
  if (name==='name' && seed && prev.name===seed.name) {
    // A sourced sale or duty-paid offer belongs to the original product.
    for (const key of amountFields) if (key!=='quantity' && seed[key]!=null) clear(key);
  }
  if (name==='method') { clear('freightRate');clear('freight'); }
  if (name==='regime') next.approvedConsumer=false;
  if (name==='quantity') { clear('freight');clear('importChargeTotal');clear('landedTotal'); }
  if (['quantity','name','sellingPrice','buyerShipping','saleTaxBasis','marketFeeMode'].includes(name)) clear('totalSellingFee');
  next.edited=[...invalidated];
  return next;
}

function freightFor(i) {
  if (i.freightMode === 'total') return {amount:decimal(i.freight), basis:'Quoted shipment total'};
  const qty = integer(i.quantity);
  const kg = product(qty, positive(i.weightKg));
  const dimensions = [i.lengthCm,i.widthCm,i.heightCm].map(positive);
  const cubicCm = present(qty,...dimensions) ? dimensions.reduce((a,b) => a.times(b),qty) : null;
  let chargeable = null;
  let unit = 'kg';
  if (i.method === 'fcl') {
    chargeable = integer(i.containers);
    unit = '40 ft container(s)';
  } else if (kg && cubicCm) {
    if (i.method === 'lcl') {
      chargeable = Decimal.max(kg.div(1000), cubicCm.div(1000000), 1);
      unit = 'revenue tonne(s)';
    } else if (i.method === 'express' || i.method === 'air') {
      chargeable = Decimal.max(kg,cubicCm.div(i.method === 'express' ? 5000 : 6000));
    }
  }
  const amount = product(chargeable,decimal(i.freightRate));
  return {amount:amount && usd(amount), basis:chargeable ? chargeable.toDP(4).toString()+' '+unit : ''};
}

function usCharges(i, goods, warnings) {
  const scheduled = validDay(i.entryDate) && i.entryDate >= '2026-10-01' && i.entryDate <= '2027-09-30';
  let processing = null;
  if (i.entryType === 'custom') processing = decimal(i.processingFee);
  else if (scheduled && i.entryType === 'formal' && goods) {
    processing = Decimal.clamp(usd(goods.times('0.003464')), '34.58', '670.86');
  } else if (scheduled && i.entryType === 'informal') processing = D('2.77');
  if (!scheduled && i.entryType && i.entryType !== 'custom') warnings.push('The FY 2027 fee table does not cover this entry date. Enter the applicable processing fee.');
  const sea = ['lcl','fcl'].includes(i.method);
  return [
    ['US base duty',pct(goods,decimal(i.dutyRate))], ['Section 301',pct(goods,decimal(i.section301))],
    ['Other ad valorem duties',pct(goods,decimal(i.otherDutyRate))], ['Customs processing',processing],
    ['Harbor maintenance',sea ? pct(goods,decimal(i.harborRate)) : D(0)],
  ];
}

function generalCharges(i, basis, reduced = false) {
  const duty = reduced ? D(0) : sum(pct(basis,sum(decimal(i.dutyRate),decimal(i.otherDutyRate))),
    i.dutyBasis === 'compound' ? decimal(i.specificDuty) : D(0));
  const specific = decimal(i.specificTax);
  const ct = decimal(i.consumptionRate);
  const taxable = sum(basis,duty,specific);
  const gross = taxable && ct && ct.lt(100) ? taxable.div(D(1).minus(ct.div(100))) : null;
  let consumption = gross ? usd(gross.times(ct).div(100).plus(specific)) : null;
  let vat = pct(gross, decimal(i.vatRate));
  if (reduced) {
    if (consumption) consumption = usd(consumption.times('0.7'));
    if (vat) vat = usd(vat.times('0.7'));
  }
  return [['Import duty',duty],['Consumption tax',consumption],['Import VAT',vat]];
}

function chinaCharges(i, cif, warnings) {
  if (i.regime === 'general') return generalCharges(i,cif);
  const fx = positive(i.fx);
  const quantity = integer(i.quantity);
  if (i.regime === 'cbec') {
    const basis = decimal(i.consumerValue);
    const spend = decimal(i.annualSpend);
    const amount = product(basis,fx);
    const eligible = i.approvedConsumer && quantity && amount && spend && amount.plus(spend).lte(26000);
    if (eligible && amount.lte(5000)) return generalCharges(i,basis,true);
    if (eligible && quantity.eq(1) && amount.gt(5000) && amount.lt(26000)) {
      warnings.push('This single-item order exceeds CNY 5,000. The calculation applies full general-trade tax rates.');
      return generalCharges(i,basis);
    }
    warnings.push('The retail e-commerce regime requires an eligible personal-use order, its retail tax base, the customs exchange rate and the buyer’s year-to-date spend. Use general trade for commercial stock or excess orders.');
    return [['Retail e-commerce import taxes',null]];
  }
  const basis = decimal(i.parcelValue);
  const assessed = product(basis,fx);
  const tax = pct(basis,decimal(i.parcelRate));
  if (!i.approvedConsumer || !assessed || !quantity || !tax || (assessed.gt(2000) && !(i.indivisible && quantity.eq(1)))) {
    warnings.push('Confirm personal use, assessed parcel value and exchange rate. Above CNY 2,000, this treatment requires one indivisible item.');
    return [['Personal parcel tax',null]];
  }
  return [['Personal parcel tax',basis.times(decimal(i.parcelRate)).times(fx).div(100).lte(50) ? D(0) : tax]];
}

function retailBreakEven(i, landed, qty, feeRate, ad, ship, fixed, buyerTaxes, buyerShipping) {
  const sale = decimal(i.sellingPrice);
  const base = decimal(i.consumerValue);
  const fx = positive(i.fx);
  const spent = decimal(i.annualSpend);
  if (!present(sale,base,fx,spent,landed,ship,fixed,buyerTaxes) || !i.approvedConsumer || !qty) return null;
  // Keep the non-item portion of the consumer's taxable checkout constant.
  // Search both legal rate bands independently. Tax jumps at the retail limit.
  const extras = base.minus(sale.times(qty));
  const currentTaxes = sum(...chinaCharges(i,null,[]).map(([,v])=>v));
  if (extras.lt(0) || !currentTaxes) return null;
  const untaxedInlay = landed.minus(currentTaxes);
  const maxRetail = Decimal.min(D(26000).minus(spent),26000);
  const upperCent = cny => cny.div(fx).minus(extras).times(100).div(qty).floor().toNumber();
  const discountedEnd = upperCent(Decimal.min(5000,maxRetail));
  const bands = [[0,discountedEnd]];
  if (qty.eq(1) && maxRetail.gt(5000)) {
    const cap = upperCent(maxRetail);
    const exclusive = fx.times(extras.plus(D(cap).div(100).times(qty))).gte(26000);
    bands.push([discountedEnd+1,cap-(exclusive ? 1 : 0)]);
  }
  const covers = cents => {
    const item = D(cents).div(100);
    const retail = extras.plus(item.times(qty));
    const tax = sum(...chinaCharges({...i,consumerValue:retail.toString()},null,[]).map(([,v])=>v));
    const receipts = item.plus(buyerShipping);
    const costs = sum(pct(receipts.plus(buyerTaxes),feeRate),pct(item,ad),ship,fixed);
    return tax && costs && receipts.minus(costs).times(qty).gte(untaxedInlay.plus(tax));
  };
  for (let [low,high] of bands) {
    if (!Number.isSafeInteger(high) || low>high) continue;
    if (covers(low)) return D(low).div(100);
    if (!covers(high)) continue;
    while (low<high) {
      const mid = low+Math.floor((high-low)/2);
      if (covers(mid)) high=mid;
      else low=mid+1;
    }
    return D(low).div(100);
  }
  return null;
}

export function calculateLane(i) {
  const warnings = [];
  const qty = integer(i.quantity);
  const goodsRaw = product(qty,decimal(i.unitPrice));
  const goods = goodsRaw && usd(goodsRaw);
  const freight = freightFor(i);
  const insurance = decimal(i.insurance);
  const cif = sum(goods,freight.amount,insurance);
  const privateParcel = i.direction === 'US_CN' && i.regime === 'parcel';
  const cbec = i.direction === 'US_CN' && i.regime === 'cbec';
  const documentedTotal = i.landedMode === 'total';
  const rows = [];
  let landed;
  if (documentedTotal) {
    landed = decimal(i.landedTotal);
    rows.push(['Delivered duty-paid order total',landed]);
  } else {
    const taxes = i.taxMode === 'total'
      ? [['Documented duty, tax and entry charges',decimal(i.importChargeTotal)]]
      : i.direction === 'CN_US' ? usCharges(i,goods,warnings) : chinaCharges(i,cif,warnings);
    rows.push(['Goods value',goods],['International freight',freight.amount],['Insurance',insurance],...taxes,
      ['Broker fees',decimal(i.brokerFee)],['Inbound delivery',decimal(i.deliveryFee)],['Other import charges',decimal(i.otherImportFees)]);
    landed = sum(...rows.map(([,v]) => v));
  }
  if (privateParcel) warnings.push('Personal parcels are for the recipient’s own use. Commercial resale metrics require general trade.');
  if (cbec) warnings.push('This retail scenario assumes an eligible direct sale to a consumer and seller-paid import taxes. Any change to the retail transaction needs a new tax calculation.');
  const unit = landed && qty ? landed.div(qty) : null;
  const sale = decimal(i.sellingPrice);
  const buyerShipping = decimal(i.buyerShipping === undefined ? 0 : i.buyerShipping);
  const receipts = sum(sale,buyerShipping);
  const totalFeeMode = i.marketFeeMode === 'total';
  const feeRate = decimal(i.marketplaceRate);
  const ad = decimal(i.adRate);
  const ship = decimal(i.sellerShipping);
  const fixed = decimal(totalFeeMode ? i.otherSellingCosts : i.fixedSellingFee);
  const buyerTaxes = decimal(i.saleTaxBasis);
  const rates = sum(feeRate,ad);
  if (!totalFeeMode && rates?.gte(100)) warnings.push('The marketplace and advertising percentages absorb all sales revenue or more. Review the percentages before evaluating break-even.');
  if (i.quantity!=='' && !qty) warnings.push('Use a positive whole number of units.');
  if (i.direction==='US_CN' && decimal(i.consumptionRate)?.gte(100)) warnings.push('The percentage consumption tax must be below 100% for this gross-up calculation.');
  // Each unit is sold as a separate order. Buyer tax is a commission base,
  // never seller revenue. A fee or postage field needs a number, including zero.
  const marketFee = totalFeeMode ? decimal(i.totalSellingFee) : pct(sum(receipts,buyerTaxes),feeRate);
  const sellingUnit = sum(marketFee,pct(sale,ad),ship,fixed);
  const validSale = !privateParcel && (!cbec || i.approvedConsumer) && qty;
  const revenue = validSale ? product(receipts,qty) : null;
  const sellingCosts = validSale ? product(sellingUnit,qty) : null;
  const profit = revenue && sellingCosts && landed ? revenue.minus(sellingCosts).minus(landed) : null;
  const ceiling = validSale && receipts && sellingUnit ? receipts.minus(sellingUnit) : null;
  const transactionBalance = validSale && totalFeeMode && present(receipts,marketFee,ship) ? receipts.minus(marketFee).minus(ship) : null;
  const breakEvenBase = sum(unit,ship,fixed,pct(sum(buyerTaxes,buyerShipping),feeRate));
  let breakEven = null;
  if (validSale && !totalFeeMode && rates?.lt(100) && breakEvenBase && buyerShipping) {
    breakEven = cbec && !documentedTotal && i.taxMode !== 'total'
      ? retailBreakEven(i,landed,qty,feeRate,ad,ship,fixed,buyerTaxes,buyerShipping)
      : Decimal.max(0,breakEvenBase.minus(buyerShipping).div(D(1).minus(rates.div(100))).toDP(2,Decimal.ROUND_CEIL));
  }
  return {
    rows:rows.map(([label,value]) => [label,value?.toNumber() ?? null]), freightBasis:documentedTotal ? '' : freight.basis,
    landed:landed?.toNumber() ?? null, unit:unit?.toNumber() ?? null, sellingCosts:sellingCosts?.toNumber() ?? null,
    profit:profit?.toNumber() ?? null, margin:profit && revenue.gt(0) ? profit.div(revenue).times(100).toNumber() : null,
    roi:profit && landed.gt(0) ? profit.div(landed).times(100).toNumber() : null,
    breakEven:breakEven?.toNumber() ?? null, ceiling:ceiling?.toNumber() ?? null,
    transactionBalance:transactionBalance?.toNumber() ?? null, warnings,
  };
}
