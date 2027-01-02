import {studio,filmControls} from './film.js'
import {loadAvatar} from './avatar.js'
import * as T from 'three'
import kb from '@kb.ui/css/styles.css?inline'
import theme from '../../examples/kinelab.css?inline'
import {wire} from './wire.js'

const style = document.createElement('style')
style.textContent = kb + theme
document.head.prepend(style)
const el = id=>document.getElementById(id)
const config=JSON.parse(el('motion').textContent)
if(config.studio)studio(config,start)
else start(config)

function start(data,initial,call){
const film=!!data.tracks
const {fps}=data
const [left,right]=data.tracks??[data.left,data.right]
const tracks = [left,right]
const view = {angleDegrees:35,elevationDegrees:9,target:[0,1.02,.13],height:2.4}
document.querySelectorAll('button').forEach(b=>b.classList.add('kb-button'))
const time=el('time'),play=el('play'),canvas=document.querySelector('canvas')
let i=0,sourceFrame=0, angle=view.angleDegrees, speed=1, playing=false, t0, origin, raf
time.max=left.length-1
time.disabled=play.disabled=false
function stage(){
 const renderer=new T.WebGLRenderer({canvas,alpha:true,antialias:true})
 renderer.setPixelRatio(Math.min(devicePixelRatio,2))
 const world=new T.Scene(), camera=new T.OrthographicCamera(-1,1,1,-1,.01,30)
 const grid=new T.GridHelper(film?40:8,film?80:20,0xb4c4d5,0xc2cedd)
 grid.material.transparent=true;grid.material.opacity=.53;world.add(grid)
 world.fog=new T.Fog(0xf9fbff,film?6.6:5.55,film?10:7.75)
 const pair=[wire(world,0x184abb),wire(world,0x006e65)]
 if(film)for(const actor of pair)for(const line of actor.group.children)line.material.fog=false
 world.add(new T.HemisphereLight(0xffffff,0xa5b5ce,2.2))
 const sun=new T.DirectionalLight(0xffffff,2)
 sun.position.set(3,5,4)
 world.add(sun)
 const profile=el('profile'), defaultProfile=profile.textContent
 let avatar
 const picker=el('model'),remove=el('remove'),state=el('modelState'),choose=el('choose')
 function replace(next){
  const previous=avatar
  if(previous)world.remove(previous.root)
  avatar=next
  if(next)world.add(next.root)
  try{draw()}
  catch(error){
   if(next){world.remove(next.root);next.dispose()}
   avatar=previous
   if(previous)world.add(previous.root)
   draw()
   throw error
  }
  previous?.dispose()
  profile.textContent=avatar?'Local model':defaultProfile
  remove.hidden=!avatar
  choose.textContent=avatar?'Replace model':'Use model'
  state.textContent=avatar?'Local model on both sides. Measurements use the source motion.':'Wireframe restored.'
 }
 choose.onclick=()=>picker.click()
 remove.onclick=()=>{replace(null);choose.focus()}
 picker.onchange=async()=>{
  const file=picker.files[0]
  picker.value=''
  if(!file)return
  pause()
  choose.disabled=remove.disabled=true
  state.textContent='Loading…'
  try{
   const next=await loadAvatar(file)
   if(el('models').hidden)next.dispose()
   else replace(next)
  }
  catch{state.textContent='Couldn’t load this model. The current view is unchanged. Try a self-contained VRM 1.0 or GLB in a T-pose, up to 32 MiB.'}
  finally{choose.disabled=remove.disabled=false}
 }
 return ()=>{
  const w=canvas.clientWidth,h=canvas.clientHeight
  if(!w||!h)return
  const size=renderer.getSize(new T.Vector2())
  if(size.x!==w||size.y!==h)renderer.setSize(w,h,false)
  const half=film?w:w/2
  const center=new T.Vector3(...view.target)
  let span=Math.max(view.height/2,.7*h/half)
  if(film){
   const hips=tracks.map(t=>new T.Vector3(...t[i][0]))
   center.copy(hips[0]).lerp(hips[1],.5)
   center.y=1.08
   span=Math.max(1.55,(hips[0].distanceTo(hips[1])/2+1)*h/w)
  }
  camera.top=span;camera.bottom=-span;camera.right=span*half/h;camera.left=-camera.right
  const a=angle*Math.PI/180,e=view.elevationDegrees*Math.PI/180
  camera.position.set(Math.sin(a)*Math.cos(e),Math.sin(e),Math.cos(a)*Math.cos(e)).multiplyScalar(5.6).add(center)
  camera.lookAt(center);camera.updateProjectionMatrix()
  if(film){
   pair.forEach((actor,n)=>actor.draw(tracks[n][i]))
   renderer.render(world,camera)
   return
  }
  renderer.setScissorTest(true)
  pair.forEach((actor,n)=>{
   pair.forEach((p,j)=>p.group.visible=!avatar&&n===j)
   if(avatar)avatar.pose(tracks[n][i])
   else actor.draw(tracks[n][i])
   renderer.setViewport(n*half,0,half,h)
   renderer.setScissor(n*half,0,half,h)
   renderer.render(world,camera)
  })
 }
}
let paint=()=>{}
function unavailable(){
 paint=()=>{}
 el('notice').hidden=false
 document.querySelectorAll('nav button').forEach(b=>b.disabled=true)
 if(film){
  canvas.hidden=true
  el('notice').textContent='3D unavailable. Only the original footage is visible.'
 }else el('stage').hidden=true
 el('models').hidden=true
 document.querySelector('details').open=true
}
try{paint=stage()}catch{unavailable()}
canvas.addEventListener('webglcontextlost',()=>{pause();unavailable();draw()})
function draw(){
 const frame=film?sourceFrame:i
 time.value=frame;time.setAttribute('aria-valuetext',(frame/fps).toFixed(2)+' seconds')
 el('stamp').textContent=(frame/fps).toFixed(2)+' / '+(Number(time.max)/fps).toFixed(2)+' s'
 if(!film)el('reading').textContent=tracks.map((track,k)=>(k?'B':'A')+' · Wrist height '+track[i][5][1].toFixed(2)+' m, hip height '+track[i][0][1].toFixed(2)+' m.').join('   ')
 paint()
}
function pause(){if(film)return document.querySelector('video')?.pause();playing=false;cancelAnimationFrame(raf);play.textContent='Play'}
function advance(now){
 const next=Math.min(+time.max,origin+Math.floor(Math.max(0,now-t0)*speed*fps/1000))
 if(next!==i){i=next;draw()}
 if(i===+time.max){pause();play.textContent='Replay'}else raf=requestAnimationFrame(advance)
}
if(film){
 filmControls(data,initial,call,(frame,tick)=>{sourceFrame=frame;i=tick;draw()})
}else{
play.onclick=()=>{
 if(playing)return pause()
 if(i===+time.max){i=0;draw()}
 playing=true;play.textContent='Pause';origin=i;t0=performance.now();raf=requestAnimationFrame(advance)
}
el('reset').onclick=()=>{pause();i=0;draw()}
time.oninput=()=>{pause();i=+time.value;draw()}
el('speed').onclick=()=>{speed=speed===1 ? .5 : 1;el('speed').textContent=speed+'×';el('speed').ariaLabel='Playback speed '+speed+'×';origin=i;t0=performance.now()}
}
for(const [id,a] of Object.entries({three:view.angleDegrees,front:0,side:90}))el(id).onclick=()=>{
 angle=a;document.querySelectorAll('nav button').forEach(b=>b.setAttribute('aria-pressed',b.id===id));draw()
}
new ResizeObserver(draw).observe(el('stage'))
document.addEventListener('visibilitychange',()=>{if(document.hidden)pause()})
draw()
}
if(parent!==window){
 const protocolVersion='2026-01-26'
 const send=body=>parent.postMessage({jsonrpc:'2.0',...body},'*')
 function ready(event){
  const msg=event.data
  if(event.source!==parent || msg?.jsonrpc!=='2.0' || msg.id!==1 || msg.result?.protocolVersion!==protocolVersion)return
  window.removeEventListener('message',ready)
  send({method:'ui/notifications/initialized',params:{}})
  new ResizeObserver(()=>send({method:'ui/notifications/size-changed',params:{height:document.querySelector('main').offsetHeight}})).observe(document.querySelector('main'))
 }
 window.addEventListener('message',ready)
 send({id:1,method:'ui/initialize',params:{appInfo:{name:config.studio?'kinelab-studio':'kinelab-reach',version:'1.0.0'},appCapabilities:{},protocolVersion}})
}
