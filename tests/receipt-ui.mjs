// Reference text is authored here. The receipt uses invented data and no personal information.
import assert from 'node:assert/strict'
import {existsSync} from 'node:fs'
import {chromium, expect} from '@playwright/test'

const origin=process.env.AISSISTLY_TEST_URL || 'http://127.0.0.1:8765'
const chrome='C:/Program Files/Google/Chrome/Application/chrome.exe'
const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_PATH||(existsSync(chrome)?chrome:undefined)})
try {
  const page=await browser.newPage({reducedMotion:'reduce'})
  await page.goto(origin)
  const data=await page.evaluate(()=>{
    const c=document.createElement('canvas')
    c.width=1120;c.height=450
    const g=c.getContext('2d')
    g.fillStyle='white';g.fillRect(0,0,c.width,c.height)
    g.fillStyle='black';g.font='38px Arial'
    const text=['TEST SUPPLIER QUOTE','Paper towels','Quantity 24 units','Unit price USD 3.50','Goods subtotal USD 84.00']
    text.forEach((line,n)=>g.fillText(line,50,75+n*70))
    return c.toDataURL('image/png').split(',')[1]
  })
  await page.getByLabel('Product photo',{exact:true}).setInputFiles({name:'test-quotation.png',mimeType:'image/png',buffer:Buffer.from(data,'base64')})
  await page.getByLabel('Product or question').fill('Read the attached quote and transcribe the visible lines.')
  const result=page.waitForResponse(async r=>{
    if(!r.url().includes('/api/jobs/'))return false
    const data=await r.json().catch(()=>({}));return data.status==='done'
  },{timeout:250000})
  await page.getByRole('button',{name:'Analyze product',exact:true}).click()
  const {result:report}=await (await result).json()
  const text=page.locator('.chat-answer').last()
  for(const term of ['Unconfirmed transcription','24','3.50','84.00'])await expect(text).toContainText(term)
  assert.deepEqual(report.economicInputs,{})
  console.log(JSON.stringify({method:report.transcriptionMethod,referenceQuantity:24,referencePrice:'USD 3.50',
    referenceSubtotal:'USD 84.00',allThreeRead:true,automaticCostInputs:Object.keys(report.economicInputs).length}))
} finally { await browser.close() }
