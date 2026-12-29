// node tests/alibaba-coverage-live.mjs https://app.example ["product name" ...]
// Use --dry-run to check the response and link assertions without opening a site.
import assert from 'node:assert/strict'
import {existsSync} from 'node:fs'
import {chromium,expect} from '@playwright/test'
import Decimal from 'decimal.js'
import {aliPriceHighlights} from '../src/aliPriceHighlights.js'
import {wholesaleComparison} from '../src/wholesaleComparison.js'

const [target,...names]=process.argv.slice(2)
const products=names.length ? names : [
  'ceramic mugs','wireless earbuds?','12V LED strip, 5m','zip ties',
  'mechanical keyboard','packing cubes','makeup wipes',
]
const normalized=value=>String(value||'').toLowerCase().replace(/[?!,]+/g,' ').replace(/\s+/g,' ').trim()
const usd=new Intl.NumberFormat('en-US',{style:'currency',currency:'USD',maximumFractionDigits:4})
const cost=value=>Number.isFinite(value)&&value>=0

function checkOffer(row,requested){
  const {unitPrice,minPrice,maxPrice,moq,unit,quantity,goodsTotal,shipping,countryFreight,tax,duty,total,estimatedTotal}=row
  const link=new URL(row.url)
  const match=link.href.match(/^https:\/\/(?:www\.)?alibaba\.com\/product-(?:detail|introduction)\/[\w.~-]*_(\d{6,22})\.html\/?$/)
  assert.ok(match&&match[1]===String(row.listingId),'Bad Alibaba product link or ID')
  assert.equal(row.currency,'USD')
  assert.ok(Number.isSafeInteger(moq)&&moq>0&&unit,'Invalid MOQ or unit')
  assert.equal(quantity,Math.max(moq,requested),'Wrong wholesale quantity')
  if(unitPrice==null){
    assert.ok(cost(minPrice)&&minPrice>0&&cost(maxPrice)&&maxPrice>=minPrice,'Missing unit price or range')
    assert.ok([goodsTotal,total,estimatedTotal].every(v=>v==null),'A range cannot establish a total')
  }else{
    assert.ok(cost(unitPrice)&&unitPrice>0&&cost(goodsTotal),'Invalid unit price or goods cost')
    assert.equal(goodsTotal,new Decimal(unitPrice).times(quantity).toDecimalPlaces(2,Decimal.ROUND_HALF_UP).toNumber())
  }
  if(estimatedTotal!=null){
    assert.ok([countryFreight,tax,estimatedTotal].every(cost)&&row.tariffFlag&&row.taxUrl,'Incomplete estimate')
    assert.equal(row.freightQuantity,quantity)
    assert.equal(row.freightUnit,unit)
    assert.equal(estimatedTotal,new Decimal(goodsTotal).plus(countryFreight).plus(tax).toNumber())
  }
  const rate=countryFreight??row.freightReference
  if(row.scenarioTotal!=null || row.beforeDuty!=null){
    assert.ok(row.total==null && cost(rate) && cost(tax) && row.taxUrl && !row.conflictingFreight)
    assert.equal(row.tariffFlag,row.scenarioTotal!=null)
    assert.equal(row.scenarioTotal??row.beforeDuty,new Decimal(goodsTotal).plus(rate).plus(tax).toNumber())
  }
  if(row.dutyScenario){
    assert.equal(row.dutyScenario.total,new Decimal(row.beforeDuty).plus(row.dutyScenario.duty).toNumber())
    assert.match(row.dutyScenario.lineUrl,/^https:\/\/hts\.usitc\.gov\/search\?query=/)
  }
  if(row.matchIssue){
    assert.equal(row.scope,'reference')
    assert.ok(!row.checkoutVerified&&total==null&&estimatedTotal==null&&row.dutyScenario==null)
  }
  if(row.shippingIncluded){
    assert.ok(row.taxIncluded&&row.dutyIncluded&&shipping==null&&tax===0&&total>=goodsTotal)
    assert.equal(row.deliveryEvidence.length,4)
  }else if(total!=null||row.scope==='delivered'){
    assert.ok([shipping,tax,total].every(cost)&&(row.dutyIncluded?(duty==null||duty===0):cost(duty)),'Incomplete delivery')
    assert.equal(total,new Decimal(goodsTotal).plus(shipping).plus(tax).plus(row.dutyIncluded?0:duty).toNumber())
  }
  return link.href
}

