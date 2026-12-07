import assert from 'node:assert/strict';
import { chromium } from '@playwright/test';
import { openTool } from '../tests/chat-navigation.mjs';

const site = 'https://aissistly.srv1624366.hstgr.cloud';
const auditTitle = 'Public verification fixture - insulated cup';
const executablePath = process.env.AISSISTLY_CHROME || undefined;
const browser = await chromium.launch({ executablePath, headless: true });
const context = await browser.newContext({ reducedMotion: 'reduce', viewport: { width: 1360, height: 980 } });
const page = await context.newPage();
const api = context.request;
const wait = ms => new Promise(resolve => setTimeout(resolve, ms));

async function research(query, extra = {}) {
  const submission = await api.post(site + '/api/research', { data: { direction: 'CN_US', query, ...extra } });
  assert.equal(submission.status(), 202);
  const { id } = await submission.json();
  const limit = Date.now() + 300000;
  while (Date.now() < limit) {
    const state = await (await api.get(site + '/api/jobs/' + id)).json();
    if (state.status === 'done') return state.result;
    assert.notEqual(state.status, 'error', state.error);
    await wait(900);
  }
  throw new Error('The public research job did not complete within five minutes');
}

async function openDetails(element) {
  if (!await element.evaluate(details => details.open)) await element.locator(':scope > summary').click();
}

try {
  assert.equal((await page.goto(site)).status(), 200);
  await page.getByLabel('Product or question').waitFor();
  const report = await research('Product: ' + auditTitle + '\nQuestion: Check the U.S. Census monthly bilateral goods trade series for imports from China.');
  const census = report.sections.flatMap(s => s.items).find(r => r.label === 'U.S. goods imports from China');
  assert.ok(census?.evidence, 'The Census import record was unavailable');
  assert.equal(census.status.toLowerCase(), 'sourced');
  assert.match(census.source, /census\.gov\//);
  assert.match(census.recordLocator, /Imports column/i);
  assert.equal(census.currency, 'USD');
  assert.match(census.unit, /million/i);
  assert.match(census.country, /USA.*China/i);
  assert.match(census.effectiveDate, /^\d{4}-\d{2}$/);
  assert.ok(census.checkedAt);
  console.log('Census record', JSON.stringify({
    value: census.value, locator: census.recordLocator, period: census.effectiveDate, market: census.country,
    unit: census.unit, source: census.source, checkedAt: census.checkedAt, scope: census.conditions,
  }));

  const saved = await api.post(site + '/api/reports', { data: { direction: 'CN_US', title: report.title, report } });
  assert.equal(saved.status(), 201);
  const snapshot = await saved.json();
  await page.reload();
  await openTool(page, 'Saved reports');
  await page.getByRole('button', { name: new RegExp('Open ' + auditTitle) }).click();
  const record = page.locator('.ec-report-row').filter({ has: page.getByText(census.label, { exact: true }) }).first();
  await openDetails(page.locator('.ec-report-group').filter({ has: record }).first());
  const panel = record.locator('.ec-evidence-panel').first();
  assert.match(await panel.locator(':scope > summary').innerText(), /View evidence/i);
  await openDetails(panel);
  const evidence = await panel.innerText();
  assert.ok(evidence.includes(census.recordLocator));
  assert.ok(evidence.includes(census.effectiveDate));
  assert.match(evidence, /million USD|USD.*million/i);
  console.log('Public figure-level View evidence opened its exact Census row and observation period.');

  const conflict = await research([
    'Product: ' + auditTitle, 'Question: Compare these supplier quotes.',
    'https://aissistly.srv1624366.hstgr.cloud/models/missing-verification-record.txt', '',
    'Supplier unit price: USD 7', 'Variant: red', 'Source: Explicit test quote A', '',
    'Supplier unit price: USD 9', 'Variant: blue', 'Source: Explicit test quote B',
  ].join('\n'));
  const disputed = conflict.evidenceConflicts.find(c => c.field === 'unitPrice');
  assert.ok(disputed?.material);
  assert.ok(disputed.records.length >= 2);
  assert.equal(conflict.economicInputs.unitPrice, undefined);
  assert.equal(conflict.decision.verdict, 'Pending verification');
  const copy = conflict.sources.find(s => s.url === census.source && s.previousVersion);
  const originalSource = report.sources.find(s => s.url === census.source);
  assert.ok(copy, 'The saved Census source was not identified as historical');
  assert.equal(copy.checkedAt, originalSource.checkedAt);
  const reopened = await (await api.get(site + '/api/reports/' + snapshot.id)).json();
  assert.equal((reopened.report || reopened).title, report.title);
  console.log('Conflict and saved fallback', JSON.stringify({
    verdict: conflict.decision.verdict, disputed: disputed.field, observations: disputed.records.length,
    savedCheckDate: copy.checkedAt, previousVersion: copy.previousVersion,
  }));

  await page.getByRole('button', { name: 'New chat', exact:true }).click();
  await page.getByLabel('Product or question').fill('What is the newest product in China?');
  await page.getByRole('button', { name: 'Analyze product' }).click();
  const reply = page.locator('.chat-answer').last();
  await reply.waitFor({ timeout: 300000 });
  const text = await reply.innerText();
  assert.match(text, /launch|announcement/i);
  assert.match(text, /20\d\d-\d\d-\d\d/);
  console.log('Public newest-product reply', text.slice(0,1000));
} finally {
  await browser.close();
}
