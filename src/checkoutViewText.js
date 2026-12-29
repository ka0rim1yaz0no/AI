import {readAliOrder} from './aliOrderReader.js'

// The browser may read the two columns in either order, or alternate them
// by line. Only accept a complete, internally consistent single frame.
const failed=()=>({ok:false,reason:'Show the seller, selected option, item price, import charges and full USD summary together.'})
const clean=s=>typeof s==='string'?s.toLowerCase().trim().replace(/[ \t]+/g,' '):''
const words=s=>s.match(/[\p{L}\p{N}]+/gu)||[]
const dollars=String.raw`(?:us ?\$|usd ?\$?|\$) ?(?:0|[1-9]\d{0,9}|[1-9]\d{0,2}(?:,\d{3}){1,3})\.\d{2}(?![\d.,])`
const price=new RegExp(dollars,'g')
const field=new RegExp(String.raw`\b(subtotal|shipping fee|shipping|sales tax|taxes|tax|import (?:charges|duties|duty)|customs dut(?:y|ies)|duties|duty|order total|total)\s*:?\s*(${dollars}|free\b|included\b)`,'g')
const unsupported=/[€£¥%]|\b(?:cad|aud|nzd|sgd|hkd|mxn|cny|eur|gbp|estimated(?! delivery)|discount|savings?|coupon|promo codes?|welcome deal|may apply|if eligible|cash on delivery|payable|not (?:included|covered)|due on delivery|excluded|vat|charges?|fees?|duties|duty|tax(?:es)?|subtotal|total)\b|[-−]\s*\$/

function sameTitle(seen,title){
  const a=words(seen),b=words(title)
  // Allow a visibly truncated long title. The brand and every visible
  // model token must match exactly. Never repair OCR guesses in the SKU.
  if(!a.length||a.length>b.length||a.some((w,i)=>w!==b[i]))return false
  if(a.length===b.length)return true
  return a.length>=8 && /(?:…|\.\.\.)$/.test(seen) &&
    !b.slice(a.length).some(w=>/\d/.test(w)&&/[\p{L}]/u.test(w))
}

export function readCheckoutView(text,expected){
  const seller=clean(expected?.seller),variant=clean(expected?.variant)
  let title=clean(expected?.title)
  if(!seller||!variant||!title||typeof text!=='string'||!text||text.length>24000)return failed()
  const suffix=' · '+variant
  if(title.endsWith(suffix))title=title.slice(0,-suffix.length)
  let view=clean(text.replace(/[\r\n]+/g,'\n'))
    .replace(/\b\d+ interest[- ]free payments of (?:us ?)?\$\d+\.\d{2}\.?/g,' ')
    .replace(/\bpromo codes\s+enter\b/g,' ')
  const button=view.indexOf('place order')
  if(button>=0)view=view.slice(0,button)+view.slice(button).replace(/\$\d+\.\d{2} coupon code if delayed\b/g,' ')
  if(view.includes('\u0001')||(view.match(/\bsummary\b/g)||[]).length!==1)return failed()
  const summaryAt=view.indexOf('summary'), fields=[]
  const marked=view.replace(field,(raw,label,value,index)=>{
    fields.push({label,value,index})
    return value==='included'?'\u0001':' '
  }).replace(/\b(?:order )?summary\b|\bplace order\b/g,' ')
  // A conditional suffix such as "for some buyers" invalidates coverage.
  // Allow another column's recognized amount and decorative icons only.
  if(marked.split('\n').some(line=>line.includes('\u0001')&&/[\p{L}\p{N}]/u.test(line.replace(price,''))))return failed()
  const rest=marked.replaceAll('\u0001',' ')
  if(unsupported.test(rest)||/\b(?:cad|aud|cny|sgd|nzd|hkd|ca|au)\s*\$/i.test(view))return failed()
  const lines=rest.split('\n').map(s=>s.trim().replace(/^[•|>»]+\s*|\s*[|>»]+$/g,'')).filter(Boolean)
  const start=lines.indexOf(seller)
  if(start<0||lines.lastIndexOf(seller)!==start)return failed()
  const header=lines.slice(0,start).join('\n')
  const item=lines.slice(start+1).join('\n')
  const amounts=item.match(price)
  if(!amounts||amounts.length!==1||header.includes('$')||item.replace(price,'').includes('$'))return failed()
  const unit=amounts[0]
  const quantities=[]
  const details=item.replace(/(?:^|\s)(?:(?:qty|quantity|x|×)\s*:?\s*(\d+)|[-−]\s*(\d+)\s*\+)(?=\s|$)/g,(_,a,b)=>{
    quantities.push(Number(a||b))
    return ' '
  })
  const [before,after]=details.split(unit)
  const bare=/^\s*(\d+)\b/.exec(after)
  if(bare)quantities.push(Number(bare[1]))
  const [qty=1]=quantities
  if(quantities.length>1||qty!==(expected.quantity??1))return failed()
  const parts=before.split('\n').map(s=>s.trim()).filter(Boolean)
  if(parts.length<2)return failed()
  const selected=parts.pop().replace(/^(?:color|size|option|variant)\s*:\s*/,'')
  if(!selected||!sameTitle(parts.join(' '),title)||/\b(?:qty|quantity|seller|vendor|store)\b|^\s*\d+\s*$/m.test(after.slice(bare?.[0].length||0)))return failed()

  // Reorder only observed fields for the shared cent arithmetic, destination
  // and duplicate-line checks. Never reuse an amount from the previous frame.
  const subtotal=fields.filter(f=>f.label==='subtotal')
  const total=fields.filter(f=>f.label.endsWith('total')&&f.label!=='subtotal')
  const fee=fields.some(f=>f.label==='shipping fee')
  const shipping=fields.filter(f=>f.label==='shipping fee'||!fee&&f.label==='shipping'&&f.index>summaryAt)
  if(subtotal.length!==1||total.length!==1||shipping.length!==1||
    subtotal[0].index<summaryAt||shipping[0].index<subtotal[0].index||total[0].index<shipping[0].index)return failed()
  const order=[],detail=[]
  for(const f of fields){
    if(f===total[0])continue
    const line=f.label+': '+f.value
    if(f.label==='shipping'&&!shipping.includes(f))detail.push(line)
    else order.push(line)
  }
  if(/\bfree shipping\b/.test(after))detail.push('free shipping')
  order.push('total: '+total[0].value)
  // Pass the visible option through. The shared order reader compares it
  // against the selected variant and independently verified warehouse.
  const normalized=[header,seller,title,selected,unit,...detail,'summary',...order].join('\n')
  const row=readAliOrder(normalized,expected,{quantity:qty,currency:'USD'})
  return row.ok||row.includedAtOtherPrice?row:failed()
}
