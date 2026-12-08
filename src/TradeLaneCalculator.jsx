import React, {useEffect, useState} from 'react';
import {calculateLane, chargeFields, editLaneInput, initialLaneInputs, laneRules} from './tradeLaneMath';
import './tradeLaneCalculator.css';

const comparisonKey = 'AISSISTLY.tradelane.comparisons.v1';
const money = new Intl.NumberFormat('en-US',{style:'currency',currency:'USD'});
const showMoney = n => Number.isFinite(n) ? money.format(n) : '—';
const showPercent = n => Number.isFinite(n) ? n.toFixed(1)+'%' : '—';
function comparisons() {
  try {
    const rows = JSON.parse(localStorage.getItem(comparisonKey) || '[]');
    return Array.isArray(rows) ? rows.filter(row => row && typeof row.id === 'string' && Number.isFinite(row.landed)) : [];
  } catch { return []; }
}
function Source({source}) {
  if (!source?.url || !/^https?:\/\//i.test(source.url)) return null;
  return <li><a href={source.url} target="_blank" rel="noreferrer">{source.title || source.label || source.url}</a>
    {source.date && <small>Record {source.date}{Date.now() - Date.parse(source.date) > 90 * 86400000 ? ' · older than 90 days' : ''}</small>}
    {source.checked && <small>Checked {source.checked}</small>}</li>;
}
function NumberField({name,label,inputs,set,proof,integer=false}) {
  return <div className="tl-calc-field"><label className="tl-field"><span>{label}</span><input type="number" min="0" step={integer ? '1' : 'any'}
    value={inputs[name]} onChange={event => set(name,event.target.value)} placeholder="Enter amount"/></label>
    {proof && <small>{proof.url && /^https?:\/\//i.test(proof.url) ? <a href={proof.url} target="_blank" rel="noreferrer">Source record</a> : 'Submitted figure'}{proof.checked && ' · '+proof.checked}</small>}</div>;
}
function Choice({name,label,options,inputs,set}) {
  return <label className="tl-field"><span>{label}</span><select aria-label={label} value={inputs[name]} onChange={event => set(name,event.target.value)}>
    {options.map(([key,title]) => <option key={key} value={key}>{title}</option>)}</select></label>;
}
const methods = [['express','Express parcel'],['air','Air freight'],['lcl','Sea · shared container'],['fcl','Sea · 40 ft container']];
const methodRules = {
  express:'Chargeable kilograms use the higher of actual weight and box volume in cm³ ÷ 5,000.',
  air:'Chargeable kilograms use the higher of actual weight and box volume in cm³ ÷ 6,000.',
  lcl:'Chargeable revenue tonnes use the highest of cubic metres, metric tonnes or the one-tonne minimum.',
  fcl:'Use the number of 40 ft containers confirmed for the load. The packing plan and payload determine the count.',
};
export default function TradeLaneCalculator({direction='CN_US',seed=null}) {
  const [i,setInputs] = useState(() => initialLaneInputs(direction,seed));
  const [saved,setSaved] = useState(comparisons);
  const [notice,setNotice] = useState('');
  useEffect(() => {
    setInputs(initialLaneInputs(direction,seed));
    setNotice('');
  },[direction,seed]);
  useEffect(() => {
    const sync = event => { if (event.key === comparisonKey || event.key === null) setSaved(comparisons()); };
    window.addEventListener('storage',sync);
    return () => window.removeEventListener('storage',sync);
  },[]);
  const set = (name,value) => {
    setInputs(prev => editLaneInput(prev,name,value,seed));
    setNotice('');
  };
  const result = calculateLane(i);
  const us = direction === 'CN_US';
  const privateUse = !us && i.regime === 'parcel';
  const sources = Array.isArray(seed?.sources) && (!seed.direction || seed.direction === direction) ? seed.sources : [];
  const fields = (entries) => entries.map(([name,label,integer]) =>
    <NumberField key={name} name={name} label={label} inputs={i} set={set} integer={integer}
      proof={!i.edited.includes(name) && i[name]!=='' && seed?.[name]!=null && Number(i[name])===Number(seed[name]) && sources.find(source=>source.field===name)}/>);
  const choice = (name,label,options) => <Choice name={name} label={label} options={options} inputs={i} set={set}/>;
  const ruleKeys = us ? ['mpf','harbor'] : i.regime === 'cbec' ? ['cbec','cbecBasis','general'] : [i.regime];
  const updateSaved = (makeNext) => {
    try {
      const next = makeNext(comparisons());
      localStorage.setItem(comparisonKey,JSON.stringify(next));
      setSaved(next);
      return true;
    } catch { setNotice('Browser storage could not save these changes.'); return false; }
  };
  const save = () => {
    if (!Number.isFinite(result.landed) || !i.name.trim() || result.unit===null) return;
    const entry = {id:crypto.randomUUID(),name:i.name.trim(),direction,quantity:i.quantity,date:new Date().toISOString().slice(0,10),
      landed:result.landed,unit:result.unit,profit:result.profit,roi:result.roi};
    if (updateSaved(prev => [entry,...prev])) setNotice('Comparison saved in this browser.');
  };
  const setExtras = () => {
    setInputs(prev => ({...prev,...Object.fromEntries(chargeFields.filter(key => prev[key] === '').map(key => [key,'0']))}));
    setNotice('Blank insurance, handling and optional selling costs now use your zero-cost assumption.');
  };
  return <div className="tl-calc">
    <div className="tl-calc-layout">
      <div className="tl-panel tl-calc-inputs">
        <header><h2>Landed cost worksheet</h2><p className="tl-note">Amounts are in USD. The worksheet starts with one unit and uses the figures you confirm.</p></header>
        <fieldset><legend>Shipment</legend><div className="tl-calc-fields">
          <label className="tl-field"><span>Product name</span><input value={i.name} maxLength="200" onChange={e=>set('name',e.target.value)} placeholder="Product and variant"/></label>
          {fields([['quantity','Order quantity',true]])}
          {choice('landedMode','Acquisition basis',[['itemized','Build from the shipment costs'],['total','Duty-paid delivered total']])}
          {i.landedMode === 'total' ? fields([['landedTotal','Duty-paid delivered order total ($)']]) : fields([['unitPrice','Supplier unit price ($)']])}
        </div></fieldset>
        {i.landedMode === 'total' ? <p className="tl-note">Use an all-in order total covering the goods, freight, insurance, duties, broker and inbound delivery for this quantity.</p> : <>
          <fieldset><legend>Freight and handling</legend><div className="tl-calc-fields">
            {choice('method','Shipping method',methods)}
            {choice('freightMode','Freight basis',[['rate','Calculate from a freight rate'],['total','Enter a shipment quote']])}
            {i.freightMode === 'total' ? fields([['freight','International freight per shipment ($)']]) : <>
              {i.method === 'fcl' ? fields([['containers','40 ft containers',true]]) : fields([
                ['weightKg','Packed weight per unit (kg)'],['lengthCm','Box length per unit (cm)'],['widthCm','Box width per unit (cm)'],['heightCm','Box height per unit (cm)']])}
              {fields([['freightRate','Freight rate ($ per '+({express:'kg',air:'kg',lcl:'revenue tonne',fcl:'container'}[i.method])+')']])}
            </>}
            {fields([['insurance','Insurance per shipment ($)'],['brokerFee','Broker fees per shipment ($)'],['deliveryFee','Inbound delivery per shipment ($)'],['otherImportFees','Other import charges per shipment ($)']])}
          </div>
          {i.freightMode==='rate' && <p className="tl-note">{methodRules[i.method]} Include carrier surcharges in your freight rate.</p>}
          </fieldset>
          <fieldset><legend>{us ? 'United States' : 'China'} import charges</legend><div className="tl-calc-fields">
            {choice('taxMode','Tax calculation',[['itemized','Apply rates and entry rules'],['total','Enter total assessed charges']])}
            {!us && choice('regime','Customs regime',[['general','General trade'],['cbec','Retail cross-border e-commerce'],['parcel','Personal parcel']])}
            {i.taxMode === 'total' ? fields([['importChargeTotal','Total duty, tax and entry fees ($)']]) : us ? <>
              <label className="tl-field"><span>Entry date</span><input type="date" value={i.entryDate} onChange={e=>set('entryDate',e.target.value)}/></label>
              {fields([['dutyRate','Base duty (%)'],['section301','Section 301 duty (%)'],['otherDutyRate','Other ad valorem duties (%)']])}
              {choice('entryType','Processing fee basis',[['','Select the entry type'],['formal','Formal · electronic'],['informal','Informal · automated, filer-prepared'],['custom','Enter applicable processing fee']])}
              {i.entryType === 'custom' && fields([['processingFee','Processing fee ($)']])}
              {['lcl','fcl'].includes(i.method) && fields([['harborRate','Harbor maintenance (%)']])}
            </> : <>
              {i.regime !== 'general' && fields([['fx','Customs exchange rate (CNY per USD)']])}
              {i.regime === 'parcel' ? fields([['parcelRate','Parcel classification rate (%)'],['parcelValue','Customs-assessed parcel value ($)']]) : <>
                {choice('dutyBasis','Product duty basis',[['percent','Percentage duties only'],['compound','Include a quantity-based duty']])}
                {i.dutyBasis==='compound' && fields([['specificDuty','Quantity-based duty per shipment ($)']])}
                {fields([['dutyRate','Base import duty (%)'],['otherDutyRate','Additional duty (%)'],['consumptionRate','Consumption tax (%)'],['specificTax','Specific consumption tax per shipment ($)'],['vatRate','Import VAT (%)']])}
                {i.regime==='cbec' && fields([['consumerValue','Retail transaction incl. freight and insurance ($)'],['annualSpend','Prior eligible purchases this year (CNY)']])}
              </>}
            </>}
          </div>
          {!us && i.regime!=='general' && <label className="tl-calc-check"><input type="checkbox" checked={i.approvedConsumer} onChange={e=>set('approvedConsumer',e.target.checked)}/>
            {i.regime==='parcel' ? 'Eligible personal-use goods for the recipient' : 'Eligible positive-list product for an individual consumer'}</label>}
          {!us && i.regime==='parcel' && <label className="tl-calc-check"><input type="checkbox" checked={i.indivisible} onChange={e=>set('indivisible',e.target.checked)}/>The parcel contains one indivisible item</label>}
          <p className="tl-note">{us ? 'Base and additional percentage duties use the goods value. Include specific duties and excise charges under other import charges. Match formal, informal or carrier entry treatment to the shipment.' :
            'General trade uses the goods, freight and insurance value. Converted USD tax figures are planning estimates. Customs assesses and rounds tax in CNY.'}</p>
          </fieldset></>}
        {!privateUse && <fieldset><legend>Resale economics</legend><div className="tl-calc-fields">
          {fields([['sellingPrice','Resale price per unit ($)'],['buyerShipping','Shipping collected from buyer per sale ($)'],['sellerShipping','Seller-paid shipping per sale ($)']])}
          {choice('marketFeeMode','Marketplace fee basis',[['rate','Percentage fee schedule'],['total','Total fee for this sale']])}
          {i.marketFeeMode==='total'
            ? fields([['totalSellingFee','Total marketplace fee per sale ($)'],['otherSellingCosts','Other selling costs excluding marketplace fees ($)']])
            : fields([['marketplaceRate','Marketplace fee (%)'],['fixedSellingFee','Fixed fee and other costs per sale ($)'],['saleTaxBasis','Buyer taxes subject to commission per sale ($)']])}
          {fields([['adRate','Ad spend (% of item price)']])}
        </div><p className="tl-note">Each unit sells in one order. Enter $0 in buyer shipping when shipping is included in the item price. Packaging, returns and overhead belong in other costs. Net profit is before business income tax.</p>
        {i.marketFeeMode==='total' && <p className="tl-note">The transaction fee applies to the entered sale terms. A percentage fee schedule is needed to calculate a break-even selling price.</p>}</fieldset>}
        <button type="button" className="tl-button" onClick={setExtras}>Assume $0 for blank optional costs</button>
        <details className="tl-calc-sources"><summary>Source records and dates</summary><ul>
          {ruleKeys.map(key => <Source key={key} source={laneRules[key]}/>)}
          {sources.map((source,index)=><Source key={index} source={source}/>)}
        </ul></details>
      </div>
      <section className="tl-panel tl-calc-results" aria-label="Calculation results">
        <h2>Order economics</h2>
        <p className="tl-note">Scenario for {i.quantity || '—'} {Number(i.quantity) === 1 ? 'unit' : 'units'} · {us ? 'China → USA' : 'USA → China'}</p>
        <dl className="tl-calc-totals">{[
          ['Total landed cost',showMoney(result.landed)],['Landed cost per unit',showMoney(result.unit)],
          ...(privateUse ? [] : [['Net profit on order',showMoney(result.profit)],['Net margin',showPercent(result.margin)],['Return on landed cost',showPercent(result.roi)],['Break-even price per unit',showMoney(result.breakEven)]]),
        ].map(([label,value])=><div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
        {result.transactionBalance!==null && <p className="tl-note">The sale leaves up to <b>{showMoney(result.transactionBalance)} per unit</b> for landed cost before ads and other selling costs. This is the item price plus buyer shipping, less the transaction fee and seller postage.</p>}
        {result.ceiling !== null && <p className="tl-note">At this resale price, the order can absorb up to <b>{showMoney(result.ceiling)}</b> in landed cost per unit at break-even.</p>}
        <h3>Cost breakdown</h3>
        <div className="tl-scroll"><table><thead><tr><th>Shipment cost</th><th>USD</th></tr></thead><tbody>
          {result.rows.map(([label,value])=><tr key={label}><td>{label}{label==='International freight' && result.freightBasis && <small>{result.freightBasis}</small>}</td><td>{showMoney(value)}</td></tr>)}
          {result.sellingCosts !== null && <tr><td>Selling costs for the order</td><td>{showMoney(result.sellingCosts)}</td></tr>}
        </tbody></table></div>
        {result.rows.some(([,value])=>value===null) && <p className="tl-note">Enter the missing amounts shown by a dash to complete the landed cost.</p>}
        {result.warnings.map(text=><p className="tl-warning" key={text}>{text}</p>)}
        <button type="button" className="tl-primary" disabled={!i.name.trim() || result.unit===null} onClick={save}>Save comparison</button>
        {notice && <p role="status" className="tl-note">{notice}</p>}
      </section>
    </div>
    {saved.length>0 && <section className="tl-panel tl-calc-saved"><h2>Saved comparisons</h2><p className="tl-note">Saved scenarios in this browser.</p><div className="tl-scroll"><table><thead><tr>
      {['Product','Route','Units','Unit cost','Order profit','Return',''].map((label,index)=><th key={index}>{label}</th>)}
    </tr></thead><tbody>{saved.map(row=><tr key={row.id}><td>{row.name}<small>{row.date}</small></td><td>{row.direction==='CN_US'?'CN → US':'US → CN'}</td>
      <td>{row.quantity}</td><td>{showMoney(row.unit)}</td><td>{showMoney(row.profit)}</td><td>{showPercent(row.roi)}</td>
      <td><button type="button" className="tl-button" aria-label={'Remove '+row.name+' comparison'} onClick={()=>updateSaved(prev=>prev.filter(other=>other.id!==row.id))}>Remove</button></td></tr>)}</tbody></table></div></section>}
  </div>;
}
