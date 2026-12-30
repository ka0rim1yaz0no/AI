import assert from 'node:assert/strict'
import test from 'node:test'
import {aliPriceHighlights,sameVariantOffers,routeAgreement,selectedAliPrice,trackedCharges,trackedCoupon,listingComparison} from '../src/aliPriceHighlights.js'
import {nextPriceCheck} from '../src/priceRefresh.js'
import {wholesaleComparison} from '../src/wholesaleComparison.js'
import {dutyDetails,offerCsv} from '../src/aliOfferExport.js'
import {mainlandBoard} from '../src/priceBoard.js'
import {checkoutTargets} from '../src/checkoutTargets.js'
import {choicesFor} from '../src/buyingPlan.js'
import {rememberCheckout,forgetCheckout} from '../src/checkoutMemory.js'

const now=Date.parse('2026-12-10T12:00:00Z')
const stamp=minutes=>new Date(now+minutes*60000).toISOString()
const ad=(n,price,changes={})=>({title:'Travel backpack',seller:'Shop '+n,price,
  url:'https://www.aliexpress.us/item/325680123456789'+n+'.html',checkedAt:stamp(-1),
  sourceMethod:'OneFindMe',currency:'USD',comparisonOnly:true,...changes})
const live=(n,price,changes={})=>({...ad(n,price),sourceMethod:'Omkar',store:'Store '+n,
  sku:'120000011112222'+n,sellerCountry:'CN',shipsFrom:'China',variant:'Navy 35L',
  expiresAt:stamp(38),newShopper:false,priceBasis:'standard-sale',comparisonOnly:false,...changes})
const scope={postalCode:'97201',quantity:1,offers:[]}

test('duty-paid comparison only ranks confirmed same-option totals for the selected ZIP',()=>{
  const first={...live(1,9),seller:'A',variant:'XY-22A-B / US plug',postalCode:'97201',tier:2,value:9}
  const delivered={...first,seller:'B',variant:'XY-22A-B / US-plug',tier:0,value:15,
    delivery:{kind:'delivered',postalCode:'97201',dutyIncluded:true,total:15,shippingEstimate:6,salesTax:0}}
  const cheaper={...delivered,seller:'C',value:13,delivery:{...delivered.delivery,shippingEstimate:4,total:13}}
  const mixed=[first,delivered,cheaper,{...cheaper,seller:'D',variant:'XY-22A-B'},
    {...cheaper,seller:'E',postalCode:'97202'},{...cheaper,seller:'F',newShopper:true},
    {...delivered,seller:'c'},{...cheaper,seller:'G',quantity:2}]
  const {stores,winner}=sameVariantOffers(mixed,first)
  assert.deepEqual(stores.map(r=>r.seller),['C','B','A'])
  assert.equal(winner.value,13)
  for(const change of [{tier:1},{taxConflict:true},{shippingConflict:true},{priceConflict:true},
      {delivery:{...delivered.delivery,dutyIncluded:false}},
      {delivery:{...delivered.delivery,url:live(6,3).url}},
      {delivery:{...delivered.delivery,shippingPostalCode:'97202'}},
      {delivery:{...delivered.delivery,taxIncluded:true,salesTax:1}},
      {delivery:{...delivered.delivery,kind:'estimate'}},{delivery:{...delivered.delivery,postalCode:'97202'}}]){
    assert.equal(sameVariantOffers([first,{...delivered,...change}],first).winner,undefined)
  }
})
const highlights=s=>aliPriceHighlights({chinaSourcing:scope,...s},now)

function zipOffer(n,{seller='Store '+n,paid=false,variant='Navy 35L'}={}){
  const proof={recordUrl:'https://example.org/order/'+n,recordLocator:'Order charges',checkedAt:stamp(-2)}
  return {...live(n,10),seller,store:seller,variant,priceBasis:'regular',role:'store',
    storeLocation:{...proof,seller,country:'CN'},dispatchEvidence:proof,shipsFromCountry:'CN',
    shippingEstimate:n,shippingPostalCode:scope.postalCode,shippingLocator:'Delivery',quantity:1,
    duty:paid?0:1,dutyIncluded:paid,salesTax:0,dutyEvidence:proof,taxEvidence:proof,total:10+n+(paid?0:1)}
}

test('the five-store menu keeps the cheapest duty-paid offer even beyond five lower ZIP totals',()=>{
  const separate=[1,2,3,4,5].map(n=>zipOffer(n))
  const paid=zipOffer(7,{paid:true})
  const offers=[...separate,paid,zipOffer(8,{paid:true})]
  for(const input of [offers,[...offers].reverse()]){
    const view=highlights({chinaSourcing:{...scope,offers:input}})
    const rows=view.pickerOptions
    const {stores,winner,lowestConfirmed}=sameVariantOffers(rows,rows[0])
    assert.equal(stores.length,5)
    assert.equal(view.deliveryOptions.length,7)
    assert.deepEqual(stores.map(r=>r.value),[12,13,14,15,17])
    assert.equal(lowestConfirmed.value,12)
    assert.equal(winner.url,paid.url+'?sku_id='+paid.sku)
    assert.equal(view.sellerGroups[0].dutyPaid,winner)
  }
})

test('a second duty-paid SKU at the same shop remains linked without counting a duplicate seller',()=>{
  const paid=zipOffer(7,{seller:'Store 1',paid:true})
  const view=highlights({chinaSourcing:{...scope,offers:[paid,zipOffer(1),zipOffer(2)]}})
  const group=view.sellerGroups[0]
  assert.equal(group.rows.length,2)
  assert.equal(group.dutyPaid.url,paid.url+'?sku_id='+paid.sku)
  const {winner,lowestConfirmed,confirmedCount}=sameVariantOffers(view.deliveryOptions,view.deliveryOptions[0])
  assert.equal(winner.sku,paid.sku)
  assert.equal(lowestConfirmed.value,12)
  assert.equal(confirmedCount,2)
})

test('a smaller verified variant group can lead without assigning duty to a different option',()=>{
  const paid=zipOffer(1,{paid:true,variant:'Red 35L'})
  const view=highlights({chinaSourcing:{...scope,offers:[paid]},liveOptions:[live(2,2),live(3,3)]})
  const [red,navy]=view.sellerGroups
  assert.equal(red.variant,'Red 35L')
  assert.equal(red.dutyPaid.value,11)
  assert.equal(navy.rows.length,2)
  assert.equal(navy.dutyPaid,undefined)
  assert.equal(sameVariantOffers(view.deliveryOptions,navy.rows[0]).winner,undefined)
  for(const diff of [{shippingPostalCode:'10001'},{expiresAt:stamp(-1)},{total:9},{newShopper:true}]){
    const revised=highlights({chinaSourcing:{...scope,offers:[{...paid,...diff}]},liveOptions:[live(2,2),live(3,3)]})
    assert.equal(revised.sellerGroups[0].variant,'Navy 35L')
    assert.equal(revised.sellerGroups[0].dutyPaid,undefined)
  }
})

