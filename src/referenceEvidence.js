export const evidenceDimensions = {
  country:'Country / market', currency:'Currency', unit:'Unit', variant:'Exact product variant', quantity:'Quantity / pack', channel:'Channel',
  effectiveDate:'Effective date', period:'Observation window', conditions:'Conditions and scope',
};

export const topicDetails = {
  'us-duty': {category:'customs',fields:{manufacture:'Country of manufacture',classification:'HTS code and classification rationale',entry:'Entry date and schedule edition',additional:'Additional tariffs and exclusions',remedies:'AD/CVD scope, producer and case record'}},
  'cn-duty': {category:'customs',fields:{manufacture:'Country of manufacture',classification:'China tariff code and rationale',entry:'Entry date and tariff schedule',vat:'VAT provision, rate and taxable base',additional:'Additional rates, valuation and conditions'}},
  'selling-price': {category:'market',fields:{category:'Listing category',priceType:'Asking, completed sale or confirmed accepted offer',condition:'Condition, pack and shipping terms',coupon:'Coupon, eligibility, minimum spend and final price',accepted:'Accepted-offer amount or disclosure limitation'}},
  demand: {category:'market',fields:{measure:'Search interest, BSR, units sold or import flows',category:'Exact category and ranking universe',period:'Geography and comparable time window',series:'Observed series, sample and interpretation limits'}},
  supplier: {category:'supplier',fields:{entity:'Registered legal name and identifier',existence:'Registry and existence finding',manufacturer:'Independent manufacturer / trading company evidence',payee:'Quote issuer and bank beneficiary match'}},
  'shipping-fees': {category:'freight',fields:{route:'Route and named places',dimensions:'Cartons, dimensions, weight and units',coverage:'Door-to-door or covered legs',expiry:'Quote validity and expiry date',exclusions:'Exclusions, surcharges and insurance',channelFees:'Selling channel, category and fee basis'}},
  compliance: {category:'compliance',fields:{regulator:'Authority and applicable product rule',screen:'Parties screened and screening result',certificate:'Certificate / test report identifier',model:'Certified model and manufacturer match',validity:'Issuing body, coverage and validity'}},
  ip: {category:'compliance',fields:{term:'Queried term, image or design',jurisdiction:'Jurisdiction searched',owner:'Rights owner',record:'Application, registration or patent record',recordStatus:'Record status, goods/classes and relevant dates'}},
};

export const topicKeyFor = item => item.topicKey || ({'U.S. duty':'us-duty','China duty and VAT':'cn-duty','Selling prices':'selling-price','Demand and trends':'demand',Suppliers:'supplier','Freight and selling fees':'shipping-fees',Compliance:'compliance','Intellectual property':'ip'})[item.topic] || '';

export function latestReferenceRecords(report={}) {
  return Object.values(report?.referenceEvidence || {}).filter(Array.isArray).flatMap(history=>history.filter(record=>!history.some(later=>later.replaces===record.id)));
}

const normalized=value=>String(value??'').trim().toLowerCase().replace(/\s+/g,' ');
const comparableValue=value=>{
  const raw=normalized(value);
  const numeric=raw.replace(/,/g,'');
  return /^-?\d+(\.\d+)?$/.test(numeric)?String(Number(numeric)):raw;
};

export function recordSignature(records=[]) {
  const fields=['id','kind','source','sourceName','recordUrl','recordLocator','value','status','direction','topicKey','country','currency','unit','variant','quantity','channel','packSize','condition','effectiveDate','observationDate','period','conditions','shippingTerms','taxTreatment','finding','outcome'];
  return JSON.stringify(records.map(record=>fields.map(key=>normalized(record?.[key]))).map(row=>JSON.stringify(row)).sort());
}

