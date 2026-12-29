// Integration test the bundled reader in a temporary browser. Serve every
// page from fixtures and block all other traffic. No profile or account needed.
import assert from 'node:assert/strict'
import {mkdtemp} from 'node:fs/promises'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
import {chromium} from '@playwright/test'
import {bundleExtension,cleanBundle} from '../scripts/build-checkout-extension.mjs'
import {APP,PREFIX} from './guard.js'

const dir=await mkdtemp(join(tmpdir(),'reader-test-'))
let browser
try{
  await bundleExtension(dir)
  browser=await chromium.launchPersistentContext('',{
    channel:'chromium',headless:true,executablePath:process.env.AISSISTLY_CHROMIUM,
    args:['--disable-extensions-except='+dir,'--load-extension='+dir,'--disable-background-networking',
      '--host-resolver-rules=MAP * ~NOTFOUND']
  })
  browser.setDefaultTimeout(7500)
  const expected={
    sku:'12345678901234',url:'https://www.aliexpress.us/item/12345678901234.html?sku_id=12345678901234',
    seller:'Demo Seller',title:'Demo Travel Set',variant:'Blue',postalCode:'97201',quantity:1,price:17.29
  }
  const checkout='https://www.aliexpress.com/p/trade/confirm.html?demo=1'
  const pages=new Map([
    [APP+'/', '<button>Check</button>'],
    [expected.url,'<main>Item</main>'],
    [checkout,'<input aria-label="product quantity" value="1"><div></div>']
  ])
  await browser.route('**/*',route=>{
    const body=pages.get(route.request().url())
    return body?route.fulfill({status:200,body,contentType:'text/html'}):route.abort()
  })
  const app=await browser.newPage()
  await app.goto(APP)
  await app.evaluate(({expected,prefix})=>{
    window.results=[]
    window.addEventListener('message',e=>{
      if(e.data.type===prefix+'RESULT')window.results.push(e.data)
      if(e.data.type===prefix+'READY')window.ready=true
    })
    document.querySelector('button').onclick=()=>{
      window.postMessage({type:prefix+'START',id:'case-1',expected},location.origin)
    }
    window.postMessage({type:prefix+'PING'},location.origin)
  },{expected,prefix:PREFIX})
  await app.waitForFunction(()=>window.ready)
  const [listing]=await Promise.all([browser.waitForEvent('page'),app.getByRole('button').click()])
  // Chromium can start an extension-created tab before Playwright attaches
  // its route. Keep real networking disabled and check the navigation target.
  await listing.waitForURL(expected.url,{waitUntil:'commit'}).catch(e=>{
    console.error('Fixture tab',listing.url())
    throw e
  })
  const order=['Demo Seller','Demo Travel Set','Blue','$17.29','Import charges included',
    'Shipping: $2.71','Summary','Subtotal','$17.29','Shipping fee','$2.71','Total','$20.00','Place order']
  async function render(page,address=[],rows=order){
    await page.evaluate(lines=>{document.querySelector('div').innerText=lines.join('\n')},[...address,...rows])
  }
  const unrelated=await browser.newPage()
  await unrelated.goto(checkout)
  await render(unrelated)
  await unrelated.waitForTimeout(1250)
  assert.deepEqual(await app.evaluate(()=>window.results),[])
  await listing.goto(checkout)
  await render(listing)
  const read=i=>app.waitForFunction(n=>window.results[n],i).then(h=>h.jsonValue())
  const preview={type:PREFIX+'RESULT',id:'case-1',result:{
    ok:true,item:17.29,shipping:2.71,importIncluded:true,tax:null,duty:null,total:20,postalCode:null,quantity:1
  }}
  assert.deepEqual(await read(0),preview)
  const address=zip=>['Shipping address','Demo Contact','Portland, OR '+zip,'United States','Payment methods','Private detail']
  await render(listing,address('97201'))
  preview.result.postalCode='97201'
  assert.deepEqual(await read(1),preview)
  await render(listing,address('10001'))
  const failed=await read(2)
  assert.equal(failed.result.ok,false)
  assert.doesNotMatch(JSON.stringify(failed),/Demo Contact|Private detail|10001/)
  await render(listing,address('97201'))
  assert.deepEqual(await read(3),preview)
  await render(listing,address('97201'),order.map(line=>line==='$20.00'?'$10.00':line))
  assert.equal((await read(4)).result.ok,false)
  console.log('Disposable Chromium passed: click, single listing, unrelated tab, preview, ZIP, privacy, updates, total mismatch.')
}finally{
  await browser?.close()
  await cleanBundle(dir)
}