test('the cheapest reconciled ZIP total can include a separate duty line, while estimates never win',()=>{
  const data={chinaSourcing:scope,liveOptions:[1,2,3].map(n=>live(n,10,
    {shippingCountry:'US',countryShipping:8,shippingMethod:'Standard'}))}
  const targets=checkoutTargets(data,null,now)
  const order={ok:true,method:'tab',quantity:1,postalCode:'97201',item:10,tax:0}
  try{
    rememberCheckout(targets[0],{...order,shipping:1,importIncluded:false,duty:1,total:12},now)
    rememberCheckout(targets[1],{...order,shipping:5,importIncluded:true,duty:null,total:15},now)
    const rows=highlights(data).pickerOptions
    const {winner,lowestConfirmed,confirmedCount,stores}=sameVariantOffers(rows,rows[2])
    assert.equal(confirmedCount,2)
    assert.equal(lowestConfirmed.value,12)
    assert.equal(stores[0],lowestConfirmed)
    assert.equal(winner.value,15)
    const csv=offerCsv(rows,'97201',now).split('\r\n')
    assert.ok(csv[1].includes('"ZIP","1.00","0.00","Extra","12.00"'))
    assert.ok(csv[1].includes('"'+lowestConfirmed.url+'","1.00","",""'))
    assert.ok(csv[2].includes('"ZIP","5.00","0.00","Included","15.00"'))
    const d=lowestConfirmed.delivery
    for(const diff of [{salesTax:null},{duty:null},{duty:2},{dutyIncluded:true},{sku:'1200000555566666'}]){
      const changed={...lowestConfirmed,delivery:{...d,...diff}}
      assert.equal(sameVariantOffers([changed],changed).confirmedCount,0)
    }
  }finally{targets.forEach(forgetCheckout)}
})

function reviewed(n,price,extra={}){
  const stateTaxRule={amount:0,postalCode:'97201',sourceName:'Oregon Department of Revenue',checkedAt:stamp(-6),
    recordUrl:'https://www.oregon.gov/dor/programs/businesses/Pages/sales-tax.aspx'}
  const row=live(n,price,{shippingCountry:'US',countryShipping:0,shippingMethod:'Standard',stateTaxRule,...extra})
  const hts='4202.92.31.20'
  const duty=row.dutyIncluded?0:2
  row.dutyReview={checkedAt:stamp(-1),expiresAt:stamp(15),postalCode:'97201',sku:row.sku,price,
    status:row.dutyIncluded?'included':row.dutyExcluded?'separate':'unknown',
    seller:row.store,url:row.url,variant:row.variant,sourceUrl:row.url+'?sku_id='+row.sku,
    shipping:0,service:row.shippingMethod,tax:0,taxSource:stateTaxRule.recordUrl,priceBasis:row.priceBasis,
    duty,withDuty:price+duty,publicCheck:'No seller description',hts,lineUrl:'https://hts.usitc.gov/search?query='+hts}
  return row
}

test('service membership stays attached to its route and cannot become a paid checkout',()=>{
  for(const listed of [true,false]){
    const row=reviewed(2,10,{shippingCode:'EXAMPLE_STANDARD'})
    const policy={code:row.shippingCode,listed,checkedAt:stamp(-30),recordUrl:routeAgreement}
    const view=diff=>{
      row.dutyReview.routePolicy={...policy,...diff}
      return highlights({liveOptions:[row]}).deliveryOptions[0]
    }
    const matching=view({})
    assert.deepEqual(matching.dutyReview.routePolicy,policy)
    const details=dutyDetails(matching,scope.postalCode,now)
    assert.equal(details.coverage,'Unknown')
    assert.ok(!details.confirmed)
    for(const change of [{code:'ANOTHER_SERVICE'},{listed:'yes'},{checkedAt:stamp(-181)},
      {recordUrl:'https://other.example/terms'}]){
      assert.equal(view(change).dutyReview.routePolicy,undefined)
    }
  }
})

test('an equal item price keeps the most complete valid seller breakdown after refresh',()=>{
  const rich=reviewed(2,10,{checkedAt:stamp(-3)})
  const partial=live(1,10,{checkedAt:stamp(-1),shippingCountry:'US',countryShipping:0,shippingMethod:'Standard'})
  for(const liveOptions of [[rich,partial],[partial,rich]]){
    const view=highlights({liveOptions})
    assert.equal(view.storeOptions[0].sku,rich.sku)
    assert.equal(view.deliveryOptions.find(r=>r.sku===partial.sku).dutyReview,undefined)
  }
  const expired={...rich,dutyReview:{...rich.dutyReview,expiresAt:stamp(-2)}}
  assert.equal(highlights({liveOptions:[expired,partial]}).storeOptions[0].sku,partial.sku)
  assert.equal(highlights({liveOptions:[rich,{...partial,price:9}]}).storeOptions[0].sku,partial.sku)
})

test('duty scenarios stay with each seller including new buyers and are never paid ZIP totals',()=>{
  const offers=[reviewed(1,11),reviewed(2,12,{dutyIncluded:true,dutyBasis:'Seller states included'}),
    reviewed(3,13,{sellerCountry:'HK',dutyExcluded:true,dutyBasis:'Buyer pays'})]
  const welcome=reviewed(4,8,{comparisonOnly:true,newShopper:true,priceBasis:'new-shopper'})
  const view=highlights({liveOptions:offers,variantChecks:[welcome]})
  const group=view.sellerGroups[0]
  assert.equal(group.rows.length,3)
  assert.equal(group.conditional.length,1)
  const details=r=>dutyDetails(r,scope.postalCode,now)
  const [unknown,covered,extra,promo]=[...group.rows.sort((a,b)=>a.price-b.price),...group.conditional].map(details)
  assert.equal(unknown.estimatedDuty,2)
  assert.equal(unknown.estimatedTotal,13)
  assert.equal(unknown.coverage,'Unknown')
  assert.equal(covered.coverage,'Included')
  assert.equal(covered.estimatedDuty,null)
  assert.equal(covered.estimatedTotal,12)
  assert.equal(extra.coverage,'Extra')
  assert.equal(extra.estimatedTotal,15)
  assert.equal(promo.estimatedTotal,10)
  assert.equal(promo.confirmed,false)
  assert.equal(group.conditional[0].delivery,undefined)
  assert.equal(sameVariantOffers(view.pickerOptions,group.rows[0]).confirmedCount,0)
  const csv=offerCsv(view.pickerOptions,'97201',now)
  assert.ok(csv.includes('"2.00","10.00","If duty is extra"'))
  assert.ok(csv.includes(welcome.dutyReview.lineUrl))
  assert.ok(csv.includes(welcome.dutyReview.taxSource))
  assert.ok(!offerCsv(view.pickerOptions,'10001',now).includes('If duty is extra'))
})

