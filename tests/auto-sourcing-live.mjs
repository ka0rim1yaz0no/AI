import assert from 'node:assert/strict'
import {mkdir,writeFile} from 'node:fs/promises'
import {existsSync} from 'node:fs'
import {chromium,expect} from '@playwright/test'
import {deliveryChecks,mainlandBoard,shoppingBoard,supplierBoard} from '../src/priceBoard.js'
import {aliPriceHighlights,sameVariantOffers} from '../src/aliPriceHighlights.js'

const [origin,id='travel']=process.argv.slice(2)
if(!origin?.startsWith('https://'))throw Error('Supply the live HTTPS app')
const cases={
  lows:{prompt:'packing cubes',expected:'packing cubes',board:true},
  lowmugs:{prompt:'ceramic mugs',expected:'ceramic mugs',mobile:true,board:true},
  lowkit:{prompt:'FNIRSI HS-02A-B',expected:'FNIRSI HS-02A-B',board:true},
  hair:{prompt:'hair dryers',expected:'hair dryers',board:true,mobile:true},
  lamps:{prompt:'flashlights',expected:'flashlights',board:true},
  lowbeauty:{prompt:'makeup wipes',expected:'makeup wipes',board:true},
  lowkeys:{prompt:'mechanical keyboards',expected:'mechanical keyboards',board:true,mobile:true},
  travel:{prompt:'packing cubes',expected:'packing cubes'},
  beauty:{prompt:'makeup wipes',expected:'makeup wipes',mobile:true},
  tools:{prompt:'Find sources for FNIRSI HS-02A kit. Prioritize AliExpress.',expected:'FNIRSI HS-02A kit'},
  kit:{prompt:'FNIRSI HS-02A kit',expected:'FNIRSI HS-02A kit'},
  transition:{prompt:'FNIRSI HS-02A kit',expected:'FNIRSI HS-02A kit'},
  kitexact:{prompt:'FNIRSI HS-02A-B kit',expected:'FNIRSI HS-02A-B kit'},
  regular:{prompt:'FNIRSI HS-02A-B',expected:'FNIRSI HS-02A-B'},
  regularphone:{prompt:'FNIRSI HS-02A-B',expected:'FNIRSI HS-02A-B',mobile:true},
  kitphone:{prompt:'FNIRSI HS-02A kit',expected:'FNIRSI HS-02A kit',mobile:true},
  kitchen:{prompt:'Find suppliers for ceramic mugs',expected:'ceramic mugs',chat:true},
  photo:{photo:'https://cdn-shop.adafruit.com/970x728/4313-07.jpg',mobile:true},
}
const test=cases[id.replace(/^(delivery|customs|ali|autoali)-/,'')]
assert.ok(test)
const chrome='C:/Program Files/Google/Chrome/Application/chrome.exe'
const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_PATH||(existsSync(chrome)?chrome:undefined)})
const page=await browser.newPage({viewport:test.mobile?{width:390,height:880}:{width:1366,height:960},reducedMotion:'reduce'})
let createdChat
try {
  const errors=[],events=[]
  page.on('pageerror',e=>errors.push(e.message))
  page.on('response',async res=>{
    if(res.url().endsWith('/api/manufacturer-alternatives')){
      const data=await res.json().catch(()=>({}))
      console.log('Factory response',res.status(),data.status,data.searchesCompleted,data.searchesAttempted)
    }
  })
  page.on('request',req=>{
    const path=new URL(req.url()).pathname
    if(path==='/api/tradelane/research')assert.equal(req.postDataJSON().allowExternalAi,false)
    if(!['/api/product-prices','/api/manufacturer-alternatives'].includes(path))return
    const body=req.postDataJSON()
    assert.deepEqual(Object.keys(body).filter(k=>!['query','refresh','orderQuantity','deliveryDestination','supplierOnly'].includes(k)),[])
    events.push({path,body})
  })
  await mkdir('test-results',{recursive:true})
  if(id==='kit')await page.clock.install()
  await page.goto(origin+(test.chat?'/':'/#product-analyst'))
  if(test.photo) {
    const picture=await page.request.get(test.photo)
    assert.ok(picture.ok())
    await page.getByLabel('Product photo',{exact:true}).setInputFiles({name:'sample.jpg',mimeType:'image/jpeg',buffer:await picture.body()})
  }else await page.getByLabel('Product or question',{exact:true}).fill(test.prompt)
  let lastState
  const done=page.waitForResponse(async r=>{
    if(!r.url().includes('/api/jobs/'))return false
    const state=(await r.json().catch(()=>({}))).status
    if(lastState!==state)console.log('Research',state,Math.round((Date.now()-started)/1000))
    lastState=state
    return ['error','stopped','done'].includes(state)
  },{timeout:test.photo?300000:165000})
  const price=page.waitForResponse(r=>r.url().endsWith('/api/product-prices') && r.ok(),{timeout:test.photo?335000:170000})
  price.catch(()=>{}) // A failing job can close the browser before there is a price request.
  const accepted=test.chat && page.waitForResponse(r=>r.url().endsWith('/api/research') && r.request().method()==='POST')
  const started=Date.now()
  await page.getByRole('button',{name:test.chat?'Analyze product':'Analyze',exact:true}).click()
  if(accepted)createdChat=(await (await accepted).json()).chatId
  const job=await (await Promise.race([done,page.getByRole('alert').first().waitFor({timeout:0}).then(async()=>{
    throw Error((await page.getByRole('alert').first().innerText()).slice(0,220))
  })])).json()
  assert.equal(job.status,'done',job.error)
  const report=test.chat?job.result:job.result.report
  console.log('Product identification',id,report?.title,report?.priceSearch)
  assert.ok(report?.priceSearch?.query,JSON.stringify(report?.warnings||[]).slice(0,320))
  if(test.photo){
    assert.ok(report.priceSearch.photoBasis)
    assert.match(report.priceSearch.query,/\b(?:LCD|TFT|display|screen)\b/i)
  }
  if(test.expected)assert.equal(report.priceSearch.query.toLowerCase(),test.expected.toLowerCase())
  const result=await (await price).json()
  const scan=result.supplier?.deliverySearch||{}
  console.log('Seller delivery lookup',JSON.stringify({itemIDs:scan.itemIdsSearched,itemsCompleted:scan.itemSearchesCompleted,
    skuIDs:scan.skuIdsSearched,skusCompleted:scan.skuSearchesCompleted,
    termsSearchCompleted:scan.termsSearchCompleted,pages:scan.linkedPagesAttempted,
    extra:scan.alternativeListings,read:scan.alternativeRead,extraMatches:scan.alternativeSellers,
    interrupted:scan.alternativeInterrupted}))
  assert.equal(result.query.toLowerCase(),report.priceSearch.query.toLowerCase())
  assert.equal(result.supplier.name,'AliExpress')
  assert.equal(events[0].path,'/api/product-prices')
  assert.equal(events[0].body.supplierOnly,false)
  assert.ok(result.resaleEvidence && result.competitors?.length)
  const region=test.chat?page.locator('.chat-turn').last():page.getByRole('region',{name:'Latest research result'})
  const table=region.getByRole('table',{name:'Product data',exact:true}).first()
  await expect(table).toBeVisible({timeout:35000})
  const leaders=aliPriceHighlights(result.supplier,Date.now(),result.customs)
  const priceRows=leaders.pickerOptions||[]
  if(process.env.REQUIRE_DELIVERY==='1'){
    const {liveOptions,variantQuery,chinaSourcing,marketListings,variantChecks}=result.supplier
    await writeFile('test-results/delivery-'+id+'.json',JSON.stringify({
      checkedAt:result.checkedAt,supplier:{liveOptions,variantQuery,chinaSourcing,marketListings,variantChecks},
      customs:result.customs,delivery:leaders.deliveryOptions
    },null,2))
  }
  if(priceRows.length||process.env.REQUIRE_ALI_PICKER==='1'){
    assert.ok(priceRows.length,'No current AliExpress item prices to compare')
    const picker=region.getByRole('combobox',{name:'AliExpress lowest price by seller'})
    const inline=table.getByRole('combobox',{name:'Compare AliExpress item prices'})
    await expect(picker).toBeVisible()
    await expect(inline).toBeVisible()
    await expect(picker.locator('option')).toHaveCount(priceRows.length)
    await expect(picker).toHaveValue(priceRows[0].url)
    await expect(inline).toHaveValue(priceRows[0].url)
    for(const group of [leaders.deliveryOptions,leaders.listingOptions]){
      for(let i=0;i<group.length;i++){
        if(i)assert.ok(group[i].tier>group[i-1].tier||(group[i].value??group[i].price)>=(group[i-1].value??group[i-1].price))
        assert.ok(!group[i].couponCode&&!group[i].newShopper)
      }
    }
    const box=region.locator('.market-prices .ali-item-picker')
    await expect(box.locator('.ali-picker-detail a')).toHaveAttribute('href',priceRows[0].url)
    const first=priceRows[0]
    if(process.env.REQUIRE_ALI_COMPETITION==='1'){
      const option=leaders.deliveryOptions.find(o=>o.sku===process.env.COMPARE_ALI_SKU)
      assert.ok(option,'Requested live AliExpress SKU missing')
      if(option!==first)await inline.selectOption({value:option.url})
      const {stores,winner}=sameVariantOffers(leaders.deliveryOptions,option)
      assert.equal(option.postalCode,process.env.REQUIRE_ALI_ZIP)
      assert.ok(stores.length>=2,'Fewer than two sellers offered the selected variant')
      assert.ok(Number.isInteger(scan.alternativeRead)||winner,'Additional seller search did not run')
      const section=table.getByRole('region',{name:'Same variant sellers'})
      await expect(section).toBeVisible()
      await expect(section.locator('li')).toHaveCount(stores.length)
      await expect(section).toContainText(winner?'Lowest confirmed duty-paid total':'No confirmed duty-paid total')
      for(const [index,offer] of stores.entries()){
        const entry=section.locator('li').nth(index)
        await expect(entry.locator('a')).toHaveAttribute('href',offer.url)
        await expect(entry).toContainText('$'+offer.price.toFixed(2))
        console.log('Same variant',offer.seller,offer.variant,offer.price,offer.shipping,offer.delivery?.salesTax,
          offer.delivery?.dutyStatus,offer.delivery?.kind,offer.url)
      }
      assert.ok(await section.evaluate(el=>el.scrollWidth<=el.clientWidth+1))
      if(option!==first)await inline.selectOption({index:0})
    }
    if(process.env.REQUIRE_ALI_SKU){
      assert.equal(first.sku,process.env.REQUIRE_ALI_SKU,'Expected the requested exact option as the default selection')
      assert.equal(first.delivery?.postalCode,process.env.REQUIRE_ALI_ZIP)
      assert.equal(first.price,Number(process.env.REQUIRE_ALI_USD))
      assert.ok(['regular','standard-sale'].includes(first.priceBasis))
    }
    if(first.delivery){
      const d=first.delivery
      const format=n=>'$'+n.toFixed(2)
      const conditional=d.kind==='subtotal'
      const displayed=conditional?d.subtotal:d.total
      assert.equal(first.value,displayed)
      await expect(picker.locator('option:checked')).toContainText(format(displayed))
      await expect(inline.locator('option:checked')).toContainText(format(displayed))
      if(conditional){
        assert.equal(d.total,undefined)
        assert.equal(d.duty,undefined)
        assert.equal(Math.round(d.subtotal*100),Math.round(d.price*d.quantity*100)+Math.round(d.shippingEstimate*100)+Math.round(d.salesTax*100))
        assert.equal(Math.round(d.ifDutyExtra.total*100),Math.round(d.subtotal*100)+Math.round(d.ifDutyExtra.duty*100))
        await expect(picker.locator('option:checked')).toContainText('subtotal')
        await expect(box).toContainText('No duty added')
        await expect(box).toContainText(format(d.ifDutyExtra.total))
        await expect(table.locator('.ali-item-picker .ali-picker-heading')).toContainText(format(displayed))
        await expect(table.locator('.ali-item-picker .ali-charge-strip dd').last()).toHaveText('Unconfirmed')
        if(d.ifDutyExtra.duty>0){
          await expect(picker.locator('option:checked')).not.toContainText(format(d.ifDutyExtra.total))
          await expect(inline.locator('option:checked')).not.toContainText(format(d.ifDutyExtra.total))
        }
        console.log('Conditional duty only',d.ifDutyExtra)
      }
      await expect(box.locator('.ali-charge-strip dd')).toHaveText([format(first.price*d.quantity),
        d.shippingIncluded?'Included':format(d.shippingEstimate),d.taxIncluded?'Included':format(d.salesTax),
        conditional?'Unconfirmed':d.dutyIncluded?'Included':format(d.duty)])
      console.log('Dropdown delivery',first.seller,first.variant,first.price,d.shippingEstimate,d.salesTax,d.dutyStatus,displayed,d.kind,d.postalCode,d.hts)
    }
    if(process.env.REQUIRE_DELIVERY==='1')assert.ok(first.delivery,'Expected all charges to calculate a delivery comparison')
    assert.ok(await box.evaluate(el=>el.scrollWidth<=el.clientWidth+1))
    await box.screenshot({path:'test-results/ali-picker-live-'+id+'.png'})
    await table.locator('.ali-item-picker').screenshot({path:'test-results/ali-delivery-live-'+id+'.png'})
    console.log('Live price menu',priceRows.map(r=>[r.price,r.seller||r.store,r.role||'listing',r.url]))
    if(priceRows.length>1){
      await picker.selectOption({index:1})
      await expect(inline).toHaveValue(priceRows[1].url)
      await expect(table.locator('.ali-picker-detail a')).toHaveAttribute('href',priceRows[1].url)
      await inline.selectOption({index:0})
      await expect(picker).toHaveValue(priceRows[0].url)
      const reset=table.getByRole('button',{name:'Return to automatic selection'})
      if(await reset.count())await reset.click()
    }
  }
  console.log('Selection query',result.supplier.variantQuery)
  for(const r of [...(result.supplier.variantChecks||[]),...(result.supplier.liveOptions||[])].slice(0,10)){
    console.log('Option evidence',r.store,r.sellerCountry,r.variant,r.sku,r.price,r.priceBasis,
      r.shipsFrom,r.countryShipping,r.dutyIncluded,r.checkedAt,r.url)
  }
  if(leaders.primary||leaders.specials?.length||leaders.delivery){
    const lead=table.getByRole('row',{name:/^Lowest AliExpress price/})
    await expect(lead).toBeVisible()
    for(const [r,label] of [[leaders.item,'View matched item'],[leaders.advertised,'View listing']]){
      if(!r)continue
      await expect(lead).toContainText('$'+r.price.toFixed(2))
      await expect(lead.getByRole('link',{name:label,exact:true})).toHaveAttribute('href',r.url)
      assert.ok(!r.newShopper && !r.couponCode && r.price>0)
      console.log('Visible in Product data',label,r.price,r.seller||r.store,r.url,r.checkedAt)
    }
    for(const special of leaders.specials||[]){
      await expect(lead.getByRole('link',{name:special.store,exact:true})).toHaveAttribute('href',special.url)
      await expect(lead).toContainText('$'+special.price.toFixed(2))
      await expect(lead).toContainText('New shoppers only')
      assert.notEqual(special.url,leaders.item?.url)
    }
    if(leaders.delivery){
      const row=leaders.delivery
      await expect(lead.getByRole('link',{name:'View priced option'})).toHaveAttribute('href',row.url)
      await expect(lead).toContainText('$'+(row.total??row.subtotal).toFixed(2))
      if(row.kind==='estimate'||row.kind==='subtotal'){
        await expect(lead).toContainText('ZIP checkout unconfirmed')
        await expect(lead).toContainText('$'+row.subtotal.toFixed(2))
      }
      console.log('Visible delivery',row.kind,row.postalCode,row.seller,row.variant,row.price,
        row.shippingEstimate,row.salesTax,row.duty,row.total)
    }
    assert.ok(await lead.evaluate(row=>row.scrollWidth<=row.clientWidth+1))
    await lead.screenshot({path:'test-results/ali-lows-'+id+'.png'})
  }else if(/lowkit|regularphone/.test(id))assert.fail('Product data is missing the AliExpress price')
  if(id.startsWith('customs-') || /^(auto)?ali-/.test(id)){
    const duty=result.customs
    assert.ok(duty,'The server did not return a customs check')
    await writeFile('test-results/'+id+'.json',JSON.stringify(duty,null,2))
    const tariff=table.locator('.ali-tariff > summary')
    if(await tariff.count())await tariff.click()
    const panel=table.getByRole('region',{name:'US customs estimate'})
    await expect(panel).toBeVisible()
    await panel.screenshot({path:'test-results/'+id+'.png'})
    console.log('US schedule',duty.edition,duty.hts,duty.rate,duty.status,duty.quote?.seller,duty.quote?.withDuty,duty.quote?.informalTotal)
    assert.equal(duty.postalCode,'97201')
    assert.equal(duty.quantity,1)
    assert.ok(duty.checkedAt && duty.release.startsWith('https://www.usitc.gov/'))
    const q=duty.quote
    if(id.startsWith('autoali-')){
      assert.equal(result.supplier.lookupMode,'automatic')
      assert.ok(!result.supplier.storefrontOffers?.length && !result.supplier.lastObservedOffers?.length)
      assert.notEqual(result.supplier.feed,'export')
      const r=q||duty.tracked
      if(id.endsWith('lowkit') || id.endsWith('regularphone')){
        assert.equal(duty.hts,'8515.11.00.00')
        assert.ok(r?.sku && r.withDuty>0 && r.tax===0,'Expected a live SKU comparison with independently sourced charges')
        assert.match(r.option,/^HS-02A-B(?: \/ US plug)?$/i)
        assert.equal(r.scope,'country')
        assert.ok(['ChartBuy','Omkar'].includes(r.sourceMethod))
        assert.equal(Math.round(r.withDuty*100),Math.round((r.price+r.shipping+r.tax+r.duty)*100))
        await expect(panel).toContainText('$'+r.withDuty.toFixed(2))
        await expect(panel).toContainText('ZIP 97201')
        await expect(panel.getByRole('link',{name:r.seller,exact:true})).toHaveAttribute('href',r.url)
        if(process.env.REQUIRE_OMKAR==='1'){
          assert.equal(q?.sourceMethod,'Omkar','A tracked price cannot establish a working Omkar account')
          assert.equal(q.sellerCountry,'CN')
          assert.equal(q.originCountry,'CN')
          assert.ok([q,...(duty.otherOffers||[])].every(offer=>offer.withDuty>=q.withDuty))
          await expect(table.getByRole('region',{name:'AliExpress mainland China suppliers'})).toContainText('AliExpress via Omkar')
          for(const value of [q.price,q.tax,q.shipping,...(q.dutyIncluded?[]:[q.duty]),q.withDuty]){
            await expect(panel).toContainText('$'+value.toFixed(2))
          }
          await panel.locator('summary').click()
          await panel.screenshot({path:'test-results/'+id+'-evidence.png'})
          await panel.locator('summary').click()
          const checkout=table.getByRole('region',{name:'AliExpress checkout'})
          await expect(checkout.getByRole('link',{name:q.seller,exact:true})).toHaveAttribute('href',q.url+'?sku_id='+q.sku)
          for(const n of [q.price,q.shipping,q.tax,q.itemAndShipping]){
            await expect(checkout).toContainText('$'+n.toFixed(2))
          }
          await expect(checkout).toContainText('ZIP 97201')
          await expect(checkout.getByRole('link',{name:'Oregon general sales tax'})).toHaveAttribute('href',q.taxSource)
          await expect(checkout.getByRole('button',{name:'Read checkout tab'})).toHaveCount(0)
          const options=checkout.getByRole('combobox',{name:'Seller and option'})
          await expect(options).toBeVisible()
          const labels=await options.locator('option').allTextContents()
          console.log('Regular dropdown',labels)
          await expect(options.locator('option:checked')).toContainText(q.seller)
          if(!leaders.delivery||['estimate','subtotal'].includes(leaders.delivery.kind)){
            await expect(checkout).toContainText('Subtotals exclude unconfirmed duty')
            assert.ok(labels.every(label=>!label.includes(' total · ')))
          }
          if(labels.length>1){
            const first=await options.inputValue()
            await options.selectOption({index:1})
            assert.notEqual(await options.inputValue(),first)
            await expect(checkout.getByRole('link').first()).toHaveAttribute('href',await options.inputValue())
            await checkout.getByRole('button',{name:'Return to automatic selection'}).click()
            await expect(options).toHaveValue(first)
            // The primary seller's tariff disclosure remounts collapsed after a switch.
            // Re-open it before checking the restored seller's subtotal and evidence.
            if(await table.locator('.ali-tariff:not([open]) > summary').count())await tariff.click()
            await expect(panel).toBeVisible()
            await expect(panel.getByRole('link',{name:q.seller,exact:true})).toHaveAttribute('href',q.url)
          }
          assert.ok(await checkout.evaluate(el=>el.scrollWidth<=el.clientWidth+1))
          await checkout.screenshot({path:'test-results/'+id+'-automatic.png'})
          await expect(panel.locator('.price-board-heading').first()).toContainText('$'+q.itemAndShipping.toFixed(2))
          const preview=process.env.AISSISTLY_TEST_CHECKOUT
          if(preview){
            const total=preview.trim().split(/\r?\n/).at(-1)
            const field=checkout.getByLabel('AliExpress order summary')
            const paste=checkout.locator('summary').filter({hasText:'copied summary'})
            const check=checkout.getByRole('button',{name:'Check summary'})
            const leaks=[]
            page.on('request',req=>{
              if((req.postData()||'').includes('Import charges included'))leaks.push(req.method())
            })
            await paste.click()
            await field.fill(preview)
            await check.click()
            await expect(checkout).toContainText('Order preview')
            await expect(checkout).toContainText('ZIP 97201 unconfirmed')
            await expect(checkout).toContainText(total)
            await expect(checkout).toContainText('Included')
            await expect(panel).toHaveCount(0)
            assert.ok(await checkout.evaluate(el=>el.scrollWidth<=el.clientWidth+1))
            await checkout.screenshot({path:'test-results/'+id+'-checkout.png'})
            console.log('Live report matched captured checkout',total,'ZIP unconfirmed')
            await checkout.getByRole('button',{name:'Clear preview'}).click()
            if(await tariff.count())await tariff.click()
            await expect(panel).toBeVisible()
            await paste.click()
            await field.fill(preview.replace(total,'$0.01'))
            await check.click()
            await expect(checkout).toContainText('differs from the displayed charges')
            await expect(field).toHaveValue('')
            await expect(panel).toBeVisible()
            assert.deepEqual(leaks,[])
          }
        }
        if(!q){
          const supplier=table.getByRole('region',{name:'AliExpress mainland China suppliers'})
          await expect(supplier).toContainText('Lowest regular item price found')
          await expect(supplier).toContainText('$'+r.price.toFixed(2))
          await panel.locator('summary').click()
          await panel.screenshot({path:'test-results/'+id+'-evidence.png'})
          await panel.locator('summary').click()
        }
      }
    }
    if(/^(auto)?ali-/.test(id)){
      await expect(panel).not.toContainText(/PHONEFIX|Shopify/i)
      if(q){
        assert.equal(q.platform,'AliExpress')
        assert.match(q.url,/^https:\/\/www\.aliexpress\.(us|com)\/item\/\d+\.html/)
        assert.ok(['regular','public-sale','standard-sale'].includes(q.priceBasis))
        await expect(panel).toContainText('$'+q.price.toFixed(2))
        if(q.scope==='city')await expect(panel).toContainText('Portland rate')
      }
      if(duty.tracked){
        assert.equal(duty.tracked.scope,'country')
        await expect(panel).toContainText('Returning-buyer comparison')
        await expect(panel).toContainText('$'+duty.tracked.price.toFixed(2))
      }
      for(const other of duty.otherOffers||[]){
        assert.equal(other.platform,'AliExpress')
        assert.notEqual(other.seller,q.seller)
        assert.equal(other.scope,q.scope)
        assert.equal(other.option.toLowerCase(),q.option.toLowerCase())
        assert.equal(Math.round(other.withDuty*100),Math.round((other.price+other.shipping+other.tax+other.duty)*100))
        await expect(panel).toContainText('$'+other.withDuty.toFixed(2))
        await expect(panel.getByRole('link',{name:other.seller,exact:true})).toHaveAttribute('href',other.url)
      }
    }
    if(id==='customs-lowkit'){
      assert.equal(duty.hts,'8515.11.00.00')
      assert.match(q?.title??'',/\bHS-02A-B\b/i)
      assert.ok(q?.withDuty>0)
    }
    if(q){
      if(['customs-hair','customs-lamps'].includes(id)){
        assert.doesNotMatch(q.title,/\b(?:attachment|module|flashlight unit)\b/i)
      }
      const dutyAmount=q.dutyIncluded?0:q.components.reduce((sum,c)=>sum+Math.round(q.customsValue*c.rate),0)
      assert.equal(Math.round(q.price),q.customsValue)
      assert.equal(Math.round(q.duty*100),dutyAmount)
      if(q.withDuty!=null){
        assert.ok(Number.isFinite(q.tax) && Number.isFinite(q.shipping))
        assert.equal(Math.round(q.withDuty*100),Math.round((q.price+q.shipping+q.tax)*100)+dutyAmount)
        await expect(panel).toContainText('$'+q.withDuty.toFixed(2))
      }
      if(q.informalTotal!=null){
        assert.equal(Math.round(q.informalTotal*100),Math.round((q.withDuty+q.entryFee)*100))
        await expect(panel).toContainText('$'+q.informalTotal.toFixed(2))
      }
      await expect(panel.getByRole('link',{name:q.seller,exact:true})).toHaveAttribute('href',q.url)
      await panel.locator('summary').click()
      await expect(panel).toContainText(duty.hts)
      await panel.screenshot({path:'test-results/'+id+'-evidence.png'})
      await panel.locator('summary').click()
    }
    assert.ok(await panel.evaluate(el=>el.scrollWidth<=el.clientWidth+1))
  }
  const auto=region.getByRole('region',{name:'Automatic supplier search'})
  await expect(auto).toHaveAttribute('aria-busy','false',{timeout:30000})
  const originRow=table.getByRole('row',{name:/^AliExpress listings/})
  const row=result.supplier.chinaSourcing?table.getByRole('row',{name:/^Competitor analysis/}):originRow
  await expect(row).toBeVisible()
  const {listings,priceReferences=[],status,checkedAt,feed,storefrontOffers=[],optionRecords=[],listingPriceChecks=[]}=result.supplier
  const stores=(result.chinaStores?.listings||[]).map(({seller,url,price,shippingEstimate,salesTax,dutyTreatment,deliveredEstimate})=>
    ({seller,url,price,shippingEstimate,salesTax,dutyTreatment,deliveredEstimate}))
  console.log('Variant prices',storefrontOffers.map(r=>[r.variant,r.price,r.shipping]),'tracker rows',optionRecords.length)
  console.log('Store comparisons',stores)
  console.log('Auto refresh',result.nextRefreshAt,listingPriceChecks.map(r=>[r.listingId,r.price,r.observedAt]))
  await writeFile('test-results/auto-options-'+id+'.json',JSON.stringify({storefrontOffers,optionRecords,
    lastObservedOffers:result.supplier.lastObservedOffers,skuChecks:result.supplier.skuChecks,
    listingPriceChecks,nextRefreshAt:result.nextRefreshAt,alternativeSellers:result.supplier.alternativeSellers,
    taxRule:result.supplier.generalTax,stores,resellers:result.manufacturers?.resellerOffers},null,2))
  const offers=[...listings,...priceReferences.filter(r=>!r.conflict)]
  if(test.board){
    const ali=supplierBoard(result.supplier)
    const mainland=mainlandBoard(result.supplier)
    assert.ok(mainland,'Mainland China sourcing must be evaluated')
    assert.equal(mainland.postalCode,'97201')
    const priority=originRow.getByRole('region',{name:'AliExpress mainland China suppliers'})
    await expect(priority).toBeVisible()
    const scan=deliveryChecks(result.supplier,mainland)
    if(id.startsWith('delivery-') && !mainland.cheapest)assert.ok(scan,'Missing expanded delivery lookup')
    if(scan){
      const {search,state,additional}=scan
      console.log('Delivery check',JSON.stringify({...search,additionalAds:additional.length,
        locationLeads:mainland.leads.length,eligible:mainland.offers.length,rule:state?.amount}))
      await expect(priority).toContainText((search.matchedSellers||search.discoverySellers||0)+' AliExpress seller')
      if(state)await expect(priority).toContainText('Oregon general sales tax · $0.00')
      if(additional.length){
        const more=row.locator('details.mp-expanded-ads')
        await more.locator('summary').click()
        for(const ad of additional){
          await expect(more).toContainText(ad.seller)
          await expect(more).toContainText('$'+ad.price.toFixed(2))
          await expect(more.getByRole('link',{name:ad.seller,exact:true})).toHaveAttribute('href',ad.url)
        }
        await more.screenshot({path:'test-results/more-stores-'+id+'.png'})
        await more.locator('summary').click()
      }
    }
    await expect(priority.getByRole('region',{name:'AliExpress advertised prices'})).toHaveCount(0)
    for(const r of mainland.offers){
      assert.equal(r.storeLocation.country,'CN')
      assert.equal(r.shipsFromCountry,'CN')
      assert.ok(r.dispatchEvidence.recordLocator)
      if(r.role==='manufacturer')assert.equal(r.manufacturerEvidence.manufacturerAddressCountry,'CN')
    }
    assert.equal(mainland.offers.length,result.supplier.chinaSourcing.offers.length)
    if(mainland.cheapest)await expect(priority).toContainText('$'+mainland.cheapest.total.toFixed(2)+' delivered')
    else await expect(priority).not.toContainText('Lowest delivered cost')
    const alternatives=(result.chinaStores?.listings||[]).filter(r=>r.marketplace!=='AliExpress' && r.deliveredEstimate>0)
    console.log('Mainland',mainland.offers.length,mainland.leads.map(r=>r.seller),'Delivered',mainland.cheapest?.total,
      'Competitor',alternatives[0]?.deliveredEstimate)
    await priority.screenshot({path:'test-results/china-suppliers-'+id+'.png'})
    const {retail,country,related,zip}=shoppingBoard(result)
    const check=table.getByRole('row',{name:/^Competitor analysis/})
    for(const lead of mainland.leads){
      await expect(priority).not.toContainText(lead.seller)
      await expect(check).toContainText(lead.seller)
    }
    if(ali.length){
      await priority.getByRole('button',{name:/Compare .* AliExpress/}).click()
      const ads=check.locator('.ali-comparison').filter({hasText:'Other AliExpress offers'})
      await expect(ads).toBeFocused()
    }
    if(alternatives.length){
      await expect(check).toContainText('Lowest competitor delivery estimate')
      await expect(check).toContainText('$'+Math.min(...alternatives.map(r=>r.deliveredEstimate)).toFixed(2))
      await check.locator('.ali-comparison').filter({hasText:'Other marketplaces · Mainland sellers'})
        .screenshot({path:'test-results/competitor-total-'+id+'.png'})
    }
    await writeFile('test-results/price-board-'+id+'.json',JSON.stringify({ali,retail,country,zip,related,mainland,alternatives,scan,
      original:result.supplier.marketListings,sellers:result.supplier.marketSellerCount,
      status:result.supplier.status,checks:result.supplier.linkChecks,competitors:result.competitors.map(
        ({name,listings,similarListings})=>({name,listings,similarListings})),postalCode:result.analysis?.postalCode},null,2))
    assert.equal(result.analysis.postalCode,'97201')
    for(const [rows,scope,label,file] of [[ali,row,'AliExpress advertised prices','ali'],
      retail.length?[retail,check,'Lowest competitor prices','retail']:[related,check,'Related eBay listings','retail']]){
      if(!rows.length)continue
      const board=scope.getByRole('region',{name:label})
      await expect(board).toBeVisible()
      const top=rows.slice(0,5)
      const prices=top.map(r=>r.price)
      assert.deepEqual(prices,[...prices].sort((a,b)=>a-b))
      assert.equal(new Set(top.map(r=>r.url)).size,top.length)
      const items=board.locator('ol > li')
      await expect(items).toHaveCount(top.length)
      for(const [index,r] of top.entries()){
        assert.ok(!r.newShopper && !r.couponCode && r.price>0)
        await expect(items.nth(index)).toContainText('$'+r.price.toFixed(2))
        await expect(items.nth(index).locator('a').first()).toHaveAttribute('href',r.url)
      }
      await board.screenshot({path:'test-results/board-'+file+'-'+id+'.png'})
      console.log('Verified',label,prices,top[0].url)
    }
    for(const r of country)assert.equal(Math.round(100*(r.price+r.shippingUS)),Math.round(100*r.priceWithUSShipping))
    if(country.length)await expect(check).toContainText('$'+country[0].priceWithUSShipping.toFixed(2))
    if(id.endsWith('lowkit')){
      for(const r of retail)assert.match(r.title,/HS[- ]?02A[- ]?B/i)
      const exact=result.competitors.find(s=>s.name==='Shopify')?.listings.find(r=>
        r.selectedOption==='HS-02A-B standard' && r.retailLinkStatus==='responded')
      if(exact){
        assert.ok(retail.some(r=>r.url===exact.url),'Variant-bound HS-02A-B should qualify')
        if(exact.priceWithShipping!=null)assert.ok(zip.some(r=>r.url===exact.url))
      }
    }
    for(const r of zip)assert.equal(Math.round(100*(r.price+r.shippingEstimate)),Math.round(100*r.priceWithShipping))
    if(zip.length)await expect(check).toContainText('$'+zip[0].priceWithShipping.toFixed(2))
    if(ali.length && (retail.length||related.length))await check.screenshot({path:'test-results/board-summary-'+id+'.png'})
  }
  if(test.expected==='FNIRSI HS-02A kit')for(const r of offers)assert.doesNotMatch(r.title,/nut (?:insert|insertion) kit/i)
  assert.doesNotMatch(await auto.innerText(),/interrupted/i)
  console.log('AliExpress',status,feed,checkedAt,offers.length,offers.map(r=>[r.price,r.url,r.sourceMethod||'primary']))
  const hrefs=await table.locator('a').evaluateAll(as=>as.map(a=>a.href))
  for(const r of offers.slice(0,5)){
    assert.ok(hrefs.includes(r.url))
    if(r.referenceUrl)assert.ok(hrefs.includes(r.referenceUrl))
  }
  if(!offers.length && !optionRecords.length && !storefrontOffers.length)assert.ok(result.chinaStores?.listings?.length ||
    result.supplier.marketListings?.length || result.competitors.some(c=>c.listings.length || c.similarListings?.length),'No priced offers in the live sample')
  assert.ok(result.additionalManufacturers?.searchesCompleted || events.some(r=>r.path==='/api/manufacturer-alternatives') || (await auto.innerText()).includes('delivered'))
  if(result.additionalManufacturers?.searchesCompleted)assert.equal(events.filter(r=>r.path==='/api/manufacturer-alternatives').length,0)
  for(const event of events)assert.equal(event.body.query.toLowerCase(),result.query.toLowerCase())
  await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth)).toBe(true)
  assert.deepEqual(errors,[])
  const summary={product:result.query,seconds:Math.round((Date.now()-started)/1000),events,offers,
    sales:result.resaleEvidence.sales?.length,competitors:result.competitors.map(c=>[c.name,c.listings.length]),
    delivered:result.chinaStores?.dutyIncludedCount,extra:await auto.innerText()}
  console.log('Result',{...summary,offers:offers.length})
  await writeFile('test-results/auto-source-'+id+'.json',JSON.stringify(summary,null,2))
  const panel=region.locator('.buying-plan')
  await panel.evaluate(el=>el.scrollIntoView({block:'start'}))
  await page.screenshot({path:'test-results/auto-source-'+id+'.png'})
  await row.screenshot({path:'test-results/auto-table-'+id+'.png'})
  if(id.startsWith('regular')){
    const data=result.supplier.alternativeSellers
    assert.equal(result.chinaStores.postalCode,'97201')
    assert.equal(data.postalCode,'97201')
    assert.equal(data.quantity,1)
    assert.ok(!result.supplier._sellerSearch && data.providers.length)
    const block=row.getByRole('region',{name:'AliExpress regular price comparison'})
    await expect(block).toBeVisible()
    await block.screenshot({path:'test-results/auto-sellers-'+id+'.png'})
    console.log('Other seller lookup',data.providers,data.sellerCount,await block.innerText())
    assert.ok(data.groups.length)
    for(const group of data.groups){
      assert.match(group.variant,/HS-02A-B\b.*US plug/i)
      const compared=group.original?[group.original,...group.offers]:group.offers
      assert.equal(new Set(compared.map(r=>r.store)).size,compared.length)
      for(const r of compared){
        assert.ok(hrefs.includes(r.url))
        await expect(block).toContainText(r.store)
        await expect(block).toContainText('$'+r.price.toFixed(2))
        if(r.state==='delivered'){
          assert.equal(r.postalCode,'97201')
          assert.equal(Math.round(r.total*100),Math.round((r.price+r.tax+r.shipping+r.duty)*100))
        }else assert.equal(r.total,undefined)
      }
      if(group.offers.every(r=>r.state==='promotion'))await expect(block).not.toContainText('Lowest confirmed delivery total')
    }
    assert.ok(Date.parse(result.nextRefreshAt)>Date.now())
  }
  if(stores.length && !result.supplier.chinaSourcing)await table.getByRole('row',{name:/^China stores/}).first().screenshot({path:'test-results/auto-store-'+id+'.png'})
  if(['kit','kitphone','transition','kitexact'].includes(id)){
    assert.ok(Date.parse(result.nextRefreshAt)>Date.now())
    assert.equal(result.chinaStores.postalCode,'97201')
    if(id==='kitexact') {
      for(const r of [...optionRecords,...storefrontOffers,...result.supplier.lastObservedOffers||[]]){
        assert.match(r.variant,/HS-02A-B\b/i)
        assert.doesNotMatch(r.variant,/100W|tips|box/i)
      }
    }
    const observedSku=[...storefrontOffers,...result.supplier.lastObservedOffers||[]].find(r=>r.sku==='12000046087437679')
    if(observedSku)await expect(row).toContainText(observedSku.sku)
    if(id==='transition') {
      assert.ok(storefrontOffers.length && observedSku)
      const until=Date.parse(observedSku.expiresAt)-Date.now()
      assert.ok(until>0 && until<8*60*1000)
      console.log('Waiting for real expiry in seconds',Math.ceil(until/1000))
      const request=await page.waitForRequest(r=>r.url().endsWith('/api/product-prices')&&r.postDataJSON().refresh,{timeout:until+45000})
      assert.deepEqual(request.postDataJSON(),{...events[0].body,refresh:true})
      const fresh=await (await request.response()).json()
      assert.ok(Date.parse(fresh.nextRefreshAt)>Date.now())
      assert.ok(!fresh.supplier.storefrontOffers?.length)
      assert.ok(fresh.supplier.lastObservedOffers?.some(r=>r.sku===observedSku.sku))
      assert.ok(fresh.supplier.optionRecords?.length)
      await expect(row).toContainText('The last store check expired.',{timeout:22000})
      await expect(row).not.toContainText('Lowest observed subtotal')
      await expect(row).toContainText(observedSku.sku)
      assert.deepEqual(errors,[])
      console.log('Real automatic expiry observed',fresh.checkedAt,fresh.supplier.refreshStatus,fresh.nextRefreshAt)
      await row.screenshot({path:'test-results/auto-table-transition-after.png'})
    }
    assert.ok(optionRecords.length>0,'Public option lookup failed')
    for(const r of [...optionRecords,...storefrontOffers]){
      assert.match(r.variant,/HS-02A/i)
      assert.doesNotMatch(r.variant,/HS-02B|Plug Type: EU|nut insert/i)
      assert.ok(hrefs.includes(r.url))
      assert.equal(r.deliveredEstimate,undefined)
      if(r.referenceUrl)assert.ok(hrefs.includes(r.referenceUrl))
    }
    if(storefrontOffers.length && id!=='transition')await expect(row).toContainText('before duty')
    if(stores.some(r=>r.deliveredEstimate))await expect(table).toContainText('OpenELAB')
    const tracked=listingPriceChecks.find(r=>r.listingId==='3256806549491565')
    assert.ok(tracked && tracked.comparisonOnly && hrefs.includes(tracked.referenceUrl))
    assert.equal(tracked.deliveredEstimate,undefined)
    await expect(row).toContainText('Next automatic check')
    await expect(row).toContainText('Listing price')
    if(id==='kit'){
      // Advance this isolated browser only. Both requests and responses
      // use the live application, real source times and unmodified bodies.
      const recheck=page.waitForRequest(r=>r.url().endsWith('/api/product-prices')&&r.postDataJSON().refresh)
      await page.clock.fastForward(Math.ceil(Date.parse(result.nextRefreshAt)-Date.now()+3000))
      const request=await recheck
      await page.clock.setSystemTime(new Date())
      assert.deepEqual(request.postDataJSON(),{...events[0].body,refresh:true})
      const fresh=await (await request.response()).json()
      assert.ok(fresh.supplier.listingPriceChecks?.some(r=>r.listingId===tracked.listingId &&
        Date.parse(r.checkedAt)>Date.parse(tracked.checkedAt) && r.comparisonOnly))
      await expect(row).toContainText('Next automatic check',{timeout:15000})
      assert.equal(events.filter(event=>event.path==='/api/product-prices').length,2)
      assert.deepEqual(errors,[])
      console.log('Unattended live recheck',fresh.checkedAt,fresh.supplier.listingPriceChecks.map(r=>r.price),
        fresh.chinaStores.listings.map(r=>[r.seller,r.price,r.shippingEstimate,r.salesTax,r.deliveredEstimate]))
    }
  }
  console.log('PASS',id)
} finally {
  try{
    if(createdChat){
      const cleanup=await page.request.delete(origin+'/api/chats/'+encodeURIComponent(createdChat))
      assert.ok(cleanup.ok(),'Clear only the test chat created in the isolated browser')
    }
  }finally{await browser.close()}
}
