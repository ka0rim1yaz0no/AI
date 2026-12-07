import {openTool} from './chat-navigation.mjs'
// Verify the deployed app from a fresh browser workspace using public product names only.
import {existsSync} from 'node:fs'
import {mkdir,writeFile} from 'node:fs/promises'
import {chromium,expect} from '@playwright/test'

const base=process.env.AISSISTLY_PUBLIC_URL||'https://aissistly.srv1624366.hstgr.cloud'
const chrome='C:/Program Files/Google/Chrome/Application/chrome.exe'
const browser=await chromium.launch({executablePath:process.env.CHROME_PATH||(existsSync(chrome)?chrome:undefined),headless:true})
const page=await browser.newPage({viewport:{width:1365,height:900},reducedMotion:'reduce'})
const browserErrors=[]
page.on('pageerror',e=>browserErrors.push(e.message))
try {
  const res=await page.goto(base,{timeout:45000})
  expect(res.status()).toBe(200)
  const jobResults=[]
  page.on('response',async response=>{
    if(!response.url().includes('/api/jobs/'))return
    const job=await response.json().catch(()=>({}))
    if(job.status==='done')jobResults.push(job.result)
  })
  await page.getByRole('textbox',{name:'Product or question'}).fill('What should I verify before importing a stainless steel bottle?\nProduct: Stainless steel bottle\nMaterial: Stainless steel\nHS code: 961700')
  await page.getByRole('button',{name:'Analyze product',exact:true}).click()
  await expect(page.locator('.chat-answer').last()).toBeVisible({timeout:240000})
  await expect(page.locator('.ec-report')).toHaveCount(0)
  await page.locator('.chat-turn').last().getByRole('button',{name:'Open product report'}).click()
  await expect(page.locator('.ec-report h1')).toContainText('Stainless steel bottle',{timeout:240000})
  await expect(page.locator('.ec-imprint')).toContainText('AI/SSISTLY')
  const sources=page.locator('summary').filter({hasText:'Opened sources'})
  await sources.click()
  await expect(page.locator('.ec-source a').first()).toBeVisible()
  await page.getByRole('button',{name:'Save report',exact:true}).click()
  await expect(page.locator('.toast')).toContainText('Version 1')
  for(const [id,label] of [['calculator','Cost calculator'],['comparison','Product comparison'],['trends','Market trends'],['reports','Saved reports'],['chat','Analyst chat']]){
    await openTool(page,label)
    await expect(id==='chat'?page.getByRole('textbox',{name:'Product or question'}):page.getByRole('heading',{name:label,exact:true})).toBeVisible()
  }
  await page.locator('.route-toggle').click()
  await page.locator('.route-menu').getByText('USA → China').click()
  await expect.poll(()=>jobResults.filter(r=>r.direction==='US_CN').length,{timeout:240000}).toBeGreaterThan(0)
  await expect(page.locator('.chat-answer').last()).toBeVisible()
  await expect(page.locator('.ec-report')).toHaveCount(0)
  await page.locator('.chat-turn').last().getByRole('button',{name:'Open product report'}).click()
  await expect(page.locator('.ec-report-meta')).toContainText('USA → China',{timeout:240000})
  for(const label of ['Cost calculator','Product comparison','Market trends','Saved reports','Analyst chat']){
    await openTool(page,label)
    await expect(page.locator('.route-toggle')).toContainText('USA → China')
    await expect(label==='Analyst chat'?page.getByRole('textbox',{name:'Product or question'}):page.getByRole('heading',{name:label,exact:true})).toBeVisible()
  }
  expect(browserErrors).toEqual([])
  const evidence=jobResults.map(r=>({direction:r.direction,checkedAt:r.checkedAt,sources:r.sources.map(s=>({title:s.title,url:s.url,checkedAt:s.checkedAt})),limitations:r.warnings}))
  const result={address:base,checkedAt:new Date().toISOString(),screensPerDirection:5,evidence}
  await mkdir('test-results',{recursive:true})
  await writeFile('test-results/AISSISTLY-public.json',JSON.stringify(result,null,2))
  console.log(JSON.stringify({address:base,screensPerDirection:5,evidence:evidence.map(r=>({route:r.direction,sources:r.sources.length,sourceHosts:[...new Set(r.sources.map(s=>new URL(s.url).host))],limitations:r.limitations.length}))}))
} finally {await browser.close()}
