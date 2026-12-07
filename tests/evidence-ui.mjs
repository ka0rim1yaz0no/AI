import {openTool} from './chat-navigation.mjs'
import assert from 'node:assert/strict';
import {expect} from '@playwright/test';

const button=(p,name)=>p.getByRole('button',{name,exact:true});
async function disclosure(locator){if(!await locator.evaluate(node=>node.open))await locator.locator(':scope > summary').click();}
async function product(page,text){
  await button(page,'New chat').click();await page.getByLabel('Product or question').fill(text);await button(page,'Analyze product').click();
  await page.locator('.chat-turn').last().getByRole('button',{name:'Open product report'}).click();await page.locator('.ec-report').waitFor();
}
async function reference(page,name){const root=page.locator('.ec-references');await disclosure(root);const row=root.locator('.ec-reference-row').filter({has:page.locator('summary').filter({hasText:name})});await disclosure(row);return row;}
async function fields(form,pairs){for(const [label,value] of Object.entries(pairs)) await form.getByLabel(label,{exact:true}).fill(value);}
const common={'Exact variant or model identifier':'Stand X1','Country or market':'United States','Effective or quote date':'2026-01-01'};

export async function testReferenceEvidence(page) {
  const results=[];
  await product(page,'Product: Reference evidence test stand\nVariant: Stand X1');
  let offers=await reference(page,'eBay Product Research');
  const originalStatus=await offers.locator(':scope > summary small').innerText();assert.match(originalStatus,/Manual check|Not checked|Unavailable/i);
  async function price(ref,value,attach=false) {
    await button(offers,'Add product-specific evidence').click();const form=offers.locator('form.ec-editor');
    await form.getByLabel('Evidence format').selectOption('Authorized export');
    if(attach)await form.getByLabel('Attach authorized export, screenshot or quote').setInputFiles({name:'AISSISTLY-authorized-offer.csv',mimeType:'text/csv',buffer:Buffer.from('sku,accepted_amount\nStand X1,19.95')});
    await fields(form,{...common,'Exact document URL, export, capture or quote reference':ref,'Listing category':'Laptop stands','Asking, completed sale or confirmed accepted offer':'Confirmed accepted offer','Coupon, eligibility, minimum spend and final price':'Seller coupon excluded, single-unit offer','Accepted-offer amount or disclosure limitation':'Amount recorded in authorized export','Finding and supporting excerpt':`The matched test export records USD ${value} for the single-unit offer.`});
    await form.getByLabel('Finding outcome').selectOption('Matched');await form.getByLabel('Comparable figure').selectOption('sellingPrice');
    await fields(form,{'Observed numeric value':value,'Currency':'USD','Unit':'per stand','Quantity / pack':'1','Channel':'eBay US','Conditions and scope':'Completed transaction, shipping excluded'});
    await button(form,'Record finding').click();await expect(form).toHaveCount(0);
  }
  await price('Export A, SKU X1, transaction 143','19.95',true);
  await expect(offers.locator(':scope > summary small')).toHaveText(originalStatus);
  await expect(offers.getByRole('link',{name:/Download saved capture/})).toHaveAttribute('href',/base64,/);
  await price('Export B, SKU X1, transaction 212','22.50');
  const differences=page.locator('.ec-panel').filter({has:page.locator('summary').filter({hasText:'Evidence differences'})}).first();await expect(differences).toContainText('Unresolved');
  await expect(page.locator('.ec-decision')).toContainText('Pending verification');
  await button(differences,'Select applicable evidence').click();await differences.getByLabel('Applicable record').selectOption('0');await fields(differences,{'Numeric amount in the source record':'19.95','Why this record applies':'Export A confirms the matching store and accepted single-unit sale.'});await differences.getByLabel(/I checked the variant/).check();await button(differences,'Apply selected record').click();await expect(differences).toContainText('Resolved');
  results.push('Matched accepted-offer observations keep source access status, exact variant, coupon conditions and original authorized export. Conflicts require an explicit choice and justification.');
  const ip=await reference(page,'USPTO trademark search');await button(ip,'Add product-specific evidence').click();const form=ip.locator('form.ec-editor');
  await form.getByLabel('Evidence format').selectOption('Pasted record');
  await fields(form,{...common,'Exact document URL, export, capture or quote reference':'Test search capture 93','Queried term, image or design':'EXAMPLE STAND','Jurisdiction searched':'US','Rights owner':'Example test entity','Application, registration or patent record':'Fixture registration 123','Record status, goods/classes and relevant dates':'Active, test class 9','Finding and supporting excerpt':'Test registry record needs claims review for this stand.'});await button(form,'Record finding').click();
  await expect(page.locator('.ec-decision')).toContainText('unresolved');
  await button(page,'Save report').click();await expect(page.locator('.toast')).toContainText('Version 1');
  await openTool(page,'Saved reports');await page.getByRole('button',{name:/^Open Reference evidence test stand/i}).click();
  offers=await reference(page,'eBay Product Research');const notes=offers.locator('.ec-reference-note');await expect(notes).toHaveCount(2);await disclosure(notes.first().locator('.ec-evidence-panel'));await expect(notes.first()).toContainText('Seller coupon excluded');
  const saved=await reference(page,'USPTO trademark search');await disclosure(saved.locator('.ec-reference-note .ec-evidence-panel'));await expect(saved).toContainText('Fixture registration 123');await expect(saved).toContainText('Example test entity');
  await button(page,'Refresh research').click();await expect(page.locator('.toast')).toContainText('Version 2',{timeout:30000});
  offers=await reference(page,'eBay Product Research');await expect(offers.getByRole('link',{name:/Download saved capture/})).toBeVisible();await expect(differences).toContainText('Resolved');
  const exported=page.waitForEvent('download');await button(page,'Download report JSON').click();const download=await exported;const stream=await download.createReadStream();const chunks=[];for await(const chunk of stream)chunks.push(chunk);const snapshot=JSON.parse(Buffer.concat(chunks));
  assert.equal(snapshot.decision.verdict,'Pending verification');assert.equal(snapshot.referenceEvidence.ip_us_mark[0].facts.term,'EXAMPLE STAND');assert.equal(snapshot.referenceEvidence.us_sold[0].originalCheck.status,originalStatus);assert.equal(Object.values(snapshot.referenceFiles).length,1);
  const bytes=Object.values(snapshot.referenceFiles)[0].data.split(',')[1];assert.equal(Buffer.from(bytes,'base64').toString(),'sku,accepted_amount\nStand X1,19.95');
  results.push('Saving, reopening, refreshing and exporting preserve exact evidence, capture bytes, original status, IP term/jurisdiction/owner/record/status and the documented selection.');
  await button(page,'Edit costs').click();const sellGroup=page.locator('.ec-group').filter({has:page.locator('summary').filter({hasText:'Selling price and expected losses'})});await disclosure(sellGroup);await expect(page.getByLabel('Selling price per unit',{exact:true})).toHaveValue('19.95');
  await product(page,'Product: Incompatible quotes test\nSupplier unit price: USD 10\nUnit: per box\nPack size: 5\nVariant: red\nSource: Quote A\n\nSupplier unit price: CNY 10\nUnit: per item\nVariant: blue\nSource: Quote B');
  await expect(differences).toContainText('Different scope');await expect(differences).toContainText(/red.*blue|blue.*red/);await expect(differences).toContainText(/USD.*CNY|CNY.*USD/);await expect(page.locator('.ec-decision')).toContainText('Pending verification');
  await button(differences,'Select applicable evidence').click();const recordSelect=differences.getByLabel('Applicable record');
  const usdOption=await recordSelect.locator('option').filter({hasText:'USD 10'}).getAttribute('value');await recordSelect.selectOption(usdOption);
  await fields(differences,{'Numeric amount in the source record':'10','Why this record applies':'The red test model is priced by the verified five-item box.'});await differences.getByLabel(/I checked the variant/).check();await button(differences,'Apply selected record').click();await expect(differences).toContainText('Document the conversion');
  await differences.getByLabel('Apply a documented currency or unit conversion').check();await fields(differences,{'Units covered by the quote':'5','Conversion record or rate source':'Carton specification TEST-5','Conversion observation date':'2026-01-01','Conversion basis and applicable terms':'Five individual red stands per priced box.'});await button(differences,'Apply selected record').click();await expect(differences).toContainText('Resolved');
  await button(page,'Edit costs').click();await expect(page.getByLabel('Supplier unit price',{exact:true})).toHaveValue('2');
  results.push('USD 10 per box and CNY 10 per item stay distinct. The box price cannot bind until a dated 5-item conversion computes USD 2 per unit.');
  return results;
}
