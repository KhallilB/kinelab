import assert from 'node:assert/strict'
import {pose} from './pose.js'

const frame=Array.from({length:17},(_,i)=>[i/10,i/5,1+i/10])
const p=pose(frame)
for(const [joint,index] of Object.entries({neck:1,head:2,rightFoot:11,leftFoot:14,rightToes:15,leftToes:16})){
  assert.deepEqual(p[joint].toArray(),frame[index],joint)
}
assert.ok(p.chest.x>p.hips.x && p.chest.x<p.neck.x)

import {execFileSync} from 'node:child_process'
import {chromium} from 'playwright'

const html=execFileSync('python',['-c',`import sys
sys.path.insert(0,'examples')
from reach_view import render
print(render({"studio":True}))`],{encoding:'utf8',maxBuffer:4e6})
import {mkdtempSync,readFileSync,unlinkSync,rmdirSync} from 'node:fs'
import {tmpdir} from 'node:os'
const dir=mkdtempSync(tmpdir()+'/film-')
const clip=dir+'/movie.mp4'
execFileSync('ffmpeg',['-loglevel','error','-f','lavfi','-i','color=blue:s=160x90:r=30:d=2','-c:v','libvpx-vp9','-f','mp4',clip])
const movie=readFileSync(clip).toString('base64')
unlinkSync(clip)
rmdirSync(dir)
for(const graphics of [true,false]){
const browser=await chromium.launch({args:[graphics?'--enable-unsafe-swiftshader':'--disable-webgl']})
try {
 const page=await browser.newPage({viewport:{width:graphics?960:390,height:760}})
 page.setDefaultTimeout(5000)
 const errors=[]
 page.on('pageerror',error=>errors.push(error.message))
 await page.route('http://127.0.0.1/',route=>route.fulfill({contentType:'text/html',body:'<main></main>'}))
 await page.goto('http://127.0.0.1/')
 await page.setContent('<iframe style="width:100%;height:720px"></iframe>')
 await page.evaluate(({html,movie,frame})=>{
  const app=document.querySelector('iframe')
  const selected={play_id:'turn',review_ref:'a'.repeat(64),frame:15}
  const tracks=Array.from({length:2},()=>Array(31).fill(frame))
  window.pauses=[]
  window.onmessage=({data})=>{
   const send=body=>app.contentWindow.postMessage({jsonrpc:'2.0',...body},'*')
   const {method,id,params}=data
   if(method==='ui/initialize')send({id,result:{protocolVersion:params.protocolVersion}})
   if(method==='ui/notifications/initialized')send({method:'ui/notifications/tool-result',params:{structuredContent:selected}})
   if(method==='tools/call'){
    if(params.name==='studio_feedback'){
     send({id,result:window.revoked?{isError:true}:{_meta:{data:{...selected,notes:[{id:1,frame:21,observation:'Late turn'}]}}}})
     return
    }
    if(params.name==='studio_pause')window.pauses.push(params.arguments.frame)
    const part=params.arguments.index?{part:movie}:{...selected,tracks,parts:1,feedback:true,frames:60,fps:30,title:'Turn',finding:'Only source',first:null}
    send({id,result:{_meta:{data:part}}})
   }
  }
  app.srcdoc=html
 },{html,movie,frame})
 const app=page.frameLocator('iframe')
 await page.waitForFunction(()=>window.pauses.includes(15))
 const slider=app.getByRole('slider')
 assert.equal(await slider.inputValue(),'15')
 await slider.press('ArrowRight')
 await page.waitForFunction(()=>window.pauses.at(-1)===16)
 assert.match(await app.locator('#reading').textContent(),/Source frame 16/)
 assert.equal(await app.locator('#notice').isVisible(),!graphics)
 const refresh=app.getByRole('button',{name:'Load saved observations'})
 await refresh.press('Enter')
 const note=app.getByRole('button',{name:'Frame 21 · Late turn'})
 await note.press('Enter')
 await page.waitForFunction(()=>window.pauses.at(-1)===21)
 assert.equal(await slider.inputValue(),'21')
 await page.evaluate(()=>{window.revoked=true})
 await refresh.press('Enter')
 await app.getByText('Saved observations unavailable. Check access and reopen the play.').waitFor()
 assert.equal(await note.count(),0)
 await app.locator('#play').press('Enter')
 await page.waitForFunction(()=>window.pauses.at(-1)===null)
 assert.deepEqual(errors,[])
} finally {await browser.close()}
}