test('a state rule can supply sales tax without a tariff estimate or a checkout',()=>{
  const raw=reviewed(1,11)
  const run=(extra={},q={})=>highlights({liveOptions:[{...raw,...extra,
    dutyReview:{...raw.dutyReview,duty:null,withDuty:null,...q}}]})?.pickerOptions?.[0]?.dutyReview
  const partial=run()
  assert.equal(partial.tax,0)
  assert.equal(partial.taxSource,raw.stateTaxRule.recordUrl)
  assert.equal(partial.withDuty,undefined)
  assert.equal(partial.lineUrl,undefined)
  for(const stateTaxRule of [undefined,{...raw.stateTaxRule,postalCode:'10001'},
    {...raw.stateTaxRule,checkedAt:stamp(-1440)},{...raw.stateTaxRule,recordUrl:'https://example.org/'}]){
    assert.equal(run({stateTaxRule})?.tax,undefined)
  }
  for(const diff of [{originCountry:'MX'},{countryOfOrigin:'CA'},{taxConflict:true},
    {shippingPostalCode:'10001'},{salesTax:1},{taxIncluded:true}]){
    assert.equal(run(diff)?.tax,undefined)
  }
  for(const q of [{tax:1},{taxSource:'https://example.org/'},{status:'conflict'},{postalCode:'10001'}]){
    assert.equal(run({},q)?.tax,undefined)
  }
})

test('missing, expired, conflicting and mismatched seller reviews cannot create a payable duty',()=>{
  const raw=reviewed(1,11)
  const run=(q,extra={})=>highlights({liveOptions:[{...raw,...extra,dutyReview:{...raw.dutyReview,...q}}]}).pickerOptions[0]
  const unknown=run({duty:null,withDuty:null})
  assert.equal(unknown.dutyReview.publicCheck,'No seller description')
  assert.equal(dutyDetails(unknown,'97201',now).estimatedTotal,undefined)
  const conflict=dutyDetails(run({status:'conflict'}),'97201',now)
  assert.equal(conflict.coverage,'Conflict')
  assert.equal(conflict.estimatedTotal,null)
  for(const diff of [{checkedAt:stamp(-61)},{expiresAt:stamp(-1)},{price:10},{priceBasis:'new-shopper'},
    {sku:live(2,11).sku},{url:live(2,11).url},{sourceUrl:live(2,11).url},{seller:'Another'},{status:'included'},
    {postalCode:'97202'},{tax:1},{taxSource:'https://example.com/'},{variant:'Green 25L'},{shipping:1},
    {service:'Express'},{duty:-1},{withDuty:12},{lineUrl:'https://hts.usitc.gov.example.com/'}]){
    assert.equal(run(diff).dutyReview,undefined,JSON.stringify(diff))
  }
  const promo=reviewed(2,8,{comparisonOnly:true,newShopper:true,priceBasis:'new-shopper'})
  promo.dutyReview.priceBasis='regular'
  assert.equal(highlights({variantChecks:[promo]}).pickerOptions[0].dutyReview,undefined)
})

test('CSV separates disabled prices from checkout and guards untrusted seller names',()=>{
  const d={postalCode:'97201',kind:'checkout',total:33,salesTax:0,dutyIncluded:true}
  const offer={...live(3,32),seller:' =HYPERLINK("test")',delivery:d,tier:0,value:33,shipping:1}
  const lines=offerCsv([offer,{...offer,availabilityReason:'out-of-stock'}, {...offer,newShopper:true}],'97201').split('\r\n')
  assert.ok(lines[1].startsWith('"\u0027=HYPERLINK(""test"")"'))
  assert.ok(lines[1].includes('"ZIP","1.00","0.00","Included","33.00"'))
  assert.ok(lines[2].includes('"Out of stock","32.00","","","","",""'))
  assert.ok(!lines[3].includes('33.00'))
  assert.ok(!offerCsv([offer],'10001').includes('33.00'))
})

test('same plug and model group has five real sellers, excludes ads and separates unavailable SKUs',()=>{
  const common={title:'Tool XY-34 series',variant:'XY-34A-B / US plug',countryShipping:0,shippingCountry:'US'}
  const rated={...common,variant:'XY-34A-B / 100V-240V US Plug'}
  const restricted={...common,available:false,comparisonOnly:true,availabilityReason:'no-us-shipping'}
  const data={variantQuery:'Tool XY-34A-B',chinaSourcing:scope,
    liveOptions:[live(0,11,common),live(1,12,common),live(2,13,rated),live(3,14,rated),
      live(6,6,{...common,variant:'XY-34A-B'}),live(7,1,{...common,variant:'XY-34A-B / EU plug'})],
    marketListings:[ad(9,1)],
    variantChecks:[live(4,9,{...common,newShopper:true,priceBasis:'new-shopper',comparisonOnly:true})],
    unavailableOptions:[live(5,2,restricted),live(8,3,{...restricted,expiresAt:stamp(-1)})]}
  const view=highlights(data)
  const group=view.sellerGroups[0]
  assert.deepEqual(group.rows.map(r=>r.price),[11,12,13,14])
  assert.deepEqual(group.conditional.map(r=>r.price),[9])
  assert.deepEqual(group.unavailable.map(r=>r.price),[2])
  assert.equal(new Set(view.pickerOptions.map(r=>r.seller)).size,5)
  assert.ok(view.pickerOptions.every(r=>r.url.endsWith('?sku_id='+r.sku)))
  assert.equal(sameVariantOffers(view.pickerOptions,group.rows[0]).stores.length,4)
  assert.equal(sameVariantOffers(view.pickerOptions,group.rows[0]).winner,undefined)
  assert.equal(view.sellerGroups[1].variant,'XY-34A-B')
  const only={chinaSourcing:scope,variantQuery:data.variantQuery,unavailableOptions:data.unavailableOptions}
  assert.equal(highlights(only).unavailableOptions[0].availabilityReason,'no-us-shipping')
  assert.deepEqual(highlights(only).pickerOptions,[])
  assert.deepEqual(checkoutTargets(only,null,now),[])
  assert.deepEqual(choicesFor({supplier:only},now),[])
  assert.deepEqual(highlights({...data,variantQuery:'Tool XY-34A-B 100V-240V US plug'}).pickerOptions.map(r=>r.price),[13,14])
})

