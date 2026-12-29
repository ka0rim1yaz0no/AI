import test from 'node:test'
import assert from 'node:assert/strict'
import {compactProductFigures, productMetricRows} from '../src/productMetricSummary.js'

const checkedAt = '2026-12-09T14:00:00Z'
const url = 'https://market.example/item'
const amount = value => 'USD '+Number(value).toFixed(2)
const record = (role, price, overrides = {}) => {
  const row = {priceRole:role, label:role, amount:String(price), value:amount(price),
    variant:'Acme MR20', currency:'USD', observationDate:'2026-12-08', checkedAt,
    recordUrl:url, recordLocator:role, ...overrides}
  return {row, status:'Verified record', value:row.value, key:row.recordLocator}
}
const report = (name, selected = {}) => ({checkedAt,direction:'CN_US',title:name,
  investmentContext:{selected:0,candidates:[{name,...selected}]},economicInputs:{quantity:1}})
const compact = (groups, r, seed) => compactProductFigures(new Map(Object.entries(groups)),r,seed)

test('shop references survive saved table filtering while calculations based on them stay excluded', () => {
  const r = report('Moondrop Chu II')
  const ref = record('shop-catalog-price-reference',22.99,{variant:'Moondrop Chu II 10mm Dynamic Driver',
    country:'US', status:'sourced', displayOnly:true, comparisonOnly:true, actionablePrice:false, useForCost:false,
    seller:'Example', recordUrl:'https://example.com/products/chu-ii?variant=1234'})
  ref.status='Catalog reference'
  const fee = {status:'calculated',priceRole:'benchmark-marketplace-fee',calculationInputs:[ref.row]}
  const cost = {status:'calculated',offerRecordUrl:ref.row.recordUrl,offerRecordLocator:ref.row.recordLocator}
  assert.deepEqual(productMetricRows([ref.row,fee,cost],r),[ref.row])
  const group=compact({price:[ref]},r).get('price')
  assert.equal(group.main,undefined)
  assert.equal(group.visible[0].status,'Catalogue asking price')
  for(const change of [{variant:'Moondrop Aria'},{useForCost:true},{displayOnly:false},{priceConflict:true},{disputed:true}]){
    assert.deepEqual(productMetricRows([{...ref.row,...change}],r),[])
  }
})

test('saved category searches keep domestic checkout and unrelated modeled figures out of product metrics', () => {
  const r = report('makeup wipes')
  const variant = 'Grove makeup wipes, 25 count'
  const item = {priceRole:'merchant-retail-ask', country:'US', variant, recordUrl:'https://shop.example/item',recordLocator:'Variant 9'}
  const categoryTitle = {...item, variant:'Makeup Wipes', matchedSubject:'makeup wipes',brand:'Other brand', recordLocator:'Second pack'}
  const categoryCart = {...categoryTitle,brand:'',gtin:'0689304455324',evidenceMode:'live-merchant-cart-quote',recordLocator:'Third pack'}
  const delivery = {...item, priceRole:'merchant-buyer-shipping',recordUrl:'https://shop.example/cart',recordLocator:'97201 rate'}
  const total = {...delivery, priceRole:'merchant-checkout-delivered-price',status:'calculated',
    calculationInputs:[item,delivery,{label:'Oregon general sales tax'}],recordLocator:'Cart total'}
  const fee = {priceRole:'benchmark-marketplace-fee',status:'calculated',calculationInputs:[item],variant}
  const postage = {priceRole:'benchmark-domestic-fulfillment',status:'calculated',marketBasis:'asking price',variant}
  const schedule = {priceRole:'marketplace-fee-schedule',country:'US'}
  const sale = {priceRole:'marketplace-completed-sale',country:'US'}
  const imported = {...item,crossBorderOffer:true,shipsFromCountry:'CN',recordUrl:'https://supplier.example/item'}
  const rows = [item,categoryTitle,categoryCart,delivery,total,fee,postage,schedule,sale,imported]
  assert.deepEqual(productMetricRows(rows,r),[schedule,sale,imported])
  assert.deepEqual(productMetricRows(rows,{...r,productQueryScope:{metric:'price'}}),rows)
})

test('retains a model-specific destination checkout and source offers in either direction', () => {
  for (const [direction,destination,origin] of [['CN_US','US','CN'],['US_CN','CN','US']]) {
    const r = {...report('Acme MR20'),direction}
    const exact = {priceRole:'merchant-checkout-delivered-price',country:destination,variant:'Acme MR20'}
    const other = {...exact,variant:'Acme travel kit',evidenceScope:'destination-retail',comparisonOnly:true}
    const identified = {...other,comparisonOnly:false}
    const sourceOffer = {priceRole:'merchant-retail-ask',country:origin,shipsFromCountry:origin,variant:'Acme MR20 kit'}
    assert.deepEqual(productMetricRows([exact,other,identified,sourceOffer],r),[exact,identified,sourceOffer])
  }
})