async function checkOfferRows(row,offers){
  const cards=row.locator('.wholesale-offer')
  await expect(cards).toHaveCount(offers.length)
  const groups=await row.locator('.wholesale-group').all()
  for(const group of groups){
    await expect(group.locator('.wholesale-offer').first()).toBeHidden()
    await group.locator('summary').first().click()
  }
  for(const offer of offers){
    const card=row.locator('.wholesale-offer[data-listing-id="'+offer.listingId+'"]')
    const {unitPrice,minPrice,maxPrice,moq,unit,goodsTotal}=offer
    const price=unitPrice!=null?usd.format(unitPrice):usd.format(minPrice)+(minPrice===maxPrice?'':'–'+usd.format(maxPrice))
    await expect(card.locator('strong').first()).toHaveText(price)
    await expect(card).toContainText('MOQ '+moq.toLocaleString('en-US')+' '+unit)
    if(offer.matchIssue)await expect(card).toContainText('excluded from exact matches')
    const link=card.locator('a').first()
    await expect(link).toHaveAttribute('href',offer.url)
    await expect(link).toBeVisible()
    const line=label=>card.locator('.wholesale-line').filter({hasText:label})
    if(goodsTotal!=null)await expect(line('Goods for').locator('b')).toHaveText(usd.format(goodsTotal))
    if(offer.scope==='delivered')await expect(line('Delivered to '+offer.postalCode).locator('strong')).toHaveText(usd.format(offer.total))
    if(offer.estimatedTotal!=null&&offer.scope!=='reference')await expect(line('Estimated US total').locator('b')).toHaveText(usd.format(offer.estimatedTotal))
    if(offer.beforeDuty!=null)await expect(line('Estimate before duty').locator('b')).toHaveText(usd.format(offer.beforeDuty))
    if(offer.dutyScenario)await expect(line('If duty is extra').locator('b')).toHaveText(usd.format(offer.dutyScenario.total))
    if(offer.scenarioTotal!=null)await expect(line('If the listed tariff').locator('b')).toHaveText(usd.format(offer.scenarioTotal))
  }
  for(const group of groups)await group.locator('summary').first().click()
}

function logPrices(body){
  const {alibaba,supplier,customs}=body
  const pricing=aliPriceHighlights(supplier,Date.now(),customs)
  const {item,advertised,delivery,promo,dated,storeOptions,specials,deliveryOptions}=pricing
  const compare=wholesaleComparison(body,pricing)
  const lead=deliveryOptions?.find(r=>r.url===storeOptions?.[0]?.url)
  const scan=supplier.deliverySearch||{}
  assert.ok(!('_detailVisited' in supplier)&&!('_detailMerchants' in supplier),'Private lookup bookkeeping leaked')
  const checked={aliAttempts:(supplier.detailAttempts||0)+(scan.alternativeListings||0),
    aliDdp:supplier.ddpSearch,b2bDdp:alibaba?.ddpSearch,extraDdp:scan.ddpAdditionalRead,
    choice:supplier.choiceSearch,extraChoice:scan.choiceAdditionalRead,
    aliListings:(supplier.detailRead||0)+(scan.alternativeRead||0),aliStores:scan.allDetailStores??supplier.detailStores,
    aliDutySkus:scan.skuIdsSearched,aliDutyListings:scan.itemIdsSearched,aliTermsPages:scan.linkedPagesAttempted,
    b2bAttempts:alibaba?.detailAttempts,b2bListings:alibaba?.detailChecks,b2bStores:alibaba?.sellersChecked,
    b2bTerms:alibaba?.publishedChecks,partial:alibaba?.pricingIncomplete,verified:compare.verifiedStores}
  assert.ok(checked.aliAttempts<=12&&(!checked.b2bAttempts||checked.b2bAttempts<=12),'Unexpected seller lookup count')
  return {
    checked,
      dutyPaid:compare.dutyPaid&&{market:compare.dutyPaid.market,total:compare.dutyPaid.offer.total,
        seller:compare.dutyPaid.offer.seller,url:compare.dutyPaid.offer.url},
    selected:deliveryOptions?.slice(0,12).map(r=>({seller:r.seller,variant:r.variant,price:r.price,
      shipping:r.shipping,tax:r.dutyReview?.tax,coverage:r.dutyReview?.status,kind:r.delivery?.kind,url:r.url,
      service:r.shippingMethod,pc:r.dutyReview?.desktopCheck??r.desktopCheck,mobile:r.dutyReview?.publicCheck??r.publicCheck,
      policy:r.dutyReview?.routePolicy})),
    lowestConfirmed:[compare.lowest.ali,compare.lowest.alibaba].map(r=>r?.total??null),
    zip:compare.postalCode,requested:compare.quantity,expandedSearch:alibaba?.discoveryTerm,checkoutWinner:compare.checkout.winner,
    checkoutAli:compare.checkout.lowest.ali?.total,checkoutAlibaba:compare.checkout.lowest.alibaba?.total,
    missingSelectors:alibaba?.offers?.filter(r=>r.matchIssue).map(r=>r.matchIssue),
    distinctAliStores:[...new Set((storeOptions||[]).map(r=>r.seller))].length,
    pricingStatus:alibaba?.pricingStatus??'missing',offerCount:alibaba?.offers?.length||0,
    offers:alibaba?.offers?.slice(0,2).map(({scope,title,variant,referenceReason,unitPrice,minPrice,maxPrice,moq,quantity,unit,goodsTotal,
      shipping,countryFreight,freightReference,tax,tariffFlag,duty,estimatedTotal,total,url,scenarioTotal,beforeDuty,dutyScenario})=>({scope,title,variant,referenceReason,unitPrice,minPrice,maxPrice,
        moq,quantity,unit,goodsTotal,shipping,countryFreight,freightReference,tax,tariffFlag,duty,estimatedTotal,total,url,scenarioTotal,beforeDuty,dutyScenario})),
    ali:{item:item?.price,store:storeOptions?.[0]?.price,advertised:advertised?.price,promo:promo?.price??specials?.[0]?.price,dated:dated?.price,
      kind:delivery?.kind,price:delivery?.price,shipping:delivery?.shippingEstimate,tax:delivery?.salesTax,
      duty:delivery?.duty,total:delivery?.total,subtotal:delivery?.subtotal,storeUrl:storeOptions?.[0]?.url,adUrl:advertised?.url,
      variant:storeOptions?.[0]?.variant,leadShipping:lead?.shipping,leadDuty:lead?.dutyReview?.duty,
      leadTax:lead?.dutyReview?.tax,leadTotalIfCharged:lead?.dutyReview?.withDuty}
  }
}

