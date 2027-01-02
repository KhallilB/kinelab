const el=id=>document.getElementById(id)

export function studio(config,start){
 const main=document.querySelector('main')
 main.classList.add('film')
 document.title='Kinelab Studio'
 document.querySelector('header small').textContent='Film review'
 document.querySelector('h1').textContent='Opening play…'
 document.querySelector('h1 + small').textContent=''
 el('stage').hidden=el('models').hidden=document.querySelector('details').hidden=true
 el('profile').textContent=''
 const status=document.querySelector('.caption span')
 status.setAttribute('role','status')
 status.textContent='Loading the original and both tracks.'
 const failed=()=>{status.textContent='Couldn’t open the play. Ask chat to reopen this comparison.'}
 if(config.payload){
  const frame=new URLSearchParams(location.hash.slice(1)).get('frame')
  start(config.payload,frame===null?null:Number(frame))
  return
 }
 const pending=new Map()
 let id=1,selected=false
 const send=body=>parent.postMessage({jsonrpc:'2.0',...body},'*')
 function call(name,args){
  const key=++id
  return new Promise((resolve,reject)=>{
   const timer=setTimeout(()=>{pending.delete(key);reject(Error('timeout'))},20000)
   pending.set(key,msg=>{
    clearTimeout(timer)
    if(msg.error||!msg.result||msg.result.isError)reject(Error('unavailable'))
    else resolve(msg.result._meta?.data)
   })
   send({id:key,method:'tools/call',params:{name,arguments:args}})
  })
 }
 async function load({play_id,review_ref,frame}){
  const read=index=>call('studio_data',{play_id,review_ref,index})
  const data=await read(0)
  if(data.review_ref!==review_ref || data.play_id!==play_id)throw Error('revision')
  const movie=[]
  for(let index=1;index<=data.parts;index++){
   status.textContent='Opening film · '+Math.round(100*(index-1)/data.parts)+'%'
   movie.push((await read(index)).part)
  }
  start({...data,movie:movie.join('')},frame,call)
 }
 window.addEventListener('message',event=>{
  const msg=event.data
  if(event.source!==parent||msg?.jsonrpc!=='2.0')return
  if(pending.has(msg.id)){pending.get(msg.id)(msg);pending.delete(msg.id)}
  if(msg.method==='ui/notifications/tool-result'&&!selected){
   selected=true
   load(msg.params.structuredContent).catch(failed)
  }
 })
}

function observations({play_id,review_ref,frames},call,seek){
 const section=document.createElement('section')
 section.setAttribute('aria-label','Saved observations')
 const refresh=document.createElement('button')
 refresh.textContent='Load saved observations'
 refresh.className='kb-button'
 const status=document.createElement('p')
 status.setAttribute('role','status')
 const list=document.createElement('ul')
 section.append(refresh,status,list)
 document.querySelector('main').append(section)
 let request=0
 async function read(){
  if(call)return call('studio_feedback',{play_id,review_ref})
  const response=await fetch(location.pathname,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({read:'feedback'})})
  if(!response.ok)throw Error('unavailable')
  return response.json()
 }
 async function load(target){
  const current=++request
  status.textContent='Checking saved observations…'
  list.replaceChildren()
  try{
   const data=await read()
   if(current!==request)return
   if(data.play_id!==play_id||data.review_ref!==review_ref||!Array.isArray(data.notes))throw Error('revision')
   const items=data.notes.map(note=>{
    if(!Number.isInteger(note.frame)||note.frame<0||note.frame>=frames)throw Error('frame')
    const item=document.createElement('li')
    const button=document.createElement('button')
    button.textContent='Frame '+note.frame+' · '+note.observation
    button.className='kb-button'
    button.onclick=()=>load(note)
    item.append(button)
    return item
   })
   if(target){
    if(!data.notes.some(n=>n.id===target.id&&n.frame===target.frame&&n.observation===target.observation))throw Error('changed')
    seek(target.frame)
    el('time').focus()
   }
   list.replaceChildren(...items)
   status.textContent=target?'Opened frame '+target.frame+'.':items.length?'Choose an observation to reopen its frame.':'No observations saved for this revision.'
  }catch{
   if(current===request)status.textContent='Saved observations unavailable. Check access and reopen the play.'
  }
 }
 refresh.onclick=()=>load()
 document.addEventListener('visibilitychange',()=>{
  if(document.hidden){request++;list.replaceChildren();status.textContent=''}
 })
}

