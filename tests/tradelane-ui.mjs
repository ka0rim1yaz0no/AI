import assert from 'node:assert/strict'
import {createServer} from 'node:http'
import {existsSync} from 'node:fs'
import {readFile,mkdir} from 'node:fs/promises'
import {resolve,sep,extname} from 'node:path'
import {chromium,expect} from '@playwright/test'

// A built application with transport fixtures to exercise consent and stop without external calls.
const dist=resolve(process.env.TRADELANE_TEST_DIST || 'dist')
const mime={'.woff2':'font/woff2','.css':'text/css','.js':'application/javascript','.html':'text/html','.svg':'image/svg+xml'}
const server=createServer(async(req,res)=>{
  try {
    const pathname=decodeURIComponent(new URL(req.url,'http://localhost').pathname)
    const path=resolve(dist,'.'+(pathname==='/'?'/index.html':pathname))
    if(!path.startsWith(dist+sep)) throw new Error('Outside build')
    const data=await readFile(path)
    res.writeHead(200,{'Content-Type':mime[extname(path)] || 'application/octet-stream'}).end(data)
  } catch {res.writeHead(404).end()}
})
await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve))
const base='http://127.0.0.1:'+server.address().port
const chrome='C:/Program Files/Google/Chrome/Application/chrome.exe'
let browser
const ts='2026-12-08T18:00:00Z'
// At 18:11 the retailer summary and old shipping quote have expired.
// Individual ads below have been rechecked inside their own 10-minute window.
const listedAt='2026-12-08T18:06:00Z'
const evidence={url:'https://example.org/sale/42',title:'Fixture sale record',date:'2026-06-01',dateKind:'observed',old:true}
const checkout=(seller,price,shipping,total,rank)=>({
  seller,price,shipping,marketplace:seller,variant:'Test coffee press',packQuantity:1,country:'US',currency:'USD',condition:'New',
  recordUrl:`https://example.org/shop/${rank}`,recordLocator:'Exact product offer',checkedAt:ts,
  shippingDestination:'97201',deliveredPriceRank:rank,
  landedRecord:{status:'calculated',label:'Published delivered price',value:total,recordUrl:`https://example.org/cart/${rank}`,
    recordLocator:'Portland order total',calculationInputs:[{label:'Oregon sales tax',value:'No general sales tax',status:'sourced',
      recordUrl:'https://example.org/tax/oregon',recordLocator:'Oregon sales tax'}]},
})
const sellers=[checkout('Store Birch','USD 24.00','USD 3.00','USD 27.00',1),checkout('Store Cedar','USD 20.00','USD 11.00','USD 31.00',2)]
const sellerGroup={market:'United States',currency:'USD',variant:'Test coffee press',condition:'New',packQuantity:1,offers:sellers,
  deliveryComparison:'Delivered prices include freight and comparable tax.',deliveredPriceSpread:'USD 4.00'}
const otherItem={...checkout('Store Maple','USD 40.00','USD 1.00','USD 41.00',3),variant:'Test coffee press with case',
  alternativeBundle:true,deliveredPriceRank:null}
const otherGroup={...sellerGroup,variant:otherItem.variant,offers:[otherItem],deliveredPriceSpread:null,deliveryComparison:null}
const listingPrice={label:'Catalog item price',priceRole:'shop-catalog-price-reference',value:'USD 24.00',amount:'24',currency:'USD',
  status:'sourced',country:'US',variant:'Test coffee press',recordUrl:sellers[0].recordUrl,recordLocator:'Exact item in catalog',checkedAt:ts}
const categoryOffer={...listingPrice,label:'Other retail bundle',priceRole:'merchant-retail-ask',variant:otherItem.variant,
  seller:otherItem.seller,recordUrl:otherItem.recordUrl,value:otherItem.price}
const productReport={title:'Test coffee press',direction:'CN_US',checkedAt:ts,sections:[{items:[listingPrice,categoryOffer]}],investmentContext:{quantityAssumed:true},
  competitorAnalysis:{asOf:ts,sellerCount:3,summary:'Store Birch has the lowest verified delivered price at USD 27.00.',currencyGroups:[sellerGroup,otherGroup]}}
const result={
  title:'Test coffee press',recommendation:'Test small',kind:'tradelane',checkedAt:ts,modelProvider:'free-sources',cached:true,
  sections:[{title:'Recommendation',paragraphs:[{text:'Test small. Compare delivered offers.',citations:[]}]},
    {title:'Prices',paragraphs:[{text:'Completed transaction for this test fixture.',citations:[evidence]}]}],
  report:productReport,calculatorInputs:{name:'Test coffee press',unitPrice:20,quantity:2},
  sourceChecks:[{title:'Merchant',status:'Access blocked',reason:'HTTP 403',checkedAt:ts}],
}
const searchFixture={
  query:'Test coffee press',checkedAt:ts,cached:false,
  webOffers:[{title:'Independent coffee press',seller:'Press Co',price:19.89,url:'https://example.org/independent',recordLocator:'Named offer A',checkedAt:ts}],
  manufacturers:{status:'results',checkedAt:ts,orderQuantity:1,searchUrl:'https://example.org/wholesale/coffee-press',
    marketChecks:['Shopify','Amazon','eBay','TikTok Shop','Etsy'].map((name,index)=>({
      key:name,name,checkedAt:ts,retailCount:index===0?6:0,searchUrl:'https://example.org/search/'+index,
      catalogStatus:index===0?'results':'key missing',indexStatus:index===2?'links':'no match',
      links:index===2?[{url:'https://www.ebay.com/itm/101111111111',title:'Test press · marketplace listing'}]:[]})),
    directPricing:{offers:[{title:'Coffee press, size 2',supplier:'Exact Press Works',url:'https://example.org/factory/offer',
      minOrderQuantity:1,
      currency:'USD',priceLow:'9.90',priceHigh:'9.90',unit:'set',quantity:1,goodsLow:'9.90',goodsHigh:'9.90',
      checkedAt:ts,manufacturerStatus:'manufacturer-declared',basis:'requested',supplierCount:2,recordLocator:'Size 2'}],guides:[]},
    delivery:{postalCode:'97201',quantity:1,partial:[],matches:[{title:'Exact delivered press',supplier:'Factory D',
      url:'https://factory.example/item/1',currency:'USD',goodsAmount:'16.25',shippingAmount:'0',purchaseTaxAmount:'0',
      totalAmount:'16.25',shippingName:'Duty-paid shipping',comparedOffers:2,checkedAt:ts,
      freightEvidence:{url:'https://factory.example/item/1',locator:'Shipping rate',checkedAt:ts},
      importEvidence:{url:'https://factory.example/item/1',locator:'U.S. duty-paid terms',checkedAt:ts},
      taxEvidence:{url:'https://factory.example/item/1',locator:'Oregon purchase tax',checkedAt:ts}}]},
    priceGuides:[{title:'Factory D bulk price guide',url:'https://factory.example/wholesale',supplier:'Factory D',
      currency:'USD',priceLow:2.5,priceHigh:5,unit:'set',minOrderQuantity:500,checkedAt:ts,terms:'FOB'}],
    offers:[{title:'Test coffee press, two-piece set',url:'https://example.org/factory/press',supplier:'Factory A',
      platform:'Made-in-China',country:'China',currency:'USD',price:4.8,unit:'set',packQuantity:2,minOrderQuantity:20,
      tierMinQuantity:20,tierMaxQuantity:49,manufacturerStatus:'manufacturer-declared',manufacturerUrl:'https://example.org/factory/profile',
      terms:'FOB Ningbo',checkedAt:ts},
      {title:'Test coffee press, domestic offer',url:'https://example.org/wholesale/press',supplier:'Wholesale B',
        market:'China domestic',country:'China',currency:'CNY',price:1.3445,unit:'piece',tierMinQuantity:2000,
        minOrderQuantity:1000,manufacturerStatus:'factory-unconfirmed',checkedAt:ts},
      {title:'Expired offer',url:'https://example.org/expired/press',price:1,currency:'USD',expiresAt:'2026-12-01T01:00:00Z'}],
    leads:[{title:'Additional coffee press supplier',url:'https://example.org/other/press',supplier:'Source C',manufacturerStatus:'trading-company'}]},
  supplier:{name:'AliExpress',status:'results',checkedAt:listedAt,listings:[{
    title:'Test press, two pieces',url:'https://www.aliexpress.us/item/1005001234567891.html',price:'16.00',packQuantity:2,unitPrice:'8.00',
    rating:'98%',recentSales:0,checkedAt:listedAt,seller:'Factory One',
  },{title:'Test press, bulk pack',url:'https://www.aliexpress.us/item/1005001234567892.html',price:25,packQuantity:3000,unitPrice:'0.0083',
    recentSales:27,recentSalesPeriod:'Last 30 days',checkedAt:listedAt}]},
  competitors:[
    {name:'Shopify',status:'results',checkedAt:ts,lowest:'18.00',median:'28.50',count:6,
      priceGap:'2.00',priceGapMedian:'18.00',gapCount:1,priceGapBasis:'Two-piece pack',
      listings:[{title:'Two-piece press',seller:'Press shop',price:18,packQuantity:2,url:'https://example.org/pack-2',
        retailLinkStatus:'blocked',linkCheckedAt:ts,comparisonOnly:true,checkedAt:listedAt,
        supplierSearchUrl:'https://www.aliexpress.us/w/wholesale-two-piece-press.html'},
        {title:'Three-piece press',price:24,packQuantity:3,url:'https://example.org/pack-3',retailLinkStatus:'responded',checkedAt:listedAt},
        ...[28,29,30,32].map((price,i)=>({title:'Press variant '+(i+3),price,url:'https://example.org/press-'+(i+3),checkedAt:listedAt}))]},
    {name:'Amazon',status:'results',checkedAt:ts,lowest:26,median:26,count:1,priceGap:null,
      listings:[{title:'Test press with handle',price:26,usedPrice:22,url:'https://example.org/press-asin'}]},
    {name:'eBay',status:'key missing',reason:'Missing server credentials: EBAY_CLIENT_ID.',checkedAt:ts,searchUrl:'https://www.ebay.com/sch/i.html?_nkw=press'},
  ],
}
searchFixture.analysis={competitorOfferCount:7,quotedOfferCount:1,postalCode:'97201',defaultDestination:true,comparableCount:1,
  lowestItem:searchFixture.competitors[0].listings[0],lowestWithShipping:{...searchFixture.competitors[0].listings[0],
    checkedAt:ts,comparisonOnly:false,shippingPostalCode:'97201',shippingEstimate:4.95,priceWithShipping:22.95,shippingLocator:'Variant 123 · economy'}}