test('an empty delivery board keeps the lowest fresh ad and its own direct link',()=>{
  const result=highlights({marketListings:[ad(1,18),ad(2,11),ad(3,20)]})
  assert.equal(result.item,undefined)
  assert.equal(result.advertised.price,11)
  assert.equal(result.primary.url,ad(2,11).url)
  assert.equal(highlights({listings:[ad(1,15),ad(2,'5.11')]}).primary.price,5.11)
  assert.equal(highlights({manufacturerListings:[ad(1,12)]}).primary.price,12)
})

test('the item picker falls back to current distinct stores when there is no maker or checkout',()=>{
  const supplier={chinaSourcing:scope,marketListings:[ad(3,5),ad(4,1,{inStock:false}),
    ad(1,8),ad(6,2,{seller:'Shop 1'}),ad(8,0.5,{expiresAt:stamp(-1)})],
    deliverySearch:{checkedAt:stamp(-1),additionalAds:[ad(2,4),ad(7,1,{couponCode:'Code'})]}}
  const rows=highlights(supplier)
  assert.deepEqual(rows.matched,[])
  assert.deepEqual(rows.listingOptions.map(r=>[r.seller,r.price]),[['Shop 1',2],['Shop 2',4],['Shop 3',5]])
  assert.equal(rows.listingOptions[0].url,ad(6,2).url)
  assert.equal(rows.delivery,undefined)
  assert.deepEqual(choicesFor({supplier},now),[])
  assert.equal(aliPriceHighlights(supplier,now+16*60000).listingOptions,undefined)
})

test('a prior option can reopen an advertised listing but cannot price it as a selected SKU',()=>{
  const previousOption={sku:'1200000111122222',variant:'Navy 35L'}
  const other=ad(1,8),matched=ad(2,8,{previousOption})
  const source={marketListings:[other,matched]}
  const result=highlights(source)
  const [first]=result.pickerOptions
  assert.equal(first.url,matched.url)
  assert.equal(first.optionLink,matched.url+'?sku_id='+previousOption.sku)
  assert.equal(first.sku,undefined)
  assert.equal(first.variant,undefined)
  assert.equal(first.delivery,undefined)
  assert.deepEqual(result.deliveryOptions,[])
  assert.equal(highlights({...source,linkChecks:{[first.optionLink]:{linkStatus:'dead'}}}).pickerOptions[0].url,other.url)
  assert.equal(highlights({marketListings:[ad(1,7),matched]}).pickerOptions[0].price,7)
})

test('live store prices permit a margin scenario without a manufacturer or ZIP total',()=>{
  const deal=live(1,9,{store:'Factory Outlet',role:'manufacturer'})
  const welcome=live(4,1,{comparisonOnly:true,newShopper:true,priceBasis:'new-shopper'})
  const supplier={chinaSourcing:scope,variantQuery:'Navy 35L backpack',
    liveOptions:[live(2,17),deal,live(3,3,{variant:'Red 10L'}),welcome],
    marketListings:[ad(1,5),ad(4,1),ad(5,6)],variantChecks:[welcome]}
  const result=highlights(supplier)
  assert.deepEqual(result.matched.map(r=>r.price),[9,17])
  assert.equal(result.matched[0].role,'store')
  assert.deepEqual(result.listingOptions.map(r=>r.price),[6])
  const choices=choicesFor({supplier},now)
  assert.deepEqual(choices.map(r=>[r.kind,r.amount]),[['direct',9],['direct',17]])
  assert.equal(choices[0].row.url,deal.url+'?sku_id='+deal.sku)
  assert.equal(result.delivery,undefined)
  assert.deepEqual(choicesFor({supplier},now+3600000),[])
})

test('the lowest matching variant is separate from the lowest ad and is independent of feed order',()=>{
  const item=live(2,22)
  const data={liveOptions:[live(1,55),item,live(3,1,{newShopper:true}),live(4,3,{sellerCountry:'HK'})],
    marketListings:[ad(5,17),ad(6,19)]}
  const r=highlights(data)
  assert.deepEqual(r.storeOptions.map(row=>row.price),[3,22,55])
  assert.equal(r.storeOptions[0].mainland,false)
  assert.equal(r.storeOptions[0].comparisonOnly,true)
  assert.equal(r.primary.price,3)
  assert.equal(r.primary.url,r.storeOptions[0].url)
  assert.equal(r.item.url,item.url+'?sku_id='+item.sku)
  assert.equal(r.advertised.price,17)
  assert.equal(highlights({...data,marketListings:[ad(7,22)]}).advertised,undefined)
  assert.equal(highlights({...data,marketListings:[],liveOptions:[item]}).primary.price,22)
})

test('the linked item minimum is independent of shipping rank, seller limit and the selected store',()=>{
  const store=(n,price,shipping,changes={})=>live(n,price,{sellerCountry:'HK',
    shippingCountry:'US',shippingMethod:'Standard',countryShipping:shipping,...changes})
  const low=store(6,7,30)
  const list=[...[1,2,3,4,5].map(n=>store(n,15+n,0)),low]
  for(const input of [list,[...list].reverse()]){
    const r=highlights({liveOptions:input,marketListings:[ad(7,25)]})
    assert.deepEqual(r.pickerOptions.map(o=>o.price),[16,17,18,19,20])
    const {item,primary}=selectedAliPrice(r,r.pickerOptions[2].url)
    assert.equal(item.price,7)
    assert.equal(primary.url,low.url+'?sku_id='+low.sku)
    assert.equal(r.item,undefined)
    assert.equal(r.delivery,undefined)
  }
  const sameShop=highlights({liveOptions:[store(2,35,0,{store:low.store}),low]})
  assert.equal(sameShop.pickerOptions.length,1)
  assert.equal(sameShop.pickerOptions[0].price,35)
  assert.equal(selectedAliPrice(sameShop).primary.price,7)
})

test('the minimum follows a variant change and never inherits a cheaper option or a promo',()=>{
  const navy=live(2,25),red=live(3,10,{variant:'Red 35L'})
  const data=highlights({liveOptions:[navy,red,live(4,28),live(1,3,{newShopper:true})]})
  assert.equal(selectedAliPrice(data).primary.price,10)
  const expensive=data.storeOptions.find(o=>o.price===28)
  const chosen=selectedAliPrice(data,expensive.url)
  assert.equal(chosen.item.price,25)
  assert.equal(chosen.item.url,navy.url+'?sku_id='+navy.sku)
  const changed=highlights({liveOptions:[navy,{...red,expiresAt:stamp(-1)}]})
  assert.equal(selectedAliPrice(changed,selectedAliPrice(data).primary.url).primary.price,25)
})

