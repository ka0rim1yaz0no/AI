import {openTool} from './chat-navigation.mjs'
import assert from 'node:assert/strict';
import {pathToFileURL} from 'node:url';
import {chromium,expect} from '@playwright/test';
import {spawn} from 'node:child_process';
import {join} from 'node:path';
import {tmpdir,homedir} from 'node:os';
import {existsSync} from 'node:fs';
import {mkdtemp,unlink,rmdir} from 'node:fs/promises';
import {once} from 'node:events';
import {testReferenceEvidence} from './evidence-ui.mjs';

async function expanded(page,name) {
  const summary=page.locator('.ec-panel>summary').filter({hasText:name}).first();
  if (!(await summary.evaluate(node=>node.parentElement.open))) await summary.click();
}
async function textOf(page,selector,label) {
  const row=page.locator(selector).filter({has:page.getByText(label,{exact:true})});
  return (await row.locator('strong').last().textContent()).trim();
}
export async function testCalculator(page) {
  const rows=[];
  await page.getByRole('button',{name:'Load test data',exact:true}).click();
  const metric=label=>textOf(page,'.ec-metrics .ec-metric',label),result=label=>textOf(page,'.ec-results>div',label);
  assert.equal(await metric('Landed cost / unit'),'$10.80');assert.equal(await result('Break-even selling price'),'$15.00');assert.equal(await result('Profit per unit'),'$4.50');assert.equal(await metric('Profit margin'),'22.5%');assert.ok(await page.getByText('Test data.',{exact:true}).isVisible());
  const unitCard=page.locator('.ec-metrics .ec-metric').filter({has:page.getByText('Landed cost / unit',{exact:true})});const proof=unitCard.locator('.ec-evidence-panel');await proof.locator(':scope > summary').click();await expect(proof).toContainText(/1,080.00 ÷ 100 = \$10.80/);await proof.locator('summary').filter({hasText:'Supplier unit price'}).click();assert.ok((await proof.innerText()).includes('Test fixture'));await proof.locator(':scope > summary').click();rows.push('Calculated figure opens its substituted formula, operands, and underlying input evidence');
  rows.push('Exact labeled test fixture: $10.80 landed, $15.00 break-even, $4.50 profit, 22.5% margin');
  await expanded(page,'Freight, insurance and import charges');
  const freight=page.getByRole('spinbutton',{name:'Freight per shipment',exact:true});await freight.fill('180');
  assert.equal(await metric('Upfront cash'),'$1,180.00');assert.equal(await result('Break-even selling price'),'$16.11');assert.equal(await result('Order profit'),'$350.00');assert.equal(await metric('Profit margin'),'17.5%');rows.push('Freight edit updates cash, margin, break-even, and order profit');
  await page.getByRole('checkbox',{name:'Freight included',exact:true}).check();assert.equal(await metric('Upfront cash'),'$1,000.00');assert.equal(await metric('Landed cost / unit'),'$10.00');rows.push('Freight included in another quote counted once');
  await page.getByRole('checkbox',{name:'Freight included',exact:true}).uncheck();await freight.fill('80');
  const duty=page.getByRole('spinbutton',{name:'Base duty rate',exact:true});await duty.fill('');assert.equal(await metric('Landed cost / unit'),'Quote needed');await expanded(page,'Decision and verification');assert.ok(await page.getByText('Verify base duty rate.',{exact:true}).isVisible());await duty.fill('0');rows.push('Missing duty blocks landed cost; explicit zero restores the calculation');
  await page.getByLabel('Earliest quote expiry',{exact:true}).fill('2000-01-01');assert.ok(await page.getByText('Quote expired before today or the intended entry date. Request a new dated quote.',{exact:true}).isVisible());await page.getByLabel('Earliest quote expiry',{exact:true}).fill('');rows.push('Expired quote flagged before purchase');
  await page.getByRole('spinbutton',{name:'Supplier MOQ',exact:true}).fill('300');await expanded(page,'Budget and purchasing limits');assert.equal(await textOf(page,'.ec-budget .ec-metric','MOQ affordability'),'MOQ cannot be funded');assert.equal(await textOf(page,'.ec-budget .ec-metric','Affordable order quantity'),'192 units');rows.push('$2,000 cannot fund a 300-unit MOQ, even with a positive margin');
  await page.getByRole('button',{name:'High',exact:true}).click();await freight.fill('200');assert.equal(await metric('Upfront cash'),'$1,200.00');await page.getByRole('button',{name:'Base',exact:true}).click();assert.equal(await metric('Upfront cash'),'$1,080.00');rows.push('Independent scenario changes preserve the base case');
  await expanded(page,'Formulas and substituted values');assert.ok(await page.getByText('($10.80 + $2.70) ÷ (1 − 10%) = $15.00',{exact:true}).isVisible());rows.push('Substituted, currency-qualified formulas displayed');
  await page.setViewportSize({width:390,height:844});
  try {
    await page.waitForFunction(()=>window.innerWidth===390 && document.querySelector('.ec-calc')?.getBoundingClientRect().right<=391 && document.documentElement.scrollWidth<=391,{},{timeout:3000});
  } catch {
    const overflow=await page.evaluate(()=>[...document.querySelectorAll('body *')].filter(el=>el.getBoundingClientRect().right>391).slice(0,15).map(el=>[el.tagName,el.className,el.getBoundingClientRect().right]));throw new Error('Mobile overflow '+JSON.stringify(overflow));
  }
  rows.push('Calculator fits a 390px mobile viewport');
  await page.setViewportSize({width:1366,height:900});
  await expanded(page,'Dated customs and marketplace schedules');
  const rule={source:'Synthetic seller statement, row 2',country:'US',currency:'USD',marketplace:'Direct retail',
    category:'Household',plan:'Individual',fulfillment:'Self',start:'2020-01-01',checked:'2020-01-01',
    includeBuyerShipping:true,includeSalesTax:true,tierMode:'marginal',tiers:[{upTo:10,rate:10},{upTo:null,rate:5}],fixed:.3};
  for(const [label,value] of Object.entries({'Marketplace fee category':'Household','Selling plan':'Individual',
    'Fulfillment method':'Self','Shipping collected per sale':'3','Sales tax collected per sale':'2','Marketplace fee schedule':JSON.stringify(rule)}))
    await page.getByLabel(label,{exact:true}).fill(value);
  assert.equal(await result('Marketplace fee per sale'),'$2.05');
  assert.equal(await result('Profit per unit'),'$7.45');
  const feeEvidence=page.locator('.ec-results > div').filter({has:page.getByText('Marketplace fee per sale',{exact:true})}).locator('.ec-evidence-panel');
  await feeEvidence.locator(':scope > summary').click();
  await expect(feeEvidence).toContainText('$20.00 item price + $3.00 buyer shipping + $2.00 collected tax = $25.00');
  rows.push('A dated tier schedule prices the order and exposes buyer shipping, collected tax and the exact fee basis');
  await page.getByRole('button',{name:'Return to live inputs'}).click();assert.equal(await metric('Upfront cash'),'Quote needed');rows.push('Leaving test data restores the live inputs');return rows;
}

