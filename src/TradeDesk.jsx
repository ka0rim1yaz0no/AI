import { lazy, Suspense, useEffect, useRef, useState } from 'react'
import { ArrowUp, ArrowUpRight, Box, ChartNoAxesCombined, Clipboard, FileText, Globe2, ImagePlus, LoaderCircle, Paperclip, Route, ScanLine, Wallet, X } from 'lucide-react'

const CargoScene = lazy(() => import('./CargoScene.jsx'))
export const directionLabel = d => d === 'CN_US' ? 'China → USA' : 'USA → China'
export function DirectionPicker({direction,onChange,compact=false}) {
  if (compact) return <span className="route-stamp"><Route size={15}/>{directionLabel(direction)}</span>
  return <div className="route-line"><span className="field-label">Trade direction</span><div className="direction-options" aria-label="Trade direction">{['CN_US','US_CN'].map(d=><button key={d} aria-pressed={d===direction} className={d===direction?'chosen':''} onClick={()=>onChange(d)}><i className={'flag '+(d==='CN_US'?'china':'usa')} aria-hidden="true"/>{directionLabel(d)}</button>)}</div></div>
}
export function Hero({direction}) {
  return <section className="hero" aria-label="Trade workspace overview">
    <div className="grid-map" aria-hidden="true"/>
    <div className="hero-copy">
      <div className="hero-kicker"><span/>Your AI Trade Analyst</div>
      <h1>Know your costs<br/>before you import</h1>
      <div className="hero-route"><Globe2 size={15}/>Cross-border intelligence</div>
    </div>
    <div className="cargo-window"><Suspense fallback={<div className="cargo-loading"><Box size={34}/></div>}><CargoScene/></Suspense></div>
    <div className="hero-corners" aria-hidden="true"><span/> <span/></div>
    <div className="hero-coordinate" aria-hidden="true"><i/>{direction === 'CN_US'?'CN / US':'US / CN'}</div>
  </section>
}
const starters = [
  {icon:Box,title:'Research a product',description:'Start with just a name.',tone:'peach',query:'Adjustable aluminum laptop stand'},
  {icon:ImagePlus,title:'Ask about a photo',description:'Attach an image and ask a question.',tone:'lavender',query:'What do you notice in this photo?',attach:true},
  {icon:Wallet,title:'Check an order',description:'Work through a budget in plain English.',tone:'sage',query:'Can I afford 250 units of desk stands at $10 each with a $2,000 budget?'},
]
export function Starters({onPick}) {
  return <section className="starter-section"><div className="section-line"><h2>Quick starts</h2><span className="section-rule"/></div>
    <div className="starters">{starters.map(({icon:Icon,...item})=><button className="starter surface-reveal" key={item.title} onClick={()=>onPick(item.query,item.attach)}><span className={'tile-icon '+item.tone}><Icon size={20}/></span><span className="starter-text"><b>{item.title}</b><small>{item.description}</small></span><ArrowUpRight className="starter-arrow" size={16}/></button>)}</div>
  </section>
}
export function Composer({direction,onDirection,value,onValue,image,onImage,onSubmit,busy,queue,composerRef,fileRef,forceEvidence=false,continuing=false,onError,externalAvailable=false,externalSelected=false,onExternalChange}) {
  const [dragging,setDragging]=useState(false)
  const localFile=useRef(null), file=fileRef||localFile
  const fileRead=useRef(0)
  useEffect(()=>()=>{fileRead.current+=1},[])
  async function attach(item) {
    if(!item) return
    const sequence=++fileRead.current
    try {
      if(/\.(txt|md|csv|tsv|json)$/i.test(item.name)){
        if(item.size>64000)return onError('Choose a text file under 64 KB, or paste the section you want analyzed.')
        const content=await item.text()
        if(sequence!==fileRead.current)return
        if(!content.trim() || content.length>12000)return onError('Choose a text excerpt between 1 and 12,000 characters.')
        onImage({text:content,name:item.name})
        composerRef.current?.focus()
        return
      }
      if(!['image/png','image/jpeg','image/webp'].includes(item.type) || item.size>4*1024*1024)return onError('Attach a JPG, PNG or WebP up to 4 MiB, or a small text, Markdown, CSV or JSON file.')
      const data=await new Promise((resolve,reject)=>{const reader=new FileReader(); reader.onload=()=>resolve(reader.result);reader.onerror=()=>reject(new Error('The image could not be read.'));reader.readAsDataURL(item)})
      if(sequence!==fileRead.current)return
      onImage({data,name:item.name})
      composerRef.current?.focus()
    } catch(e){if(sequence===fileRead.current)onError(e.message)}
  }
  const prompt=continuing?'Ask a follow-up or add more details…':'Ask anything, enter a name, or paste a link…'
  return <section className={'composer-panel '+(continuing?'continuing ':'')+(dragging?'dragging':'')}
    onDragOver={e=>{if(e.dataTransfer.types.includes('Files')){e.preventDefault();setDragging(true)}}} onDragLeave={()=>setDragging(false)}
    onDrop={e=>{if(e.dataTransfer.files.length){e.preventDefault();setDragging(false);attach(e.dataTransfer.files[0])}}}>
    {!continuing&&<div className="analyst-intro"><span className="analyst-glyph"><ScanLine size={25}/><i/></span><div><h2>Ask your analyst</h2><p><strong>What are you thinking of importing?</strong> Share a product name, photo, or listing, and I’ll help you check demand, estimate your landed cost, and see whether it fits your budget.</p></div></div>}
    {forceEvidence&&<div className="recovery"><b>Listing unavailable</b><span>Paste the listing details or attach a screenshot to continue.</span><button onClick={()=>composerRef.current?.focus()}><Clipboard size={14}/>Paste details</button><button onClick={()=>file.current?.click()}><ImagePlus size={14}/>Upload screenshot</button></div>}
    <DirectionPicker direction={direction} onChange={onDirection}/>
    <form className="entry-box" onSubmit={e=>{e.preventDefault();if(!busy)onSubmit()}}>
      <textarea ref={composerRef} aria-label="Product or question" value={value} onChange={e=>onValue(e.target.value)} placeholder={prompt} maxLength={16000}
        onPaste={e=>{const item=Array.from(e.clipboardData.files).find(f=>f.type.startsWith('image/'));if(item){e.preventDefault();attach(item)}}}
        onKeyDown={e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.nativeEvent.isComposing){e.preventDefault();if(!busy)onSubmit()}}}/>
      {image&&<span className="attachment">{image.data?<img src={image.data} alt="Attached photo"/>:<FileText size={16}/>} {image.name}<button type="button" aria-label="Remove attachment" onClick={()=>onImage(null)}><X size={14}/></button></span>}
      <div className="input-foot"><div className="input-tools">
        <button type="button" title="Attach an image or text file" onClick={()=>file.current?.click()}><Paperclip size={16}/><span>Attach</span></button>
        {externalAvailable&&<label className="model-choice"><input type="checkbox" checked={externalSelected} onChange={e=>onExternalChange(e.target.checked)}/>Use OpenAI <small>Share chat context for model answers</small></label>}
      </div><button className="send-button" disabled={busy||(!value.trim()&&!image)} title="Analyze product" aria-label="Analyze product">{busy?<LoaderCircle size={18} className="spin"/>:<ArrowUp size={20}/>}</button></div>
    </form>
    <input ref={file} type="file" accept="image/jpeg,image/png,image/webp,.txt,.md,.csv,.tsv,.json" aria-label="Product photo" hidden onChange={e=>{attach(e.target.files[0]);e.target.value=''}}/>
    {busy&&!continuing&&<div className="job-status" role="status"><LoaderCircle className="spin" size={15}/>{queue}</div>}
  </section>
}
export function Trends({direction,onRun,busy,queue}) {
  const [focus,setFocus]=useState('buyers'), [period,setPeriod]=useState('30'), [category,setCategory]=useState('')
  const dest=direction==='CN_US'?'USA':'China',origin=direction==='CN_US'?'China':'USA'
  const market=focus==='buyers'?dest:origin
  return <section className="page-section"><div className="section-icon"><ChartNoAxesCombined/></div><h1>Market trends</h1><p className="lead">Research destination demand or find products emerging from suppliers.</p>
    <div className="form-card"><h2>Research a market</h2><div className="choice-pair">{[{id:'buyers',title:'Buyer demand',description:'Buying interest in '+dest},{id:'suppliers',title:'Supplier activity',description:'New listings and launches in '+origin}].map(v=><button key={v.id} aria-pressed={focus===v.id} className={focus===v.id?'selected':''} onClick={()=>setFocus(v.id)}>{v.id==='buyers'?<ChartNoAxesCombined size={20}/>:<Box size={20}/>}<b>{v.title}</b><small>{v.description}</small></button>)}</div>
    <div className="form-row"><label>Product category<input value={category} onChange={e=>setCategory(e.target.value)} placeholder="e.g. Desk accessories"/></label><label>Time window<select value={period} onChange={e=>setPeriod(e.target.value)}><option value="7">Past 7 days</option><option value="30">Past 30 days</option><option value="90">Past 90 days</option></select></label></div>
    <button className="primary" disabled={busy} onClick={()=>onRun('What is trending in '+market+' for '+(category.trim()||'consumer products')+' in the past '+period+' days? Focus on '+(focus==='buyers'?'buyer demand.':'products emerging from suppliers.'),focus)}>{busy?<LoaderCircle size={16} className="spin"/>:<Globe2 size={16}/>}Research trends</button>{busy&&<p role="status">{queue}</p>}
    </div></section>
}