test('a listing-only fallback keeps ambiguous historical SKU links separate from its advertised price',()=>{
  const previousOptions=[live(1,12),live(2,13)].map(({sku,variant})=>({sku,variant}))
  const listing=ad(1,9,{previousOptions})
  const data=highlights({marketListings:[listing]})
  const {primary,item}=selectedAliPrice(data)
  assert.equal(item,undefined)
  assert.equal(primary.url,listing.url)
  assert.equal(primary.sku,undefined)
  assert.deepEqual(primary.optionLinks.map(r=>r.url),previousOptions.map(r=>listing.url+'?sku_id='+r.sku))
  const other=highlights({marketListings:[listing],variantQuery:'Red 35L backpack'})
  assert.equal(other.listingOptions[0].optionLinks,undefined)
})

test('an independent China-dispatched store gets its SKU link but never sets a mainland purchase cost',()=>{
  const other=live(3,10,{sellerCountry:'HK'})
  const source={chinaSourcing:scope,variantQuery:'Navy 35L backpack',liveOptions:[other],marketListings:[ad(3,15)]}
  const result=highlights(source)
  assert.equal(result.storeOptions[0].url,other.url+'?sku_id='+other.sku)
  assert.equal(result.storeOptions[0].sellerCountry,'HK')
  assert.deepEqual(result.listingOptions,[])
  assert.equal(result.delivery,undefined)
  assert.equal(result.item,undefined)
  assert.deepEqual(choicesFor({supplier:source},now),[])
  for(const change of [{shipsFrom:'US'},{newShopper:true},{couponCode:'SAVE'},{variant:'Red 25L'},
    {expiresAt:stamp(-1)},{currency:'PHP'},{priceBasis:'new-shopper'},{shippingCountry:'FR'}]){
    assert.equal(highlights({...source,liveOptions:[{...other,...change}]}).storeOptions.length,0)
  }
  assert.equal(highlights({...source,liveOptions:[other,{...other,price:20}]}).storeOptions.length,0)
})

test('a verified delivered total cannot hide a cheaper item price at another China seller',()=>{
  const proof={recordUrl:'https://example.org/offer',recordLocator:'Seller and charges',checkedAt:stamp(-1)}
  const quote=(n,price,shipping)=>({...live(n,price),priceBasis:'regular',seller:'Store '+n,role:'store',
    storeLocation:{...proof,seller:'Store '+n,country:'CN'},dispatchEvidence:proof,shipsFromCountry:'CN',
    shippingEstimate:shipping,shippingPostalCode:'97201',shippingLocator:'Checkout',quantity:1,
    duty:0,salesTax:0,dutyEvidence:proof,taxEvidence:proof,total:price+shipping})
  const supplier={chinaSourcing:{...scope,offers:[quote(1,20,2),quote(2,17,10)]}}
  assert.equal(mainlandBoard(supplier,now).cheapest.price,20)
  assert.equal(highlights(supplier).item.price,17)
  assert.equal(highlights(supplier).delivery.total,22)
  assert.equal(highlights(supplier).delivery.kind,'delivered')
  assert.equal(highlights(supplier).delivery.seller,'Store 1')
  assert.deepEqual(highlights(supplier).deliveryOptions.map(r=>[r.price,r.value,r.tier]),[[20,22,0],[17,27,0]])
})

test('seller terms confirm a non-mainland comparison only for the same SKU, service, price and ZIP',()=>{
  const proof={recordUrl:'https://example.org/terms',recordLocator:'Selected offer',checkedAt:stamp(-4)}
  const row=live(3,17,{sellerCountry:'HK',originCountry:'CN',countryShipping:2,shippingCountry:'US',
    shippingMethod:'Standard',dutyIncluded:true,dutyBasis:'Seller declaration',shippingPostalCode:'97201'})
  const quote={url:row.url,sku:row.sku,variant:row.variant,seller:row.store,price:17,currency:'USD',
    publishedDelivery:true,shippingPostalCode:'97201',quantity:1,shippingEstimate:2,salesTax:0,
    shippingService:'Standard',shippingLocator:'Shipping',dutyIncluded:true,total:19,
    goodsEvidence:proof,dutyEvidence:proof,freightEvidence:proof,taxEvidence:proof,
    checkedAt:stamp(-4),expiresAt:stamp(9)}
  const run=(extra={})=>highlights({variantQuery:'Navy 35L backpack',
    liveOptions:[{...row,sellerDeclaration:{...quote,...extra}}]})
  assert.equal(run().delivery,undefined)
  assert.equal(run().deliveryOptions[0].delivery.kind,'delivered')
  assert.equal(run().deliveryOptions[0].value,19)
  const data={query:'Navy 35L backpack',supplier:{chinaSourcing:scope,variantQuery:'Navy 35L backpack',
    liveOptions:[{...row,sellerDeclaration:quote}]}}
  const verified=wholesaleComparison(data,run(),now)
  const domestic={...row,sellerCountry:'CN',sellerDeclaration:quote}
  const mainland=highlights({variantQuery:'Navy 35L backpack',liveOptions:[domestic]})
  assert.equal(mainland.deliveryOptions[0].delivery?.total,19)
  assert.equal(mainland.deliveryOptions[0].delivery?.kind,'delivered')
  assert.ok(!mainland.deliveryOptions[0].delivery.checkoutVerified)
  assert.equal(checkoutTargets({...data.supplier,liveOptions:[{...domestic,price:18}]},scope,now).length,0)
  assert.equal(verified.ali?.total,19)
  assert.equal(verified.ali.dispatchComparison,true)
  assert.equal(verified.ali.sellerCountry,'HK')
  assert.equal(verified.checkout.lowest.ali,null)
  assert.equal(wholesaleComparison({...data,supplier:{chinaSourcing:scope}},run(),now).ali,null)
  assert.equal(wholesaleComparison(data,run(),now+10*60000).ali,null)
  const bundled=run({taxIncluded:true,salesTax:undefined}).deliveryOptions[0]
  assert.equal(bundled.tier,0)
  assert.equal(bundled.value,19)
  assert.equal(bundled.delivery.taxIncluded,true)
  assert.equal(bundled.delivery.salesTax,undefined)
  for(const change of [{price:18,total:20},{shippingPostalCode:'97202'},{shippingService:'Air'},
    {taxIncluded:true},{taxIncluded:true,salesTax:undefined,taxEvidence:null},
    {taxIncluded:true,salesTax:undefined,shippingPostalCode:'97202'},
    {sku:'1200000111122345'},{seller:'Other shop'},{total:17},{expiresAt:stamp(-2)},
    {dutyEvidence:null},{dutyIncluded:false},{freightEvidence:{...proof,checkedAt:stamp(-70)}}]){
    assert.ok(!run(change).deliveryOptions?.some(r=>r.delivery))
  }
})