export async function testReport(page) {
  const rows=[];
  async function openCurrentReport() {
    await page.locator('.chat-answer').last().waitFor({timeout:30000});
    await page.locator('.chat-turn').last().getByRole('button',{name:'Open product report'}).click();
    await page.locator('.ec-report').waitFor();
  }
  await page.getByRole('button',{name:'New chat'}).click();
  const original='Test aluminum', revision='Test anodized aluminum';
  await page.getByRole('textbox',{name:'Product or question'}).fill(`Product: Portable stand test fixture\nMaterial: ${original}`);
  const image=Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a1S8AAAAASUVORK5CYII=','base64');
  await page.getByLabel('Product photo').setInputFiles({name:'AISSISTLY-ambiguous-test.png',mimeType:'image/png',buffer:image});
  await page.getByRole('button',{name:'Analyze product'}).click();await openCurrentReport();
  assert.ok(await page.getByText('What does the photo show? Add the material, dimensions, model number or a close-up of the label.',{exact:true}).isVisible());assert.ok(await page.getByRole('button',{name:'Add product details'}).isVisible());rows.push('Unidentifiable photo prompts for material, dimensions, model or label; follow-up entry is available');
  await page.getByRole('button',{name:'Edit Material',exact:true}).click();
  const editor=page.locator('form.ec-editor');await editor.getByLabel('Value',{exact:true}).fill(revision);await editor.getByLabel('Source URL or quote reference',{exact:true}).fill('Supplier specification, test fixture');await editor.getByRole('button',{name:'Apply evidence'}).click();
  assert.ok(await page.locator('.ec-report-row > p').filter({hasText:revision}).isVisible());const material=page.locator('.ec-report-row').filter({has:page.getByRole('button',{name:'Edit Material',exact:true})});await material.locator('summary').filter({hasText:'Original evidence'}).click();assert.ok((await material.innerText()).includes(original));rows.push('Evidence edit records the revision and retains the original user-supplied material');
  await expanded(page,'Express, air and sea quotes');await page.getByRole('button',{name:'Edit air shipment quote'}).click();const q=page.locator('form.ec-editor');
  for(const [label,value] of Object.entries({'Shipment cost':'145','Purchased units in shipment':'100','Shipment weight and dimensions':'1 carton, 10 kg, 40×30×25 cm','Full route':'Shenzhen to Los Angeles','Delivery range':'7–10 days','Door-to-door or covered legs':'Door-to-door','Quote date':'2025-12-01','Valid through':'2099-12-31','Carrier or forwarder quote reference':'Air quote test fixture'})) await q.getByLabel(label,{exact:true}).fill(value);
  await q.getByRole('button',{name:'Save shipment quote'}).click();assert.ok((await page.locator('.ec-report').innerText()).includes('$1.45 per purchased unit'));await page.getByRole('button',{name:'Use air quote in calculator'}).click();assert.ok(await page.getByText('Quote applied to the active scenario.',{exact:true}).isVisible());rows.push('Dated air shipment quote calculates per-unit cost and transfers to matched scenario');
  await page.getByRole('button',{name:'Calculate a carrier rate'}).click();
  const worksheet=['Freight worksheet','service: Fixture express','mode: Express','direction: CN_US','origin: Shenzhen','destination: Chicago',
    'source: Operator test quote fixture FR1','date: 2025-12-01','expiry: 2099-12-31','scope: Port-to-port','units: 100','cartons: 2',
    'dimensions: 40.1 x 30 x 25 cm','weight: 4.1 kg','divisor: 5000 cm3/kg','dimension rounding: up 1 cm','weight rounding: up 0.5 kg',
    'billing: per carton','rate: USD 3.50/kg','minimum charge: 0','coverage: base only','conditions: Line haul only.'].join('\n');
  await page.getByRole('textbox',{name:'Carrier rate record'}).fill(worksheet);
  await page.getByRole('button',{name:'Calculate and save comparison'}).click();
  await expect(page.getByRole('status').filter({hasText:'Saved as a partial freight comparison'})).toContainText('USD 45.50');
  await page.getByRole('button',{name:'Use express quote in calculator'}).click();
  await expect(page.getByText('This comparison covers part of the route.',{exact:false})).toBeVisible();
  rows.push('A dated dimensional-rate record calculates a freight subtotal and keeps a partial route out of landed cost');
  await page.getByRole('button',{name:'Save report',exact:true}).click();
  await page.getByText('Saved report · Version 1',{exact:true}).waitFor();
  await openTool(page,'Saved reports');
  await page.getByRole('button',{name:/^Open Portable stand test fixture/i}).click();
  await page.locator('.ec-report-row > p').filter({hasText:revision}).waitFor();
  await expanded(page,'Express, air and sea quotes');assert.ok((await page.locator('.ec-report').innerText()).includes('$1.45 per purchased unit'));
  await page.getByRole('button',{name:'Edit costs'}).click();await expanded(page,'Freight, insurance and import charges');
  assert.equal(await page.getByRole('spinbutton',{name:'Freight per shipment',exact:true}).inputValue(),'145');
  rows.push('Reopening the saved report retains original and revised evidence, quote details, and edited calculator freight');
  for(const field of ['Country of manufacture','Shipping origin','Intended entry date']) assert.equal(await page.getByLabel(field,{exact:true}).inputValue(),'');
  rows.push('Manufacturing country, ship-from location and entry date remain blank until supplied');
  await page.getByRole('button',{name:'New chat'}).click();
  await page.getByRole('textbox',{name:'Product or question'}).fill('What should I sell with $2,000?\nMOQ: 250\nQuantity: 250\nPrice tier: 250+\nUnit price: USD 10');
  await page.getByRole('button',{name:'Analyze product'}).click();await openCurrentReport();await page.getByRole('heading',{name:'Budget shortlist'}).waitFor();
  assert.ok((await page.locator('.ec-decision').innerText()).includes('MOQ goods alone cost $2,500.00'));await page.getByRole('button',{name:'Edit costs'}).click();await page.getByRole('spinbutton',{name:'Supplier unit price',exact:true}).fill('5');await expanded(page,'Decision and verification');
  assert.match(await page.locator('.ec-panel').filter({has:page.locator('summary').filter({hasText:'Decision and verification'})}).innerText(),/Pending verification/);
  rows.push('Budget report surfaces MOQ cash shortfall with unknown fees; a lower price triggers fresh verification');
  await page.getByRole('button',{name:'New chat'}).click();
  await page.getByRole('textbox',{name:'Product or question'}).fill('What is trending in the USA?\nDemand: Test fixture with 38 catalog searches\nGeography and period: US sample catalog, four weeks');
  await page.getByRole('button',{name:'Analyze product'}).click();await openCurrentReport();await page.getByRole('heading',{name:'Market findings'}).waitFor();
  assert.match(await page.locator('.ec-findings').innerText(),/38 catalog searches/);assert.match(await page.locator('.ec-findings').innerText(),/User-supplied text/);assert.match(await page.locator('.ec-decision').innerText(),/time series/);
  rows.push('Trend report surfaces the supplied measure, source, period and market-specific next verification');
  return rows;
}

