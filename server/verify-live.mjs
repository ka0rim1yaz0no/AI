// Uses the real app and installed local vision model. A temporary database isolates this check.
import assert from 'node:assert/strict'
import {spawn} from 'node:child_process'
import {existsSync} from 'node:fs'
import {mkdir, mkdtemp} from 'node:fs/promises'
import {homedir, tmpdir} from 'node:os'
import {join} from 'node:path'
import {chromium, expect} from '@playwright/test'

const bundled = join(homedir(), '.cache', 'codex-runtimes', 'codex-primary-runtime', 'dependencies', 'python', 'python.exe')
const python = process.env.AISSISTLY_PYTHON || (existsSync(bundled) ? bundled : process.platform === 'win32' ? 'py' : 'python3')
const port = process.env.AISSISTLY_VISION_TEST_PORT || '18983'
const url = 'http://127.0.0.1:' + port
const temp = await mkdtemp(join(tmpdir(), 'AISSISTLY-vision-'))
const child = spawn(python, [...(python === 'py' ? ['-3'] : []), 'server/app.py', '--port', port], {
  env: {...process.env, AISSISTLY_DB: join(temp,'test.sqlite3'), AISSISTLY_PUBLIC:'0', AISSISTLY_HOSTED:'0', AISSISTLY_OFFLINE:'1', AISSISTLY_VISION:'on'},
  stdio: ['ignore','ignore','pipe'],
})
let browser
try {
  for (let i=0; i<80; i++) {
    if (child.exitCode !== null) throw Error('Could not start the isolated test server.')
    if (await fetch(url+'/api/status').then(r=>r.ok).catch(()=>false)) break
    await new Promise(resolve=>setTimeout(resolve,150))
  }
  const chrome='C:/Program Files/Google/Chrome/Application/chrome.exe'
  browser = await chromium.launch({executablePath:process.env.CHROME_PATH || (existsSync(chrome)?chrome:undefined), headless:true})
  const page = await browser.newPage({viewport:{width:1280,height:900},reducedMotion:'reduce'})
  await page.goto(url)
  if (process.argv.includes('--chat')) {
    const reply = async (text, index) => {
      const start=Date.now()
      await page.getByRole('textbox',{name:'Product or question'}).fill(text)
      await page.getByRole('button',{name:'Analyze product',exact:true}).click()
      const answer=page.locator('.chat-answer').nth(index)
      await expect(answer).toContainText(/lavender/i,{timeout:250000})
      return {seconds:(Date.now()-start)/1000, text:await answer.innerText()}
    }
    const first=await reply('Write a single short sentence that includes the exact flower name lavender.',0)
    const second=await reply('Which flower did we use in the previous sentence? Reply only with its name.',1)
    assert(second.text.length<150,'The reply should identify the previous turn’s flower.')
    await expect(page.getByRole('button',{name:'Open product report'})).toHaveCount(0)
    await mkdir('test-results',{recursive:true})
    await page.screenshot({path:'test-results/AISSISTLY-local-conversation.png'})
    console.log(JSON.stringify({test:'Live local contextual chat through browser',first,second},null,2))
  } else if (process.argv.includes('--names') || process.argv.includes('--trade')) {
    const names = process.argv.includes('--names')
    const prompt = names ? 'Eiffel Tower' : '100 mugs at $3 each plus $45 shipping: what is the goods and shipping cost per mug?'
    await page.getByRole('textbox',{name:'Product or question'}).fill(prompt)
    const start=Date.now()
    await page.getByRole('button',{name:'Analyze product',exact:true}).click()
    const answer=page.locator('.chat-answer').first()
    await expect(answer).toContainText(names?/Paris/i:'$3.45',{timeout:250000})
    if (!names) await expect(answer).toContainText('$345.00')
    await expect(page.getByRole('button',{name:'Open product report'})).toHaveCount(names?0:1)
    console.log(JSON.stringify({test:names?'Local general name identification':'Real in-chat trade arithmetic',seconds:(Date.now()-start)/1000,answer:await answer.innerText()},null,2))
    if(names){
      await page.getByRole('button',{name:'New chat',exact:true}).click()
      await page.getByRole('textbox',{name:'Product or question'}).fill('Bluetooth speaker')
      const productStart=Date.now()
      await page.getByRole('button',{name:'Analyze product',exact:true}).click()
      const description=page.locator('.chat-answer').first()
      await expect(description).toContainText(/wireless|audio|sound/i,{timeout:250000})
      await expect(page.getByRole('button',{name:'Open product report'})).toBeVisible()
      console.log(JSON.stringify({test:'Local bare product identification',seconds:(Date.now()-productStart)/1000,answer:await description.innerText()},null,2))
    }
  } else {
  const png = await page.evaluate(()=>{
    const canvas = document.createElement('canvas')
    canvas.width=192; canvas.height=192
    const c = canvas.getContext('2d')
    c.fillStyle='white'; c.fillRect(0,0,192,192)
    c.fillStyle='rgb(155,151,146)'; c.beginPath(); c.roundRect(65,35,61,129,8); c.fill()
    c.fillStyle='rgb(208,202,192)'; c.beginPath(); c.ellipse(95.5,35,30.5,11,0,0,Math.PI*2); c.fill()
    return canvas.toDataURL('image/png').split(',')[1]
  })
  await page.getByLabel('Product photo',{exact:true}).setInputFiles({name:'AISSISTLY-test-cylinder.png',mimeType:'image/png',buffer:Buffer.from(png,'base64')})
  await page.getByRole('textbox',{name:'Product or question'}).fill('I want to import this part. What could it be?')
  const start=Date.now()
  await page.getByRole('button',{name:'Analyze product',exact:true}).click()
  await expect(page.locator('.chat-answer')).toContainText('Likely photo matches (model estimates)',{timeout:250000})
  await page.getByRole('button',{name:'Open product report'}).click()
  const details=await page.locator('.ec-report section').filter({hasText:'Details to clarify'}).getByRole('listitem').allTextContents()
  assert(details.length >= 2, 'Model candidates and clarification should both be visible.')
  await mkdir('test-results',{recursive:true})
  await page.screenshot({path:'test-results/AISSISTLY-local-vision.png', fullPage:true})
  console.log(JSON.stringify({test:'Live Ollama upload via browser',seconds:(Date.now()-start)/1000,details},null,2))
  }
} finally {
  await browser?.close()
  child.kill()
}
