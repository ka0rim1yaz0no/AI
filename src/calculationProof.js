import {currencyText} from './economics.js';
const whole = value => value==null ? 'Quote needed' : value.toLocaleString('en-US');
const pct = value => value==null ? 'Quote needed' : `${Number(value.toFixed(2))}%`;
export function calculationRows(i,r) {
  const m=n=>currencyText(n,i.currency), c=r.cost;
  return [
    ['Purchase cost','Quantity × supplier price × exchange rate',c ? `${r.quantity} × ${currencyText(Number(i.unitPrice),i.supplierCurrency)} × ${c.fx} = ${m(c.goods)}` : null],
    ['Customs value',i.customsValue!==''?'Order quantity × customs value override':'Purchase cost + freight and insurance selected for the customs base',c && c.combined==null ? i.customsValue!==''?`${r.quantity} × ${m(Number(i.customsValue))} = ${m(c.customs)}`:`${m(c.goods)} + ${m(i.freightInBasis?c.freight:0)} + ${m(i.insuranceInBasis?c.insurance:0)} = ${m(c.customs)}` : null],
    ['Base duty and additional tariff','Customs value × each applicable rate',c && c.combined==null ? `${m(c.customs)} × ${i.dutyRate}% = ${m(c.baseDuty)}; ${m(c.customs)} × ${i.additionalRate}% = ${m(c.extraDuty)}` : null],
    ['Import tax','Applicable tax base × tax rate',c && c.combined==null ? `${m(c.taxBase)} × ${i.taxRate}% = ${m(c.assessedTax)}` : null],
    ['Cash required upfront','Purchase + additional freight + insurance + duty + tariff + tax + other import fees',c ? `${(c.combined==null?[c.goods,c.freight,c.insurance,c.dutyPaid,c.additionalPaid,c.taxPaid,c.fees]:[c.goods,c.freight,c.insurance,c.combined]).map(m).join(' + ')} = ${m(c.upfront)}` : null],
    ['Recoverable tax',i.recoveryAmount!==''?'Documented recovery capped at assessed tax':'Assessed tax × supported recoverable share',c ? c.combined!=null?'No separately documented recoverable tax':i.recoveryEvidence?.trim() ? (i.recoveryAmount!==''?`min(${m(c.assessedTax)}, ${m(Number(i.recoveryAmount))}) = ${m(c.recoverable)}`:`${m(c.assessedTax)} × ${i.recoveryRate}% = ${m(c.recoverable)}`):`${m(0)} supported` : null],
    ['Economic landed cost','Upfront cash − supported recoverable tax',c ? `${m(c.upfront)} − ${m(c.recoverable)} = ${m(c.economic)}` : null],
    ['Sellable units',i.sellable!==''?'Entered expected sellable units':'Floor(order quantity × (1 − loss rate))',r.sellable==null?null:i.sellable!==''?`${r.sellable} units`:`floor(${r.quantity} × (1 − ${i.lossRate}%)) = ${r.sellable}`],
    ['Landed cost per sellable unit','Economic landed cost ÷ sellable units',r.landedPerUnit==null?null:`${m(c.economic)} ÷ ${r.sellable} = ${m(r.landedPerUnit)}`],
    ['Break-even selling price','(Landed unit cost + fixed selling cost) ÷ (1 − selling fee)',r.breakEven==null?null:`(${m(r.landedPerUnit)} + ${m(r.fixed)}) ÷ (1 − ${r.fee}%) = ${m(r.breakEven)}`],
    ['Profit per sellable unit','Sale price × (1 − selling fee) − landed unit cost − fixed selling cost',r.profitPerUnit==null?null:`${m(r.price)} × (1 − ${r.fee}%) − ${m(r.landedPerUnit)} − ${m(r.fixed)} = ${m(r.profitPerUnit)}`],
    ['Order profit','Profit per unit × sellable units',r.orderProfit==null?null:`${m(r.profitPerUnit)} × ${r.sellable} = ${m(r.orderProfit)}`],
    ['Profit margin','Profit per unit ÷ sale price × 100',r.margin==null?null:`${m(r.profitPerUnit)} ÷ ${m(r.price)} × 100 = ${pct(r.margin)}`],
    ['Return on invested cash','Order profit ÷ upfront cash × 100',r.roi==null?null:`${m(r.orderProfit)} ÷ ${m(c.upfront)} × 100 = ${pct(r.roi)}`],
    ['Cash remaining after reserve','Budget − reserve − upfront cash',r.remaining==null?null:`${m(r.budget)} − ${m(r.reserve)} − ${m(c.upfront)} = ${m(r.remaining)}`],
    ['Affordable order quantity','Largest whole quantity in the entered price tier whose upfront cash fits budget less reserve',r.affordableQuantity==null?null:`Available ${m(r.available)} → ${whole(r.affordableQuantity)} units at this tier and fixed shipment quote`],
    ['Maximum freight at target margin','Starting freight + (landed-cost allowance after sales costs and target profit − economic cost at starting freight) ÷ marginal cost per freight dollar. Starting freight accounts for any fixed tax recovery cap.',r.maxFreightDetail?`${m(r.maxFreightDetail.pivot)} + (${m(r.maxFreightDetail.allowed)} − ${m(r.maxFreightDetail.costAtPivot)}) ÷ ${r.maxFreightDetail.slope.toFixed(4)} = ${m(r.maxFreight)}`:null],
  ];

}