export function localConflicts(report) {
  const records=latestReferenceRecords(report).filter(r=>r.metric && String(r.value??'').trim() && r.direction===report.direction);
  for(const metric of new Set(records.map(r=>r.metric))) {
    const source=report.inputSources?.[metric],value=report.economicInputs?.[metric];
    if(source && value!==undefined && value!==null && value!=='')records.push({...source,...source.evidence,id:`original-${metric}`,value,metric,direction:report.direction});
  }
  const conflicts=[];
  records.forEach((a,index)=>records.slice(index+1).forEach(b=>{
    if(a.metric!==b.metric) return;
    const keys=['country','currency','unit','variant','quantity','channel','packSize','effectiveDate','observationDate','period','shippingTerms','taxTreatment','conditions'];
    const differences=keys.filter(k=>normalized(a[k]) && normalized(b[k]) && normalized(a[k])!==normalized(b[k]));
    for(const key of ['category','priceType','condition','coupon','accepted','measure','coverage','exclusions','channelFees']) {
      const left=a.facts?.[key],right=b.facts?.[key];
      if(normalized(left)&&normalized(right)&&normalized(left)!==normalized(right))differences.push({field:key,label:topicDetails[a.topicKey]?.fields[key]||key,values:[left,right]});
    }
    if(comparableValue(a.value)===comparableValue(b.value) && !differences.length) return;
    // A different written condition may describe a missing term, so it alone cannot settle a mismatch.
    const scoped=differences.some(k=>k!=='conditions');
    const id=[a.id,b.id].sort().join('|');
    const saved=report.evidenceResolutions?.[id];
    const resolution=saved && !saved.reviewRequired && saved.direction===report.direction && (saved.signature||recordSignature(saved.records))===recordSignature([a,b]) ? saved:null;
    conflicts.push({id,metric:a.metric,records:[a,b],differences,status:resolution?'Resolved':scoped?'Different scope':'Unresolved',resolution,scope:'manual'});
  }));
  return conflicts;
}

export function reportConflicts(report={}) {
  const original=(report?.evidenceConflicts || []).map((c,index)=>{
    const id=c.id || `research-${index}`, records=c.records || c.evidence || [],saved=report?.evidenceResolutions?.[id];
    const resolution=saved && !saved.reviewRequired && saved.direction===report.direction && (saved.signature||recordSignature(saved.records))===recordSignature(records)?saved:null;
    const status=normalized(c.status);
    return {...c,id,metric:c.metric || c.field || c.inputKey || c.label || 'Research evidence',records,differences:c.differences||[],status:resolution?'Resolved':status.includes('scope')||status==='different-basis'||status.includes('explain')?'Different scope':status==='resolved'?'Resolved':'Unresolved',resolution,scope:'research'};
  });
  return [...original,...localConflicts(report || {})];
}

const itemMoney=new Set(['unitPrice','sellingPrice','fulfillment']);
const shipmentMoney=new Set(['freight','insurance','fees']);
const percentages=new Set(['dutyRate','additionalRate','taxRate','sellingFee']);
const positive=value=>value!=='' && Number.isFinite(Number(value)) && Number(value)>0;