const minimumOffer={...searchFixture.manufacturers.delivery.matches[0],title:'Exact press from Factory D',
  quantity:40,minOrderQuantity:40,minimumBasis:'merchant-minimum',unit:'piece',goodsAmount:'320.00',
  shippingAmount:'160.00',totalAmount:'480.00',comparedOffers:1}
const minimumDelivery={mode:'minimum-order',postalCode:'97201',quantity:null,lowest:minimumOffer,
  matches:[{...minimumOffer,title:'Exact press from Factory E',supplier:'Factory E',url:'https://factory.example/item/2',
    quantity:100,minOrderQuantity:100,goodsAmount:'600.00',shippingAmount:null,shippingIncluded:true,
    purchaseTaxAmount:null,purchaseTaxIncluded:true,bundledTotalAmount:'700.00',totalAmount:'700.00'},minimumOffer],
  partial:[{...minimumOffer,title:'Exact press from Factory F',supplier:'Factory F',url:'https://factory.example/item/3',
    quantity:60,minOrderQuantity:60,totalAmount:undefined,importEvidence:undefined}],
  minimumOrders:[{title:'Additional factory minimum',supplier:'Factory G',url:'https://factory.example/item/4',
    quantity:50,unit:'piece',minimumBasis:'merchant-minimum',terms:'FOB Ningbo',checkedAt:ts}]}
const resaleDelivery={...minimumOffer,title:'One retail coffee press',seller:'Reseller H',supplier:'Reseller H',
  url:'https://example.org/item/retail-press',quantity:undefined,orderQuantity:1,unit:'one listed package',
  goodsAmount:'40.00',shippingAmount:'3.00',totalAmount:'43.00',minimumBasis:undefined}
const guideTiers=[...searchFixture.manufacturers.priceGuides,
  {...searchFixture.manufacturers.priceGuides[0],minOrderQuantity:1000,priceLow:2.25,priceHigh:2.25}]
async function expectSupplierListingsInProductData(table) {
  const row=table.getByRole('row').filter({has:table.page().getByRole('rowheader',{name:'AliExpress listings',exact:true})})
  for(const offer of searchFixture.supplier.listings){
    const listing=row.getByRole('listitem').filter({has:table.page().getByRole('link',{name:offer.title,exact:true})})
    const link=listing.getByRole('link',{name:offer.title,exact:true})
    await expect(link).toBeVisible()
    await expect(link).toHaveAttribute('href',offer.url)
    await expect(listing).toContainText('$'+Number(offer.price).toFixed(2))
  }
  return row
}
const charts=Array.from({length:7},(_,i)=>({product:i===0?'Stainless stockpot':'Chart product '+(i+1),rank:i+1,
  category:'Kitchen',marketplace:'JD',platform:'Rank publisher',chartUrl:'https://example.org/chart/'+i,
  recordLocator:'$.items['+i+']',dateLocator:'$.asOf',dateProof:{day:'2026-12-09'},metric:'Category chart',
  signal:i===0?'4 two-hour affiliate sales':'',period:'Rolling two hours'}))
const trendResult={...result,title:'Physical products trending in China',report:{trendRoundup:{records:charts}},
  sections:[result.sections[0],{title:'Product and demand',paragraphs:[{text:'Long duplicated claim about Stainless stockpot.',
    citations:[{url:charts[0].chartUrl}]},{text:'A separate observation from the analyst.',citations:[]}]},
    ...['Prices','Landed cost and profit','Competition and risks','Next steps'].map(title=>({title,text:'Data for this section.'}))]}