function checkResponse(product,body){
  const expected=normalized(product)
  assert.ok(expected)
  assert.equal(normalized(body.query),expected,'Product name or variant changed in price lookup')
  assert.equal(body.supplier?.name,'AliExpress','AliExpress must remain the primary source')
  const {alibaba}=body
  assert.ok(alibaba?.searchUrl,'Missing Alibaba search link')
  const search=new URL(alibaba.searchUrl)
  assert.equal(search.origin,'https://www.alibaba.com')
  assert.equal(search.pathname,'/trade/search')
  assert.ok(!search.username&&!search.password)
  assert.deepEqual(search.searchParams.getAll('SearchText').map(normalized),[expected],'Wrong Alibaba search term')
  assert.ok(Array.isArray(alibaba.links),'Missing Alibaba item links array')
  const items=alibaba.links.map(({url})=>{
    const link=new URL(url)
    assert.ok(link.protocol==='https:' && !link.username && !link.password && !link.port &&
      /(^|\.)alibaba\.com$/.test(link.hostname) && link.pathname!==search.pathname,'Unexpected Alibaba item URL')
    return link.href
  })
  const offers=(alibaba.offers||[]).map(row=>checkOffer(row,alibaba.quantity??1))
  return [search.href,...items,...offers]
}

function checkAnchors(required,actual){
  for(const href of required)assert.ok(actual.includes(href),'Missing Product data link '+href)
}

if(target==='--dry-run'){
  for(const name of products){
    const query=normalized(name)
    const searchUrl='https://www.alibaba.com/trade/search?SearchText='+encodeURIComponent(query)
    const links=[{url:'https://www.alibaba.com/product-detail/test_123456.html'}]
    const data={query,supplier:{name:'AliExpress'},alibaba:{searchUrl,links}}
    const offer={...links[0],listingId:'123456',moq:10,quantity:10,unit:'piece',unitPrice:1.245,
      currency:'USD',goodsTotal:12.45,scope:'tier'}
    const estimate={...offer,countryFreight:3,freightQuantity:10,freightUnit:'piece',tax:0,taxUrl:'https://example.org/',
      tariffFlag:true,estimatedTotal:15.45}
    const delivered={...offer,scope:'delivered',shipping:3,tax:0,duty:1,total:16.45}
    checkOffer(estimate,1)
    checkOffer(delivered,1)
    checkOffer({...offer,scope:'range',unitPrice:null,goodsTotal:null,minPrice:1,maxPrice:2},1)
    for(const invalid of [{...offer,moq:0},{...offer,unitPrice:null},{...offer,goodsTotal:1},
      {...offer,listingId:'invalid'},{...estimate,estimatedTotal:12.45},{...delivered,total:15.45}]){
      assert.throws(()=>checkOffer(invalid,1))
    }
    const required=checkResponse(name,data)
    checkAnchors(required,[links[0].url,searchUrl])
    assert.throws(()=>checkAnchors(required,[searchUrl]))
    assert.throws(()=>checkResponse(name,{...data,alibaba:{links,searchUrl:searchUrl+'-wrong'}}))
    assert.throws(()=>checkResponse(name,{...data,alibaba:{searchUrl,links:[{url:'https://alibaba.com.invalid/' }]}}))
    checkAnchors(checkResponse(name,{...data,alibaba:{searchUrl,links:[]}}),[searchUrl])
  }
  console.log('PASS offline response, wholesale prices, totals and link checks for',products.length,'names. No live requests.')
  process.exit(0)
}