if (process.argv[1] && import.meta.url===pathToFileURL(process.argv[1]).href) {
  let isolated,temporaryDir,browser,url=process.env.AISSISTLY_APP_URL||'http://127.0.0.1:8765';
  try {
    if(process.argv.includes('--isolated')) {
      const port=Number(process.env.AISSISTLY_TEST_PORT||18762);temporaryDir=await mkdtemp(join(tmpdir(),'aissistly-economics-'));
      const bundled=join(homedir(),'.cache','codex-runtimes','codex-primary-runtime','dependencies','python','python.exe');
      const python=process.env.AISSISTLY_PYTHON || (existsSync(bundled)?bundled:process.platform==='win32'?'py':'python3');
      isolated=spawn(python,[...(python==='py'?['-3']:[]),'server/app.py','--port',String(port)],{windowsHide:true,env:{...process.env,AISSISTLY_DB:join(temporaryDir,'test.sqlite3'),AISSISTLY_OFFLINE:'1',AISSISTLY_VISION:'off'},stdio:['ignore','pipe','pipe']});
      await new Promise((resolve,reject)=>{const timer=setTimeout(()=>reject(new Error('Local test server failed to start')),20000);isolated.once('error',reject);isolated.once('exit',code=>{clearTimeout(timer);reject(new Error(`Test server exited with ${code}`));});isolated.stdout.on('data',chunk=>{if(chunk.toString().includes('ready at')){clearTimeout(timer);resolve();}});});url=`http://127.0.0.1:${port}`;
    }
    const chrome='C:/Program Files/Google/Chrome/Application/chrome.exe';
    const executablePath=process.env.AISSISTLY_BROWSER || process.env.CHROME_PATH || (existsSync(chrome)?chrome:undefined);
    browser=await chromium.launch({headless:true,executablePath,args:['--disable-gpu']});
    const page=await browser.newPage({viewport:{width:1366,height:900},reducedMotion:'reduce'});const errors=[];page.on('pageerror',e=>errors.push(e.message));page.setDefaultTimeout(15000);
    await page.goto(url,{waitUntil:'domcontentloaded',timeout:45000});await openTool(page,'Cost calculator');
    for(const line of await testCalculator(page)) console.log(`PASS ${line}`);
    if(isolated) for(const line of await testReport(page)) console.log(`PASS ${line}`);
    if(isolated) for(const line of await testReferenceEvidence(page)) console.log(`PASS ${line}`);
    assert.deepEqual(errors,[]);console.log('PASS No uncaught page errors');
  } finally {await browser?.close();if(isolated && isolated.exitCode===null){const end=once(isolated,'exit');isolated.kill();await end;}if(temporaryDir){for(const name of ['test.sqlite3','test.sqlite3-wal','test.sqlite3-shm'])await unlink(join(temporaryDir,name)).catch(()=>{});await rmdir(temporaryDir).catch(()=>{});}}
}