test('selects the newest completed transaction and folds other transactions at the same price under evidence', () => {
  const variant = 'Nykthos THS #223 · Simplified Chinese · Non-foil'
  const mkSale = date => record('marketplace-completed-sale',36,{variant,condition:'Near Mint',
    recordLocator:'Transaction '+date,observationDate:date})
  const older = mkSale('2026-12-03')
  const recent = mkSale('2026-12-08')
  const french = record('marketplace-completed-sale',12,{variant:'Nykthos THS #223 · French · Non-foil',
    condition:'Near Mint',observationDate:'2026-12-09'})
  const ceiling = record('benchmark-landed-cost-ceiling',32.86,{variant})
  const saleProceeds = record('alternate-marketplace-net-proceeds',32.86,{variant})
  const r = report('Nykthos')
  const seed = {name:variant+' (Near Mint)',sellingPrice:36,sources:[{field:'sellingPrice',url}]}
  const groups = compact({completed:[older,recent,french],landed:[ceiling],profit:[saleProceeds]},r,seed)
  assert.deepEqual(groups.get('completed'),{main:recent,visible:[],other:[older,french],conflict:false})
  assert.equal(groups.get('landed').main,undefined)
  assert.equal(groups.get('profit').main,undefined)
  assert.deepEqual(groups.get('landedCeiling'),{main:ceiling,visible:[],other:[saleProceeds],conflict:false})
})

test('chooses the selected edition and condition before other books by the same title', () => {
  const selected = 'Fourth Wing · ISBN 9780349437019 · Paperback'
  const exact = record('marketplace-completed-sale',5,{variant:selected,condition:'excellent'})
  const damaged = record('marketplace-completed-sale',3,{variant:selected,condition:'poor'})
  const alternateEdition = record('marketplace-completed-sale',12,{variant:'Fourth Wing · ISBN 9781649376169 · Hardcover',condition:'like new'})
  const seed = {name:selected+' (excellent)',sellingPrice:5,sources:[{url,field:'sellingPrice'}]}
  const chosen = compact({completed:[damaged,alternateEdition,exact]},report('Fourth Wing'),seed).get('completed')
  assert.equal(chosen.main,exact)
  assert.deepEqual(chosen.other,[damaged,alternateEdition])
})

test('uses one matched import quote and preserves domestic alternatives as separate seller data', () => {
  const variant = 'Acme MR20 tool with guarded case'
  const bind = {variant,matchedSubject:'Acme MR20',quantity:1}
  const goods = record('merchant-retail-ask',36,{...bind,shipsFromCountry:'CN'})
  const freight = record('exact-international-freight',4,bind)
  const otherFreight = record('exact-international-freight',2,{variant:'Acme MX30'})
  const landed = record('merchant-delivered-landed-cost',40,{...bind,calculationInputs:[goods.row,freight.row]})
  const partial = record('merchant-price-and-international-delivery',38,bind)
  const deliveredDomestic = record('alternate-domestic-delivered-price',31,{variant:'Acme MR20 with six bits',shipsFromCountry:'US'})
  const alternativePrice = record('merchant-comparable-ask',12,{variant:'Acme MX30'})
  const seed = {name:variant,landedTotal:40,sources:[{field:'landedTotal',url}]}
  const result = compact({chinaPrice:[goods],retailDelivered:[deliveredDomestic],price:[alternativePrice],
    landed:[partial,landed],freight:[otherFreight,freight]},report('Acme MR20'),seed)
  assert.equal(result.get('supplierPrice').main,goods)
  assert.equal(result.get('landed').main,landed)
  assert.equal(result.get('freight').main,freight)
  assert.equal(result.get('retailDelivered').main,undefined)
  assert.deepEqual(result.get('retailDelivered').visible.map(figure=>figure.row),[deliveredDomestic.row])
  assert.equal(result.get('price').main,undefined)
  assert.equal(result.get('costSubtotal').main,undefined)
  assert.deepEqual(result.get('costSubtotal').other,[partial])
})