test('China-dispatched store totals reconcile per SKU, shipping method and tax jurisdiction',()=>{
  const tax={amount:0,postalCode:'97201',sourceName:'Oregon Department of Revenue',checkedAt:stamp(-6),
    recordUrl:'https://www.oregon.gov/dor/programs/businesses/Pages/sales-tax.aspx'}
  const row=live(4,16,{sellerCountry:'HK',shippingCountry:'US',countryShipping:0,shippingMethod:'Standard',stateTaxRule:tax})
  const alternate=live(2,1,{shippingCountry:'US',countryShipping:1})
  const q={...row,seller:row.store,option:row.variant,role:'comparison-store',comparisonOnly:true,
    scope:'country',shipping:0,tax:0,taxSource:tax.recordUrl,service:'Standard',dutyIncluded:false,
    duty:3.2,withDuty:19.2,originAssumed:true,lineUrl:'https://hts.usitc.gov/search'}
  const source={variantQuery:'Navy 35L backpack',chinaSourcing:scope,liveOptions:[row,alternate]}
  const run=(changes={},c={})=>aliPriceHighlights(source,now,{...scope,checkedAt:stamp(-4),comparisonOffers:[{...q,...changes}],...c})
  const r=run()
  assert.equal(r.delivery,undefined,'a comparison store cannot set the mainland purchase price')
  assert.deepEqual(r.deliveryOptions.map(o=>[o.tier,o.price,o.value]),[[2,16,16],[3,1,2]])
  assert.equal(r.deliveryOptions[0].delivery.kind,'subtotal')
  assert.equal(r.deliveryOptions[0].delivery.subtotal,16)
  assert.deepEqual(r.deliveryOptions[0].delivery.ifDutyExtra,{duty:3.2,total:19.2})
  assert.equal(r.deliveryOptions[0].delivery.total,undefined)
  assert.equal(r.deliveryOptions[0].delivery.duty,undefined)
  for(const diff of [{price:14},{sku:'123456789123'},{sellerCountry:'CN'},{role:'store'},{tax:null},
    {shipping:2},{withDuty:19.19},{service:'Different'},{taxSource:'https://example.com/'},{expiresAt:stamp(-2)},
    {dutyExcluded:true},{dutyConflict:true},{dutyStatus:'included'}]){
    assert.ok(!run(diff).deliveryOptions.some(o=>o.delivery),JSON.stringify(diff))
  }
  assert.ok(!run({}, {comparisonOffers:[q,q]}).deliveryOptions.some(o=>o.delivery))
  assert.ok(!run({}, {postalCode:'97202'}).deliveryOptions.some(o=>o.delivery))
  const covered=highlights({liveOptions:[{...row,dutyIncluded:true,dutyBasis:'Import charges included'}]})
  assert.equal(covered.deliveryOptions[0].value,16)
  assert.equal(covered.deliveryOptions[0].delivery.dutyIncluded,true)
  assert.equal(covered.deliveryOptions[0].delivery.duty,0)
  assert.equal(covered.deliveryOptions[0].delivery.ifDutyExtra,undefined)
  const extra={dutyExcluded:true,dutyBasis:'Buyer pays duties',dutyStatus:'separate'}
  const billed=aliPriceHighlights({...source,liveOptions:[{...row,...extra}]},now,
    {...scope,checkedAt:stamp(-1),comparisonOffers:[{...q,...extra}]})
  assert.equal(billed.deliveryOptions[0].tier,1)
  assert.equal(billed.deliveryOptions[0].delivery.total,19.2)
  assert.equal(billed.deliveryOptions[0].delivery.duty,3.2)
  assert.equal(billed.deliveryOptions[0].delivery.ifDutyExtra,undefined)
  const [target]=checkoutTargets(source,null,now,{includeStores:true}).filter(t=>t.comparison)
  try {
    rememberCheckout(target,{ok:true,method:'tab',quantity:1,postalCode:'97201',item:16,shipping:0,
      tax:null,duty:null,importIncluded:true,total:16},now)
    const actual=run().deliveryOptions[0]
    assert.equal(actual.value,16)
    assert.equal(actual.delivery.kind,'checkout')
    assert.equal(actual.delivery.salesTax,0)
  }finally{forgetCheckout(target)}
})

test('the listing ad, new-shopper selection and returning-buyer offer have separate evidence',()=>{
  const special=live(1,13,{store:'Shop 1',sellerCountry:'HK',comparisonOnly:true,newShopper:true,
    priceBasis:'new-shopper',onePerShopper:true})
  const data={variantQuery:'Navy 35L backpack',marketListings:[ad(1,15)],liveOptions:[live(2,20)],
    variantChecks:[live(3,1,{...special,url:ad(3,1).url,price:1}),special]}
  const r=highlights(data)
  assert.equal(r.primary.price,20)
  assert.equal(r.advertised.price,15)
  assert.equal(r.promo.price,13)
  assert.equal(r.promo.url,special.url+'?sku_id='+special.sku)
  const tie={...special,store:'Shop 2',url:ad(2,15).url,sku:live(4,1).sku,price:11}
  const tied=highlights({...data,marketListings:[ad(1,15),ad(2,15)],variantChecks:[special,tie]})
  assert.equal(tied.promo.store,'Shop 1')
  assert.deepEqual(tied.specials.map(r=>r.price),[11,13])
  assert.equal(r.delivery,undefined)
  for(const change of [{store:'Other'},{variant:'Red 15L'},{inStock:false},{expiresAt:stamp(-5)},
      {newShopper:false},{sku:'not-a-sku'},{currency:'CNY'}]){
    assert.equal(highlights({...data,variantChecks:[{...special,...change}]}).promo,undefined)
  }
})

test('a country estimate requires the exact seller service, tax rule and reconciled duty',()=>{
  const stateTaxRule={amount:0,postalCode:'97201',sourceName:'Oregon Department of Revenue',checkedAt:stamp(-1),
    recordUrl:'https://www.oregon.gov/dor/programs/businesses/Pages/sales-tax.aspx'}
  const r=live(1,20,{shippingCountry:'US',countryShipping:3,shippingMethod:'Standard',stateTaxRule})
  const source={variantQuery:'Navy 35L backpack',chinaSourcing:scope,liveOptions:[r,live(2,2,{variant:'Red 15L'})]}
  const quote={...r,scope:'country',option:r.variant,shipping:3,seller:r.store,tax:0,duty:5,dutyIncluded:false,withDuty:28}
  const run=(change={},customs={})=>aliPriceHighlights(source,now,{...scope,checkedAt:stamp(-1),
    quote:{...quote,...change},...customs})
  assert.equal(run().delivery.kind,'subtotal')
  assert.equal(run().delivery.total,undefined)
  assert.deepEqual(run().delivery.ifDutyExtra,{duty:5,total:28})
  assert.equal(run().delivery.subtotal,23)
  assert.equal(run().item.price,20)
  for(const change of [{sku:'123456789012345'},{option:'Navy 25L'},{shipping:0},{tax:null},{duty:null},
    {seller:'Different'},{service:'Express'},{withDuty:29},{expiresAt:stamp(-1)}])assert.equal(run(change).delivery,undefined)
  assert.equal(run({}, {postalCode:'10001'}).delivery,undefined)
})

