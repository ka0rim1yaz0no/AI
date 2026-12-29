import {readCheckoutView} from './checkoutViewText.js'
import {summary} from '../checkout-extension/guard.js'

// One short, foreground-authorized tab capture. No upload, screen recording,
// clipboard read, cookies or browser automation. Only validated numbers leave.
export async function createReader(){
  const base=new URL('/checkout-reader-7/',location.origin).href
  const {default:ocr}=await import(/* @vite-ignore */ base+'text.js')
  const worker=await ocr.createWorker('eng',1,{
    workerPath:base+'worker.js',corePath:base+'engine.js',langPath:base,
    workerBlobURL:false,cacheMethod:'none',errorHandler:()=>{}
  })
  try{
    await worker.setParameters({tessedit_pageseg_mode:'6',user_defined_dpi:'180'})
    return worker
  }catch(error){await worker.terminate();throw error}
}

// AliExpress desktop checkout has a product column and a narrower summary.
// Prefer an actual gutter near the expected split. Never join different frames.
function divider(ctx,w,h){
  const from=Math.round(w*.56),to=Math.round(w*.76),mid=Math.round(w*.652)
  const strip=ctx.getImageData(from,0,to-from,h)
  let best=mid,score=Infinity
  for(let x=from;x<to;x++){
    let dark=0
    for(let y=0;y<h;y+=3)if(strip.data[4*(y*(to-from)+x-from)+1]<167)dark++
    const cost=dark+Math.abs(x-mid)/w*65
    if(cost<score){best=x;score=cost}
  }
  return best
}

export async function readFrame(worker,video,wide=true,scale=2){
  const canvas=document.createElement('canvas')
  const context=canvas.getContext('2d',{willReadFrequently:true,alpha:false})
  const w=video.videoWidth,h=video.videoHeight
  if(!w||!h||w<550)return ''
  scale=Math.min(scale,Math.sqrt(6500000/(w*h)))
  canvas.width=Math.round(w*scale)
  canvas.height=Math.round(h*scale)
  try{
    context.imageSmoothingQuality='high'
    context.drawImage(video,0,0,canvas.width,canvas.height)
    const scan=async(left,width)=>{
      const {data}=await worker.recognize(canvas,{rectangle:{left,top:0,width,height:canvas.height}})
      return data.text
    }
    if(wide&&w>=960){
      const split=divider(context,canvas.width,canvas.height)
      return await scan(0,split)+'\n'+await scan(split,canvas.width-split)
    }
    return await scan(0,canvas.width)
  }finally{canvas.width=canvas.height=0}
}

// Match all candidates against the same frame. A second seller can only
// replace the automatic choice for the exact option and a confirmed ZIP.
export function matchingSummary(text,expected,alternates=[]){
  const primary=summary(readCheckoutView(text,expected),expected)
  let match=primary.ok?primary:null
  let difference=primary.includedAtOtherPrice?primary:null
  for(const other of alternates){
    if(other.variant!==expected.variant||other.quantity!==expected.quantity||
        other.postalCode!==expected.postalCode||!other.url)continue
    const row=summary(readCheckoutView(text,other),other)
    if(row.includedAtOtherPrice){
      if(difference||match)return {ok:false,reason:'More than one listing matches the visible order.'}
      difference={...row,matchedLink:other.url}
    }
    if(!row.ok)continue
    if(match||difference)return {ok:false,reason:'More than one listing matches the visible order.'}
    if(row.postalCode===other.postalCode)match={...row,matchedLink:other.url}
  }
  return match||difference||primary
}

export async function inspectSharedTab(stream,expected,signal,onProgress,{keepConnected=false,alternates=[]}={}){
  const [track]=stream.getVideoTracks()
  const video=document.createElement('video')
  let worker,stopped=false
  function stop(){
    if(stopped)return
    stopped=true
    if(!keepConnected)for(const t of stream.getTracks())t.stop()
    video.srcObject=null
    if(worker)void worker.terminate()
  }
  signal.addEventListener('abort',stop,{once:true})
  track?.addEventListener('ended',stop,{once:true})
  window.addEventListener('pagehide',stop,{once:true})
  const limit=setTimeout(stop,45000)
  try{
    if(signal.aborted)return null
    if(!track||track.getSettings().displaySurface!=='browser'){
      return {ok:false,reason:'Choose the AliExpress browser tab only. Window and screen sharing are disabled here.'}
    }
    video.muted=true
    video.playsInline=true
    video.srcObject=stream
    onProgress('Loading the local reader. Keep the seller and order summary visible together.')
    await video.play()
    if(stopped)return null
    worker=await createReader()
    if(stopped){await worker.terminate();return null}
    let previous='',layout=0
    for(let attempt=0;attempt<6&&!stopped;attempt++){
      onProgress(attempt?'Checking again. Zoom out until the seller, shipping and total fit together.':'Checking visible charges on this device…')
      // Repeat a legible layout on a fresh frame. Switching scale between
      // every pass can turn punctuation in an exact SKU into a different SKU.
      // Try alternate scales/columns only after a failed or conflicting read.
      const text=await readFrame(worker,video,layout%3!==2,layout%2?2.3:2)
      if(stopped||track.readyState!=='live')return null
      const row=matchingSummary(text,expected,alternates)
      const observation=row.ok||row.includedAtOtherPrice?JSON.stringify(row):''
      if(observation&&observation===previous)return row
      if(!observation||previous){layout++;previous=''}
      else previous=observation
    }
    return {ok:false,reason:'No consistent summary found. Show one product, shipping and the complete USD summary together, or check copied text.'}
  }finally{
    clearTimeout(limit)
    signal.removeEventListener('abort',stop)
    track?.removeEventListener('ended',stop)
    window.removeEventListener('pagehide',stop)
    stop()
  }
}