export function currentRecordIssue(record={},entryDate='',at=new Date(),field='') {
  const quality=record.quality || record.evidence?.quality || {}
  const financialField=itemMoney.has(field) || shipmentMoney.has(field) || percentages.has(field) ||
    ['fx','customsValue','taxBase','recoveryRate','recoveryAmount'].includes(field)
  if (record.useForCost===false || record.displayOnly===true || (financialField && quality.useForCurrentCost===false))
    return 'This record is retained for reference. Its terms do not establish a current cost.'
  if (['expired','future','stale','historical','directory','unverified','date-unknown'].includes(quality.status))
    return quality.detail || 'Recheck the original record before using it for a current cost.'
  if (record.actionablePrice===false || ['unavailable','reported-unavailable'].includes(record.availabilityStatus || quality.availabilityStatus))
    return 'This displayed price has unresolved availability or conditions. Add a quote applicable to your order.'
  const expires=record.validUntil || record.expiry || record.expiresAt || quality.validUntil
  const starts=record.validFrom || quality.validFrom
  const end=expires && Date.parse(/^\d{4}-\d\d-\d\d$/.test(expires)?expires+'T23:59:59.999Z':expires)
  const start=starts && Date.parse(starts)
  const current=at.getTime(), entry=Date.parse(entryDate)
  if ((expires && !Number.isFinite(end)) || (starts && !Number.isFinite(start)) || (Number.isFinite(start) && Number.isFinite(end) && end<start))
    return 'Confirm the stated validity dates on the original record.'
  if (Number.isFinite(end) && end<Math.max(current,Number.isFinite(entry)?entry:current))
    return 'The recorded validity ends before the purchase or entry date. Obtain a renewed quote.'
  if (Number.isFinite(start) && start>current)
    return 'This record takes effect in the future. It cannot establish a current purchase cost.'
  if (field==='fx' && ['dated','calculated'].includes(quality.status) && (quality.publisherHost || quality.effectiveDate)) {
    const day=Date.parse(at.toISOString().slice(0,10)), rateDay=Date.parse(String(quality.effectiveDate || '').slice(0,10))
    if (!Number.isFinite(rateDay) || rateDay>day || day-rateDay>7*86400000)
      return 'Obtain a dated reference rate from the past seven days for this conversion.'
  }
  if (['unitPrice','sellingPrice'].includes(field) && quality.status==='observed') {
    const checked=Date.parse(quality.checkedAt)
    if (!Number.isFinite(checked) || current<checked || current-checked>86400000)
      return 'Reopen the listing to verify the price and stock for this purchase.'
  }
  return ''
}