test('does not present a winner from a broad brand or from contradictory quotes for the same scope', () => {
  const quote = record('merchant-retail-ask',42,{mpn:'MR20',quantity:1})
  const contradiction = record('merchant-retail-ask',37,{mpn:'MR20',quantity:1})
  const caution = compact({price:[quote]},report('Acme')).get('price')
  assert.equal(caution.main,undefined)
  const conflict = compact({price:[quote,contradiction]},report('Acme MR20')).get('price')
  assert.equal(conflict.main,undefined)
  assert.equal(conflict.conflict,true)
  const expired = record('merchant-retail-ask',21,{mpn:'MR20',quantity:1,expiresAt:'2026-12-09T05:00:00Z'})
  const current = compact({price:[quote,expired]},report('Acme MR20')).get('price')
  assert.equal(current.main,quote)
  assert.equal(current.conflict,false)
})

test('displays sourced listing prices, comparable transactions, carrier, tax and fee references without making them calculation inputs', () => {
  const catalogue = {...record('shop-catalog-price-reference',24,{recordUrl:'https://seller.example/product/24',useForCost:false}),status:'Catalog reference'}
  const comparison = {...record('marketplace-comparable-sale',40,{variant:'Acme MR20 with other bits'}),status:'Different kit'}
  const freight = {...record('',27,{shippingRole:'carrier-shipping-benchmark',label:'Carrier published parcel reference',
    recordLocator:'Parcel rate table',route:'CN_US',variant:''}),status:'Published benchmark'}
  const tax = {...record('us-base-duty-reference',5,{value:'5%',variant:''}),status:'Official reference'}
  const fee = {...record('marketplace-fee-schedule',10,{value:'10% of item price and buyer-paid shipping',variant:''}),status:'Published schedule'}
  const domestic = record('alternate-domestic-delivered-price',31,{variant:'Acme MR20 with six bits',postalCode:'97201',country:'US',quantity:2})
  const shipping = record('alternate-seller-shipping-rate',2,{variant:'Acme MR20 with six bits',postalCode:'97201',country:'US',quantity:2})
  const result = compact({price:[catalogue],completed:[comparison],freight:[freight],tax:[tax],sellingFees:[fee],
    retailDelivered:[domestic],delivery:[shipping]},report('Acme MR20'))
  for (const [metric,figure,status] of [['price',catalogue,'Catalogue asking price'],['completed',comparison,'Comparable completed sale'],
    ['freight',freight,'Published freight benchmark'],['tax',tax,'Official base duty rate'],['sellingFees',fee,'Published fee schedule'],
    ['retailDelivered',domestic,'Alternate domestic total'],['delivery',shipping,'Alternate seller shipping']]) {
    const selected = result.get(metric)
    assert.equal(selected.main,undefined)
    assert.equal(selected.visible.length,1)
    assert.equal(selected.visible[0].status,status)
    assert.equal(selected.visible[0].value,figure.value)
    assert.equal(selected.visible[0].row,figure.row)
    assert.deepEqual(selected.other,[])
  }
  assert.match(result.get('price').visible[0].referenceNote,/Dispatch warehouse unconfirmed/)
  assert.match(result.get('delivery').visible[0].referenceNote,/97201.+2 units/)
  assert.deepEqual(result.get('landed').visible,[])
  assert.deepEqual(result.get('profit').visible,[])
})

test('keeps mismatched, unpublished, expired and conflicting listing values out of the visible supplier references', () => {
  const first = record('shop-catalog-price-reference',42,{mpn:'MR20',shipsFromCountry:'CN'})
  const conflict = record('shop-catalog-price-reference',37,{mpn:'MR20',shipsFromCountry:'CN'})
  const wrong = record('merchant-retail-ask',6,{variant:'Acme MX30'})
  const expired = record('merchant-retail-ask',7,{expiresAt:'2026-12-08T05:00:00Z'})
  const noLocator = record('merchant-retail-ask',8,{recordLocator:''})
  const unconfirmed = {...record('merchant-retail-ask',9),status:'Unconfirmed record'}
  const unsafe = record('merchant-retail-ask',10,{recordUrl:'javascript:alert(1)'})
  const chosen = compact({price:[first,conflict,wrong,expired,noLocator,unconfirmed,unsafe]},report('Acme MR20')).get('supplierPrice')
  assert.equal(chosen.main,undefined)
  assert.equal(chosen.conflict,true)
  assert.deepEqual(chosen.visible,[])
  assert.deepEqual(chosen.other,[first,conflict])
})

