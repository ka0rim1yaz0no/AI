export const APP='https://aissistly.srv1624366.hstgr.cloud'
export const PREFIX='AISSISTLY_CHECKOUT_'
export const LIFETIME=15*60*1000
export const CONFIRM='/p/trade/confirm.html'
const cents=n=>Math.round(n*100)
const money=n=>Number.isFinite(n)&&n>=0&&n<1e10&&cents(n)/100===n
const label=v=>typeof v==='string'&&v.trim()&&v.length<=640&&!/[\x00-\x1f\x7f<>]/.test(v)

export function request(data){
  const {id,expected}=data||{}
  if(typeof id!=='string'||!/^[A-Za-z0-9_-]{1,96}$/.test(id)||!expected)return null
  const {url,sku,title,seller,variant,price,quantity,postalCode,shipsFromCountry}=expected
  if(typeof url!=='string'||typeof sku!=='string'||
      (shipsFromCountry!==undefined&&shipsFromCountry!=='CN')||
      !/^[1-9]\d{10,20}$/.test(sku)||
      !/^https:\/\/www\.aliexpress\.(?:us|com)\/item\/[1-9]\d{7,20}\.html\?sku_id=[1-9]\d{10,20}$/.test(url)||
      !url.endsWith('='+sku)||![seller,title,variant].every(label)||
      !money(price)||!price||!Number.isSafeInteger(quantity)||quantity<1||quantity>100000||
      typeof postalCode!=='string'||!/^\d{5}$/.test(postalCode))return null
  return {id,expected:{url,sku,title,seller,variant,price,quantity,postalCode,
    ...(shipsFromCountry==='CN'?{shipsFromCountry}:{})}}
}

export function merchant(url){
  try{
    const u=new URL(url)
    return ['https://www.aliexpress.us','https://www.aliexpress.com'].includes(u.origin)&&u.pathname===CONFIRM
  }catch{return false}
}

// Only the originating ZIP can be acknowledged. No free-form merchant fields,
// payment details, page URLs or unrecognized data may cross the bridge.
export function summary(row,expected){
  const failure={ok:false,reason:'Check one matching item, its shipping ZIP, import charges and total on AliExpress.'}
  if(row?.ok===false&&expected?.quantity===1&&money(row.includedAtOtherPrice)&&
      row.includedAtOtherPrice>0&&row.includedAtOtherPrice!==expected.price){
    return {...failure,includedAtOtherPrice:row.includedAtOtherPrice}
  }
  if(!row||row.ok!==true)return failure
  const {item,shipping,tax,duty,total,importIncluded,postalCode,quantity}=row
  if(![item,shipping,total].every(money)||!total||(tax!==null&&!money(tax))||
    typeof importIncluded!=='boolean'||(importIncluded?duty!==null:!money(duty))||
    (postalCode!==null&&postalCode!==expected.postalCode)||quantity!==expected.quantity||
    cents(item)!==cents(expected.price)*quantity||
    cents(total)!==cents(item)+cents(shipping)+cents(tax??0)+cents(duty??0))return failure
  return {ok:true,item,shipping,tax,duty,total,importIncluded,postalCode,quantity}
}
