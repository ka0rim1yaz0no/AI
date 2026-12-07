import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { chromium, expect } from '@playwright/test';

const site = process.env.AISSISTLY_CHECK_SITE || 'https://aissistly.srv1624366.hstgr.cloud';
const { version: selectorVersion } = JSON.parse(await readFile(new URL('../server/AISSISTLY_Analyst_Model.json', import.meta.url), 'utf8'));
assert.ok(selectorVersion);
const browser = await chromium.launch({ executablePath:process.env.AISSISTLY_CHROME || undefined, headless:true });
const cases = [
  {prompt:"My unit cost is USD 9 and my selling price is USD 15. What are my gross margin and markup?", method:'margin', words:[/40%/, /66\.67%/]},
  {prompt:"Change the selling price to USD 12, keeping the same cost. What is my gross margin now?", method:'margin', sameChat:true, words:[/USD 9\.00/, /25%/, /33\.33%/]},
  {prompt:'Supplier A quotes USD 4 per unit with MOQ 36 units. Supplier B quotes USD 3 per unit with MOQ 60 units. Compare the minimum cash commitments.', method:'supplier', words:[/USD 144\.00/, /USD 180\.00/, /USD 36\.00 less/]},
  {prompt:'如何比较两家供应商的报价？', method:'supplier', words:[/报价/, /交货|运费|运输/]},
  {prompt:'Product: Tactile index tabs', method:null, title:'Tactile index tabs', words:[/Tactile index tabs|merchant catalog|variant/i]},
  {prompt:'Product: Wire clips\nQuantity: 140\nSupplier unit price: USD 2.50\nPrice tier: 100-199\nFreight: USD 14', method:null, title:'Wire clips', words:[/\$350\.00/,/\$364\.00/]},
  {prompt:'Change the order from 140 units to 115 units.', method:null, sameChat:true, title:'Wire clips', words:[/115 units/,/\$287\.50/,/\$301\.50/]},
  {prompt:'Make it 85 units.', method:null, sameChat:true, title:'Wire clips', words:[/85 units/,/tier/], withheldPrice:true},
  {prompt:'eBay', method:null, words:[/most-bought item is unverified/i]},
];
try {
  const page = await browser.newPage({ viewport:{width:1440,height:940}, reducedMotion:'reduce' });
  await page.goto(site);
  const chats = [];
  for (const { prompt, method, words, sameChat, title, withheldPrice } of cases) {
    if (!sameChat) await page.getByRole('button',{name:'New chat',exact:true}).click();
    await page.getByLabel('Product or question').fill(prompt);
    const queued = page.waitForResponse(r => r.request().method()==='POST' && new URL(r.url()).pathname==='/api/research');
    await page.getByRole('button',{name:'Analyze product'}).click();
    const response = await queued;
    assert.equal(response.status(),202);
    const { id, chatId } = await response.json();
    if (sameChat) assert.equal(chats.at(-1),chatId);
    else chats.push(chatId);
    const answer = page.locator('.chat-answer').last();
    for (const word of words) await expect(answer).toContainText(word,{timeout:120000});
    const result = (await (await page.request.get(site+'/api/jobs/'+id)).json()).result;
    assert.equal(result.analysisMethod?.name || null,method);
    if (method) assert.equal(result.analysisMethod.selectorVersion,selectorVersion);
    if (title) assert.equal(result.title,title);
    if (withheldPrice) assert.equal(result.economicInputs?.unitPrice,undefined);
    console.log(JSON.stringify({prompt, method:result.analysisMethod || null, answer:result.answer.slice(0,350)}));
  }
  for (const id of chats) assert.equal((await page.request.delete(site+'/api/chats/'+id)).status(),200);
} finally {
  await browser.close();
}
