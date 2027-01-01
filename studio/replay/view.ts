import {editing} from './draft'
import {scene, type Frame} from './scene'
import '@kb.ui/css/styles.css'
import '../../examples/kinelab.css'
import '../src/trial.css'
import './view.css'

const get=(id:string)=>document.getElementById(id)!
const message=get('message')
function button(id:string,label:string,fn:()=>void) {
  const control=document.createElement('button')
  control.className='kb-button'
  control.dataset.variant='secondary'
  control.textContent=label
  control.onclick=fn
  get(id).append(control)
  return control
}

async function start(){
  const pin=document.querySelector('main')!.dataset.digest!
  if(!/^[A-Za-z0-9+/]{43}=$/.test(pin)) throw Error()
  const response=await fetch('./replay.json',{integrity:'sha256-'+pin,cache:'no-store',redirect:'error'})
  if(!response.ok) throw Error()
  const data=await response.json()
  const frames:Frame[]=data.frames
  const source=data.window
  if(data.status!=='ready'||source.project!=='movement'||source.recording_id!=='recording-a'||
    source.interval_id!=='stop'||source.revision!==data.revision||data.unit!=='m'||
    frames.length!==3||frames.some((f,i)=>f.sample!==7+i||f.source_tick!==f.sample)) throw Error()
  let index=location.hash ? frames.findIndex(f=>f.selection===location.hash.slice(1)) :
    frames.findIndex(f=>f.sample===data.sample)
  if(index<0) throw Error()
  get('source').textContent=[source.project,source.recording_id,source.interval_id,source.revision].join(' · ')
  let angle=0, zoom=1, exchange=false, subject=-1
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
      fallback()
      exchange=false
      subject=-1
      if(editor.active()) editor.show()
      else draw()
    })
  }catch{fallback()}
  function draw(){
    const f=frames[index]
    stage?.draw(f,angle,zoom,exchange,subject)
    get('legend').textContent=exchange ?
      `Illustration only · Blue giver and teal receiver. Giver hand gap ${f.hand} cm. These rigs are absent from the recording.` :
      'Recorded positions · Blue runner and orange ball. The ring marks the other version. Rig unavailable.'
    get('actors').hidden=!exchange
    document.querySelector('h1')!.textContent=exchange?'How do the hands meet?':'Where did the ball move?'
    get('facts').hidden=exchange
    previous.disabled=index===0
    next.disabled=index===frames.length-1
    get('moment').textContent=`Paused · Sample ${f.sample} · Tick ${f.source_tick} · ${f.seconds} s`
    get('facts').textContent=`Recorded ball gap ${f.distance} m. Baseline (${f.baseline.object.join(', ')}) m. Candidate (${f.candidate.object.join(', ')}) m. Runner in both (${f.baseline.body.join(', ')}) m.`
    get('link').setAttribute('href','#'+f.selection)
    history.replaceState(null,'','#'+f.selection)
  }
  function jump(illustration=false){
    exchange=illustration
    index=1
    subject=-1
    angle=0
    zoom=1
    draw()
  }
  const previous=button('time','Previous',()=>move(-1))
  button('time','Contact · 8',()=>editor.active()?editor.update('4/3'):jump()).dataset.variant='primary'
  const next=button('time','Next',()=>move(1))
  button('camera','Orbit left',()=>{angle-=Math.PI/6;draw()})
  button('camera','Orbit right',()=>{angle+=Math.PI/6;draw()})
  button('camera','Zoom',()=>{zoom=zoom===1?1.15:1;draw()})
  button('camera','Exchange example',()=>jump(true))
  ;['Isolate giver','Isolate receiver'].forEach((label,i)=>button('actors',label,()=>{
    subject=i;zoom=1;draw()
  }))
  button('actors','Full exchange',()=>jump(true))
  for(const f of frames){
    const item=document.createElement('li')
    item.textContent=`Sample ${f.sample} · ${f.seconds} s · Ball gap ${f.distance} m`
    if(f.sample===data.original) item.textContent+=' · Contact'
    if(f.candidate.layers.back===null) item.textContent+=' · Candidate back layer unavailable'
    document.querySelector('ol')!.append(item)
  }
  function move(direction:number){
    if(editor.active()) return editor.step(direction)
    index+=direction
    draw()
  }
  const between=button('time','Between samples',()=>editor.update('5/4'))
  between.hidden=true
  const editor=editing(data.previews,previous,next,between,()=>{
    exchange=false
    subject=-1
    get('player').hidden=!stage
    draw()
  },pose=>stage?.compare(pose))
  get('try').onclick=()=>editor.enter(frames[index].seconds)
  get('view').hidden=false
  draw()
  if(stage) new ResizeObserver(()=>editor.active()?editor.show():stage?.draw(frames[index],angle,zoom,exchange,subject)).observe(stage.canvas)
}

function clear(){
  get('view').replaceChildren()
  message.textContent='Replay unavailable. Reopen the approved citation.'
}
window.addEventListener('hashchange',()=>{clear();location.reload()})
start().catch(clear)
