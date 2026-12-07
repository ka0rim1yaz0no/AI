import React, {useState} from 'react';
import {api} from './store';

const common=['service','origin','destination','units','date','expiry','source','scope','coverage','included nonfreight','conditions','rate','minimum charge'];
function template(direction,mode) {
  const cargo=mode==='FCL'?['containers','equipment']:['cartons','dimensions','weight','dimension rounding','weight rounding',
    ...(mode==='LCL'?['kg per cbm','minimum wm']:['divisor','billing'])];
  return ['Freight worksheet',`direction: ${direction}`,`mode: ${mode}`,...[...common,...cargo].map(key=>key+': ')].join('\n');
}

export default function FreightWorksheet({direction,onSave}) {
  const [open,setOpen]=useState(false),[mode,setMode]=useState('Express'),[text,setText]=useState(''),[drafts,setDrafts]=useState({}),
    [message,setMessage]=useState(''),[busy,setBusy]=useState(false);
  async function submit(event) {
    event.preventDefault();
    if(busy)return;
    setBusy(true);setMessage('');
    try {
      const {mode:service,quote}=await api('/freight-worksheet',{method:'POST',body:JSON.stringify({direction,worksheet:text})});
      onSave(service,quote);setOpen(false);
      setMessage(`${service} · ${quote.formula}. ${quote.completeTransport?'Saved as a door-to-door freight calculation.':'Saved as a partial freight comparison.'}`);
    } catch(error) {setMessage(error.message);}
    finally {setBusy(false);}
  }
  return <div className="ec-ledger">
    <button type="button" className="ec-link" aria-expanded={open} onClick={()=>{setText(text||template(direction,mode));setOpen(!open);setMessage('');}}>Calculate a carrier rate</button>
    {open&&<form onSubmit={submit} className="ec-editor"><label className="ec-field"><span>Worksheet format</span>
      <select disabled={busy} value={mode} onChange={e=>{setDrafts({...drafts,[mode]:text});setMode(e.target.value);setText(drafts[e.target.value]||template(direction,e.target.value));setMessage('');}}>
        {['Express','Standard parcel','Air','LCL','FCL','Dropshipping'].map(value=><option key={value}>{value}</option>)}
      </select></label>
      <label className="ec-field"><span>Carrier rate record</span><textarea rows={12} required value={text} onChange={e=>setText(e.target.value)} maxLength={12000}/></label>
      <p className="ec-hint">Enter the dated offer’s terms. Use USD or CNY per kg, lb, wm or container. For coverage enter “base only” or “all-in freight”. A door-to-door amount can fill the calculator’s freight field when the record specifies “none” for included nonfreight charges such as insurance and taxes.</p>
      {mode!=='FCL'&&<p className="ec-hint">Use packed dimensions such as 40 × 30 × 25 cm and weight per carton. Give the carrier’s rounding as “exact”, “up 1 cm” or “nearest 0.5 kg”, with the applicable unit. {mode==='LCL'?'Use wm for LCL rounding.':'Include the dimensional divisor with cm3/kg or in3/lb and specify per carton or per shipment billing.'}</p>}
      <button type="submit" disabled={busy} className="ec-primary">{busy?'Calculating…':'Calculate and save comparison'}</button></form>}
    {message&&<p className="ec-hint" role="status">{message}</p>}
  </div>;
}
