// Read only the displayed English AliExpress order preview. Never return any
// checkout text, buyer details or an address taken from the page.
const fail=reason=>({ok:false,reason})
const clean=s=>typeof s==='string'?s.trim().replace(/\s+/g,' ').toLowerCase():''
const zip=s=>typeof s==='string' && /^(\d{5})(?:-\d{4})?$/.exec(s.trim())?.[1] || null
const count=v=>['string','number'].includes(typeof v) && /^(?:[1-9]\d{0,4}|100000)$/.test(String(v))?Number(v):0
const included=/^(?:(?:import|customs) (?:charges|duties|fees)|duties)(?:\s*:)? (?:are )?included$/
const field=/^(subtotal|shipping fee|shipping|sales tax|tax(?:es)?|import charges|import duties|import duty|customs duty|customs duties|duties|duty|order total|total)(?:\s*:\s*|\s+|$)(.*)$/
const sections=/^(?:payment methods?(?: view more)?|payment details|order details|items|review your order)$/
const collection=/\b(?:tax(?:es)?|import (?:charges|fees)|customs (?:charges|fees|duties)|duties|duty)\b.{0,50}\b(?:estimated|may apply|extra|excluded|not included|due|payable|collected|charged later|on delivery)\b/
const conditional=/\b(?:welcome (?:deal|offer)|new (?:shopper|customer|user) (?:discount|offer|deal|price)|(?:coupon|promo code) applied|cash on delivery|estimated (?:tax|import|duties))\b/
const day=String.raw`(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\.? (?:0?[1-9]|[12]\d|3[01])`
const delivery=new RegExp(`(?:^| )delivery: ${day}(?: [-–] ${day})?$`)

function money(value){
  // Some checkout amounts use a separate glyph for every digit. Only
  // collapse a single USD amount with a decimal point and exactly two cents.
  const spaced=/^(?:us ?\$|usd ?\$?|\$) ?(?:0|[1-9](?: \d){0,9}) \. \d \d$/.test(value)
  if(spaced)value=value.replaceAll(' ','')
  const match=/^(?:us ?\$|usd ?\$?|\$) ?(0|[1-9]\d{0,9}|[1-9]\d{0,2}(?:,\d{3}){1,3})(?:\.(\d\d))?$/.exec(value)
  return match?Number(match[1].replaceAll(',',''))*100+Number(match[2]||0):null
}

// A ZIP in an editable form, payment details, order note or instructions
// cannot confirm a selected shipping destination.
function destination(before,requested,context){
  const start=before.indexOf('shipping address')
  const end=before.findIndex((line,i)=>i>start && sections.test(line))
  const lines=start<0?[]:before.slice(start+1,end<0?undefined:end)
  const editing=lines.some(l=>/^(?:add new address|enter manually|set as default shipping address)$/.test(l))
  const fromPage=editing?[]:lines.flatMap(line=>[...line.matchAll(/\b(\d{5})(?:-\d{4})?\b/g)].map(m=>m[1]))
  const fromReader=zip(context.postalCode)
  if(requested && (fromPage.some(n=>n!==requested) || (fromReader && fromReader!==requested)))return false
  if(!requested || editing || context.addressConfirmed===false)return null
  if(context.addressConfirmed===true && fromReader===requested)return requested
  // A street number, telephone fragment or note must not stand in for a ZIP.
  const zipIndex=lines.findIndex(l=>/\b\d{5}(?:-\d{4})?(?:$|[, ]+\s*(?:united states(?: of america)?|usa|us)\s*$)/.test(l))
  const nearby=lines.slice(Math.max(0,zipIndex-1),zipIndex+2)
  return fromPage.length===1 && zipIndex>=0 &&
    nearby.some(line=>/\b(?:united states(?: of america)?|usa|us)(?:$|[, ]+\d{5}(?:-\d{4})?$)/.test(line))?requested:null
}

function charges(lines,summary){
  const result={}
  for(let i=0;i<lines.length;i++){
    let line=lines[i]
    if(summary && line==='promo codes' && lines[i+1]==='enter'){i++;continue}
    // AliExpress may put delivery dates on the same line as shipping.
    // Never discard adjacent fees, qualifications or delivery warnings.
    if(!summary && /^(?:delivery:|shipping\b|free shipping\b)/.test(line)){
      line=line.replace(delivery,'')
      if(!line)continue
    }
    if(line==='free shipping')line='shipping: free'
    if(included.test(line)){
      if('duty' in result)return null
      result.duty='included'
      continue
    }
    const match=field.exec(line)
    if(!match)return null
    const key=match[1]==='subtotal'?'item':match[1].startsWith('shipping')?'shipping':
      match[1].includes('tax')?'tax':match[1].endsWith('total')?'total':'duty'
    if(key in result || (!summary && (key==='total'||key==='item')))return null
    const value=match[2]||lines[++i]
    if(key==='duty' && value==='included')result.duty='included'
    else{
      const cents=key==='shipping' && (value==='free' || value==='free shipping')?0:money(value)
      if(cents===null)return null
      result[key]=cents
    }
    if(key==='total' && i!==lines.length-1)return null
  }
  return result
}

