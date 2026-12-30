// Exercise a clean, local-AI-only session against the installed app.
// Run with the HTTPS app origin and one or more product names.
import assert from 'node:assert/strict'
import {existsSync} from 'node:fs'
import {chromium,expect} from '@playwright/test'

const [origin,...names]=process.argv.slice(2)
assert.match(origin,/^https:\/\/[\w.-]+$/)
assert.ok(names.length)
const chrome='C:/Program Files/Google/Chrome/Application/chrome.exe'
const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_PATH||(existsSync(chrome)?chrome:undefined)})
const usd=new Intl.NumberFormat('en-US',{style:'currency',currency:'USD'})
try{
  for(const [i,name] of names.entries()){
    const mobile=i%2===1
    const context=await browser.newContext({serviceWorkers:'block',reducedMotion:'reduce',
      viewport:mobile?{width:390,height:850}:{width:1366,height:940}})
    const page=await context.newPage()
    const errors=[]
    page.on('pageerror',e=>errors.push(e.message))
    await context.route('**/*',route=>{
      const url=new URL(route.request().url())
      if(url.origin!==origin)return route.abort()
      if(url.pathname==='/api/tradelane/research'&&route.request().postDataJSON().allowExternalAi!==false)
        return route.abort()
      return route.continue()
    })
    const watch=()=>page.waitForResponse(r=>r.url()===origin+'/api/product-prices'&&r.status()!==429,{timeout:110000})
    async function check(response,phase){
      assert.equal(response.status(),200)
      const data=await response.json()
      const source=data.supplier
      assert.ok(!source.detailAttempts&&!source.liveOptions?.some(r=>r.sourceMethod==='Omkar'))
      assert.ok(!('_catalogStores' in source))
      const {additionalAds,...scan}=source.deliverySearch||{}
      console.log(JSON.stringify({phase,scan,verified:source.chinaSourcing?.offers?.filter(r=>r.total).length}))
      const quote=data.customs?.tracked
      console.log(JSON.stringify({name,phase,postal:data.customs?.postalCode||source.chinaSourcing?.postalCode,
        skus:source.skuChecks?.map(r=>[r.sku,r.variant,r.price,source.linkChecks?.[r.url]?.linkStatus]),
        ads:source.marketListings?.map(r=>[r.listingId,r.price]),shipping:quote?.shipping,tax:quote?.tax,
        duty:quote?.duty,dutyStatus:quote?.dutyStatus,subtotal:quote?.beforeSeparateDuty,
        withDuty:quote?.withDuty,hts:quote?.hts,rate:quote?.rate,components:quote?.components}))
      const region=page.getByRole('region',{name:'Latest research result'})
      const card=region.locator('.market-prices .ali-minimum')
      const table=region.locator('.product-data .ali-minimum')
      await expect(card).toBeVisible({timeout:20000})
      await expect(table).toBeVisible({timeout:20000})
      const kind=await card.getAttribute('data-price-kind')
      const lead=table.locator('xpath=ancestor::tr[1]')
      await lead.screenshot({path:'test-results/ali-minimum-'+i+'-'+phase+'.png'})
      const rows=kind==='tracked'?source.skuChecks:kind==='item'?[...source.liveOptions||[],...source.chinaSourcing?.offers||[]]:
        [...source.marketListings||[],...source.listings||[],...source.deliverySearch?.additionalAds||[]]
      const href=await card.locator(':scope > a').getAttribute('href')
      const selected=rows.find(r=>r.url===href||r.sku&&r.url+'?sku_id='+r.sku===href)
      assert.ok(selected,'The price and link must come from one AliExpress record')
      if(process.env.EXPECT_TRACKED==='1'){
        assert.equal(kind,'tracked')
        assert.equal(data.customs?.postalCode,'97201')
        assert.equal(data.customs?.quantity,1)
        assert.equal(quote?.sku,selected.sku)
        assert.equal(quote?.option,selected.variant)
        assert.equal(quote?.seller,selected.store)
        assert.equal(quote?.shipping,selected.countryShipping)
        assert.equal(quote?.tax,0)
        assert.equal(quote?.dutyStatus,'unknown')
        assert.ok(Number.isFinite(quote?.withDuty))
        assert.equal(Math.round(quote.withDuty*100),Math.round((selected.price+quote.shipping+quote.tax+quote.duty)*100))
      }
      if(kind==='tracked'){
        assert.ok(selected.trackedRegular&&selected.comparisonOnly&&href.endsWith('?sku_id='+selected.sku))
        assert.equal(selected.sourceMethod,'ChartBuy')
        await expect(table).toContainText(selected.variant)
        await expect(table).toContainText('checkout total unconfirmed')
        const promo=selected.couponScenario
        if(promo&&Date.parse(promo.expiresAt)>Date.now()){
          const details=table.locator('.ali-coupon')
          await expect(details).toBeVisible()
          const future=Date.parse(promo.startsAt)>Date.now()
          await expect(details.locator('summary')).toContainText(future?'Upcoming US coupon':'US coupon to check')
          await details.locator('summary').click()
          await expect(details).toContainText(promo.code)
          await expect(details).toContainText(usd.format(promo.itemPrice))
          assert.equal(promo.sku,selected.sku)
          assert.equal(Math.round(selected.price*100),Math.round(promo.itemPrice*100)+Math.round(promo.discount*100))
          await expect(table.locator('strong')).toHaveText(usd.format(selected.price))
          console.log(JSON.stringify({phase,coupon:promo.code,starts:promo.startsAt,ends:promo.expiresAt,future,
            regular:selected.price,conditional:promo.itemPrice}))
          await lead.screenshot({path:'test-results/coupon-'+i+'-'+phase+'.png'})
        }
        if(quote?.sku===selected.sku&&quote?.withDuty!=null){
          await expect(table).toContainText(usd.format(quote.withDuty))
          await expect(table).toContainText(usd.format(quote.beforeSeparateDuty))
        }
      }
      assert.match(href,/^https:\/\/www\.aliexpress\.(us|com)\/item\/\d+\.html(\?sku_id=\d+)?$/)
      if(kind==='advertised'){
        const accepted=rows.filter(r=>!r.newShopper&&!r.conflict&&!r.conditionalPrice&&r.available!==false&&
          !['dead','invalid'].includes(source.linkChecks?.[r.url]?.linkStatus))
        assert.equal(+selected.price,Math.min(...accepted.map(r=>+r.price)))
        await expect(card).toContainText('Selected option unconfirmed')
      }
      for(const view of [card,table]){
        await expect(view.locator('strong')).toHaveText(usd.format(selected.price))
        await expect(view.locator(':scope > a')).toHaveAttribute('href',href)
        await expect(view).toContainText(selected.seller||selected.store||selected.title)
        assert.ok(await view.evaluate(el=>el.scrollWidth<=el.clientWidth+1),'Price card overflow')
      }
      if(response.request().postDataJSON().supplierOnly){
        assert.deepEqual(data.competitors,[])
        assert.equal(data.alibaba,undefined)
      }else if(process.env.CHECK_ALIBABA==='1'){
        const wholesale=region.locator('.product-data [data-marketplace="alibaba"]')
        await expect(wholesale).toBeVisible()
        const catalog=data.alibaba
        assert.equal(catalog.platform,'Alibaba.com')
        assert.ok(!/omkar/i.test(catalog.provider||''))
        const ids=catalog.links.map(r=>r.listingId)
        console.log(JSON.stringify({phase,platform:catalog.platform,status:catalog.status,ids,
          offers:catalog.offers?.length||0,checks:catalog.publishedChecks,discovery:catalog.discoveryChecks}))
        const urls=await wholesale.locator('a').evaluateAll(links=>links.map(link=>link.href))
        for(const link of catalog.links){
          assert.ok(urls.includes(link.url),'Missing supplier URL '+link.url)
          if(link.broader)assert.equal(link.status,'discovery-only')
        }
        if(scan.itemIdsSearched||catalog.publishedChecks?.itemIdsSearched){
          const summary=wholesale.locator('.seller-checks summary')
          await expect(summary).toBeVisible()
          await summary.click()
          if(scan.catalogSearchesAttempted>0){
            await expect(wholesale.locator('[data-catalog-coverage]')).toContainText(
              scan.catalogSearches+' of '+scan.catalogSearchesAttempted+' searches completed')
          }
          const leads=scan.sellerLeads||[]
          if(leads.length){
            const matches=wholesale.locator('.wholesale-leads a')
            await expect(matches).toHaveCount(leads.length)
            assert.equal(new Set(leads.map(lead=>lead.store.toLowerCase())).size,leads.length)
            for(const [idx,lead] of leads.entries()){
              assert.match(lead.url,/^https:\/\/www\.aliexpress\.(us|com)\/item\/\d+\.html(\?sku_id=\d+)?$/)
              await expect(matches.nth(idx)).toHaveAttribute('href',lead.url)
              await expect(matches.nth(idx)).toHaveText(lead.store)
            }
          }
          if(scan.itemIdsSearched)await expect(wholesale.locator('[data-search-ids="ali"]')).toContainText(scan.itemIdsSearched+' listing ID')
          if(catalog.publishedChecks?.itemIdsSearched)await expect(wholesale.locator('[data-search-ids="alibaba"]')).toContainText(catalog.publishedChecks.itemIdsSearched+' item ID')
          assert.ok(await wholesale.evaluate(el=>el.scrollWidth<=el.clientWidth+1),'Comparison overflow')
        }
        if(kind==='tracked'){
          await expect(wholesale.locator('[data-basis="tracked"]')).toContainText(usd.format(selected.price))
        }
        await wholesale.screenshot({path:'test-results/wholesale-no-key-'+i+'-'+phase+'.png'})
      }
      console.log(JSON.stringify({phase,name,query:data.query,checked:source.optionCheck,kind,price:selected.price,
        store:selected.store||selected.seller,href,source:selected.sourceMethod,at:selected.checkedAt,
        previousOptions:selected.previousOptions?.length,marketListings:source.marketListings?.length}))
    }
    try{
      await page.goto(origin+'/#product-analyst')
      await page.getByLabel('Product or question',{exact:true}).fill(name)
      const ready=watch()
      await page.getByRole('button',{name:'Analyze',exact:true}).click()
      const prices=await ready
      // The research job replaces the provisional price row with the saved
      // report. Capture that final table even when prices arrived first.
      await expect(page.getByLabel('Follow-up question',{exact:true})).toBeVisible({timeout:95000})
      await check(prices,'open')
      if(i===0&&process.env.CHECK_RELOAD==='1'){
        const next=watch()
        await page.reload()
        await check(await next,'reloaded')
      }
      assert.deepEqual(errors,[])
    }catch(e){
      console.error('FAIL',name,errors,e.message.slice(0,600))
      process.exitCode=1
    }finally{await context.close()}
  }
}finally{await browser.close()}
