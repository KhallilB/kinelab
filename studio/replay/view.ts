import {editing} from './draft'
import {scene, type Frame} from './scene'
import '@kb.ui/css/styles.css'
import '../../examples/kinelab.css'
import '../src/trial.css'
import './view.css'

const get=(id:string)=>document.getElementById(id)!
const message=get('message')
function button(parent:string|HTMLElement,label:string,fn:()=>void) {
  const control=document.createElement('button')
  control.className='kb-button'
  control.dataset.variant='secondary'
  control.textContent=label
  control.onclick=fn
  const container=typeof parent==='string'?get(parent):parent
  container.append(control)
  return control
}

async function start(){
  const pin=document.querySelector('main')!.dataset.digest!
  if(!/^[A-Za-z0-9+/]{43}=$/.test(pin)) throw Error()
  const response=await fetch('./replay.json',{integrity:'sha256-'+pin,cache:'no-store',redirect:'error'})
  if(!response.ok) throw Error()
  const data=await response.json()
  const frames:(Frame & {estimate:Frame['candidate']['object']|null,uncertainty:number|null})[]=data.frames
  const times=frames.map(f=>{
    const [n,d=1]=f.seconds.split('/').map(Number)
    return n/d
  })
  const source=data.window
  if(data.status!=='ready'||source.project!=='movement'||source.recording_id!=='recording-a'||
    source.interval_id!=='stop'||source.revision!==data.revision||data.unit!=='m'||
    data.original!==8||times.some((t,i)=>!Number.isFinite(t)||(i>0&&t<=times[i-1]))||
    frames.length!==3||frames.some((f,i)=>f.sample!==7+i||f.source_tick!==f.sample)) throw Error()
  let index=location.hash ? frames.findIndex(f=>f.selection===location.hash.slice(1)) :
    frames.findIndex(f=>f.sample===data.sample)
  if(index<0) throw Error()
  get('source').textContent=[source.project,source.recording_id,source.interval_id,source.revision].join(' · ')
  let angle=0, zoom=1, exchange=false, subject=-1
  let timer=0, estimate=false
  const moment=get('moment')
  let stage:ReturnType<typeof scene>|undefined
  function fallback(){
    stage?.canvas.remove()
    stage=undefined
    get('player').hidden=true
    message.textContent='3D unavailable. Inspect the same samples below.'
  }
  message.textContent=''
  try{
    stage=scene()
    get('player').querySelector('.stage')!.append(stage.canvas)
    stage.canvas.addEventListener('webglcontextlost',()=>{
      pause()
      fallback()
      exchange=false
      subject=-1
      if(editor.active()) editor.show()
      else draw()
    })
  }catch{fallback()}
  function paint(){
    const f=frames[index]
    const object=estimate&&!exchange?f.estimate:f.baseline.object
    const player=get('player')
    if(!object&&player.contains(document.activeElement)) play.focus()
    player.hidden=!stage||!object
    if(stage&&object) stage.draw({...f,baseline:{...f.baseline,object}},angle,zoom,exchange,subject)
  }
  function draw(){
    const f=frames[index]
    paint()
    document.querySelector('.frames b')!.textContent=estimate&&!exchange?'Estimate':'Baseline'
    get('legend').textContent=exchange ?
      `Illustration only · Blue giver and teal receiver. Giver hand gap ${f.hand} cm. These rigs are absent from the recording.` :
      estimate?'Estimated ball on the left, recorded candidate on the right. The blue runner is recorded. Rings mark the opposite ball.' :
      'Recorded positions · Blue runner and orange ball. The ring marks the other version. Rig unavailable.'
    get('actors').hidden=!exchange
    document.querySelector('h1')!.textContent=exchange?'How do the hands meet?':'Where did the ball move?'
    get('facts').hidden=exchange
    const focused=document.activeElement
    previous.disabled=index===0
    next.disabled=index===frames.length-1
    restoreFocus(focused)
    rows.forEach((row,i)=>{
      row.setAttribute('aria-current',i===index?'time':'false')
      row.firstElementChild!.setAttribute('data-variant',i===index?'primary':'secondary')
    })
    compare.hidden=exchange
    compare.textContent=estimate?'Use baseline':'Use estimate'
    const error=f.estimate?Math.hypot(...f.estimate.map((x,i)=>x-f.candidate.object[i])):null
    const prediction=f.estimate?`Estimate (${f.estimate.join(', ')}) m. Estimate error ${error} m. Uncertainty ${f.uncertainty} m.`:'No estimate.'
    const baseline=`Baseline gap ${f.distance} m against candidate`
    const predicted=error===null?'No estimate':`Estimate error ${error} m against candidate`
    const input=exchange?'Illustration':estimate?predicted:baseline
    moment.textContent=`${timer?'Playing at ¼ speed':'Paused'} · Sample ${f.sample} · Tick ${f.source_tick} · ${f.seconds} s · ${input}`
    get('facts').textContent=`Recorded ball gap ${f.distance} m. Baseline (${f.baseline.object.join(', ')}) m. Candidate (${f.candidate.object.join(', ')}) m. Runner in both (${f.baseline.body.join(', ')}) m. ${prediction}`
    get('link').setAttribute('href','#'+f.selection)
    history.replaceState(null,'','#'+f.selection)
  }
  function pause(){
    clearTimeout(timer)
    timer=0
    play.textContent='Play'
    moment.setAttribute('aria-live','polite')
  }
  function schedule(){
    if(index===frames.length-1) pause()
    else timer=window.setTimeout(()=>{index++;schedule()},4000*(times[index+1]-times[index]))
    draw()
  }
  function jump(illustration=false){
    pause()
    exchange=illustration
    index=1
    subject=-1
    angle=0
    zoom=1
    draw()
  }
  const previous=button('time','Previous',()=>move(-1))
  const contact=button('time','Contact · 8',()=>editor.active()?editor.update(frames[1].seconds):jump())
  contact.dataset.variant='primary'
  const next=button('time','Next',()=>move(1))
  const play=button('time','Play',()=>{
    if(timer){pause();draw();return}
    if(index===frames.length-1) index=0
    moment.setAttribute('aria-live','off')
    play.textContent='Pause'
    schedule()
  })
  get('time').onkeydown=e=>{
    if(e.altKey||e.metaKey||e.ctrlKey||e.shiftKey) return
    if(e.key==='ArrowLeft') previous.click()
    if(e.key==='ArrowRight') next.click()
  }
  const compare=button('recording','Use estimate',()=>{pause();estimate=!estimate;draw()})
  get('recording').prepend(compare)
  button('camera','Orbit left',()=>{angle-=Math.PI/6;draw()})
  button('camera','Orbit right',()=>{angle+=Math.PI/6;draw()})
  button('camera','Zoom',()=>{zoom=zoom===1?1.15:1;draw()})
  button('camera','Reset view',()=>{angle=0;zoom=1;draw()})
  button('camera','Exchange example',()=>jump(true))
  ;['Isolate giver','Isolate receiver'].forEach((label,i)=>button('actors',label,()=>{
    subject=i;zoom=1;draw()
  }))
  button('actors','Full exchange',()=>jump(true))
  const rows=frames.map((f,i)=>{
    const item=document.createElement('li')
    item.textContent=` · ${f.seconds} s · Ball gap ${f.distance} m`
    if(f.sample===data.original) item.textContent+=' · Contact'
    if(f.candidate.layers.back===null) item.textContent+=' · Candidate back layer unavailable'
    if(!f.estimate) item.textContent+=' · No estimate'
    const seek=button(item,'Sample '+f.sample,()=>{
      pause()
      index=i
      exchange=false
      subject=-1
      draw()
    })
    item.prepend(seek)
    document.querySelector('ol')!.append(item)
    return item
  })
  function restoreFocus(focused:Element|null){
    if((previous.disabled&&focused===previous)||(next.disabled&&focused===next)) contact.focus()
  }
  function move(direction:number){
    if(editor.active()){
      const focused=document.activeElement
      editor.step(direction)
      restoreFocus(focused)
      return
    }
    pause()
    index+=direction
    draw()
  }
  const between=button('time','Between samples',()=>editor.update('5/4'))
  between.hidden=true
  const editor=editing(data.previews,previous,next,between,()=>{
    exchange=false
    subject=-1
    play.hidden=false
    draw()
  },pose=>stage?.compare(pose))
  get('try').onclick=()=>{
    pause()
    play.hidden=true
    editor.enter(frames[index].seconds)
  }
  window.addEventListener('pagehide',()=>{if(timer){pause();draw()}})
  get('view').hidden=false
  draw()
  if(stage) new ResizeObserver(()=>editor.active()?editor.show():paint()).observe(stage.canvas)
}

function clear(){
  get('view').replaceChildren()
  message.textContent='Replay unavailable. Reopen the approved citation.'
}
window.addEventListener('hashchange',()=>{clear();location.reload()})
start().catch(clear)
