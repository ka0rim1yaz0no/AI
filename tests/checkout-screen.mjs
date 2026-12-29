// Render a sanitized two-column checkout from public product lines. Never
// enable device capture or sign in to a marketplace during this test.
import {chromium,expect} from '@playwright/test'
import {createServer} from 'node:http'
import {readFile} from 'node:fs/promises'
import {existsSync} from 'node:fs'
import assert from 'node:assert/strict'
import {checkoutTargets} from '../src/checkoutTargets.js'
import {checkoutComparison} from '../src/checkoutComparison.js'
const resources=new Set(['/src/checkoutTab.js','/src/checkoutViewText.js','/src/aliOrderReader.js','/checkout-extension/guard.js'])
const root=process.argv[2]||''
const seen=[]
const server=createServer(async(req,res)=>{
  if(req.url==='/'){
    res.writeHead(200,{'Content-Type':'text/html'})
    res.end('<!doctype html><html><body>Test</body></html>')
    return
  }
  const asset=/^\/checkout-reader-7\/(text\.js|engine\.js|worker\.js|eng\.traineddata\.gz)$/.test(req.url)
  if(req.method!=='GET'||(!resources.has(req.url)&&!asset)){res.writeHead(404);res.end();return}
  seen.push(req.url)
  try{
    const bytes=await readFile((asset?'public':'.')+req.url)
    res.writeHead(200,{'Content-Type':req.url.endsWith('.js')?'application/javascript':'application/gzip'})
    res.end(bytes)
  }catch{res.writeHead(500);res.end()}
})
await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve))
const chrome='C:/Program Files/Google/Chrome/Application/chrome.exe'
let browser
try{
  const app='http://127.0.0.1:'+server.address().port
  browser=await chromium.launch({headless:true,executablePath:existsSync(chrome)?chrome:undefined})
  const page=await browser.newPage({viewport:{width:1280,height:900}})
  const external=[]
  await page.route('**/*',route=>{
    if(route.request().url().startsWith(app+'/')&&route.request().method()==='GET')return route.continue()
    external.push('unexpected request')
    return route.abort()
  })
  await page.goto(app)
  await page.setContent('<style>body{margin:0;font:14px Arial;color:#161616}main,aside{position:absolute;left:67px;top:620px;width:732px}aside{left:867px;top:108px;width:332px}p{margin:12px 0}span{float:right}b{font-size:18px}</style>'+
    '<main><strong>Happy Life Decorations Store</strong><div style="padding-left:132px"><p>FNIRSI HS-02A HS-02B Smart Soldering Iron 100W Mini Electric Solder Pen 0.96…</p><p>HS-02A-B</p><b>$44.99</b><p>Import charges included</p><p>Shipping: $16.27 Delivery: Dec. 28 - Jan. 04</p></div></main>'+
    '<aside><b>Summary</b><p>Subtotal <span>$44.99</span></p><p>Promo codes <span>Enter</span></p><p>Shipping fee <span>$16.27</span></p><hr><b>Total <span>$61.26</span></b><p>Place order</p></aside>')
  const shot=await page.screenshot()
  await page.evaluate(()=>{
    const box=document.createElement('div')
    box.style='position:absolute;top:108px;left:67px;line-height:28px;font-size:18px'
    box.innerText='Shipping address\nTest checkout only\nPortland, OR 97201, United States\nPayment methods'
    document.body.append(box)
  })
  const syntheticZip=await page.screenshot()
  const result=await page.evaluate(async ([data,sample])=>{
    const {createReader,readFrame,inspectSharedTab}=await import('/src/checkoutTab.js')
    const {readCheckoutView}=await import('/src/checkoutViewText.js')
    const expected={seller:'Happy Life Decorations Store',title:'FNIRSI HS-02A HS-02B Smart Soldering Iron 100W Mini Electric Solder Pen 0.96" IPS Display PD QC Fast Heating Temperature Control',variant:'HS-02A-B',price:44.99,quantity:1,postalCode:'97201'}
    const img=new Image()
    img.src='data:image/png;base64,'+data
    await img.decode()
    img.videoWidth=img.width
    img.videoHeight=img.height
    const w=await createReader()
    const observations=[]
    for(const scale of [2,2.3]){
      const text=await readFrame(w,img,true,scale)
      observations.push({text,parsed:readCheckoutView(text,expected)})
    }
    const destination=new Image()
    destination.src='data:image/png;base64,'+sample
    await destination.decode()
    destination.videoWidth=destination.width
    destination.videoHeight=destination.height
    const withAddress=await readFrame(w,destination,true,2)
    const matched=readCheckoutView(withAddress,expected)
    const mismatched=readCheckoutView(withAddress,{...expected,postalCode:'97202'})
    await w.terminate()
    const canvas=document.createElement('canvas')
    canvas.width=img.width
    canvas.height=img.height
    const ctx=canvas.getContext('2d')
    const stream=canvas.captureStream(2)
    const [track]=stream.getVideoTracks()
    const denied=await inspectSharedTab(stream,expected,new AbortController().signal,()=>{})
    const later=canvas.captureStream(2)
    const t=later.getVideoTracks()[0]
    t.getSettings=()=>({displaySurface:'browser'})
    const timer=setInterval(()=>ctx.drawImage(img,0,0),250)
    const live=await inspectSharedTab(later,expected,new AbortController().signal,()=>{})
    clearInterval(timer)
    return {observations,live,matched,mismatched,stopped:t.readyState,denied:denied.ok===false&&track.readyState==='ended'}
  },[shot.toString('base64'),syntheticZip.toString('base64')])
  console.log(JSON.stringify(result,null,2))
  assert.deepEqual(external,[])
  assert.equal(result.denied,true)
  assert.equal(result.stopped,'ended')
  assert.equal(result.live?.total,61.26)
  assert.equal(result.live.postalCode,null)
  assert.equal(result.live.importIncluded,true)
  assert.equal(result.matched.postalCode,'97201')
  assert.equal(result.mismatched.ok,false)
  console.log('PASS local screen reading, automatic stop, window refusal, no upload')
  // Optional sanitized replay of a differently priced checkout observed
  // on the exact option. Use only public product and summary lines.
  const other=process.env.AISSISTLY_TEST_OTHER_CHECKOUT?.trim()
  let previewImage=shot
  let mismatch
  if(other){
    const lines=other.split(/\r?\n/)
    assert.equal(lines.length,16)
    assert.equal(lines[4],'Import charges included')
    assert.equal(lines[7],'Summary')
    assert.equal(lines.at(-1),lines[3])
    assert.ok(!/shipping address|payment methods?/i.test(other))
    mismatch='shows import charges included at '+lines[3]
    await page.evaluate(lines=>{
      document.querySelector('body>div').remove()
      const write=(selector,text)=>{document.querySelector(selector).textContent=text}
      write('main strong',lines[0])
      write('main p:nth-child(1)',lines[1])
      write('main p:nth-child(2)',lines[2])
      write('main b',lines[3])
      write('main p:last-child',lines[5]+' '+lines[6])
      write('aside p:nth-child(2) span',lines[9])
      write('aside p:nth-child(4) span',lines[13])
      write('aside b:last-of-type span',lines[15])
    },lines)
    previewImage=await page.screenshot()
    const replay=await page.evaluate(async ([image,rows])=>{
      const {createReader,readFrame,matchingSummary}=await import('/src/checkoutTab.js')
      const img=new Image()
      img.src='data:image/png;base64,'+image
      await img.decode()
      img.videoWidth=img.width
      img.videoHeight=img.height
      const worker=await createReader()
      const checks=[]
      try{
        for(const scale of [2,2.3]){
          const text=await readFrame(worker,img,true,scale)
          checks.push({text,match:matchingSummary(text,{seller:rows[0],title:rows[1],variant:'HS-02A-B / US plug',
            quantity:1,shipsFromCountry:'CN',price:29.99,postalCode:'97201'})})
        }
      }finally{await worker.terminate()}
      return checks
    },[previewImage.toString('base64'),lines])
    console.log('Screen replay',JSON.stringify(replay))
    // OCR can confuse a comma with a period in the model/plug separator.
    // An unreadable scale must fail closed. The integration test below
    // verifies two consistent readings using the automatic layout choice.
    assert.ok(replay.every(r=>!r.match.ok))
    assert.ok(replay.some(r=>r.match.includedAtOtherPrice===Number(lines[3].slice(1))))
  }
  if(root){
    assert.equal(root,'https://aissistly.srv1624366.hstgr.cloud')
    const live=await browser.newPage({viewport:{width:1366,height:920},reducedMotion:'reduce'})
    const requests=[]
    if(process.env.DEBUG_CHECKOUT_REPLAY)live.on('response',async response=>{
      if(!response.url().endsWith('/api/product-prices')||!response.ok())return
      const prices=await response.json()
      const now=await live.evaluate(()=>Date.now())
      const targets=checkoutTargets(prices.supplier,prices.customs,now,{includeStores:true})
      const {entries}=checkoutComparison(targets,prices.customs,now)
      console.log('Replay priority',JSON.stringify(entries.map(e=>[e.target.expected.seller,e.target.expected.price,e.tier])),
        JSON.stringify(entries.find(e=>e.target.expected.seller==='FNIRSI Factory Store')?.target.expected))
    })
    await live.route('**/*',route=>{
      const req=route.request()
      const u=new URL(req.url())
      if(u.origin!==root||req.method()!=='GET'&&
        (/Import charges included|data:image|[a-zA-Z0-9+/]{2048}/i.test(req.postData()||'')||req.postDataBuffer()?.length>8192)){
        external.push('blocked network request')
        return route.abort()
      }
      requests.push(u.pathname)
      return route.continue()
    })
    // Simulate the browser's selected tab stream using the two-column image
    // above. Never grant, request or touch actual OS display permissions.
    await live.addInitScript(data=>{
      // Test-only diagnostics. No genuine device stream is permitted here.
      if(data.debug){
        const WorkerCtor=window.Worker
        window.Worker=class ReplayWorker extends WorkerCtor{
          constructor(...args){
            super(...args)
            this.addEventListener('message',e=>{
              if(e.data?.status==='resolve'&&typeof e.data.data?.text==='string')
                console.log('REPLAY OCR',JSON.stringify(e.data.data.text.slice(0,400)))
            })
          }
        }
      }
      navigator.mediaDevices.getDisplayMedia=async opts=>{
        window.asked=(window.asked||0)+1
        if(opts.audio!==false||opts.video?.displaySurface!=='browser')throw Error('Bad requested scope')
        const img=new Image()
        img.src='data:image/png;base64,'+data.image
        await img.decode()
        const canvas=document.createElement('canvas')
        canvas.width=img.width
        canvas.height=img.height
        const ctx=canvas.getContext('2d')
        const stream=canvas.captureStream(2)
        const t=stream.getVideoTracks()[0]
        window.simulatedTrack=t
        t.getSettings=()=>({displaySurface:'browser'})
        const timer=setInterval(()=>{
          if(t.readyState==='ended'){clearInterval(timer);return}
          ctx.drawImage(img,0,0)
        },250)
        return stream
      }
    },{image:previewImage.toString('base64'),debug:!!process.env.DEBUG_CHECKOUT_REPLAY})
    live.on('console',event=>{if(event.text().startsWith('REPLAY OCR'))console.log(event.text())})
    live.on('pageerror',e=>console.log('Page error',e.message.slice(0,160)))
    await live.goto(root+'/#product-analyst')
    await live.getByLabel('Product or question',{exact:true}).fill('FNIRSI HS-02A-B')
    await live.getByRole('button',{name:'Analyze',exact:true}).click()
    const check=live.getByRole('region',{name:'AliExpress checkout',exact:true})
    await check.waitFor({timeout:140000})
    await live.locator('.tl-answer-head').first().waitFor({timeout:130000})
    const publicPrice=other?'$29.99':'$61.26'
    await expect(check).toContainText(publicPrice)
    assert.ok(!requests.some(p=>p.includes('checkout-reader-7')))
    await check.screenshot({path:'test-results/checkout-no-install.png'})
    await check.getByText('Connect a private checkout (optional)').click()
    await check.getByRole('button',{name:'Connect until stopped'}).click()
    await expect(check).toContainText(mismatch||'Shared tab',{timeout:51000})
    await expect(check).toContainText(publicPrice)
    if(other){
      const picker=live.locator('.ali-item-inline').first()
      await expect(picker).toContainText(mismatch)
      await expect(picker.locator('option:checked')).toContainText(publicPrice+' subtotal')
    }else{
      await expect(check).toContainText('ZIP 97201 unconfirmed')
      await expect(check).toContainText('Included')
    }
    await expect(live.getByRole('button',{name:'Stop sharing'})).toBeVisible()
    assert.equal(await live.evaluate(()=>window.simulatedTrack.enabled),false)
    // Advance only the test browser. No waiting for, or changing, the
    // server's clock. A stale preview must be reread on the same connection.
    const reads=requests.filter(p=>p.endsWith('/eng.traineddata.gz')).length
    console.log('PASS initial screen, checking renewal with the existing connection')
    await live.clock.setFixedTime(new Date(await live.evaluate(()=>Date.now()+16*60000)))
    await live.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')))
    await expect.poll(()=>requests.filter(p=>p.endsWith('/eng.traineddata.gz')).length,
      {timeout:60000}).toBeGreaterThan(reads)
    console.log('Rechecking selection',await check.locator('option:checked').textContent())
    await expect(check).toContainText(mismatch||'Shared tab',{timeout:51000})
    await expect(check).toContainText(other?'97201.':'ZIP 97201 unconfirmed')
    assert.equal(await live.evaluate(()=>window.asked),1)
    await live.getByRole('button',{name:'Stop sharing'}).click()
    assert.equal(await live.evaluate(()=>window.simulatedTrack.readyState),'ended')
    assert.ok(requests.includes('/checkout-reader-7/eng.traineddata.gz'))
    assert.deepEqual(external,[])
    console.log('PASS live app, simulated tab, automatic new read after 16 simulated minutes, one opt-in, ZIP unconfirmed')
  }
}finally{await browser?.close();server.close()}