test('the cheapest recent exact checkout beats the lowest sticker price and expires privately',()=>{
  const source={variantQuery:'Navy 35L backpack',chinaSourcing:scope,liveOptions:[live(1,20),live(2,17)]}
  const targets=checkoutTargets(source,null,now)
  const order={ok:true,postalCode:'97201',quantity:1,importIncluded:true,duty:null,tax:0,method:'tab'}
  try{
    for(const t of targets){
      const item=t.expected.price,shipping=item===17?9:2
      rememberCheckout(t,{...order,item,shipping,total:item+shipping},now)
    }
    const r=highlights(source)
    assert.equal(r.item.price,17)
    assert.equal(r.delivery.total,22)
    assert.equal(r.delivery.kind,'checkout')
    assert.equal(r.delivery.seller,'Store 1')
    assert.equal(aliPriceHighlights(source,now+16*60000).delivery,undefined)
    assert.equal(highlights({...source,chinaSourcing:{...scope,postalCode:'97202'}}).delivery,undefined)
  }finally{targets.forEach(forgetCheckout)}
})

test('extra sellers can win without promoting stale, conditional, broken or contradictory prices',()=>{
  const data={marketListings:[ad(1,20),ad(3,0.6,{priceBasis:'new-shopper'}),ad(4,2,{inStock:false}),ad(6,1),ad(6,2)],
    deliverySearch:{checkedAt:stamp(0),additionalAds:[ad(2,14),ad(5,3,{couponCode:'CODE'}),ad(7,1,{expiresAt:stamp(-1)})]}}
  assert.equal(highlights(data).primary.price,14)
  assert.equal(highlights({...data,linkChecks:{[ad(2,14).url]:{linkStatus:'dead'}}}).primary.price,20)
  assert.equal(aliPriceHighlights(data,now+16*60000).primary,undefined)
  assert.equal(highlights({feed:'export',listings:[ad(8,3)]}).primary,undefined)
})

test('a dated observation remains separate from a live price',()=>{
  const dated=ad(1,10,{sourceMethod:'DipScout',observedAt:stamp(-600),referenceUrl:'https://dipscout.com/product/1'})
  const r=highlights({listingPriceChecks:[dated]})
  assert.equal(r.primary,undefined)
  assert.equal(r.dated.price,10)
  assert.equal(highlights({listingPriceChecks:[{...dated,observedAt:stamp(-1500)}]}).dated,undefined)
})

const tracked={...ad(1,19),store:'Shop 1',sourceMethod:'ChartBuy',trackedRegular:true,
  trackedAt:stamp(-60),trackedUntil:'2026-12-11',sku:'12000011122233344',listingId:'1005001234567890',
  variant:'Navy 35L',referenceUrl:'https://www.chartbuy.com/products/bag-1005001234567890-12000011122233344'}
const keyless={chinaSourcing:scope,variantQuery:'Navy 35L backpack',skuChecks:[tracked],
  marketListings:[ad(1,9),ad(2,8)]}

test('scheduled savings stay separate from price, delivery and verified seller rankings',()=>{
  const couponScenario={sku:tracked.sku,listingId:tracked.listingId,country:'US',currency:'USD',code:'A3OFF',
    minimum:15,discount:3,itemPrice:16,startsAt:stamp(8),expiresAt:stamp(20)}
  const record={...tracked,couponScenario}
  const supplier={...keyless,skuChecks:[record]}
  assert.equal(trackedCoupon(record,1,now).upcoming,true)
  assert.equal(nextPriceCheck({supplier},now),Date.parse(stamp(8)))
  assert.equal(trackedCoupon(record,1,Date.parse(stamp(9))).upcoming,false)
  assert.equal(nextPriceCheck({supplier},Date.parse(stamp(9))),Date.parse(stamp(20)))
  assert.equal(trackedCoupon(record,1,Date.parse(stamp(20))),undefined)
  assert.equal(trackedCoupon(record,2,now),undefined)
  for(const invalid of [{sku:'000'},{listingId:'000'},{country:'GB'},{code:'invalid text'},{minimum:24},
      {itemPrice:15},{discount:4},{expiresAt:stamp(7)},{startsAt:'invalid'}]){
    assert.equal(trackedCoupon({...record,couponScenario:{...couponScenario,...invalid}},1,now),undefined)
  }
  const prices=highlights(supplier)
  assert.equal(selectedAliPrice(prices).primary.price,19)
  assert.equal(prices.delivery,undefined)
})

test('an exact public SKU beats an unbound ad, with country charges kept out of checkout',()=>{
  const record={...tracked,shippingCountry:'US',countryShipping:0}
  const source={...keyless,skuChecks:[record]}
  const prices=highlights(source)
  const {primary,tracked:match}=selectedAliPrice(prices)
  assert.equal(primary,match)
  assert.equal(primary.price,19)
  assert.equal(prices.advertised.price,8)
  const comparison={...ad(1,15),observedAt:stamp(-30),sourceMethod:'DipScout',market:'us',
    store:record.store,referenceUrl:'https://dipscout.com/product/example'}
  assert.equal(listingComparison({listingPriceChecks:[comparison]},match,now),comparison)
  for(const change of [{url:ad(2,15).url},{store:'Other'},{observedAt:stamp(-1500)},{market:'global'}]){
    assert.equal(listingComparison({listingPriceChecks:[{...comparison,...change}]},match,now),undefined)
  }
  assert.equal(nextPriceCheck({supplier:source},now),Date.parse(stamp(59)))
  const q={...record,option:record.variant,platform:'AliExpress',role:'tracker',scope:'country',dutyStatus:'unknown',
    shipping:0,tax:0,taxSource:'https://www.oregon.gov/dor/programs/businesses/pages/sales-tax.aspx',
    lineUrl:'https://hts.usitc.gov/',duty:4,beforeSeparateDuty:19,withDuty:23,expiresAt:stamp(59)}
  const customs={postalCode:'97201',quantity:1,tracked:q}
  assert.deepEqual(trackedCharges(match,customs,'97201',now),{shipping:0,scenario:q})
  for(const change of [{sku:'12000011122233345'},{seller:'Other'},{price:8},{shipping:1},{withDuty:22},
    {tax:null},{duty:null},{dutyStatus:'included'},{expiresAt:stamp(-1)},{checkedAt:stamp(-7)}]){
    assert.deepEqual(trackedCharges(match,{...customs,tracked:{...q,...change}},'97201',now),{shipping:0})
  }
  assert.deepEqual(trackedCharges(match,customs,'97202',now),{shipping:0})
  assert.deepEqual(trackedCharges({...match,shippingCountry:'CN'},customs,'97201',now),{shipping:null})
  assert.equal(prices.delivery,undefined)
})

