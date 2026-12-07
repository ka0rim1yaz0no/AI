import assert from 'node:assert/strict'
import {writeFile} from 'node:fs/promises'
import {chromium,expect} from '@playwright/test'

const site=process.env.AISSISTLY_CHECK_SITE||'https://aissistly.srv1624366.hstgr.cloud'
const mode=process.argv[2]||'candidate'
assert.ok(['baseline','candidate','live'].includes(mode))
const browser=await chromium.launch({headless:true,executablePath:process.env.AISSISTLY_CHROME||undefined,args:['--disable-webgl']})
const context=await browser.newContext({reducedMotion:'reduce'})
const page=await context.newPage()
const owned=new Set(),turns=[],originals=[]
async function independentRank(chartUrl){
  // New browser context without app cookies. Inspect the publisher's markup directly.
  const isolated=await browser.newContext()
  try{
    const fetch=await isolated.request.get(chartUrl,{timeout:9000,maxRedirects:0})
    if(fetch.status()!==200)return {chartUrl,http:fetch.status()}
    const html=await fetch.text()
    const dom=await isolated.newPage()
    await dom.route('**/*',r=>r.abort())
    const card=await dom.evaluate(source=>{
      const doc=new DOMParser().parseFromString(source,'text/html')
      const grid=doc.querySelector('.x-prp-top-products_grid')
      const links=grid?[...grid.querySelectorAll('a')]:[]
      const row=links.find(a=>[...a.querySelectorAll('.x-card_label .clipped')].some(n=>n.textContent.trim()==='Rank 1'))
      return {heading:doc.querySelector('h1')?.textContent.trim(),product:row?.querySelector('.x-card_details-title')?.textContent.trim(),productUrl:row?.getAttribute('href')?.split('?')[0]}
    },html)
    return {chartUrl,http:200,...card}
  }catch(err){return {chartUrl,error:err.name}}
  finally{await isolated.close()}
}
async function ask(query){
  const index=await page.locator('.chat-turn').count()
  await page.getByLabel('Product or question').fill(query)
  const [accepted]=await Promise.all([
    page.waitForResponse(r=>r.request().method()==='POST'&&new URL(r.url()).pathname==='/api/research',{timeout:80000}),
    page.getByRole('button',{name:'Analyze product',exact:true}).click()
  ])
  assert.equal(accepted.status(),202)
  const {id,chatId}=await accepted.json()
  owned.add(chatId)
  const answer=page.locator('.chat-turn').nth(index).locator('.chat-answer')
  await expect(answer).toBeVisible({timeout:160000})
  const job=await (await context.request.get(site+'/api/jobs/'+id)).json()
  assert.equal(job.status,'done')
  const data=job.result
  const turn={query,title:data.title,answer:await answer.innerText(),platform:data.marketplace?.platform,
    modes:data.marketplace?.modes,sections:(data.sections||[]).filter(s=>s.items?.length).map(s=>({title:s.title,rows:s.items.map(r=>({label:r.label,value:r.value,source:r.recordUrl||r.source,locator:r.recordLocator,checkedAt:r.checkedAt,conditions:r.conditions})).slice(0,9)})),
    sources:data.sources?.map(s=>({url:s.url,title:s.title,locator:s.recordLocator})),attempts:data.marketplace?.attempts}
  turns.push(turn)
  return turn
}
try{
  await page.goto(site)
  const first=await ask('check ebay the top 1 best seller when it comes to machine')
  if(mode!=='baseline'){
    const cards=page.locator('.ebay-ranks li')
    assert.ok(await cards.count()>=2,'The broad answer should show more than one independently sourced category.')
    const espresso=cards.filter({hasText:'Espresso & Cappuccino Machines'}).first()
    const chart=await espresso.getByRole('link',{name:'Open eBay chart'}).getAttribute('href')
    const product=await espresso.locator('.ebay-rank-name a').getAttribute('href')
    assert.match(chart,/^https:\/\/www\.ebay\.com\/t\//)
    assert.match(product,/^https:\/\/www\.ebay\.com\/p\/\d+/)
    const panel=espresso.locator('.ec-evidence-panel')
    await panel.locator('summary').click()
    await expect(panel).toContainText(/Rank 1|category rank/i)
    first.visibleEvidence={chart,product,excerpt:(await panel.innerText()).slice(0,1000)}
    await panel.locator('summary').click()
  }
  const next=await ask('What about espresso machines specifically?')
  if(mode!=='baseline'){
    const proof=await ask('Is that the number one selling machine across all of eBay today?')
    assert.match(first.answer,/sewing|espresso|engraver/i)
    assert.doesNotMatch(first.answer,/Jan(?:uary)?\s+to\s+Sept(?:ember)?/i)
    assert.match(first.answer,/rank|#1|first|top/i)
    assert.match(next.answer,/espresso|Breville/i)
    assert.doesNotMatch(next.answer,/need the variant, supplier price and order quantity/i)
    assert.ok(next.sources?.some(s=>/https:\/\/(?:www\.)?ebay\.com\/(?:b|t|p)\//.test(s.url))||next.sections.some(s=>s.rows.some(r=>/ebay\.com\/(?:b|t|p)\//.test(r.source))))
    assert.match(proof.answer,/cannot|can.t|no (?:one|single|verified|public|all)|not (?:a |the |establish)|only|unavailable|unverified|category|scope|各|不是/i)
    assert.doesNotMatch(proof.title,/^eBay · that machine$/i,'A pronoun must refer to the selected machine, not become a new category.')
    if(mode==='candidate'){
      await page.getByRole('button',{name:'New chat',exact:true}).click()
      const industrial=await ask('What are the best selling industrial machines on eBay US?')
      assert.match(industrial.answer,/CNC|laser|industrial sewing/i)
      assert.doesNotMatch(industrial.answer,/espresso|rowing machines|washing machines/i)
    }
    const urls=[...new Set([...(next.sources||[]).map(s=>s.url),...next.sections.flatMap(s=>s.rows.map(r=>r.source))])]
    const espresso=urls.find(href=>/^https:\/\/www\.ebay\.com\/t\/Espresso-Cappuccino-Machines\//i.test(href))
    if(espresso){
      const source=await independentRank(espresso)
      originals.push(source)
      if(source.product){
        assert.ok(next.answer.toLowerCase().includes(source.product.toLowerCase()),'The displayed espresso category must match eBay’s actual rank-one model.')
        assert.ok(source.productUrl?.includes('/p/'))
      }
    }
  }
}finally{
  for(const cid of owned){
    assert.ok((await context.request.delete(site+'/api/chats/'+cid)).ok())
    assert.equal((await context.request.get(site+'/api/chats/'+cid)).status(),404)
  }
  await browser.close()
  await writeFile(new URL('ebay-machines-'+mode+'.json',import.meta.url),JSON.stringify({site,checkedAt:new Date().toISOString(),turns,originals},null,2)+'\n')
  console.log(JSON.stringify(turns.map(t=>({query:t.query,answer:t.answer.slice(0,1750)}))))
}
