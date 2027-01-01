import assert from 'node:assert/strict'
import {Vector3} from 'three'
import {loadAvatar} from './avatar.js'

export async function checkRetargeting(frames){
 const model=await loadAvatar(new Blob([fixture().buffer]))
 try{
  for(const frame of frames){
   model.pose(frame)
   for(const [i,side] of ['right','left'].entries()){
    for(const [j,bone] of ['UpperArm','LowerArm','Hand','UpperLeg','LowerLeg','Foot'].entries()){
     const index=(j<3?3:6)+i*3+j
     const observed=model.root.getObjectByName(side+bone).getWorldPosition(new Vector3())
     assert.ok(observed.distanceTo(new Vector3(...frame[index]))<1e-6,side+bone)
    }
   }
  }
 }finally{model.dispose()}
}

function fixture(bad=''){
 const nodes=[]
 function joint(name,parent,x,y){
  if(parent!==null)(nodes[parent].children??=[]).push(nodes.length)
  return nodes.push({name,translation:[x,y,0]})-1
 }
 const hips=joint('hips',null,0,.97),spine=joint('spine',hips,0,.26)
 joint('head',spine,0,.36)
 for(const [side,s] of [['left',1],['right',-1]]){
  const arm=joint(side+'UpperArm',spine,s*.19,.25)
  const elbow=joint(side+'LowerArm',arm,s*.3,bad==='bent' ? .08:0)
  joint(side+'Hand',bad==='parent'?spine:elbow,s*.26,bad==='bent'?-.08:0)
  const leg=joint(side+'UpperLeg',hips,(bad==='mirrored'?-s:s)*.16,0)
  const knee=joint(side+'LowerLeg',leg,0,-.45)
  joint(side+'Foot',knee,0,-.45)
 }
 if(bad==='chest'||bad==='torso'){
  const chest=joint('chest',bad==='chest'?nodes.findIndex(n=>n.name==='leftHand'):spine,0,.1)
  if(bad==='torso'){
   nodes[chest].children=nodes[spine].children.filter(i=>i!==chest)
   for(const i of nodes[chest].children)nodes[i].translation[1]-=.1
   nodes[spine].children=[chest]
  }
 }
 const doc={asset:{version:'2.0'},scene:0,scenes:[{nodes:[0,nodes.length]}],nodes,accessors:[],bufferViews:[]}
 const chunks=[]
 function add(arr,type,num,size){
  const index=chunks.length
  doc.bufferViews.push({buffer:0,byteLength:arr.byteLength,byteOffset:chunks.reduce((n,c)=>n+c.length,0)})
  doc.accessors.push({bufferView:index,componentType:num,count:arr.length/size,type})
  chunks.push(Buffer.from(arr.buffer))
  return index
 }
 const joints=nodes.map((_,i)=>i)
 const coords=[],weights=[],ids=[],matrices=[],rest=[]
 for(const [i,n] of nodes.entries()){
  const p=nodes.findIndex(b=>b.children?.includes(i))
  const [x,y,z]=rest[i]=n.translation.map((v,k)=>v+(rest[p]?.[k]||0))
  matrices.push(1,0,0,0,0,1,0,0,0,0,1,0,-x,-y,-z,1)
  coords.push(x-.065,y,z,x+.065,y,z,x,y+.12,z)
  for(let j=0;j<3;j++){ids.push(i,0,0,0);weights.push(1,0,0,0)}
 }
 doc.skins=[{joints,inverseBindMatrices:add(new Float32Array(matrices),'MAT4',5126,16)}]
 const attributes={POSITION:add(new Float32Array(coords),'VEC3',5126,3),JOINTS_0:add(new Uint16Array(ids),'VEC4',5123,4),WEIGHTS_0:add(new Float32Array(weights),'VEC4',5126,4)}
 Object.assign(doc.accessors[attributes.POSITION],{min:[-.82,0,0],max:[.82,1.9,.17]})
 doc.meshes=[{primitives:[{attributes,material:0}]}]
 doc.materials=[{doubleSided:true,pbrMetallicRoughness:{baseColorFactor:[1,0,0,1],metallicFactor:0}}]
 if(bad==='missing')nodes.find(n=>n.name==='leftHand').name='other'
 if(bad==='image')doc.images=[{uri:'https://example.invalid/texture'}]
 if(['vrm','chest','torso'].includes(bad)){
  doc.extensionsUsed=['VRMC_vrm']
  doc.extensions={VRMC_vrm:{specVersion:'1.0',humanoid:{humanBones:Object.fromEntries(nodes.map((n,i)=>[n.name,{node:i}]))}}}
  nodes.forEach((n,i)=>n.name='b'+i)
 }
 nodes.push({mesh:0,skin:0})
 const bin=Buffer.concat(chunks)
 doc.buffers=[{byteLength:bin.length}]
 if(bad==='external')doc.buffers[0].uri='https://example.invalid/asset'
 let json=JSON.stringify(doc)
 json+=' '.repeat((4-json.length%4)%4)
 const ints=(...n)=>Buffer.from(new Uint32Array(n).buffer)
 return {name:'test.'+(bad==='vrm'?'vrm':'glb'),mimeType:'model/gltf-binary',buffer:Buffer.concat([ints(0x46546c67,2,28+json.length+bin.length,json.length,0x4e4f534a),Buffer.from(json),ints(bin.length,0x004e4942),bin])}
}

export async function checkModels(page,html) {
 const item = id=>page.locator('#'+id)
 const reading = await item('reading').textContent()
 const choose = async kind=>{
  await item('model').setInputFiles(fixture(kind))
  await page.waitForFunction(()=>document.querySelector('#modelState').textContent!=='Loading…',null,{timeout:4000})
 }
 async function painted(){
  return page.evaluate(()=>{
   document.querySelector('#time').dispatchEvent(new Event('input'))
   const gl=document.querySelector('canvas').getContext('webgl2')
   const w=gl.drawingBufferWidth,h=gl.drawingBufferHeight,rgba=new Uint8Array(4*w*h)
   gl.readPixels(0,0,w,h,gl.RGBA,gl.UNSIGNED_BYTE,rgba)
   const hits=[0,0]
   for(let i=0;i<w*h;i++)if(rgba[i*4]>120&&rgba[i*4+1]<60)hits[+(i%w>=w/2)]++
   return hits.map(h=>h>50)
  })
 }
 assert.deepEqual(await painted(),[false,false])
 for (const bad of ['missing','external','image','parent','mirrored','bent','chest']){
  await choose(bad)
  assert.match(await item('modelState').innerText(),/Couldn’t/)
  assert.equal(await item('remove').isVisible(),false)
 }
 for(const kind of ['glb','torso','vrm']){
  await choose(kind)
  assert.match(await item('modelState').innerText(),/both/)
  assert.deepEqual(await painted(),[true,true])
  await choose('missing')
  assert.match(await item('modelState').innerText(),/Couldn’t/)
  assert.deepEqual(await painted(),[true,true])
  assert.equal(await item('time').inputValue(),'25')
  assert.equal(await item('reading').textContent(),reading)
  assert.equal(await item('profile').innerText(),'Local model')
  if(kind==='vrm'){
   await page.goto('about:blank')
   await page.setContent(html)
   assert.equal(await item('time').inputValue(),'0')
   assert.equal(await item('remove').isVisible(),false)
  }else await item('remove').click()
  assert.match(await item('profile').innerText(),/22 bones/)
  assert.deepEqual(await painted(),[false,false])
 }
}