assert.match(target||'',/^https:\/\/[^/?#@]+\/?$/,'Supply an HTTPS app origin or --dry-run')
const origin=new URL(target).origin
const chrome='C:/Program Files/Google/Chrome/Application/chrome.exe'
const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_PATH||(existsSync(chrome)?chrome:undefined)})
const failures=[]
try{
  for(const name of products){
    // Each context starts with no saved topic, previous job, cookies or consent.
    const context=await browser.newContext({serviceWorkers:'block',reducedMotion:'reduce',
      viewport:process.env.MOBILE==='1'?{width:390,height:860}:{width:1366,height:940}})
    const page=await context.newPage()
    const errors=[]
    const report={product:name}
    let guarded=false
    try{
      page.on('pageerror',error=>errors.push(error.message))
      await context.route('**/*',async route=>{
        const req=route.request()
        const url=new URL(req.url())
        if(url.origin!==origin)return route.abort()
        if(url.pathname==='/api/tradelane/research'){
          const input=req.postDataJSON()
          if(input.allowExternalAi!==false || input.previousJobId || input.query!==name){
            errors.push('Blocked external AI, reused topic or unexpected prompt')
            return route.abort()
          }
          guarded=true
        }
        return route.continue()
      })
      await page.goto(origin+'/#product-analyst')
      await page.getByLabel('Product or question',{exact:true}).fill(name)
      const prices=page.waitForResponse(r=>new URL(r.url()).pathname==='/api/product-prices' &&
        r.request().method()==='POST' && r.status()!==429,{timeout:120000})
      const alert=page.getByRole('alert').first()
      const failed=alert.waitFor({state:'visible',timeout:120000}).then(async()=>{
        throw Error((await alert.innerText()).slice(0,240))
      })
      const result=Promise.race([prices,failed])
      result.catch(()=>{}) // The context can close if the button itself fails.
      await page.getByRole('button',{name:'Analyze',exact:true}).click()
      const response=await result
      assert.ok(guarded,'Missing local-only research request')
      assert.equal(response.status(),200,'Product prices endpoint failed')
      const body=await response.json()
      const supplier=body.supplier||{}
      Object.assign(report,{query:body.query,aliExactSkus:supplier.liveOptions?.length||0,
        aliIndexedLinks:supplier.links?.length||0,aliAds:supplier.marketListings?.length||0,
        aliStatus:supplier.status,alibabaLinks:body.alibaba?.links?.length,alibabaStatus:body.alibaba?.status,
        productLinks:body.alibaba?.links?.filter(x=>x.kind==='listing').length,
        suppliers:body.alibaba?.links?.filter(x=>x.kind==='supplier').length})
      const required=checkResponse(products.length===1&&process.env.EXPECT_QUERY||name,body)
      Object.assign(report,logPrices(body))
      if(process.env.EXPECT_SINGLE==='1')assert.equal(report.requested,1,'Pack size was interpreted as order quantity')
      if(process.env.EXPECT_QUANTITY)assert.equal(report.requested,Number(process.env.EXPECT_QUANTITY),'Unexpected order quantity')
      if(process.env.PORTLAND_TEST==='1')assert.equal(report.zip,'97201')
      if(process.env.REQUIRE_PRICES==='1'){
        assert.ok(body.alibaba.offers?.length>0,'No matching Alibaba price and MOQ records returned')
      }
      const row=page.getByRole('region',{name:'Latest research result'})
        .getByRole('table',{name:'Product data',exact:true}).locator('tr[data-marketplace="alibaba"]')
      await expect(row).toBeVisible({timeout:20000})
      if(process.env.PORTLAND_TEST==='1'){
        await expect(row.locator('.wholesale-comparison')).toContainText('ZIP 97201')
        if(!report.checkoutWinner)await expect(row.locator('[data-winner]')).toHaveCount(0)
        if(/\bUS plug\b/i.test(name))await expect(row.locator('.wholesale-comparison')).toContainText('US plug')
      }
      if(process.env.CHECK_SELLERS==='1'){
        const summary=row.locator('.seller-checks summary')
        await expect(summary).toBeVisible()
        const {aliStores,b2bStores}=report.checked
        if(aliStores!=null)await expect(summary).toContainText('AliExpress '+aliStores)
        if(b2bStores!=null)await expect(summary).toContainText('Alibaba.com '+b2bStores)
        await summary.click()
        await expect(row.locator('.seller-checks')).toContainText('verified total')
        if(process.env.CHECK_DDP==='1'){
          const {aliDdp,b2bDdp}=report.checked
          assert.ok(aliDdp&&b2bDdp,'Missing targeted search on one or both marketplaces')
          for(const [market,check] of [['AliExpress',aliDdp],['Alibaba.com',b2bDdp]]){
            await expect(row.locator('[data-ddp-source="'+market+'"]')).toBeVisible()
            assert.ok(Number.isInteger(check.candidates)&&check.candidates>=0)
          }
          if(report.dutyPaid)await expect(row.locator('[data-paid-source]')).toContainText(usd.format(report.dutyPaid.total))
          else await expect(row.locator('[data-paid-source]')).toHaveCount(0)
        }else await summary.click()
          if(process.env.CHECK_ROUTE==='1'){
            const policy=report.selected?.find(s=>s.url===report.ali.storeUrl)?.policy
            assert.ok(policy,'Missing service check on the leading offer')
            const route=row.locator('.ali-route-policy').first()
            await expect(route).toBeVisible()
            await expect(route).toContainText(policy.code)
            await expect(route.locator('a')).toHaveAttribute('href',policy.recordUrl)
            await expect(route).toContainText(policy.listed?'lists this service':'doesn’t list this service')
          }
          if(process.env.CHECK_ALTERNATIVES==='1'){
            assert.ok(report.checked.choice,'Missing Choice seller search')
            await expect(row.locator('[data-choice-check]')).toBeVisible()
            report.otherServiceSellers=await row.locator('[data-route-seller]').evaluateAll(nodes=>
              nodes.map(n=>({seller:n.dataset.routeSeller,url:n.querySelector('a').href})))
            for(const option of report.otherServiceSellers){
              const found=report.selected.find(r=>r.url===option.url&&r.seller===option.seller)
              assert.ok(found?.policy?.listed && found.coverage==='unknown','Unrelated or unlisted alternative')
            }
          }
          const terms=row.locator('.supplier-terms')
          if(await terms.count()){
            await terms.locator('summary').click()
            await expect(terms).toContainText('SKU ')
            if(process.env.CHECK_TERMS==='1')await expect(terms).toContainText('Desktop listing')
            assert.doesNotMatch(await terms.innerText(),/token=|sellerId=|key=/i)
          }else if(process.env.CHECK_TERMS==='1'&&!report.lowestConfirmed[0]){
            assert.fail('No detailed seller evidence for the selected AliExpress option')
          }
      }
      await expect(row.locator('a').filter({visible:true}).first()).toBeVisible()
      const links=row.locator('a[href]')
      await expect(async()=>{
        const visible=await links.filter({visible:true}).evaluateAll(nodes=>nodes.map(a=>a.href))
        checkAnchors(required.slice(0,1),visible)
        checkAnchors(required,await links.evaluateAll(nodes=>nodes.map(a=>a.href)))
      }).toPass({timeout:5000})
      const offers=body.alibaba.offers||[]
      if(offers.length){
        await expect(row.locator('.wholesale-product')).toContainText(body.query)
        const current=row.locator('.wholesale-totals [data-basis]').first()
        if(await current.count())report.displayedBasis=await current.getAttribute('data-basis')
        assert.ok(await row.evaluate(el=>el.getBoundingClientRect().right<=innerWidth+1),'Offer table exceeds screen width')
        await checkOfferRows(row,offers)
      }
      if (process.env.CAPTURE_ROW==='1') {
        const key=name.replace(/[^a-z0-9]/gi,'-').slice(0,48)
        await row.screenshot({path:'test-results/wholesale-'+key+'.png',timeout:6000})
        console.log('Sample',name,offers[0]?.url||body.alibaba.links[0]?.url||body.alibaba.searchUrl)
      }
      assert.deepEqual(errors,[])
      console.log('PASS',JSON.stringify(report))
    }catch(error){
      failures.push(name)
      console.error('FAIL',JSON.stringify(report),...errors,error.message.slice(0,600))
    }finally{
      await context.close()
    }
  }
}finally{await browser.close()}
if(failures.length){
  console.error('Failed names:',failures.join(' | '))
  process.exitCode=1
}