try {
  browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_PATH || (existsSync(chrome)?chrome:undefined)})
  await mkdir('test-results',{recursive:true})
  const context=await browser.newContext({viewport:{width:1360,height:900},colorScheme:'light',reducedMotion:'reduce'})
  const page=await context.newPage(), errors=[], submissions=[], cancelled=[], priceRequests=[]
  page.on('pageerror',e=>errors.push(e.message))
  page.setDefaultTimeout(10000)
  let hold=false, reply=result, priceQueueBusy=0
  const extraChecks=[]
  await context.route('**/api/**',async route=>{
    const req=route.request(),url=new URL(req.url())
    let json={}
    if(url.pathname==='/api/status')json={ready:true}
    if(url.pathname==='/api/chats')json={chats:[]}
    if(url.pathname==='/api/reports')json={reports:[]}
    if(url.pathname==='/api/tradelane/config')json={openaiAvailable:true,sourceAudit:{checkedAt:ts,scope:'Test connections.',results:[{id:'fixture',title:'Access test',url:evidence.url,status:'Access blocked (HTTP 403)'}]}}
    if(url.pathname==='/api/tradelane/sources')json={sources:[{id:'fixture',title:'Fixture source',url:evidence.url,role:'Marketplace reference',access:'Public',reviewedOn:'2026-06-01'}]}
    if(url.pathname==='/api/tradelane/research'){
      submissions.push(req.postDataJSON());json={id:'job-'+submissions.length,priceSearch:reply.report?.priceSearch}
    }
    if(url.pathname==='/api/manufacturer-alternatives'){
      const body=req.postDataJSON()
      extraChecks.push(body)
      if(extraChecks.length===1){
        await route.fulfill({json:{status:'no matches',searchesCompleted:0,searchesAttempted:4,delivery:{matches:[]}}})
        return
      }
      const proof={url:'https://example.org/factory-trial',locator:'Shipment 1',checkedAt:ts}
      json={searchesCompleted:4,searchesAttempted:4,pagesAttempted:3,checkedAt:ts,delivery:{postalCode:'97201',matches:[{
        ...proof,title:'Test coffee press',manufacturerStatus:'manufacturer-declared',supplier:'Fixture manufacturer',
        manufacturerAddressCountry:'CN',manufacturerUrl:'https://example.org/factory-profile',currency:'USD',
        quantity:1,goodsAmount:'8',shippingAmount:'2.50',purchaseTaxAmount:'0',totalAmount:'10.50',
        goodsEvidence:proof,freightEvidence:proof,importEvidence:proof,taxEvidence:proof}]}}
    }
    if(url.pathname==='/api/product-prices'){
      const body=req.postDataJSON()
      priceRequests.push(body)
      if(priceQueueBusy){
        priceQueueBusy--
        await route.fulfill({status:429,headers:{'Retry-After':'1'},json:{error:'Price search is busy.'}})
        return
      }
      json=body.refresh?{...searchFixture,cached:false,
        chinaStores:{postalCode:'97201',quantity:1,defaultDestination:true,checkedDomains:3,listings:[{
          title:'Two-piece press',seller:'Press shop',price:18,marketplace:'Shopify',url:'https://example.org/pack-2',
          checkedAt:ts,expiresAt:new Date(Date.now()+3600000).toISOString(),shippingPostalCode:'97201',shippingEstimate:4.95,
          priceWithTax:22.95,salesTax:0,shippingLocator:'Variant 123 · economy',
          taxEvidence:{sourceName:'Oregon Department of Revenue',recordUrl:'https://www.oregon.gov/dor',recordLocator:'Sales tax',checkedAt:ts},
          storeLocation:{seller:'Press shop',country:'CN',checkedAt:ts,recordUrl:'https://example.org/contact',recordLocator:'Address in Shenzhen, China'}}]},
        manufacturers:{...searchFixture.manufacturers,status:'leads',offers:[],directPricing:null,
        delivery:minimumDelivery,resellerOffers:[resaleDelivery],priceGuides:guideTiers},
        supplier:{name:'AliExpress',checkedAt:ts,status:'key missing',
        reason:'Missing server settings: ALIEXPRESS_APP_KEY.',searchUrl:'https://www.aliexpress.com/w/wholesale-press.html',
        ...(!body.supplierOnly && {lowestPriceSearchUrl:'https://www.aliexpress.us/w/wholesale-test-coffee-press.html?g=y&SearchText=test+coffee+press&sortType=price_asc'}),
        listings:[],linkStatus:body.supplierOnly?'timeout':'results',links:body.supplierOnly?[]:[
          {unnamed:true,title:'AliExpress item 1234567891',url:'https://www.aliexpress.com/item/1234567891.html'},
          {title:'AliExpress item 1234567892',url:'https://www.aliexpress.com/item/1234567892.html'},
          {title:'Travel coffee press',url:'https://www.aliexpress.com/item/1005001234567890.html'},
          {title:'AliExpress search',url:'https://www.aliexpress.com/w/wholesale-press.html'}]}}:searchFixture
    }
    if(url.pathname.startsWith('/api/jobs/'))json=hold?{status:'running'}:{status:'done',result:reply}
    if(req.method()==='DELETE'){cancelled.push(url.pathname);json={status:'stopped'}}
    await route.fulfill({json})
  })
  await page.goto(base+'/#product-analyst')
  await expect(page.getByRole('heading',{name:'TradeLane Analyst'})).toBeVisible()
  await page.evaluate(()=>document.fonts.ready)
  assert(await page.evaluate(()=>document.fonts.check('700 32px "TL Barlow Condensed"') && document.fonts.check('400 15px "TL IBM Plex Sans"')))
  await page.screenshot({path:'test-results/AISSISTLY-tradelane-desktop.png'})
  await page.getByRole('button',{name:'What to sell with $2,000'}).click()
  await expect(page.getByLabel('Budget in USD (optional)')).toHaveValue('2000')
  await page.getByLabel('Product or question',{exact:true}).fill('Test coffee press')
  await page.getByRole('button',{name:'Analyze',exact:true}).click()
  await expect(page.getByRole('article',{name:'Product analysis'})).toContainText('Cached research')
  assert.equal(submissions[0].allowExternalAi,false)
  assert.equal(submissions[0].budget,2000)
  const data=page.getByRole('table',{name:'Product data',exact:true})
  await expect(data.getByRole('row',{name:/Destination retail asking price/}).getByText('USD 24.00',{exact:true})).toBeVisible()
  await expect(data.getByRole('row',{name:/Supplier item price/})).not.toContainText('USD 24.00')
  await expect(data).not.toContainText('Other retail bundle')
  await expect(data).not.toContainText('USD 40.00')
  await expect(page.getByRole('table',{name:'Visible seller prices'})).toHaveCount(0)
  await expect(page.getByText('Completed transaction for this test fixture.',{exact:true})).toBeHidden()
  await page.getByText('Analysis notes and sources',{exact:true}).click()
  await expect(page.locator('.tl-citations')).toContainText('observed Jun 1, 2026 · Older than 90 days')
  await expect(page.getByRole('link',{name:'Fixture sale record'})).toHaveAttribute('href',evidence.url)
  const competitors=page.getByRole('region',{name:'Competitor analysis'})
  const offers=competitors.getByRole('table',{name:'Competitor offers'})
  await expect(offers).toBeVisible()
  await expect(offers.getByRole('columnheader',{name:'Shipping & tax'})).toBeVisible()
  const birch=offers.getByRole('row',{name:/Store Birch/})
  const cedar=offers.getByRole('row',{name:/Store Cedar/})
  await expect(birch).toContainText('USD 27.00')
  await expect(birch).toContainText('Lowest delivered price')
  await expect(birch).toContainText('Oregon sales tax · No general sales tax')
  await expect(cedar).not.toContainText('Lowest delivered price')
  await expect(offers.getByRole('row',{name:/Store Maple/})).toHaveCount(0)
  await competitors.getByRole('button',{name:'Other variants'}).click()
  await expect(offers.getByRole('row',{name:/Store Maple/})).toBeVisible()
  await expect(birch).toHaveCount(0)
  await competitors.getByRole('button',{name:'Matching offers'}).click()
  await birch.getByRole('button',{name:/View evidence for Store Birch/}).click()
  await expect(offers.getByRole('link',{name:'Open original listing'})).toHaveAttribute('href',sellers[0].recordUrl)
  await page.getByRole('button',{name:'Send figures to calculator'}).click()
  await expect(page.getByRole('tab',{name:'Landed cost',exact:true})).toHaveAttribute('aria-selected','true')
  await expect(page.getByRole('textbox',{name:'Product name',exact:true})).toHaveValue('Test coffee press')
  await page.getByRole('tab',{name:'Analyst',exact:true}).click()
  const png=Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO4G+ioAAAAASUVORK5CYII=','base64')
  await page.getByLabel('Product photo',{exact:true}).setInputFiles({name:'sample.png',mimeType:'image/png',buffer:png})
  await page.getByLabel('Follow-up question').fill('Check this photo and my listing')
  await page.getByText('Paste text from a listing',{exact:true}).click()
  await page.getByLabel('Page text',{exact:true}).fill('A merchant description.')
  await page.getByRole('checkbox',{name:/Use OpenAI for this question/}).check()
  hold=true
  await page.getByRole('button',{name:'Analyze',exact:true}).click()
  await expect(page.getByRole('status')).toContainText('Checking product records')
  await page.getByRole('button',{name:'Stop',exact:true}).click()
  await expect.poll(()=>cancelled).toContain('/api/tradelane/jobs/job-2')
  await expect(page.getByRole('status')).toContainText('Research stopped')
  assert.equal(submissions.length,2)
  assert.equal(submissions[1].allowExternalAi,true)
  assert.equal(submissions[1].previousJobId,'job-1')
  assert.match(submissions[1].image,/^data:image\/png;base64,/)
  assert.match(submissions[1].query,/A merchant description\./)
  await expect(page.getByRole('checkbox',{name:/Use OpenAI for this question/})).not.toBeChecked()
  await page.getByRole('button',{name:'USA → China',exact:true}).click()
  await expect(page.getByRole('article',{name:'Product analysis'})).toHaveCount(0)
  await page.getByRole('tab',{name:'Find sources'}).click()
  await page.getByLabel('Product in English').fill('test coffee & tea')
  await expect(page.getByRole('link',{name:'eBay sold items'})).toHaveAttribute('href',/LH_Sold=1&LH_Complete=1&_nkw=test%20coffee%20%26%20tea/)
  await page.getByText(/Directory access checks/).click()
  await expect(page.locator('.tl-checks')).toContainText('HTTP 403')
  await expect(page.getByRole('link',{name:'Fixture source'})).toBeVisible()
  await page.getByRole('tab',{name:'Market & rules'}).click()
  await expect(page.getByRole('heading',{name:'Selling trends in China'})).toBeVisible()
  await expect(page.getByRole('link',{name:/USPS Notice 123/})).toBeVisible()
  await page.setViewportSize({width:360,height:800})
  await page.emulateMedia({colorScheme:'dark'})
  await page.getByRole('tab',{name:'Analyst',exact:true}).click()
  assert.equal(await page.locator('.trade-lane').evaluate(el=>getComputedStyle(el).colorScheme),'dark')
  for(const tab of ['Analyst','Landed cost','Market & rules','Find sources']){
    await page.getByRole('tab',{name:tab,exact:true}).click()
    await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth)).toBe(true)
  }
  await page.getByRole('tab',{name:'Analyst',exact:true}).click()
  await page.screenshot({path:'test-results/AISSISTLY-tradelane-phone.png',fullPage:true})
  hold=false;reply=trendResult
  await page.getByRole('button',{name:'Best product trends'}).click()
  await page.getByRole('button',{name:'Analyze',exact:true}).click()
  const table=page.getByRole('table',{name:'Dated product rankings'})
  await expect(table.getByRole('row')).toHaveCount(7)
  await expect(table.getByRole('rowheader',{name:'Stainless stockpot'})).toBeVisible()
  const first=table.getByRole('row',{name:/Stainless stockpot/})
  await expect(first).toContainText('4 two-hour affiliate sales')
  await expect(first).toContainText('Dec 9, 2026')
  await expect(first.getByRole('link',{name:'Rank publisher'})).toHaveAttribute('href',charts[0].chartUrl)
  await first.getByText('View evidence').click()
  await expect(first).toContainText('$.items[0]')
  await expect(page.getByText('Long duplicated claim about Stainless stockpot.')).toHaveCount(0)
  await expect(page.getByText('A separate observation from the analyst.')).toBeVisible()
  await page.getByRole('button',{name:'Show all 7 products'}).click()
  await expect(table.getByRole('row')).toHaveCount(8)
  assert.equal(await page.locator('.tl-answer-section h3').count(),6)
  await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth)).toBe(true)
  await page.getByRole('button',{name:'New topic'}).click()
  await expect(page.getByLabel('Budget in USD (optional)')).toHaveValue('')
  reply={...result,report:{...productReport,competitorAnalysis:{
    asOf:ts,sellerCount:1,summary:'One current offer verified. A seller ranking needs another matching offer.',
    currencyGroups:[{...sellerGroup,offers:[{...sellers[0],deliveredPriceRank:null}],deliveredPriceSpread:null,
      deliveryComparison:'A delivered-price ranking needs complete costs from two sellers.'}],
  }}}
  await page.getByLabel('Product or question',{exact:true}).fill('Test coffee press')
  await page.getByRole('button',{name:'Analyze',exact:true}).click()
  await expect(offers).toBeVisible()
  await expect(offers).not.toContainText('Lowest delivered price')
  await expect(competitors).toContainText('1 verified seller')
  await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth)).toBe(true)
  await page.getByRole('button',{name:'New topic'}).click()
  reply={...result,report:{...productReport,competitorAnalysis:null,
    evidenceConflicts:[{id:'duty-1',material:true,status:'unresolved',label:'Base duty rate',
      reason:'Two different rates for the same entry.',records:[{value:'8%',recordUrl:'https://example.org/tariff/1',sourceName:'Tariff record one'},
        {value:'12%',recordUrl:'https://example.org/tariff/2',sourceName:'Tariff record two'}]}],
    costSourceChecks:[{sourceName:'Seller marketplace',status:'requires-approved-api',reason:'A seller lookup needs API access.',
      url:'https://example.org/merchant',checkedAt:ts}]}}
  await page.getByLabel('Product or question',{exact:true}).fill('Test coffee press')
  await page.getByRole('button',{name:'Analyze',exact:true}).click()
  await expect(competitors).toContainText('No current seller offer matched this product.')
  await expect(offers).toHaveCount(0)
  const conflict=page.getByRole('complementary',{name:'Conflicting figures'})
  await expect(conflict).toBeVisible()
  await conflict.getByText('Base duty rate',{exact:true}).click()
  await expect(conflict.getByRole('link',{name:'Tariff record one'})).toHaveAttribute('href','https://example.org/tariff/1')
  await expect(conflict.getByRole('link',{name:'Tariff record two'})).toHaveAttribute('href','https://example.org/tariff/2')
  await competitors.getByText('Source checks (1)',{exact:true}).click()
  await expect(competitors.getByText('Requires approved API',{exact:true})).toBeVisible()
  await page.getByRole('button',{name:'New topic'}).click()
  reply={...result,report:{...productReport,importDecision:{status:'pending',figures:[]},priceSearch:{query:'Test coffee press'}}}
  await page.clock.setFixedTime(new Date('2026-12-08T18:11:00Z'))
  hold=true
  await page.getByLabel('Product or question',{exact:true}).fill('Test coffee press')
  await page.getByRole('button',{name:'Analyze',exact:true}).click()
  const prices=page.getByRole('region',{name:'Marketplace price search',exact:true})
  await prices.scrollIntoViewIfNeeded()
  const supplier=prices.getByRole('table',{name:'AliExpress supplier prices'})
  const marketplace=prices.getByRole('table',{name:'U.S. competitor prices'})
  const audit=prices.getByText('All listings and marketplace checks',{exact:true})
  const priceInput=prices.getByLabel('Resale per pack ($)')
  await expect(prices).toContainText('$20.00')
  await expect(supplier).toBeHidden()
  const auto=prices.getByRole('region',{name:'Automatic supplier search'})
  await expect(auto).toContainText('Fixture manufacturer')
  assert.ok(extraChecks.length>=2)
  assert.deepEqual(extraChecks[1],extraChecks[0])
  await expect(auto).toContainText('$10.50 delivered')
  await expect(auto).not.toContainText('limit')
  await expect(priceInput).toHaveValue('')
  assert.deepEqual(extraChecks.at(-1),{query:'Test coffee press',orderQuantity:1,refresh:false})
  const withoutInputs=extraChecks.length
  await priceInput.fill('25')
  await prices.getByLabel('Margin (%)').fill('30')
  await expect(prices.locator('.bp-insight')).toContainText('$1.50')
  await prices.getByRole('button',{name:'Test $16.25 delivered'}).click()
  await expect(prices.locator('.bp-insight')).toContainText('$1.25')
  await prices.locator('.buying-plan').screenshot({path:'test-results/plan-fixture.png'})
  await audit.click()
  await expect(supplier).toContainText('$8.00/piece')
  await expect(page.getByRole('button',{name:'Stop',exact:true})).toBeVisible()
  await expectSupplierListingsInProductData(data)
  hold=false
  await expect(page.getByRole('button',{name:'Send figures to calculator'})).toBeVisible()
  await expect(supplier).toContainText('$8.00/piece')
  await expect(priceInput).toHaveValue('25')
  const decision=page.getByRole('region',{name:'Latest research result'}).locator('.bp-recommendation')
  await expect(decision).toContainText('$16.25')
  await expect(decision).toContainText('$1.25')
  await expect(prices.locator('.bp-insight')).toContainText('$1.25')
  await expect(prices.getByRole('group',{name:'Price sensitivity'})).toContainText('10% price cut')
  await prices.getByText('Fees and other costs',{exact:true}).click()
  await expect(prices.getByLabel('Inbound freight, duty and tax ($)')).toHaveCount(0)
  await prices.getByLabel('Selling fee (%)').fill('10')
  await prices.getByLabel('Outbound shipping ($)').fill('2')
  await expect(prices.locator('.bp-insight')).not.toContainText('modeled per sale')
  const limits=prices.getByRole('region',{name:'Buying limits'})
  await expect(limits).toContainText('$13.00')
  await expect(limits).toContainText('$20.28')
  await expect(limits).toContainText('$30.43')
  const rescue=prices.getByRole('region',{name:'China manufacturer search'})
  await expect(rescue).toContainText('Factory delivery within the limit')
  await expect(rescue).toContainText('$10.50 delivered')
  assert.equal(extraChecks.length,withoutInputs)
  await expect(rescue).toContainText('$10.00 per sale')
  const replacement=data.getByRole('row',{name:/China manufacturer search/})
  await expect(replacement).toContainText('$10.50 delivered')
  assert.deepEqual(extraChecks.at(-1),{query:'Test coffee press',orderQuantity:1,refresh:false})
  const calls=extraChecks.length
  await prices.getByLabel('Margin (%)').fill('50')
  await expect(rescue).toContainText('exceeds the limit')
  await expect(replacement).toContainText('$8.00 per unit')
  await prices.getByLabel('Margin (%)').fill('30')
  await expect(rescue).toContainText('Factory delivery within the limit')
  assert.equal(extraChecks.length,calls)
  await limits.getByRole('button',{name:'Test $30.43 resale'}).click()
  await expect(priceInput).toHaveValue('30.43')
  await expect(limits).toContainText('$16.25')
  await priceInput.fill('25')
  await prices.getByLabel('Other costs ($)').fill('0')
  await expect(prices.locator('.bp-insight')).toContainText('$4.25 modeled per sale')
  await expect(data.getByRole('row',{name:/Resale scenario/})).toContainText('$4.25 contribution per sale')
  await expect(decision).toContainText('Avoid this offer')
  await expect(decision).toContainText('$3.25')
  await priceInput.fill('35')
  await expect(decision).toContainText('$13.25')
  await prices.getByRole('combobox',{name:'Offer for margin check'}).selectOption({index:0})
  await expect(decision).toContainText('$16.00')
  await expect(prices.locator('.bp-insight')).toContainText('inbound shipping, tax and duty')
  await expect(prices.locator('.bp-insight')).not.toContainText('modeled per sale')
  await prices.getByLabel('Inbound freight, duty and tax ($)').fill('4')
  await expect(prices.locator('.bp-insight')).toContainText('$9.50 modeled per sale')
  await prices.getByRole('combobox',{name:'Offer for margin check'}).selectOption({index:1})
  await expect(prices.getByLabel('Inbound freight, duty and tax ($)')).toHaveValue('')
  await expect(prices.locator('.bp-insight')).not.toContainText('modeled per sale')
  await expect(prices.locator('.bp-insight')).toContainText('$6.00 over your cost limit')
  await expect(data.getByRole('link',{name:'Independent coffee press'})).toHaveAttribute('href','https://example.org/independent')
  const aliData=await expectSupplierListingsInProductData(data)
  const quickComparison=prices.getByRole('region',{name:'Supplier and competitor comparison'})
  await expect(quickComparison).toContainText('default ZIP 97201')
  // The blocked two-piece page is still in the evidence table. It cannot
  // supply the displayed 3,000-piece offer with an unrelated shipping rate.
  await expect(quickComparison).not.toContainText('$22.95')
  await expect(quickComparison).toContainText('Excluded from profit')
  const marketRow=data.getByRole('row').filter({has:page.getByRole('rowheader',{name:'Competitor analysis',exact:true})})
  await expect(marketRow).toContainText('Median $28.50')
  await expect(marketRow).toContainText('$22.95 est. before tax')
  await marketRow.getByText('View shipping evidence').click()
  await expect(marketRow).toContainText('Variant 123 · economy')
  const factoryData=data.getByRole('row').filter({has:page.getByRole('rowheader',{name:'Manufacturer sourcing',exact:true})})
  const factories=factoryData.getByRole('list',{name:'Wholesale offers'}).getByRole('listitem')
  const manufacturerPricing=data.getByRole('list',{name:'Manufacturer price comparison'})
  await expect(data.getByRole('list',{name:'Store offers'})).toHaveCount(0)
  await expect(manufacturerPricing).toContainText('Lowest of 2 comparable manufacturers')
  await expect(manufacturerPricing).toContainText('MOQ 1 set')
  await expect(manufacturerPricing.getByRole('link',{name:/Exact Press Works/})).toHaveAttribute('href','https://example.org/factory/offer')
  const checkedMarkets=data.getByRole('row').filter({has:page.getByRole('rowheader',{name:'Factory price & MOQ'})})
  await checkedMarkets.getByText(/Marketplace checks \(5\)/).click()
  for (const item of searchFixture.manufacturers.marketChecks) {
    await expect(checkedMarkets.getByRole('link',{name:'Search '+item.name,exact:true})).toHaveAttribute('href',item.searchUrl)
  }
  await expect(checkedMarkets.getByRole('link',{name:/marketplace listing/})).toHaveAttribute('href','https://www.ebay.com/itm/101111111111')
  await checkedMarkets.getByText(/Marketplace checks \(5\)/).click()
  await expect(manufacturerPricing).toContainText(/Goods subtotal USD\s*9\.90/)
  await expect(manufacturerPricing).not.toContainText('Wholesale B')
  await expect(factories).toHaveCount(1)
  const maker=factories.first()
  await factoryData.getByText(/Other wholesale sellers \(1\)/).click()
  const wholesale=factoryData.getByRole('list',{name:'Other wholesale sellers'}).getByRole('listitem')
  await expect(maker.getByRole('link',{name:'Test coffee press, two-piece set'})).toHaveAttribute('href',searchFixture.manufacturers.offers[0].url)
  await expect(maker).toContainText(/USD\s*4\.80 per set/)
  await expect(maker).toContainText('20–49 (set)')
  await expect(maker.locator('dd').nth(1)).toHaveText('20 (set)')
  await expect(maker).toContainText('2 items per package')
  await expect(maker).toContainText('FOB Ningbo')
  await expect(maker).toContainText('does not cover the requested quantity of 1')
  await expect(maker.getByRole('link',{name:'Supplier lists itself as the manufacturer'})).toHaveAttribute('href',searchFixture.manufacturers.offers[0].manufacturerUrl)
  await expect(maker.locator('time')).toHaveAttribute('datetime',ts)
  await expect(wholesale).toContainText(/CNY\s*1\.3445 per piece/)
  await expect(wholesale).toContainText('China domestic')
  await expect(wholesale).toContainText('Factory status unconfirmed')
  await expect(wholesale).toContainText('2,000+ (piece)')
  await expect(factoryData.getByRole('link',{name:'Expired offer'})).toHaveCount(0)
  await expect(factoryData.getByRole('list',{name:'Factory price guides'})).toContainText('Above requested quantity')
  const factoryDelivery=data.getByRole('row').filter({has:page.getByRole('rowheader',{name:'Factory delivered price',exact:true})})
  await expect(factoryDelivery).toContainText('Portland, OR 97201')
  await expect(factoryDelivery).toContainText('Lowest of 2 verified offers for this variant')
  await expect(factoryDelivery).toContainText(/USD\s*16\.25/)
  await expect(factoryDelivery.getByText(/USD\s*0\.00/)).toHaveCount(2)
  await factoryDelivery.getByText('View delivery evidence',{exact:true}).click()
  await expect(factoryDelivery.getByRole('link',{name:'Purchase tax record'})).toHaveAttribute('href','https://factory.example/item/1')
  const shopifyData=data.getByRole('row').filter({has:page.getByRole('rowheader',{name:'Shopify retail listings',exact:true})})
  const shopifyProducts=searchFixture.competitors[0].listings
  await expect(shopifyData).toContainText('Store blocked the link check')
  await expect(data.getByRole('link',{name:/Another listing · .*Three-piece press/})).toHaveAttribute('href',shopifyProducts[1].url)
  for (const offer of shopifyProducts.slice(0,5)) {
    const link=shopifyData.getByRole('link',{name:offer.title,exact:true})
    await expect(link).toBeVisible()
    await expect(link).toHaveAttribute('href',offer.url)
    await expect(link.getByText('View product',{exact:true})).toBeVisible()
    await expect(shopifyData.getByRole('listitem').filter({has:page.getByRole('link',{name:offer.title,exact:true})})).toContainText('$'+Number(offer.price).toFixed(2))
  }
  await expect(shopifyData).toContainText('U.S. retail asking prices in USD, before shipping and tax.')
  await expect(shopifyData.locator('time').first()).toHaveAttribute('datetime',ts)
  await expect(shopifyData.getByRole('link',{name:shopifyProducts[5].title,exact:true})).toBeHidden()
  await shopifyData.getByText('1 more Shopify listing',{exact:true}).click()
  await expect(shopifyData.getByRole('link',{name:shopifyProducts[5].title,exact:true})).toHaveAttribute('href',shopifyProducts[5].url)
  await expect(data.getByRole('row',{name:/Destination retail asking price/})).toContainText('USD 24.00')
  await expect(offers.getByRole('row',{name:/Store Birch/})).toContainText('USD 27.00')
  assert.equal(priceRequests.length,1,'TradeLane keeps its early price check when the full report arrives')
  await expect(supplier).toContainText('$0.0083/piece')
  await expect(supplier).toContainText('Factory One')
  await expect(supplier).toContainText('Reported sales 0 (period unpublished)')
  await expect(supplier).toContainText('Reported sales 27 (Last 30 days)')
  await expect(prices.getByRole('link',{name:'View lowest price on AliExpress',exact:true}))
    .toHaveAttribute('href',searchFixture.supplier.listings[0].url)
  await expect(supplier.getByRole('link',{name:'Test press, two pieces'})).toHaveAttribute('href',searchFixture.supplier.listings[0].url)
  await expect(supplier.locator('time').first()).toHaveAttribute('datetime',listedAt)
  await expect(data.getByRole('row',{name:/^Lowest AliExpress price/})).toContainText('$16.00')
  const itemPicker=prices.getByRole('combobox',{name:'AliExpress lowest price by seller'})
  const inlinePicker=data.getByRole('combobox',{name:'Compare AliExpress item prices'})
  await expect(itemPicker).toBeVisible()
  await expect(inlinePicker).toBeVisible()
  await expect(itemPicker.locator('option')).toHaveCount(2)
  await expect(itemPicker.locator('option:checked')).toContainText('$16.00')
  await expect(prices.locator('.ali-item-picker')).toContainText('Manufacturer unconfirmed')
  await itemPicker.selectOption({index:1})
  await expect(inlinePicker).toHaveValue(searchFixture.supplier.listings[1].url)
  await expect(data.locator('.ali-picker-detail a')).toHaveAttribute('href',searchFixture.supplier.listings[1].url)
  await data.locator('.ali-item-picker').getByRole('button',{name:'Back to $16.00'}).click()
  await expect(itemPicker).toHaveValue(searchFixture.supplier.listings[0].url)
  await prices.locator('.ali-item-picker').screenshot({path:'test-results/ali-picker-desktop.png'})
  const shopifySummary=marketplace.getByRole('row').filter({has:page.getByRole('rowheader',{name:/Shopify/})})
  await expect(shopifySummary).toContainText('$2.00')
  await expect(marketplace.getByText('Press shop',{exact:true})).toBeVisible()
  await expect(shopifySummary).toContainText('Earlier observation')
  await expect(marketplace.getByRole('link',{name:'Three-piece press'})).toHaveAttribute('href','https://example.org/pack-3')
  await expect(marketplace.getByRole('link',{name:'Press variant 5'})).toBeVisible()
  await expect(marketplace.getByRole('link',{name:'Press variant 6'})).not.toBeVisible()
  await marketplace.getByText('1 more listing from Shopify',{exact:true}).click()
  await expect(marketplace.getByRole('link',{name:'Press variant 6'})).toBeVisible()
  await expect(marketplace.getByRole('link',{name:'Search AliExpress for Two-piece press'})).toHaveCount(0)
  await expect(prices.getByRole('link',{name:'Search eBay'})).not.toBeVisible()
  await prices.getByText('Other marketplaces (1)',{exact:true}).click()
  await expect(prices.getByText('Price feed awaiting connection.',{exact:true})).toBeVisible()
  await expect(prices.getByRole('link',{name:'Search eBay'})).toHaveAttribute('href',searchFixture.competitors[2].searchUrl)
  await expect(prices).not.toContainText('EBAY_CLIENT_ID')
  await expect(marketplace.getByText('Used featured offer $22.00')).toBeVisible()
  await expect(prices.getByText(/As an Amazon Associate/)).toBeVisible()
  await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth)).toBe(true)
  await prices.getByRole('button',{name:/Refresh marketplace prices/}).click()
  const productLeads=prices.getByRole('table',{name:'AliExpress product listings'})
  await audit.click()
  await expect(prices.getByRole('link',{name:'Browse AliExpress by price',exact:true})).toHaveAttribute('href',
    'https://www.aliexpress.us/w/wholesale-test-coffee-press.html?g=y&SearchText=test+coffee+press&sortType=price_asc')
  await expect(prices.getByRole('link',{name:'View lowest price on AliExpress',exact:true})).toHaveCount(0)
  await expect(prices.getByRole('link',{name:'Search AliExpress',exact:true})).toHaveCount(0)
  await expect(prices.getByText(/AliExpress Affiliate price feed is awaiting connection/)).toBeVisible()
  await expect(productLeads.getByRole('link',{name:'Open item on AliExpress: Travel coffee press',exact:true}))
    .toHaveAttribute('href','https://www.aliexpress.com/item/1005001234567890.html')
  await expect(productLeads.getByRole('link')).toHaveCount(1)
  await expect(prices.getByRole('link',{name:'AliExpress item 1234567891'})).not.toBeVisible()
  await prices.getByText('Other indexed links (2)',{exact:true}).click()
  await expect(prices.getByRole('link',{name:'AliExpress item 1234567892'})).toBeVisible()
  await expect(marketplace.getByRole('link',{name:'Search AliExpress for Two-piece press'})).toHaveAttribute('href',searchFixture.competitors[0].listings[0].supplierSearchUrl)
  await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth)).toBe(true)
  await expect(productLeads).not.toContainText('$')
  await expect(aliData.locator('a[href="https://www.aliexpress.com/item/1005001234567890.html"]')).toBeVisible()
  await expect(aliData).not.toContainText(/\$[\d,.]+|\bUSD\s+[\d,.]+/)
  await expect(aliData.locator(`a[href="${searchFixture.supplier.listings[0].url}"]`)).toHaveCount(0)
  await expect(aliData).not.toContainText('ALIEXPRESS_APP_KEY')
  const stores=data.getByRole('list',{name:'Store offers'})
  await expect(stores).toBeVisible()
  await expect(stores).toContainText('Press shop')
  await expect(stores).toContainText('$18.00')
  await expect(stores.getByRole('link',{name:'Two-piece press'})).toHaveAttribute('href','https://example.org/pack-2')
  await expect(stores.getByRole('link',{name:'Mainland China location'})).toHaveAttribute('href','https://example.org/contact')
  const cnRow=data.getByRole('row').filter({has:page.getByRole('rowheader',{name:'China stores'})})
  await expect(cnRow).toContainText('$22.95')
  await expect(cnRow).toContainText('sales tax $0.00')
  await expect(stores).not.toContainText('Factory One')
  await expect(factories).toHaveCount(0)
  await expect(factoryDelivery).toContainText('Portland, OR 97201 · Supplier minimum orders')
  const rankedMinimums=factoryDelivery.getByRole('list',{name:'Verified factory delivery'}).getByRole('listitem')
  await expect(rankedMinimums).toHaveCount(2)
  await expect(rankedMinimums.first()).toContainText('Lowest verified order total')
  await expect(rankedMinimums.first()).toContainText(/USD\s*480\.00/)
  await expect(rankedMinimums.first()).toContainText('40 pieces')
  await expect(rankedMinimums.first()).toContainText(/USD\s*12\.00/)
  await expect(rankedMinimums.last()).toContainText('100 pieces')
  await expect(rankedMinimums.last()).toContainText(/USD\s*700\.00/)
  await expect(rankedMinimums.last()).toContainText('Included in total')
  await expect(rankedMinimums.last()).not.toContainText(/USD\s*0\.00/)
  await expect(rankedMinimums.first()).not.toContainText('Reseller H')
  const resellerDelivery=factoryDelivery.getByRole('list',{name:'Reseller delivery alternatives'})
  await expect(resellerDelivery).toContainText(/USD\s*43\.00/)
  await expect(resellerDelivery).toContainText('1 listed package')
  const factoryGuides=factoryData.getByRole('list',{name:'Factory price guides'})
  await expect(factoryGuides).not.toContainText('Above requested quantity')
  await expect(factoryGuides.getByText(/Minimum 500 sets/)).toBeVisible()
  await expect(factoryGuides.getByText('Tier starts at 1,000 sets',{exact:true})).toBeHidden()
  await factoryGuides.getByText('Higher quantity price tiers (1)',{exact:true}).click()
  await expect(factoryGuides.getByText('Tier starts at 1,000 sets',{exact:true})).toBeVisible()
  await factoryDelivery.getByText('Factory offers with partial delivery data',{exact:true}).click()
  await expect(factoryDelivery.getByText('Not published for this shipment',{exact:true})).toBeVisible()
  await factoryDelivery.getByText('Published minimum orders (1)',{exact:true}).click()
  await expect(factoryDelivery.getByRole('link',{name:'Additional factory minimum'})).toHaveAttribute('href','https://factory.example/item/4')
  await expect(factoryDelivery).toContainText('50 pieces · Minimum order')
  await expect(factoryData.getByRole('link',{name:'Additional coffee press supplier'})).toBeVisible()
  await expect(factoryData).toContainText('Supplier lists itself as a trading company')
  await expect(factoryData.getByRole('link',{name:'Search wholesale suppliers'})).toHaveAttribute('href',searchFixture.manufacturers.searchUrl)
  await expect(shopifyData.getByRole('link',{name:shopifyProducts[0].title,exact:true})).toHaveAttribute('href',shopifyProducts[0].url)
  await expect(shopifyData.locator('a[href*="aliexpress."]')).toHaveCount(0)
  await aliData.getByText('Record an AliExpress listing price',{exact:true}).click()
  const noteUrl='https://www.aliexpress.us/item/1005001234567897.html'
  await aliData.getByLabel('Direct item URL',{exact:true}).fill(noteUrl)
  await aliData.getByLabel('Product or variant',{exact:true}).fill('Travel press · 350 mL')
  await aliData.getByLabel('Displayed item price (USD)',{exact:true}).fill('9.37')
  await aliData.getByLabel(/Price conditions/).fill('New-buyer price for the 350 mL variant')
  await aliData.getByRole('button',{name:'Save price note'}).click()
  const savedNote=aliData.getByRole('list',{name:'Saved AliExpress listing prices'}).getByRole('listitem')
  await expect(savedNote.getByRole('link',{name:'Travel press · 350 mL',exact:true})).toHaveAttribute('href',noteUrl)
  await expect(savedNote).toContainText('$9.37')
  await expect(savedNote).toContainText('Browser price note')
  await expect(savedNote).toContainText('New-buyer price for the 350 mL variant')
  await expect(prices).not.toContainText('$9.37')
  await expect(data.getByRole('row',{name:/^Full landed cost/})).not.toContainText('$9.37')
  await savedNote.getByRole('button',{name:'Remove price note for Travel press · 350 mL'}).click()
  await expect(savedNote).toHaveCount(0)
  await expect(data.getByRole('row',{name:/Destination retail asking price/})).toContainText('USD 24.00')
  await expect(offers.getByRole('row',{name:/Store Birch/})).toContainText('USD 27.00')
  await expect(prices).not.toContainText('ALIEXPRESS_APP_KEY')
  await expect(supplier).toHaveCount(0)
  assert.deepEqual(priceRequests,[{query:'Test coffee press',refresh:false,supplierOnly:false},{query:'Test coffee press',refresh:true,supplierOnly:false}])
  priceQueueBusy=3;hold=true
  await page.getByLabel('Follow-up question',{exact:true}).fill('Test coffee press')
  await page.getByRole('button',{name:'Analyze',exact:true}).click()
  await expect(prices.getByRole('status')).toContainText('Waiting for a price search slot')
  await audit.click({timeout:12000})
  await expect(supplier).toContainText('$16.00',{timeout:10000})
  hold=false
  await expect(page.getByRole('button',{name:'Send figures to calculator'})).toBeVisible()
  await expectSupplierListingsInProductData(data)
  assert.equal(priceRequests.length,6,'The price check recovers from several consecutive busy responses')
  // Two verified China sellers. The manufacturer wins sourcing priority
  // while the cheaper store wins the delivered comparison.
  const proofCN={checkedAt:ts,recordUrl:'https://factory.example/press',recordLocator:'CN shipping origin'}
  const qualifiedCN=(index,role,seller,price)=>({title:'Test coffee press',seller,role,price,checkedAt:ts,
    url:'https://www.aliexpress.us/item/325680123456789'+index+'.html',variant:'350 mL',sku:'120003450123'+index,
    shipsFromCountry:'CN',shippingPostalCode:'97201',shippingEstimate:2,duty:1,salesTax:0,total:price+3,
    shippingLocator:'Checkout',quantity:1,currency:'USD',marketplace:'AliExpress',
    storeLocation:{...proofCN,country:'CN',seller},dispatchEvidence:proofCN,taxEvidence:proofCN,dutyEvidence:proofCN,
    ...(role==='manufacturer'?{manufacturerEvidence:{...proofCN,manufacturer:seller,countryOfOrigin:'CN',manufacturerAddressCountry:'CN'}}:{})})
  const ordered=[qualifiedCN(1,'store','Test reseller',10),qualifiedCN(2,'manufacturer','Test maker',12)]
  const mainlandFixture={...searchFixture,supplier:{...searchFixture.supplier,
    chinaSourcing:{postalCode:'97201',quantity:1,offers:ordered,leads:[]},
    marketListings:[{title:'Test coffee press',url:'https://www.aliexpress.us/item/3256801234567895.html',
      seller:'Unconfirmed seller',price:3,checkedAt:ts,sourceMethod:'OneFindMe'}]}}
  await page.route('**/api/product-prices',route=>route.fulfill({json:mainlandFixture}),{times:1})
  await prices.getByRole('button',{name:/Refresh marketplace prices/}).click()
  const priority=data.getByRole('region',{name:'AliExpress mainland China suppliers'})
  await expect(priority).toContainText('$13.00 delivered')
  const lead=data.getByRole('row',{name:/^Lowest AliExpress price/})
  await expect(lead).toBeVisible()
  await expect(lead).toContainText('$10.00')
  await expect(lead).not.toContainText('$3.00')
  await expect(lead.getByRole('link',{name:'View matched item'})).toHaveAttribute('href',ordered[0].url+'?sku_id='+ordered[0].sku)
  await expect(lead.getByRole('link',{name:'View listing'})).toHaveCount(0)
  await lead.screenshot({path:'test-results/ali-lows-fixture.png'})
  await expect(priority.locator('li').first()).toContainText('Test maker')
  await expect(priority).not.toContainText('Unconfirmed seller')
  await expect(data.getByRole('row',{name:/^Competitor analysis/})).toContainText('Unconfirmed seller')
  await expect(prices.locator('.bp-lead')).toContainText('$15.00')
  await expect(prices.locator('.bp-lead')).toContainText('Test maker')
  await priority.screenshot({path:'test-results/china-priority-fixture.png'})
  // A price lookup can finish long before the report. Verify a checkout
  // survives the preliminary table being replaced by the research table.
  const matchedOption={...ordered[0],store:'Test reseller',sourceMethod:'Omkar',variant:'350 mL',
    priceBasis:'regular',shipsFrom:'China',sellerCountry:'CN',newShopper:false,expiresAt:'2026-12-08T19:00:00Z'}
  const checkoutFixture={...mainlandFixture,supplier:{...mainlandFixture.supplier,liveOptions:[matchedOption]}}
  await page.route('**/api/product-prices',route=>route.fulfill({json:checkoutFixture}),{times:2})
  hold=true
  await page.getByLabel('Follow-up question',{exact:true}).fill('Test coffee press')
  await page.getByRole('button',{name:'Analyze',exact:true}).click()
  const helper=data.getByRole('region',{name:'AliExpress checkout'})
  await helper.getByText('Check a copied summary instead').click()
  await helper.getByLabel('AliExpress order summary').fill([
    'Test reseller','Test coffee press','350 mL','$10.00','Import charges included','Shipping: $2.00',
    'Summary','Subtotal','$10.00','Shipping fee','$2.00','Total','$12.00'].join('\n'))
  await helper.getByRole('button',{name:'Check summary'}).click()
  await expect(helper).toContainText('$12.00')
  hold=false
  await expect(page.getByRole('button',{name:'Send figures to calculator'})).toBeVisible()
  await expect(helper).toContainText('Pasted summary')
  await expect(helper).toContainText('$12.00')
  await prices.getByRole('button',{name:/Refresh marketplace prices/}).click()
  await expect(helper).toContainText('Check a copied summary instead')
  await expect(helper).not.toContainText('Pasted summary')
  // One seller temporarily drops out of a live comparison. Neither a
  // partial result nor a transport failure should reset the chosen SKU.
  {
    const items=Array.from({length:5},(_,i)=>({
      url:'https://www.aliexpress.us/item/325680123457789'+i+'.html',store:'Store '+i,
      sku:'120003450124'+i,title:'Test coffee press',variant:'350 mL',price:10+i,currency:'USD',
      priceBasis:'regular',sourceMethod:'Omkar',shipsFrom:'China',sellerCountry:'CN',newShopper:false,
      checkedAt:ts,expiresAt:'2026-12-08T19:00:00Z'
    }))
    const unavailableOptions=['no-us-shipping','out-of-stock'].map((availabilityReason,i)=>({...items[0],
      url:'https://www.aliexpress.us/item/325680123458789'+i+'.html',store:'Restricted '+i,
      sku:'120003450130'+i,price:4+i,availabilityReason,comparisonOnly:true,available:false}))
    const snapshot=count=>({...searchFixture,market:'US',currency:'USD',supplier:{
      ...searchFixture.supplier,name:'AliExpress',listings:[],marketListings:[],storefrontOffers:[],
      chinaSourcing:{postalCode:'97201',quantity:1,offers:[],leads:[]},unavailableOptions,liveOptions:items.slice(0,count)}})
    const button=prices.getByRole('button',{name:/Refresh marketplace prices/})
    const top=prices.getByRole('combobox',{name:'AliExpress lowest price by seller'})
    const inline=data.getByRole('combobox',{name:'Compare AliExpress item prices'})
    const lowest=prices.getByRole('link',{name:'View lowest price on AliExpress',exact:true})
    const matched=data.getByRole('link',{name:'View matched item',exact:true})
    const regional=snapshot(2)
    regional.supplier.liveOptions=[{...items[0],sellerCountry:'HK',price:6.65},items[1],
      {...items[2],sellerCountry:'HK',variant:'500 mL',price:15.25}]
    regional.supplier.marketListings=[{...mainlandFixture.supplier.marketListings[0],price:49}]
    await page.route('**/api/product-prices',route=>route.fulfill({json:regional}),{times:1})
    await button.click()
    await expect(lowest).toBeVisible()
    for(const [index,cost] of [[0,'$6.65'],[2,'$15.25']]){
      const href=items[index].url+'?sku_id='+items[index].sku
      if(index)await prices.getByRole('combobox',{name:'Product variant',exact:true}).selectOption(href)
      await expect(lowest).toHaveAttribute('href',href)
      await expect(matched).toHaveAttribute('href',href)
      await expect(data.locator('.ali-minimum strong')).toHaveText(cost)
      await expect(prices.locator('.ali-minimum strong')).toHaveText(cost)
      await expect(prices.locator('.ali-minimum')).toContainText('Hong Kong store')
    }
    await prices.getByRole('combobox',{name:'Product variant',exact:true}).selectOption({index:0})
    const limited=snapshot(0)
    limited.supplier.optionCheck='free-limit'
    limited.supplier.marketListings=[{...regional.supplier.marketListings[0],price:7.35}]
    await page.route('**/api/product-prices',route=>route.fulfill({json:limited}),{times:1})
    await button.click()
    await expect(lowest).toHaveAttribute('href',limited.supplier.marketListings[0].url)
    await expect(data.locator('.ali-minimum strong')).toHaveText('$7.35')
    await expect(data.locator('.ali-minimum')).toContainText('Selected option unconfirmed')
    await expect(data.locator('.ali-minimum')).toContainText('free option lookup')
    await expect(matched).toHaveCount(0)
    await page.route('**/api/product-prices',route=>route.fulfill({json:snapshot(5)}),{times:1})
    await button.click()
    await expect(button).toBeEnabled()
    const selected=items[2].url+'?sku_id='+items[2].sku
    const disabled=data.locator('.ali-unavailable')
    await disabled.locator('summary').click()
    await expect(disabled).toContainText('Does not ship to the US')
    await expect(disabled).toContainText('Out of stock')
    await expect(disabled).toContainText('$4.00')
    await expect(disabled.locator('a').first()).toHaveAttribute('href',unavailableOptions[0].url+'?sku_id='+unavailableOptions[0].sku)
    await expect(top.locator('option')).toHaveCount(5)
    await disabled.locator('summary').click()
    await top.selectOption(selected)
    await expect(inline).toHaveValue(selected)
    let send
    const delayed=new Promise(resolve=>{send=resolve})
    await page.route('**/api/product-prices',async route=>{await delayed;await route.fulfill({json:snapshot(1)})},{times:1})
    await button.click()
    await expect(button).toBeDisabled()
    await expect(inline).toHaveValue(selected)
    send()
    await expect(button).toBeEnabled()
    await expect(inline.locator('optgroup[label="Recent checks · Item only"] option')).toHaveCount(4)
    await expect(top).toHaveValue(selected)
    await expect(data.locator('.ali-item-inline')).toContainText('Previously checked')
    await page.route('**/api/product-prices',route=>route.fulfill({status:503,json:{error:'Temporary error'}}),{times:1})
    await button.click()
    await expect(prices.getByRole('alert')).toContainText('Temporary error')
    await expect(inline).toHaveValue(selected)
    await top.selectOption({index:0})
  }
  // Include a more expensive item whose lower shipping makes it the winner.
  // The highest-price seller is listed first to avoid relying on feed order.
  const expiring='2026-12-08T18:11:40Z'
  const quotes=[{...ordered[0],shippingEstimate:9,total:20},
    {...ordered[1],shippingEstimate:1,total:14,expiresAt:expiring}].map(q=>({
      ...q,priceBasis:'regular',expiresAt:q.expiresAt||'2026-12-08T19:00:00Z'
    }))
  const scoped={...mainlandFixture,supplier:{...mainlandFixture.supplier,
    chinaSourcing:{...mainlandFixture.supplier.chinaSourcing,offers:quotes}}}
  await page.route('**/api/product-prices',route=>route.fulfill({json:scoped}),{times:1})
  await prices.getByRole('button',{name:/Refresh marketplace prices/}).click()
  const dropdown=helper.getByRole('combobox',{name:'Seller and option'})
  await expect(dropdown.locator('option')).toHaveCount(2)
  await expect(dropdown.locator('option:checked')).toContainText('$14.00 total')
  await expect(itemPicker.locator('option:checked')).toContainText('$14.00 total')
  await expect(prices.locator('.ali-charge-strip dd')).toHaveText(['$12.00','$1.00','$0.00','$1.00'])
  await expect(inlinePicker).toBeVisible()
  await expect(inlinePicker.locator('option:checked')).toContainText('Test maker')
  await expect(inlinePicker.locator('option:checked')).toContainText('China manufacturer')
  await prices.locator('.ali-item-picker').screenshot({path:'test-results/ali-picker-mobile.png'})
  await expect(helper).toContainText('2 of 2 ZIP totals verified')
  await expect(helper.getByRole('link',{name:'Test maker',exact:true})).toBeVisible()
  await expect(lead).toContainText('$14.00')
  await dropdown.selectOption({index:1})
  await expect(itemPicker.locator('option:checked')).toContainText('$20.00 total')
  await expect(data.locator('.ali-item-picker .ali-charge-strip dd')).toHaveText(['$10.00','$9.00','$0.00','$1.00'])
  await expect(helper).toContainText('$20.00')
  await expect(helper.getByRole('link',{name:'Test reseller',exact:true})).toBeVisible()
  await helper.getByRole('button',{name:'Return to automatic selection'}).click()
  await expect(dropdown.locator('option:checked')).toContainText('Test maker')
  await helper.screenshot({path:'test-results/ali-checkout-ranked-mobile.png'})
  await page.clock.setFixedTime(new Date('2026-12-08T18:11:41Z'))
  await page.evaluate(()=>window.dispatchEvent(new Event('focus')))
  await expect(dropdown.locator('option')).toHaveCount(1)
  await expect(dropdown.locator('option:checked')).toContainText('$20.00 total')
  await expect(inlinePicker.locator('option:checked')).toContainText('$20.00 total')
  await expect(helper).toContainText('1 of 1 ZIP totals verified')
  await page.clock.setFixedTime(new Date('2026-12-08T18:11:00Z'))
  await page.setViewportSize({width:1280,height:850})
  await page.goto(base)
  reply={kind:'trade',title:'Test coffee press',direction:'CN_US',checkedAt:ts,sections:[],sources:[],
    investmentContext:{candidates:[{name:'Test coffee press'}],selected:0},sourceScope:'aliexpress-only',
    answer:'Marketplace search',priceSearch:{query:'Test coffee press',supplierOnly:true}}
  hold=true
  await page.route('**/api/research',route=>route.fulfill({json:{id:'chat-price',status:'queued',priceSearch:reply.priceSearch}}))
  await page.getByLabel('Product or question',{exact:true}).fill('Check AliExpress only for Test coffee press')
  await page.getByRole('button',{name:'Analyze product'}).click()
  await prices.scrollIntoViewIfNeeded()
  await expect(supplier).toContainText('$16.00')
  await expect(marketplace).toHaveCount(0)
  await expect(page.locator('.chat-turn .job-status')).toBeVisible()
  hold=false
  const chatData=page.getByRole('region',{name:'Conversation'}).getByRole('table',{name:'Product data',exact:true})
  const aliChatData=await expectSupplierListingsInProductData(chatData)
  await expect(itemPicker).toBeVisible()
  await expect(chatData.getByRole('combobox',{name:'Compare AliExpress item prices'})).toBeVisible()
  await expect(chatData.getByRole('rowheader',{name:'Shopify retail listings',exact:true})).toHaveCount(0)
  await expect(chatData.getByRole('rowheader',{name:'Manufacturer sourcing',exact:true})).toHaveCount(0)
  await expect(chatData).not.toContainText(/Store Birch|Press shop|USD 24\.00/)
  assert.deepEqual(priceRequests.at(-1),{query:'Test coffee press',refresh:false,supplierOnly:true})
  assert.equal(priceRequests.length,7,'Chat keeps the early price check when its answer arrives')
  await prices.getByRole('button',{name:/Refresh marketplace prices/}).click()
  await expect(prices.getByText(/The product lookup timed out\. Browse AliExpress to see the current selection/)).toBeVisible()
  await expect(prices.getByRole('table',{name:'AliExpress product listings'})).toHaveCount(0)
  await expect(prices.getByRole('link',{name:'Search AliExpress',exact:true})).toBeVisible()
  await expect(prices.getByRole('link',{name:'View lowest price on AliExpress',exact:true})).toHaveCount(0)
  await expect(itemPicker).toHaveCount(0)
  await expect(aliChatData.locator(`a[href="${searchFixture.supplier.listings[0].url}"]`)).toHaveCount(0)
  await expect(aliChatData).not.toContainText(/\$[\d,.]+|\bUSD\s+[\d,.]+/)
  assert.equal(priceRequests.length,8,'Refreshing the supplier price updates both views with one request')
  const recordUrl='https://kubabu.com/item/1005888888888888/coffee-press/'
  const trackedPress={url:'https://www.aliexpress.com/item/1005888888888888.html',price:8.56,
    title:'Travel coffee press',referenceUrl:recordUrl,sourceMethod:'Kubabu',pageDate:ts.slice(0,10),checkedAt:ts,reportedOrders:317,reportedRating:4.7}
  await page.route('**/api/product-prices',route=>route.fulfill({json:{...searchFixture,
    supplier:{...searchFixture.supplier,status:'key missing',listings:[],manufacturerSearch:true,
      priceReferences:[trackedPress],linkChecks:{[trackedPress.url]:{linkStatus:'unconfirmed'}}}}}))
  await prices.getByRole('button',{name:/Refresh marketplace prices/}).click()
  const refs=aliChatData.getByRole('list',{name:'AliExpress price references'})
  await expect(refs).toContainText('$8.56')
  await expect(refs).toContainText('Price date unpublished')
  await expect(refs).toContainText('317 reported orders')
  await expect(refs).toContainText('Period and market unspecified')
  await expect(refs.getByRole('link',{name:/Travel coffee press/})).toHaveAttribute('href',trackedPress.url)
  await expect(refs.getByRole('link',{name:/Kubabu/})).toHaveAttribute('href',recordUrl)
  await expect(aliChatData).not.toContainText('The AliExpress Affiliate price connection is not active')
  const [cheap,documented]=searchFixture.supplier.listings
  const chinaMaker={...documented,manufacturerEvidence:{recordUrl:'https://factory.example/press',manufacturer:'Manufacturer D',
    recordLocator:'Manufacturer and offer seller',checkedAt:ts}}
  const badLink='https://www.aliexpress.com/item/1005999999999999.html'
  await page.route('**/api/product-prices',route=>route.fulfill({json:{...searchFixture,
    supplier:{...searchFixture.supplier,manufacturerSearch:true,manufacturerListings:[chinaMaker],
      listings:[{...cheap,url:badLink},cheap,documented],linkChecks:{[badLink]:{linkStatus:'dead'},
        [cheap.url]:{linkStatus:'blocked'},[documented.url]:{linkStatus:'responded',linkCheckedAt:ts}}}}}))
  await prices.getByRole('button',{name:/Refresh marketplace prices/}).click()
  await expect(aliChatData).toContainText('Lowest item price found $25.00')
  await expect(aliChatData.getByRole('link',{name:/Manufacturer D/})).toHaveAttribute('href','https://factory.example/press')
  await expect(prices.locator('a[href="'+badLink+'"]')).toHaveCount(0)
  await expect(aliChatData.locator('a[href="'+badLink+'"]')).toHaveCount(0)
  await expect(aliChatData.getByText('Test press, two pieces')).toBeHidden()
  await aliChatData.getByText(/Other listings · Manufacturer unconfirmed/).click()
  await expect(aliChatData.getByText(/Link check blocked/)).toBeVisible()
  await page.setViewportSize({width:390,height:820})
  await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth)).toBe(true)
  await page.route('**/api/product-prices',route=>route.fulfill({json:searchFixture}))
  await page.route('**/api/tradelane/research',route=>route.fulfill({json:{
    id:'failed-report',priceSearch:{query:'Test coffee press'}}}))
  await page.route('**/api/jobs/failed-report',route=>route.fulfill({json:{status:'error',error:'Research interrupted'}}))
  await page.goto(base+'/#product-analyst')
  await page.reload()
  await page.getByLabel('Product or question',{exact:true}).fill('Test coffee press')
  await page.getByRole('button',{name:'Analyze',exact:true}).click()
  await expect(page.getByText(/The full report could not finish/)).toBeVisible()
  await expectSupplierListingsInProductData(page.getByRole('table',{name:'Product data',exact:true}))
  // Expiry must refresh the price endpoint, never submit another chat job.
  await page.clock.install()
  const observed=await page.evaluate(()=>Date.now())
  const iso=seconds=>new Date(observed+seconds*1000).toISOString()
  const renewalCalls=[]
  const returning={state:'delivered',url:'https://www.aliexpress.us/item/3256801234511144.html',
    variant:'Two pieces',store:'Second coffee store',sku:'12000000000001111',price:18,
    shipping:2,tax:0,duty:1.35,total:21.35,postalCode:'97201',checkedAt:iso(1198),expiresAt:iso(2400)}
  const promo={url:cheap.url,title:cheap.title,price:11.09,shipping:0,store:'Coffee maker',
    variant:'Two pieces',city:'Portland',newShopper:true,checkedAt:iso(-3530),expiresAt:iso(70)}
  const refreshed={url:cheap.url,title:cheap.title,listingId:'1005001234567891',
    price:18.95,sourceMethod:'DipScout',referenceUrl:'https://dipscout.com/products/1005001234567891',
    observedAt:iso(-300),checkedAt:iso(71),comparisonOnly:true}
  await page.route('**/api/product-prices',route=>{
    renewalCalls.push(route.request().postDataJSON())
    const initial=renewalCalls.length===1
    const later=renewalCalls.length>2
    return route.fulfill({json:{...searchFixture,nextRefreshAt:iso(initial?120:later?2400:1200),
      supplier:{...searchFixture.supplier,listings:[],...(initial?{storefrontOffers:[promo]}:
        {refreshStatus:'expired',lastObservedOffers:[promo],
         ...(later?{alternativeSellers:{postalCode:'97201',quantity:1,
           groups:[{variant:returning.variant,offers:[returning]}]}}:{}),listingPriceChecks:[
          later?{...refreshed,price:19.56,observedAt:iso(1198)}:refreshed]})}}})
  })
  const productTable=page.getByRole('table',{name:'Product data',exact:true})
  await prices.getByRole('button',{name:/Refresh marketplace prices/}).click()
  await expect(productTable).toContainText('Lowest observed subtotal · $11.09')
  await expect(prices.locator('.mp-head')).toContainText('Next automatic check')
  await expect(prices.locator('.mp-head time').last()).toHaveAttribute('datetime',promo.expiresAt)
  await page.evaluate(()=>Object.defineProperty(document,'hidden',{value:true,configurable:true}))
  await page.clock.fastForward(73000)
  await expect(prices).toContainText('Prices will recheck when this view is open and online.')
  await expect(page.getByText('$11.09',{exact:true})).toHaveCount(0)
  assert.equal(renewalCalls.length,1,'The hidden tab must not start a refresh')
  await page.evaluate(()=>{
    delete document.hidden
    document.dispatchEvent(new Event('visibilitychange'))
    window.dispatchEvent(new Event('online'))
  })
  const freshCheck=productTable.getByRole('region',{name:'AliExpress listing price checks'})
  await expect(freshCheck).toContainText('$18.95')
  await expect(freshCheck.getByRole('link',{name:'DipScout'})).toHaveAttribute('href',refreshed.referenceUrl)
  await expect(freshCheck.locator('time')).toHaveAttribute('datetime',refreshed.observedAt)
  await expect(productTable).toContainText('The last store check expired.')
  await expect(productTable.getByText('$11.09',{exact:true})).toBeHidden()
  await expect(productTable).not.toContainText('Lowest observed subtotal')
  await productTable.getByText('Expired offers (1)').click()
  await expect(productTable.getByText('$11.09',{exact:true})).toBeVisible()
  assert.equal(renewalCalls.length,2,'Visibility and online events must share one refresh')
  assert.deepEqual(renewalCalls[1],{query:'Test coffee press',refresh:true,supplierOnly:false})
  await expect(prices.locator('.mp-head time').last()).toHaveAttribute('datetime',iso(1200))
  await page.clock.fastForward(1140000)
  const comparison=productTable.getByRole('region',{name:'AliExpress regular price comparison'})
  await expect(comparison).toContainText('Lowest confirmed delivery total · $21.35')
  await expect(comparison).toContainText('$0.00 tax · $1.35 duty')
  await expect(comparison.getByRole('link',{name:returning.store})).toHaveAttribute('href',returning.url)
  await productTable.getByText('Price history and other listings').click()
  await expect(freshCheck).toContainText('$19.56')
  await expect(freshCheck).not.toContainText('$18.95')
  assert.equal(renewalCalls.length,3,'Active views update once at the server deadline without any user interaction')
  await page.getByRole('button',{name:'New topic'}).click()
  await expect(page.getByRole('table',{name:'Product data',exact:true})).toHaveCount(0)
  await page.clock.fastForward(1300000)
  assert.equal(renewalCalls.length,3,'A cleared topic does not recheck its former product')
  assert.deepEqual(errors,[])
  console.log('PASS TradeLane desktop, mobile dark mode, follow-up, consent, citation age, stop, calculator, both routes, competitor coverage and live-price UI with refresh and supplier-only chat (fixture responses).')
} finally {await browser?.close();await new Promise(resolve=>server.close(resolve))}
