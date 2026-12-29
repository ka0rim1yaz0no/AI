// Live AI/SSISTLY integration. Block real marketplace navigation in case
// the initial extension tab opens before Playwright can install its route.
// Replay only anonymized lines. No buyer profile or checkout submission.
import {chromium,expect} from '@playwright/test'
import {mkdtemp} from 'node:fs/promises'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
import {APP} from '../checkout-extension/guard.js'
import {bundleExtension,cleanBundle} from '../scripts/build-checkout-extension.mjs'
import assert from 'node:assert/strict'

const order=process.env.AISSISTLY_TEST_CHECKOUT?.trim()
assert.ok(order && !/shipping address|payment methods?/i.test(order))
const dir=await mkdtemp(join(tmpdir(),'reader-integration-'))
let context
try{
  await bundleExtension(dir)
  context=await chromium.launchPersistentContext('',{
    channel:'chromium',headless:true,executablePath:process.env.AISSISTLY_CHROMIUM,
    args:['--disable-extensions-except='+dir,'--load-extension='+dir,'--disable-background-networking',
      '--host-resolver-rules=MAP *.aliexpress.us ~NOTFOUND, MAP *.aliexpress.com ~NOTFOUND']
  })
  context.setDefaultTimeout(10000)
  const terms='/p/trade/confirm.html'
  const leaks=[]
  await context.route('**/*',route=>{
    const req=route.request()
    const url=new URL(req.url())
    if(url.origin===APP){
      if(/Import charges included|REPLAY_TEST_PRIVATE/.test(req.postData()||'')){
        leaks.push(req.method())
        return route.abort()
      }
      return route.continue()
    }
    if(!/^https:\/\/www\.aliexpress\.(us|com)$/.test(url.origin))return route.abort()
    const body=url.pathname===terms?'<input aria-label="product quantity" value="1"><div></div>':'<main>Listing</main>'
    return route.fulfill({status:200,body,contentType:'text/html'})
  })
  const report=await context.newPage()
  await report.goto(APP+'/#product-analyst')
  const offers=report.waitForResponse(r=>r.url().endsWith('/api/product-prices')&&r.ok(),{timeout:140000})
  await report.getByLabel('Product or question',{exact:true}).fill(process.argv[2]||'FNIRSI HS-02A-B')
  await report.getByRole('button',{name:'Analyze',exact:true}).click()
  const section=report.getByRole('table',{name:'Product data',exact:true}).first().getByRole('region',{name:'AliExpress checkout'})
  const check=section.getByRole('button',{name:'Check on AliExpress'})
  await check.waitFor({timeout:140000})
  const direct=await section.getByRole('link').first().getAttribute('href')
  const choice=(await (await offers).json()).supplier.liveOptions.find(row=>row.url+'?sku_id='+row.sku===direct)
  assert.ok(choice)
  const [tab]=await Promise.all([context.waitForEvent('page'),check.click()])
  console.log('Opening SKU',direct, 'test tab',tab.url().slice(0,96))
  await tab.waitForURL(url=>[choice.url,choice.globalUrl].includes(url.origin+url.pathname)&&
    url.searchParams.get('sku_id')===choice.sku,{waitUntil:'domcontentloaded'}).catch(e=>{
    console.log('Unexpected test tabs',context.pages().map(p=>p.url().slice(0,96)))
    throw e
  })
  const replay=new URL(terms,tab.url())
  await tab.goto(replay.href)
  const render=(address,lines=order)=>tab.evaluate(text=>{document.querySelector('div').innerText=text},
    'Shipping address\n'+address+'\nPayment methods\nREPLAY_TEST_PRIVATE\n'+lines+'\nPlace order')
  const other=process.env.AISSISTLY_TEST_OTHER_CHECKOUT?.trim()
  if(other){
    assert.ok(!/shipping address|payment methods?/i.test(other))
    await render('Add new address',other)
    const price=other.split(/\r?\n/).at(-1)
    const alert='shows import charges included at '+price
    await expect(section).toContainText(alert)
    await expect(section).not.toContainText('Checkout total · ZIP')
    const picker=report.getByRole('table',{name:'Product data',exact:true}).first().locator('.ali-item-picker')
    await expect(picker).toContainText(alert)
    await expect(picker.locator('.ali-charge-strip dd').last()).toHaveText('Unconfirmed')
    await expect(picker.locator('option:checked')).toContainText('$'+choice.price.toFixed(2)+' subtotal')
    await picker.screenshot({path:'test-results/ali-duty-preview-replay.png'})
    console.log('PASS separate preview price excluded',price,choice.price)
  }
  await render('Add new address')
  await expect(section).toContainText('Order preview')
  await expect(section).toContainText(order.split(/\r?\n/).at(-1))
  await expect(section).toContainText('97201 unconfirmed')
  // Let the final report replace the early price preview before changing
  // the address. The connected checkout must still own this exact SKU.
  await report.getByRole('region',{name:'Latest research result'}).locator('.tl-answer-head').waitFor({timeout:120000})
  await expect(section).toContainText(order.split(/\r?\n/).at(-1))
  await expect(section).toContainText('Read from AliExpress')
  await render('Test address\nPortland, OR 97201\nUnited States')
  await expect(section).toContainText('Checkout total · ZIP 97201')
  if(other){
    const picker=report.getByRole('table',{name:'Product data',exact:true}).first().locator('.ali-item-picker')
    await expect(picker.locator('.ali-charge-strip dd').last()).toHaveText('Included')
    await expect(picker.locator('option:checked')).toContainText('$'+choice.price.toFixed(2)+' total')
    await render('Test address\nPortland, OR 97201\nUnited States',other)
    await expect(picker.locator('.ali-charge-strip dd').last()).toHaveText('Unconfirmed')
    await expect(picker.locator('option:checked')).toContainText('subtotal')
  }
  await render('Test address\nPortland, OR 97202\nUnited States')
  await expect(section).not.toContainText('Checkout total · ZIP 97201')
  await expect(section).toContainText('Check one matching item')
  assert.deepEqual(leaks,[])
  console.log('PASS live Hostinger app with real Chrome helper, replayed merchant summary and simulated ZIP changes only.')
}finally{
  await context?.close()
  await cleanBundle(dir)
}
