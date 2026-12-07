import assert from 'node:assert/strict';
import { chromium } from '@playwright/test';
import { openTool } from '../tests/chat-navigation.mjs';

const address = 'https://aissistly.srv1624366.hstgr.cloud';
const options = process.env.AISSISTLY_CHROME ? { executablePath: process.env.AISSISTLY_CHROME } : {};
const browser = await chromium.launch({ ...options, headless: true });
try {
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 }, reducedMotion: 'reduce' });
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  const response = await page.goto(address);
  assert.equal(response.status(), 200);
  const security = await response.securityDetails();
  assert.ok(security?.issuer, 'HTTPS certificate details missing');
  await page.getByLabel('Product or question').waitFor();
  console.log('Desktop chat and HTTPS passed. TLS issuer:', security.issuer);

  for (const name of ['Cost calculator', 'Product comparison', 'Market trends', 'Saved reports', 'Analyst chat']) {
    await openTool(page, name);
    if (name === 'Cost calculator') {
      await page.getByRole('button', { name: 'Load test data' }).click();
      assert.match(await page.locator('.ec-calc').innerText(), /22.5\s*%/);
    }
  }
  console.log('All five desktop screens and calculator demo margin passed');
  await page.locator('.direction-options').getByRole('button', { name: 'USA → China' }).click();
  assert.match(await page.locator('.route-toggle').innerText(), /USA → China/);
  await page.locator('.direction-options').getByRole('button', { name: 'China → USA' }).click();
  await page.getByLabel('Product or question').fill('Explain in one short sentence why stainless steel resists rust.');
  await page.getByRole('button', { name: 'Analyze product' }).click();
  await page.locator('.chat-answer').first().waitFor({ timeout: 300000 });
  assert.match(await page.locator('.chat-answer').first().innerText(), /chrom|oxide|passiv/i);
  console.log('Public text reply:', await page.locator('.chat-answer').first().innerText());
  const artwork = await page.request.get(address + '/models/AISSISTLY-container.webp');
  assert.ok(artwork.ok());
  await page.getByLabel('Product photo').setInputFiles({
    name: 'AISSISTLY-container.webp', mimeType: 'image/webp', buffer: await artwork.body(),
  });
  await page.getByLabel('Product or question').fill('What color is the main object in this image? Answer in one short sentence.');
  await page.getByRole('button', { name: 'Analyze product' }).click();
  await page.locator('.chat-answer').nth(1).waitFor({ timeout: 300000 });
  const imageReply = await page.locator('.chat-answer').nth(1).innerText();
  console.log('Public image reply:', imageReply);
  assert.match(imageReply, /orange|copper|rust|red|terracotta|coral/i);
  assert.equal(await page.getByRole('button', { name: 'Open product report' }).count(), 0);
  await page.getByLabel('Product or question').fill('Research importing insulated stainless steel water bottles.');
  await page.getByRole('button', { name: 'Analyze product' }).click();
  const reportButton = page.getByRole('button', { name: 'Open product report' });
  await reportButton.waitFor({ timeout: 300000 });
  assert.equal(await page.locator('.chat-answer').count(), 3);
  await reportButton.click();
  await page.getByText('Decision summary', { exact: true }).waitFor();
  console.log('Live product report:', await page.locator('.ec-decision h2').innerText());
  assert.match(await page.locator('.ec-imprint').innerText(), /AI\/SSISTLY/);
  for (const [prompt, required] of [
    ['Marie Curie', [/radioactiv|radium|polonium/i]],
    ['100 mugs at $3 each plus $45 shipping: what is the goods and shipping cost per mug?', [/\$345(?:\.00)?/, /\$3\.45/]],
  ]) {
    await page.getByRole('button', { name: 'New chat', exact:true }).click();
    await page.getByLabel('Product or question').fill(prompt);
    await page.getByRole('button', { name: 'Analyze product' }).click();
    const responseText = page.locator('.chat-turn').last().locator('.chat-answer');
    await responseText.waitFor({ timeout: 300000 });
    const text = await responseText.innerText();
    for (const expected of required) assert.match(text, expected);
    console.log('Public reply to', prompt, text);
  }
  const cookies = await page.context().cookies();
  assert.ok(cookies.some(c => c.name === 'aissistly_workspace' && c.secure && c.httpOnly));
  const mobile = await browser.newPage({
    viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, reducedMotion: 'reduce',
  });
  await mobile.goto(address);
  await mobile.getByLabel('Product or question').waitFor();
  assert.equal(await mobile.evaluate(() => document.documentElement.scrollWidth > window.innerWidth), false);
  await openTool(mobile, 'Market trends');
  await mobile.getByRole('button', { name: 'Research trends' }).waitFor();
  console.log('Mobile menu, trends and width passed');
  assert.deepEqual(errors, []);
} finally {
  await browser.close();
}