export function filmControls(data,initial,call,draw){
 const {play_id,review_ref,fps,frames,first}=data
 const video=document.createElement('video')
 video.muted=true
 video.playsInline=true
 video.preload='auto'
 video.setAttribute('aria-label','Original footage')
 const stage=el('stage'),time=el('time'),play=el('play')
 const [a,b]=stage.querySelectorAll('.label')
 a.textContent='Original'
 stage.prepend(video)
 stage.hidden=document.querySelector('details').hidden=false
 document.querySelector('header small').textContent='Studio  /  '+play_id.replace('play-','Play ')
 document.querySelector('h1').textContent=data.title
 document.querySelector('h1 + small').textContent=first===null?'Reconstruction only':'Model output begins at frame '+first
 document.querySelector('details p').textContent=data.finding
 document.querySelector('canvas').setAttribute('aria-label','Two players on the same 3D court')
 el('profile').textContent='Two players · 17 joints each'
 const status=document.querySelector('.caption span')
 const prompt='Pause anywhere and tell chat what you see.'
 let viewer,sequence=0,paused=null,chain=Promise.resolve(),raf
 const send=async body=>{
  if(call)return call('studio_pause',{play_id,review_ref,...body})
  const r=await fetch(location.pathname,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body),keepalive:true})
  if(!r.ok)throw Error('stale')
 }
 function publish(frame,claim=false){
  if(claim){
   viewer=crypto.randomUUID().replaceAll('-','')
   sequence=0
  }
  if(!viewer)return
  paused=frame
  const body={viewer,sequence:++sequence,frame}
  if(frame===null)status.textContent=prompt
  else if(claim)status.textContent='Sharing this moment with chat…'
  chain=chain.then(()=>send(body)).then(()=>{
   if(body.viewer===viewer && body.sequence===sequence && frame!==null)status.textContent='Paused · Tell chat what you noticed here.'
  }).catch(()=>{
   if(body.viewer!==viewer)return
   viewer=null
   status.textContent='Chat lost this moment. Play and pause again to reconnect.'
  })
 }
 setInterval(()=>{if(paused!==null)publish(paused)},30000)
 window.addEventListener('pagehide',()=>{if(paused!==null)publish(null)})
 function show(frame){
  const tick=Math.floor((frame+1)/2)
  b.textContent=first===null?'Reconstruction':frame<first?'Reconstructed lead-in':'Model output'
  el('reading').textContent='Source frame '+frame+' · Pose sample '+tick+'. The grid shows the reconstructed court. Light lines include inferred joints.'
  draw(frame,tick)
 }
 function frame(){return Math.min(frames-1,Math.floor(video.currentTime*fps+1e-5))}
 function advance(){
  show(frame())
  if(!video.paused)raf=requestAnimationFrame(advance)
 }
 function seek(n){
  video.pause()
  video.currentTime=(n+.25)/fps
  show(n)
 }
 video.onloadedmetadata=()=>{
  if(Math.abs(video.duration*fps-frames)>1){status.textContent='The film and motion clocks differ. Reopen this play.';return}
  time.disabled=play.disabled=false
  if(data.feedback)observations(data,call,seek)
  status.textContent=prompt
  if(Number.isInteger(initial)&&initial>=0&&initial<frames)seek(initial)
  else if(!document.hidden)publish(null,true)
 }
 video.onerror=()=>{status.textContent='Video unavailable. Reopen this play.';play.disabled=time.disabled=true}
 video.onplay=()=>{
  play.textContent='Pause'
  publish(null,true)
  advance()
 }
 video.onpause=()=>{
  cancelAnimationFrame(raf)
  play.textContent=video.ended?'Replay':'Play'
  if(!video.seeking){show(frame());publish(frame(),true)}
 }
 video.onseeked=()=>{if(video.paused){show(frame());publish(frame(),true)}}
 play.onclick=()=>{
  if(!video.paused)return video.pause()
  if(frame()===frames-1)video.currentTime=0
  video.play().catch(()=>{status.textContent='Playback stopped. Press Play to try again.'})
 }
 stage.onclick=()=>play.click()
 el('reset').onclick=()=>seek(0)
 time.oninput=()=>seek(+time.value)
 el('speed').onclick=()=>{
  video.playbackRate=video.playbackRate===1 ? .5 : 1
  el('speed').textContent=video.playbackRate+'×'
  el('speed').ariaLabel='Playback speed '+video.playbackRate+'×'
 }
 document.addEventListener('keydown',event=>{
  if(event.code==='Space'&&!event.repeat&&!event.target.closest('button,summary,input')){
   event.preventDefault()
   play.click()
  }
 })
 document.addEventListener('visibilitychange',()=>{
  if(!document.hidden&&!play.disabled)publish(paused,true)
 })
 time.max=frames-1
 play.disabled=time.disabled=true
 show(0)
 video.src='data:video/mp4;base64,'+data.movie
}