// AliExpress can render a selected "model / US plug" as three comma-separated
// choices. Require the exact model, plug and independently matched dispatch.
function sameOption(selected,variant,dispatch){
  if(selected===variant)return true
  if(dispatch!=='CN'||!selected)return false
  const parts=selected.split(',').map(value=>value.trim())
  // A listing with no plug choice may append only the dispatch location.
  if(parts.length===2)return parts[0]===variant&&parts[1]==='china mainland'
  const wanted=/^([^,/]+) \/ (us|uk|eu|au) plug$/.exec(variant)
  if(!wanted)return false
  return parts.length===3&&parts[0]===wanted[1]&&parts[1]===wanted[2]&&parts[2]==='china mainland'
}

export function readAliOrder(text,expected,context={}){
  const seller=clean(expected?.seller), variant=clean(expected?.variant)
  let title=clean(expected?.title)
  const quantity=count(expected?.quantity??1)
  const price=expected?.price, cents=typeof price==='number'?Math.round(price*100):0
  if(!seller || !variant || !title || !quantity || !Number.isSafeInteger(cents*quantity) || cents<=0 || cents/100!==price)
    return fail('Choose a priced seller and a specific variant first.')
  if(!context || [context.currency,expected.currency].some(v=>v!=null && clean(v)!=='usd'))
    return fail('Select US dollars at checkout.')
  if((context.quantity!=null || quantity!==1) && count(context.quantity)!==quantity)
    return fail('Check the quantity selected on AliExpress.')
  if(typeof text!=='string' || !text.trim() || text.length>100000)
    return fail('Include the seller, product, selected option and complete order summary.')
  const lines=text.split(/\r\n?|\n/).map(clean).filter(Boolean)
  const end=lines.indexOf('place order')
  const footer=end>=0?lines.splice(end):[]
  const first=lines.indexOf(seller), summary=lines.findIndex(l=>/^(?:order )?summary$/.test(l))
  if(first<0 || summary<=first || lines.lastIndexOf(seller)!==first)
    return fail('Use a single seller and include the full order summary.')
  const before=lines.slice(0,first)
  if(before.some(l=>money(l)!==null || /^shipping:|^subtotal\b/.test(l)))
    return fail('Select just this product before checking the order.')
  // Disclosures may follow the button. Check both outer sections, without
  // treating words in a product name (e.g. "Heavy Duty Extra") as terms.
  if([...before,...footer].some(l=>collection.test(l)||conditional.test(l)||included.test(l)||
    /^(?:import|customs|duties|duty|tax|taxes|sales tax)\b/.test(l)&&field.test(l)))
    return fail('Use an order with final charges and no conditional discounts.')
  const postalCode=destination(before,zip(expected.postalCode),context)
  if(postalCode===false)return fail('The shipping ZIP differs from the selected destination.')

  // An app quote can include the option as a display suffix. AliExpress
  // presents the original product title followed by its selected option.
  const suffix=' · '+variant
  if(title.endsWith(suffix))title=title.slice(0,-suffix.length)
  const product=lines.slice(first+1,summary)
  const amount=product.findIndex(l=>money(l)!==null)
  // The selected option can share the last title line. Match the entire
  // title, a word boundary and the complete remaining option on that line.
  const label=amount>0?product.slice(0,amount).join(' '):''
  const option=label.slice(title.length+1)
  if(!title || !label.startsWith(title+' ') || option.length>product[amount-1].length ||
    !sameOption(option,variant,expected.shipsFromCountry))
    return fail('Match the full product title and exact option at this seller.')
  const unit=money(product[amount])
  const differentPrice=unit!==cents && unit!==cents*quantity
  if(differentPrice&&(quantity!==1||unit<=0))
    return fail('The price changed. Refresh the offer before comparing it.')
  const detail=product.slice(amount+1)
  const qty=/^(?:quantity|qty|x|×)\s*:?\s*(\d+)$/.exec(detail[0])
  if(qty){
    if(count(qty[1])!==quantity)return fail('The displayed quantity differs from the order.')
    detail.shift()
  }
  const itemCharges=charges(detail,false), order=charges(lines.slice(summary+1),true)
  if(!order || !itemCharges || !('shipping' in order) || !('total' in order) || order.item!==(differentPrice?unit:cents*quantity))
    return fail('Check one item with a matching subtotal, shipping and total. Remove promotions or extra fees.')
  for(const [key,value] of Object.entries(itemCharges)){
    if(key in order && order[key]!==value)return fail('The item charges and order summary disagree.')
    order[key]=value
  }
  if(!('duty' in order))return fail('Import charges must be explicitly included or shown as a separate amount.')
  const importIncluded=order.duty==='included'
  const duty=importIncluded?null:order.duty
  // An absent tax line is not a zero tax claim. It is accepted only when
  // the visible charges already reconcile the full total to the cent.
  if(order.item+order.shipping+(order.tax??0)+(duty??0)!==order.total)
    return fail('The order total differs from the displayed charges.')
  // A welcome offer can have the same title, option and store. Its duty
  // wording explains the mismatch, but can never become a quote or a cost.
  if(differentPrice)return {...fail('Checkout shows a different item price.'),
    ...(importIncluded?{includedAtOtherPrice:unit/100}:{})}
  return {ok:true,item:order.item/100,shipping:order.shipping/100,tax:order.tax==null?null:order.tax/100,
    duty:duty==null?null:duty/100,total:order.total/100,importIncluded,postalCode,quantity}
}
