import assert from 'node:assert/strict';
import { chromium, expect } from '@playwright/test';

const site = process.env.AISSISTLY_CHECK_SITE || 'https://aissistly.srv1624366.hstgr.cloud';
const browser = await chromium.launch({ executablePath:process.env.AISSISTLY_CHROME || undefined, headless:true });
try {
  const page = await browser.newPage({ viewport:{width:1400,height:950}, reducedMotion:'reduce' });
  await page.goto(site);
  const accepted = page.waitForResponse(r => new URL(r.url()).pathname === '/api/research' && r.request().method() === 'POST');
  await page.getByLabel('Product or question').fill('eBay');
  await page.getByRole('button',{name:'Analyze product'}).click();
  const { id, chatId } = await (await accepted).json();
  const answer = page.locator('.chat-answer');
  await expect(answer).toContainText(/most-bought item is unverified/i,{timeout:180000});
  const answerText = await answer.innerText();
  assert.match(answerText, /manufacturer announcement/i);
  const job = await (await page.request.get(site + '/api/jobs/' + id)).json();
  const sources = job.result.sources.filter(s => s.style && new URL(s.url).hostname === 'pages.ebay.com');
  for (const source of sources) {
    assert.ok(source.checkedAt && source.period && source.recordLocator);
    assert.ok(answerText.includes(source.period));
  }
  if (sources.length) {
    await page.locator('.chat-sources summary').click();
    await expect(page.locator('.chat-sources a').first()).toBeVisible();
  } else {
    assert.ok(job.result.warnings.length, 'Unverified rankings must report a source-access limitation');
  }
  console.log('Public marketplace reply:', answerText);
  console.log('Retrieved publisher records:', JSON.stringify(sources.map(({url,period,scope,unit,recordLocator}) => ({url,period,scope,unit,recordLocator}))));
  console.log('Source limitations:', JSON.stringify(job.result.warnings));
  assert.equal((await page.request.delete(site + '/api/chats/' + chatId)).status(),200);
} finally {
  await browser.close();
}
