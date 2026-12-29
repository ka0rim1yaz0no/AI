// A single, explicitly shared browser tab, in this app window only. No
// persistent permission, screen/window capture, background polling or upload.
// The connection lasts for this page. Each individual quote expires separately.
export function createSession(){
  let current=null
  const listeners=new Set()
  const notify=()=>listeners.forEach(f=>f())
  function disconnect(){
    const old=current
    if(!old)return
    current=null
    window.removeEventListener('pagehide',disconnect)
    old.controller.abort()
    for(const track of old.stream.getTracks())track.stop()
    notify()
  }
  function connect(stream){
    const track=stream.getVideoTracks()[0]
    if(!track||track.readyState!=='live'||track.getSettings().displaySurface!=='browser'||
        stream.getTracks().length!==1){
      stream.getTracks().forEach(t=>t.stop())
      return false
    }
    disconnect()
    track.enabled=false
    const session={stream,controller:new AbortController()}
    current=session
    track.addEventListener('ended',()=>{if(current===session)disconnect()},{once:true})
    window.addEventListener('pagehide',disconnect,{once:true})
    notify()
    return true
  }
  function acquire(session,control){
    if(!session||session!==current||control.signal.aborted||session.busy)return false
    const [track]=session.stream.getVideoTracks()
    if(!track||track.readyState!=='live'||track.getSettings().displaySurface!=='browser'||
        session.stream.getTracks().length!==1){
      disconnect()
      return false
    }
    session.busy=true
    const abort=()=>control.abort()
    session.controller.signal.addEventListener('abort',abort,{once:true})
    let released=false
    const release=()=>{
      if(released)return
      released=true
      track.enabled=false
      session.busy=false
      session.controller.signal.removeEventListener('abort',abort)
      control.signal.removeEventListener('abort',release)
    }
    control.signal.addEventListener('abort',release,{once:true})
    track.enabled=true
    return release
  }
  return {connect,disconnect,acquire,snapshot:()=>current,subscribe:f=>{listeners.add(f);return ()=>listeners.delete(f)}}
}

export const checkoutSession=createSession()