test('keeps domestic destination retailers separate from the China supplier pack', () => {
  const name = 'make up wipes'
  const grove = record('merchant-retail-ask',12.99,{variant:name,seller:'US retailer',country:'US',shipsFromCountry:'US'})
  const china = record('china-wholesale-listing',0.75,{variant:'25-count makeup remover wipes',matchedSubject:name,
    country:'CN',currency:'CNY',value:'CNY 0.75',packQuantity:25,minOrderQuantity:1,recordUrl:'https://china.example/item'})
  const hongKong = record('merchant-retail-ask',3,{variant:name,shipsFromCountry:'HK',recordUrl:'https://retail.example/item'})
  const result = compact({price:[grove,hongKong],chinaPrice:[china]},report(name))
  assert.equal(result.get('supplierPrice').main,undefined)
  assert.deepEqual(result.get('supplierPrice').visible.map(row=>row.row),[china.row])
  assert.equal(result.get('supplierPrice').visible[0].status,'China domestic wholesale')
  assert.ok([result.get('price').main,...result.get('price').visible,...result.get('price').other].some(row=>row?.row===grove.row))
  assert.equal(result.get('landed').main,undefined)
})

test('prioritizes quoted purchase sales tax that is bound to the exact international order', () => {
  const purchase = record('merchant-purchase-local-tax',0,{postalCode:'97201',quantity:1,quoteContext:'International order'})
  const domestic = record('merchant-purchase-local-tax',0,{postalCode:'97201',quantity:1,quoteContext:'Destination retail order'})
  const differentZip = record('merchant-purchase-local-tax',3,{postalCode:'10001',quantity:1,quoteContext:'International order'})
  const landed = record('merchant-delivered-landed-cost',30,{postalCode:'97201',quantity:1,calculationInputs:[purchase.row]})
  const result = compact({purchaseTax:[domestic,differentZip,purchase],landed:[landed]},report('Acme MR20'))
  assert.equal(result.get('purchaseTax').main,purchase)
  assert.deepEqual(result.get('purchaseTax').other,[domestic,differentZip])
  const fallback = compact({purchaseTax:[domestic]},report('Acme MR20')).get('purchaseTax')
  assert.equal(fallback.main,undefined)
  assert.equal(fallback.visible[0].status,'Purchase tax reference')
  assert.match(fallback.visible[0].referenceNote,/97201/)
})

test('shows each asking-price record once and keeps alternative listings and applicable price ceilings visible', () => {
  const same = record('merchant-retail-ask',25,{shipsFromCountry:'CN',recordUrl:'https://import.example/exact'})
  const alternate = {...record('merchant-comparable-ask',35,{variant:'Acme MR20 with six tips',alternativeBundle:true}),status:'Category example'}
  const other = {...record('merchant-retail-ask',38,{recordUrl:'https://seller.example/model'}),status:'Observed listing price'}
  const ceiling = record('benchmark-landed-cost-ceiling',19,{variant:'Acme MR20 larger pack',marketBasis:'active offer'})
  const floor = record('benchmark-resale-floor-after-fees',43,{variant:'Acme MR20 larger pack',marketBasis:'active offer'})
  const chosen = compact({chinaPrice:[same],price:[{...same},alternate,other],landed:[ceiling],profit:[floor]},report('Acme MR20'))
  assert.equal(chosen.get('supplierPrice').main,same)
  assert.deepEqual(chosen.get('price').visible.map(figure=>figure.value),[other.value,alternate.value])
  assert.deepEqual(chosen.get('price').other,[])
  assert.equal(chosen.get('landedCeiling').visible[0].status,'Landed-cost ceiling reference')
  assert.equal(chosen.get('breakEvenPrice').visible[0].status,'Published-fee break-even reference')
  assert.equal(chosen.get('profit').main,undefined)
  assert.equal(chosen.get('landed').main,undefined)
})