export function checkedTransfer(field,record,inputs,raw,conversion={}) {
  const recency=currentRecordIssue(record,inputs.entryDate,new Date(),field)
  if (recency) return {error:recency}
  const amount=Number(raw), text=String(record.value??'').replace(/,/g,'');
  if(String(raw??'').trim()==='' || !Number.isFinite(amount) || amount<0)return {error:'Enter the nonnegative numeric amount in the source record.'};
  const quotedMoney=[...text.matchAll(/(?:USD|CNY|RMB|GBP|EUR|US\$|[$¥€£])\s*([-+]?\d+(?:\.\d+)?)/gi)].map(m=>Number(m[1]));
  const parsed=quotedMoney.length?quotedMoney:(text.match(/[-+]?\d+(?:\.\d+)?/g)||[]).map(Number);
  if(!parsed.includes(amount) || (!quotedMoney.length && new Set(parsed).size>1))return {error:'Use the exact, unambiguous numeric amount in the source record. Record its unit and amount separately if needed.'};
  const monetary=itemMoney.has(field)||shipmentMoney.has(field), currency=String(record.currency||'').trim().toUpperCase(), target=field==='unitPrice'?inputs.supplierCurrency:inputs.currency;
  const unit=normalized(record.unit).replace(/\s+/g,' '), targetUnit=itemMoney.has(field)?'per item':shipmentMoney.has(field)?'per shipment':percentages.has(field)?'%':field==='fx'?`${inputs.currency}/${inputs.supplierCurrency}`:'units';
  if(!unit || monetary&&!currency)return {error:'Document the source unit and monetary currency before transferring this figure.'};
  const per=unit.replace(/^(?:per\s+|\/\s*|a\s+)/,'').trim();
  const pack=String(record.packSize||'').match(/\d+(?:\.\d+)?/);
  const nonSinglePack=(pack && Number(pack[0])!==1)||/\b(pack|box|carton|lot|dozen|hundred|thousand|million|kg|pound|tonne)s?\b/i.test(unit)||/\b(pack|box|carton|lot)\s+(?:of\s+)?[2-9\d]\d*/i.test(String(record.quantity||''));
  const identity=normalized([record.variant,record.product].filter(Boolean).join(' ')).split(/[^\p{L}\d]+/u);
  const single=/^(?:(?:sellable|purchased) )?(?:unit|piece|item|pc)s?$/.test(per)||unit==='each'||(unit.startsWith('per ')&&identity.includes(per));
  const aligned=itemMoney.has(field)?single&&!nonSinglePack:shipmentMoney.has(field)?/^(?:shipment|order)$/.test(per):percentages.has(field)?['%','percent','percentage points'].includes(unit):field==='fx'?unit.replace(/\s+per\s+|\s*\/\s*/g,'/').toUpperCase()===targetUnit:single&&!nonSinglePack;
  const same=!monetary || currency===target;
  if(field==='fx' && inputs.currency===inputs.supplierCurrency && amount!==1)return {error:'The rate for the same currency must be 1.'};
  if(['moq','tierMin','tierMax'].includes(field)&&!conversion.enabled&&!Number.isInteger(amount))return {error:'An order quantity or tier must be a whole number of units.'};
  if(!conversion.enabled) return aligned && same ? {value:amount,unit:targetUnit,currency:monetary?target:undefined} : {error:`The source basis (${currency?currency+' ':''}${unit}) differs from ${monetary?target+' ':''}${targetUnit}. Document the conversion before using it.`};
  if(!positive(conversion.numerator)||!positive(conversion.denominator)||(!same&&!positive(conversion.fx))||!conversion.source?.trim()||!conversion.reason?.trim()||!/^\d{4}-\d{2}-\d{2}$/.test(conversion.date||''))return {error:'Provide positive conversion factors, a dated supporting reference and the unit or currency basis.'};
  const ratio=Number(conversion.numerator)/Number(conversion.denominator);
  const packCount=Number(pack?.[0]||unit.match(/(?:pack|box|lot|carton)\s+(?:of\s+)?(\d+)/)?.[1]);
  if(itemMoney.has(field) && /box|pack|carton|dozen|lot/.test(unit) && packCount>0 && Math.abs(ratio-1/packCount)>1e-9)return {error:`This source covers ${packCount} items. The conversion must divide the quoted package amount by ${packCount}.`};
  if(percentages.has(field) && /fraction|decimal/.test(unit) && Math.abs(ratio-100)>1e-9)return {error:'Convert a decimal share to percent by multiplying by 100.'};
  if(percentages.has(field) && /basis point|^bps$/.test(unit) && Math.abs(ratio-0.01)>1e-9)return {error:'Convert basis points to percent by dividing by 100.'};
  const fx=same?1:Number(conversion.fx), converted=amount*fx*Number(conversion.numerator)/Number(conversion.denominator);
  if(!Number.isFinite(converted) || (['moq','tierMin','tierMax'].includes(field)&&!Number.isInteger(converted)))return {error:'The converted quantity must be finite and whole for a unit count.'};
  if(field==='fx' && inputs.currency===inputs.supplierCurrency && converted!==1)return {error:'The rate for the same currency must be 1.'};
  return {value:converted,unit:targetUnit,currency:monetary?target:undefined,conversion:{...conversion,fx,sourceValue:amount,sourceCurrency:currency,sourceUnit:unit,targetUnit,targetCurrency:monetary?target:undefined,result:converted,formula:`${amount} × ${fx} × ${conversion.numerator} ÷ ${conversion.denominator} = ${converted}`}};
}

export function hasDocumentedReview(record,directory=[]) {
  return !!record && !record.reviewRequired && record.status==='user-provided' && record.outcome==='confirmed' &&
    !!record.reference?.trim() && !!record.finding?.trim() && !/^https?:\/\/\S+$/i.test(record.finding.trim()) &&
    !(directory||[]).some(source=>source.url?.replace(/\/$/,'')===record.reference.trim().replace(/\/$/,'')) &&
    normalized(record.reference)!==normalized(record.finding) && /^\d{4}-\d\d-\d\d/.test(record.checkedAt || '');
}
