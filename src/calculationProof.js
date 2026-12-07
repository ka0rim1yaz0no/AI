import {currencyText} from './economics.js';
const whole = value => value==null ? 'Quote needed' : value.toLocaleString('en-US');
const pct = value => value==null ? 'Quote needed' : `${Number(value.toFixed(2))}%`;
export function calculationRows(i,r) {
  const m=n=>currencyText(n,i.currency), c=r.cost;
  const moneyAt=(value,formula)=>value==null?null:formula+' = '+m(value);
  const feeProof=r.feeProof;
  const tierExplanation=feeProof?[
    'Fee basis '+[m(r.price)+' item price',...(feeProof.shipping===null?[]:[m(feeProof.shipping)+' buyer shipping']),...(feeProof.collectedTax===null?[]:[m(feeProof.collectedTax)+' collected tax'])].join(' + ')+' = '+m(feeProof.basis),
    feeProof.tiers.map(t=>m(t.basis)+' x '+t.rate+'%').join(' + ')+' + '+m(Number(feeProof.perItemFixed))+' fixed per item',
    ...(feeProof.minimum===null?[]:['minimum '+m(feeProof.minimum)]),...(feeProof.maximum===null?[]:['maximum '+m(feeProof.maximum)]),
    ...(feeProof.perOrderFixed===null?[]:[m(feeProof.perOrderFixed)+' per order / '+feeProof.unitsPerOrder+' items']),
  ].join('. '):null;
  return [
    ['Purchase cost','Quantity × supplier price × exchange rate',r.purchaseCost==null ? null : `${r.quantity} × ${new Intl.NumberFormat('en',{style:'currency',currency:i.supplierCurrency,maximumFractionDigits:12}).format(Number(i.unitPrice))} × ${i.currency===i.supplierCurrency?1:i.fx} = ${m(r.purchaseCost)}`],
    ['Customs value',i.customsValue!==''?'Order quantity × customs value override':'Purchase cost + freight and insurance selected for the customs base',c && c.combined==null ? i.customsValue!==''?`${r.quantity} × ${m(Number(i.customsValue))} = ${m(c.customs)}`:`${m(c.goods)} + ${m(i.freightInBasis?c.freight:0)} + ${m(i.insuranceInBasis?c.insurance:0)} = ${m(c.customs)}` : null],
    ['Base duty and additional tariff',i.customsSchedule?'Dated tariff line applied to the customs value and purchased quantity':'Customs value × each applicable rate',i.customsSchedule && c?.baseDuty!=null ? 'Base '+m(c.baseDuty)+' + additional '+m(c.extraDuty) : c && c.combined==null ? `${m(c.customs)} × ${i.dutyRate}% = ${m(c.baseDuty)}; ${m(c.customs)} × ${i.additionalRate}% = ${m(c.extraDuty)}` : null],
    ['Import tax','Applicable tax base × tax rate',c && c.combined==null ? `${m(c.taxBase)} × ${i.taxRate}% = ${m(c.assessedTax)}` : null],
    ['Cash required upfront','Purchase + additional freight + insurance + duty + tariff + tax + other import fees',c ? `${(c.combined==null?[c.goods,c.acquisition,c.freight,c.insurance,c.dutyPaid,c.additionalPaid,c.taxPaid,c.fees]:[c.goods,c.acquisition,c.freight,c.insurance,c.combined]).map(m).join(' + ')} = ${m(c.upfront)}` : null],
    ['Recoverable tax',i.recoveryAmount!==''?'Documented recovery capped at assessed tax':'Assessed tax × supported recoverable share',c ? c.combined!=null?'Documented recovery from combined entry total '+m(c.recoverable):i.recoveryEvidence?.trim() ? (i.recoveryAmount!==''?`min(${m(c.assessedTax)}, ${m(Number(i.recoveryAmount))}) = ${m(c.recoverable)}`:`${m(c.assessedTax)} × ${i.recoveryRate}% = ${m(c.recoverable)}`):`${m(0)} supported` : null],
    ['Economic landed cost','Upfront cash − supported recoverable tax',c ? `${m(c.upfront)} − ${m(c.recoverable)} = ${m(c.economic)}` : null],
    ['Sellable units',i.sellable!==''?'Entered expected sellable units':'Floor(order quantity × (1 − loss rate))',r.sellable==null?null:i.sellable!==''?`${r.sellable} units`:`floor(${r.quantity} × (1 − ${i.lossRate}%)) = ${r.sellable}`],
    ['Landed cost per sellable unit','Economic landed cost ÷ sellable units',r.landedPerUnit==null?null:`${m(c.economic)} ÷ ${r.sellable} = ${m(r.landedPerUnit)}`],
    ['Break-even selling price',i.feeSchedule?'Lowest billable price covering unit cost under the entered fee schedule':'(Landed unit cost + fixed selling cost) ÷ (1 − selling fee)',r.breakEven==null?null:(i.feeSchedule||Number(i.buyerShipping)>0)?m(r.breakEven)+' at the active fees and shipping receipts':`(${m(r.landedPerUnit)} + ${m(r.fixed)}) ÷ (1 − ${r.fee}%) = ${m(r.breakEven)}`],
    ['Profit per sellable unit','Sale proceeds including buyer shipping less marketplace fees, landed unit cost and fixed selling costs',r.profitPerUnit==null?null:(i.feeSchedule || Number(i.buyerShipping)>0)?[m(r.price),m(Number(i.buyerShipping||0))].join(' + ')+' - '+[m(r.sellerFeePerUnit),m(r.landedPerUnit),m(r.fixed)].join(' - ')+' = '+m(r.profitPerUnit):`${m(r.price)} × (1 − ${r.fee}%) − ${m(r.landedPerUnit)} − ${m(r.fixed)} = ${m(r.profitPerUnit)}`],
    ['Order profit','Profit per unit × expected units sold',r.orderProfit==null?null:`${m(r.profitPerUnit)} × ${r.unitsSold} = ${m(r.orderProfit)}`],
    ['Profit margin','Profit per unit divided by unit revenue including buyer shipping',r.margin==null?null:`${m(r.profitPerUnit)} ÷ ${m(r.price+Number(i.buyerShipping||0))} × 100 = ${pct(r.margin)}`],
    ['Return on invested cash','Order profit ÷ upfront cash × 100',r.roi==null?null:`${m(r.orderProfit)} ÷ ${m(c.upfront)} × 100 = ${pct(r.roi)}`],
    ['Cash remaining after reserve','Budget − reserve − upfront cash',r.remaining==null?null:`${m(r.budget)} − ${m(r.reserve)} − ${m(c.upfront)} = ${m(r.remaining)}`],
    ['Affordable order quantity','Largest whole quantity in the entered price tier whose upfront cash fits budget less reserve',r.affordableQuantity==null?null:`Available ${m(r.available)} → ${whole(r.affordableQuantity)} units at this tier and fixed shipment quote`],
    ['Known goods and shipment charges','Sum of recorded goods, transport, insurance and entry or other fixed import fees available for this quantity',moneyAt(r.knownSubtotal,r.subtotalInputs.map(item=>item.label+' '+m(item.value)).join(' + '))],
    ['Expected sales revenue','Units sold times unit revenue',moneyAt(r.revenue,r.unitsSold+' units at '+m(r.price+Number(i.buyerShipping||0)))],
    ['Marketplace fee per sale','Applicable charge on the entered fee basis',moneyAt(r.sellerFeePerUnit,tierExplanation??(r.fee+'% of '+m(r.price)))],
    ['Cost of goods sold','Economic landed unit cost times units sold',moneyAt(r.goodsSold,m(r.landedPerUnit)+' x '+r.unitsSold)],
    ['Gross profit','Revenue less cost of goods sold',moneyAt(r.grossProfit,m(r.revenue)+' - '+m(r.goodsSold))],
    ['Markup on unit cost','Contribution per unit divided by landed cost per unit',r.markup==null?null:m(r.profitPerUnit)+' / '+m(r.landedPerUnit)+' = '+pct(r.markup)],
    ['Net profit after overhead and tax','Order contribution less period expenses and income tax',moneyAt(r.netProfit,m(r.orderProfit)+' - '+m(Number(i.expenses))+' - '+m(Number(i.incomeTax)))],
    ['Remaining sellable inventory','Sellable units less expected units sold',r.remainingInventory==null?null:r.sellable+' - '+r.unitsSold+' = '+r.remainingInventory],
    ['Break-even sales quantity','Period expenses divided by contribution per unit, rounded up',r.breakEvenUnits==null?null:m(Number(i.expenses))+' / '+m(r.profitPerUnit)+' rounded up = '+r.breakEvenUnits],
    ['Net sale proceeds before landed costs','Net sale proceeds after variable selling costs times units sold',moneyAt(r.cashRecovered,'Net proceeds for '+r.unitsSold+' sales')],
    ['Capital shortfall','Upfront cash less available budget when positive',moneyAt(r.capitalShortfall,'Positive shortfall at '+m(r.available)+' available')],
    ['Maximum supplier price at target margin','Highest supplier-currency unit price that still covers selling costs, modeled import charges and your target margin',r.maxSupplierPrice==null?null:currencyText(r.maxSupplierPrice,i.supplierCurrency)+' per purchased unit at '+pct(r.target)],
    ['Maximum freight at target margin','Starting freight + (landed-cost allowance after sales costs and target profit − economic cost at starting freight) ÷ marginal cost per freight dollar. Starting freight accounts for any fixed tax recovery cap.',r.maxFreightDetail?`${m(r.maxFreightDetail.pivot)} + (${m(r.maxFreightDetail.allowed)} − ${m(r.maxFreightDetail.costAtPivot)}) ÷ ${r.maxFreightDetail.slope.toFixed(4)} = ${m(r.maxFreight)}`:null],
  ];

}