test('a dated exact SKU leads the picker ahead of cheaper listing ads without creating a checkout',()=>{
  const r=highlights(keyless)
  assert.deepEqual(r.pickerOptions,[r.dated,...r.listingOptions])
  assert.deepEqual(r.pickerOptions.map(row=>row.price),[19,8,9])
  assert.equal(r.dated.observedAt,tracked.trackedAt)
  assert.equal(r.dated.url,tracked.url+'?sku_id='+tracked.sku)
  assert.equal(r.dated.referenceUrl,tracked.referenceUrl)
  assert.equal(r.advertised.price,8)
  assert.equal(r.item,undefined)
  assert.equal(r.delivery,undefined)
  assert.deepEqual(r.deliveryOptions,[])
  assert.deepEqual(checkoutTargets(keyless,null,now),[])
  assert.deepEqual(choicesFor({supplier:keyless},now),[])
  const only=highlights({...keyless,marketListings:[]})
  assert.deepEqual(only.pickerOptions,[only.dated])
  assert.equal(only.primary,undefined)
})

test('a tracker never displaces a live SKU or shows stale, conditional, mismatched or family prices as an exact option',()=>{
  const active=highlights({...keyless,liveOptions:[live(3,26,{sellerCountry:'HK'})]})
  assert.equal(active.dated,undefined)
  assert.deepEqual(active.pickerOptions.map(r=>r.url),active.deliveryOptions.map(r=>r.url))
  assert.equal(active.pickerOptions[0].price,26)
  for(const change of [{variant:'Red 35L'},{checkedAt:stamp(-61)},{trackedAt:stamp(-10500)},
    {newShopper:true},{couponCode:'FIRST'},{available:false},{trackedUntil:'2026-12-09'},
    {matchScope:'family'},{priceBasis:'new-shopper'},{url:tracked.url+'?sku_id=12000011122233345'}]){
    const r=highlights({...keyless,skuChecks:[{...tracked,...change}]})
    assert.equal(r.dated,undefined)
    assert.deepEqual(r.pickerOptions,r.listingOptions)
  }
  const family=highlights({regularLeads:[{...tracked,matchScope:'family',variant:undefined}]})
  assert.equal(family.pickerOptions,undefined)
  assert.equal(family.dated.matchScope,'family')
})

test('covered pages and welcome deals do not consume the five available ad slots',()=>{
  const marketListings=Array.from({length:10},(_,i)=>ad(i,i+1))
  const variantChecks=marketListings.slice(0,5).map((r,i)=>live(i,r.price,{
    store:r.seller,newShopper:true,priceBasis:'new-shopper',comparisonOnly:true}))
  for(const n of [4,5]){
    const supplier={chinaSourcing:scope,variantChecks:variantChecks.slice(0,n),marketListings}
    const result=highlights(supplier)
    assert.deepEqual(result.listingOptions.map(r=>r.price),[n+1,n+2,n+3,n+4,n+5])
    assert.equal(result.pickerOptions.length,n)
    assert.ok(result.pickerOptions.every(r=>r.newShopper))
    assert.deepEqual(result.deliveryOptions,[])
    assert.deepEqual(choicesFor({supplier},now),[])
  }
  const sibling=ad(6,9,{seller:marketListings[0].seller})
  const result=highlights({variantChecks,marketListings:[marketListings[0],sibling,ad(8,10)]})
  assert.deepEqual(result.listingOptions.map(r=>r.url),[sibling.url,ad(8,10).url])
})

test('distinct eligible tracked SKUs survive partial results without becoming purchase quotes',()=>{
  const second={...tracked,...ad(2,21),store:'Shop 2',sourceMethod:'ChartBuy',
    sku:'12000011122233345',listingId:'1005001234567891',
    referenceUrl:'https://www.chartbuy.com/products/bag-1005001234567891-12000011122233345'}
  const input={...keyless,marketListings:[],skuChecks:[second,tracked,{...tracked}]}
  const prior=highlights(input)
  assert.deepEqual(prior.pickerOptions.map(r=>r.price),[19,21])
  assert.deepEqual(prior.trackedOptions,prior.pickerOptions)
  assert.equal(prior.dated,prior.pickerOptions[0])
  assert.deepEqual(choicesFor({supplier:input},now),[])
  const liveOffer=live(1,35,{store:tracked.store})
  const result=highlights({...input,liveOptions:[liveOffer]})
  assert.deepEqual(result.pickerOptions.map(r=>r.price),[35])
  assert.equal(result.item.price,35)
  assert.equal(result.dated,undefined)
  assert.equal(result.trackedOptions[0].url,second.url+'?sku_id='+second.sku)
  assert.equal(result.delivery,undefined)
  assert.equal(result.deliveryOptions.length,1)
  const repeated=highlights({...input,marketListings:[ad(1,20,{url:prior.dated.url})]})
  assert.deepEqual(repeated.pickerOptions.map(r=>r.price),[21,20])
  assert.equal(new Set(repeated.pickerOptions.map(r=>r.url)).size,2)
  for(const change of [{variant:'Red 35L'},{checkedAt:stamp(-61)},{newShopper:true},{inStock:false}]){
    const rows=highlights({...input,skuChecks:[tracked,{...second,...change}]}).pickerOptions
    assert.deepEqual(rows.map(r=>r.price),[19])
  }
})

test('recent listing observations have their own picker group without checkout or margin data',()=>{
  const observed=n=>ad(n,n+1,{sourceMethod:'DipScout',observedAt:stamp(-240),
    referenceUrl:'https://dipscout.com/product/'+n})
  const listingPriceChecks=[observed(3),observed(1),observed(1),
    {...observed(4),newShopper:true},{...observed(5),observedAt:stamp(-1500)},
    {...observed(6),checkedAt:stamp(-62)},{...observed(7),expiresAt:stamp(-1)}]
  const supplier={chinaSourcing:scope,listingPriceChecks}
  const result=highlights(supplier)
  assert.deepEqual(result.pickerOptions.map(r=>r.price),[2,4])
  assert.deepEqual(result.observedListings,result.pickerOptions)
  assert.equal(result.dated,result.pickerOptions[0])
  assert.equal(result.primary,undefined)
  assert.equal(result.delivery,undefined)
  assert.deepEqual(choicesFor({supplier},now),[])
  const updated=highlights({...supplier,marketListings:[ad(3,20)]})
  assert.deepEqual(updated.pickerOptions.map(r=>r.price),[20,2])
  assert.deepEqual(updated.observedListings.map(r=>r.price),[2])
})