test('matches dated documented counts by exact transaction evidence and preserves separate comparable snapshots', () => {
  const sale = record('marketplace-completed-sale',30,{transactionId:'known-01',marketplace:'ebay-us',country:'US',
    recordLocator:'Sale dated Dec 8',condition:'new',packQuantity:1})
  const earlierKit = {...record('marketplace-comparable-sale',40,{variant:'Acme MR20 with six bits',recordLocator:'Other-kit sale',
    transactionId:'other-01',marketplace:'ebay-us',country:'US',observationDate:'2026-10-02'}),status:'Different kit'}
  const count = {...record('documented-completed-sales',1,{variant:'Acme MR20 standard box',recordLocator:'Count worksheet',
    value:'1 documented sale',country:'US',marketplace:'ebay-us',periodStart:'2026-12-08',periodEnd:'2026-12-08',
    calculationInputs:[sale.row]}),status:'Calculated'}
  const comparable = {...record('documented-comparable-sales',1,{variant:'Acme MR20 with six bits',country:'US',
    periodStart:'2026-10-02',periodEnd:'2026-10-02',value:'1 comparable sale'}),status:'Calculated'}
  const badge = {...record('marketplace-comparable-listing-sold',8,{variant:'Acme MR20 with six bits',country:'US',
    observationDate:undefined,value:'8 sold · cumulative eBay listing badge',comparisonOnly:true,status:'sourced',
    checkedAtBasis:'Public snapshot viewed, snapshot date unpublished',quality:{status:'date-unknown'}}),status:'Listing snapshot'}
  const wrongMarket = record('marketplace-completed-sale',31,{country:'CN',recordLocator:'China sale',observationDate:'2026-12-09'})
  const noSaleDate = record('marketplace-completed-sale',99,{country:'US',observationDate:undefined})
  const result = compact({completed:[wrongMarket,noSaleDate,sale,earlierKit],sales:[count,comparable,badge]},report('Acme MR20'))
  assert.equal(result.get('completed').main,sale)
  assert.deepEqual(result.get('completed').visible.map(figure=>figure.row),[earlierKit.row])
  assert.equal(result.get('sales').main,count)
  assert.deepEqual(result.get('sales').visible.map(figure=>figure.status),['Listing snapshot · different kit','Comparable sale sample'])
  assert.match(result.get('sales').visible[0].referenceNote,/does not state a dated sales period/)
  assert.equal(result.get('sales').visible[0].row.observationDate,undefined)
  const withoutExact = compact({completed:[earlierKit],sales:[comparable,badge]},report('Acme MR20'))
  assert.equal(withoutExact.get('completed').main,undefined)
  assert.equal(withoutExact.get('sales').main,undefined)
  assert.equal(withoutExact.get('completed').visible[0].status,'Comparable completed sale')
})

test('keeps actual transaction fees ahead of modeled schedule values and exposes bounded modeled net separately', () => {
  const sale = record('marketplace-completed-sale',32,{transactionId:'known-01',marketplace:'ebay-us',country:'US',
    recordLocator:'Sale dated Dec 8',condition:'new',packQuantity:1})
  const fee = record('marketplace-completed-sale-fee',4,{variant:undefined,transactionId:'known-01',marketplace:'ebay-us',
    recordUrl:'https://market.example/seller-order'})
  const unrelatedFee = record('marketplace-completed-sale-fee',1,{transactionId:'other-02',marketplace:'ebay-us',
    recordUrl:'https://market.example/another-unit'})
  const benchmarkFee = {...record('benchmark-marketplace-fee',4.5,{variant:undefined,transactionId:'known-01',marketplace:'ebay-us',
    recordUrl:'https://market.example/fee-schedule',marketBasis:'completed sale'}),status:'Conditional calculation'}
  const cost = record('merchant-delivered-landed-cost',22,{recordUrl:'https://seller.example/offer',recordLocator:'Portland checkout',quantity:1})
  const netScope = {acquisitionRecordUrl:cost.row.recordUrl,acquisitionRecordLocator:cost.row.recordLocator,
    calculationInputs:[cost.row,sale.row],marketBasis:'completed sale',transactionId:'known-01',marketplace:'ebay-us',quantity:1}
  const modeledNet = {...record('benchmark-one-unit-net',2,netScope),status:'Conditional calculation'}
  const parity = {...record('benchmark-price-parity-net',1,{...netScope,marketBasis:'matching U.S. asking price'}),status:'Conditional calculation'}
  const unboundNet = record('benchmark-one-unit-net',11,{...netScope,acquisitionRecordLocator:'Different checkout'})
  const result = compact({completed:[sale],sellingFees:[unrelatedFee,fee,benchmarkFee],landed:[cost],
    profit:[modeledNet,parity,unboundNet]},report('Acme MR20'))
  assert.equal(result.get('sellingFees').main,fee)
  assert.ok(![...result.get('sellingFees').visible,...result.get('sellingFees').other].some(figure=>figure.row===benchmarkFee.row))
  assert.equal(result.get('profit').main,undefined)
  assert.deepEqual(result.get('profit').visible.map(figure=>figure.status),['Modeled net profit','Modeled price-parity net'])
  const withoutActual = compact({completed:[sale],sellingFees:[benchmarkFee]},report('Acme MR20')).get('sellingFees')
  assert.equal(withoutActual.main,undefined)
  assert.equal(withoutActual.visible[0].status,'Modeled selling fee')
  const net = record('completed-resale-projected-net',3,netScope)
  assert.equal(compact({completed:[sale],landed:[cost],profit:[net]},report('Acme MR20')).get('profit').main,net)
})
