import * as T from 'three'
import {GLTFLoader} from 'three/examples/jsm/loaders/GLTFLoader.js'

const parents={hips:null,spine:'hips',chest:'spine',upperChest:'chest',neck:'upperChest',head:'neck',jaw:'head'}
const required=new Set(['hips','spine','head'])
const strictParent=new Set(['upperChest'])
for(const side of ['left','right']){
 parents[side+'Eye']='head'
 parents[side+'Shoulder']='upperChest'
 parents[side+'Toes']=side+'Foot'
 for(const chain of [['Shoulder','UpperArm','LowerArm','Hand'],['hips','UpperLeg','LowerLeg','Foot']]){
  for(let i=1;i<chain.length;i++){
   required.add(side+chain[i])
   parents[side+chain[i]]=chain[i-1]==='hips'?'hips':side+chain[i-1]
  }
 }
 for(const digit of ['Thumb','Index','Middle','Ring','Little']){
  const parts=digit==='Thumb'?['Metacarpal','Proximal','Distal']:['Proximal','Intermediate','Distal']
  for(const [i,part] of parts.entries()){
   const name=side+digit+part
   parents[name]=i?side+digit+parts[i-1]:side+'Hand'
   if(i)strictParent.add(name)
  }
 }
}

function rotations(frame){
 const result={}
 const x=new T.Vector3(1,0,0),y=new T.Vector3(0,1,0),z=new T.Vector3(0,0,1)
 const turn=(axis,angle)=>new T.Quaternion().setFromAxisAngle(axis,angle)
 const angle=i=>Math.atan2(frame[i+1][2]-frame[i][2],frame[i][1]-frame[i+1][1])
 for(const [i,side] of ['right','left'].entries()){
  const a=3+3*i,leg=a+6,s=i?1:-1
  const arm=angle(a),forearm=angle(a+1),thigh=angle(leg),shin=angle(leg+1)
  result[side+'UpperArm']=turn(x,-arm).multiply(turn(z,-s*Math.PI/2))
  result[side+'LowerArm']=turn(y,s*(arm-forearm))
  result[side+'UpperLeg']=turn(x,-thigh)
  result[side+'LowerLeg']=turn(x,thigh-shin)
  result[side+'Foot']=turn(x,shin)
 }
 return result
}

function dispose(root){
 const resources=new Set()
 root.traverse(o=>{
  if(!o.isMesh)return
  resources.add(o.geometry)
  if(o.skeleton)resources.add(o.skeleton)
  for(const mat of [].concat(o.material)){
   resources.add(mat)
   for(const v of Object.values(mat))if(v?.isTexture)resources.add(v)
  }
 })
 for(const r of resources)r.dispose()
}

export async function loadAvatar(file){
 if(file.size>32*1024*1024)throw Error('size')
 const buf=await file.arrayBuffer()
 const header=new DataView(buf)
 if(header.getUint32(4,true)!==2||header.getUint32(16,true)!==0x4e4f534a||header.getUint32(0,true)!==0x46546c67||header.getUint32(8,true)!==buf.byteLength)throw Error('GLB')
 const json=JSON.parse(new TextDecoder().decode(new Uint8Array(buf,20,header.getUint32(12,true))))
 if(json.extensions?.VRM||!json.skins?.length||json.buffers?.length!==1||json.buffers[0].uri!=null||json.images?.some(i=>i.uri!=null))throw Error('embedded assets required')
 const manager=new T.LoadingManager()
 manager.setURLModifier(url=>{
  if(!url.startsWith('blob:'))throw Error('external resource')
  return url
 })
 const model=await new GLTFLoader(manager).parseAsync(buf,'')
 try{return bind(model)}
 catch(err){dispose(model.scene);throw err}
}

function bind({scene,parser}){
 const vrm=parser.json.extensions?.VRMC_vrm
 if(vrm&&vrm.specVersion!=='1.0')throw Error('VRM version')
 const map=vrm?.humanoid?.humanBones
 if(vrm&&!map)throw Error('missing humanoid')
 const names=new Map(Object.entries(map??{}).map(([name,b])=>[b.node,name]))
 if(map&&names.size!==Object.keys(map).length)throw Error('duplicate mapping')
 const nodes=new Map(),skinned=new Set()
 scene.traverse(o=>{
  if(o.isLight)o.visible=false
  if(o.isSkinnedMesh){
   o.frustumCulled=false
   for(const b of o.skeleton.bones)skinned.add(b)
  }
  const index=parser.associations.get(o)?.nodes
  if(index==null)return
  const key=vrm?names.get(index):parser.json.nodes[index].name
  if(!Object.hasOwn(parents,key))return
  if(nodes.has(key))throw Error('duplicate joint')
  nodes.set(key,o)
 })
 for(const name of required){
  if(!skinned.has(nodes.get(name)))throw Error('missing skin joint')
 }
 for(const name of Object.keys(map??{})){
  if(!nodes.has(name))throw Error('missing mapped node')
 }
 const byNode=new Map([...nodes].map(([name,node])=>[node,name]))
 for(const [name,node] of nodes){
  let expected=parents[name]
  if(strictParent.has(name)&&!nodes.has(expected))throw Error('missing parent')
  while(expected&&!nodes.has(expected))expected=parents[expected]
  let parent=node.parent
  while(parent&&!byNode.has(parent))parent=parent.parent
  if((byNode.get(parent)??null)!==expected)throw Error('hierarchy')
 }
 const pos=k=>nodes.get(k).getWorldPosition(new T.Vector3())
 const hip=pos('hips'),height=hip.y-(pos('leftFoot').y+pos('rightFoot').y)/2
 if(!(height>0&&pos('head').y>hip.y))throw Error('up axis')
 for(const side of ['left','right']){
  const sign=side==='left'?1:-1
  if(!((pos(side+'UpperLeg').x-hip.x)*sign>0))throw Error('hip side')
  for(const [start,end,axis,direction] of [
   ['UpperArm','LowerArm','x',sign],['LowerArm','Hand','x',sign],
   ['UpperLeg','LowerLeg','y',-1],['LowerLeg','Foot','y',-1]
  ]){
   const unit=pos(side+end).sub(pos(side+start)).normalize()
   if(!(unit[axis]*direction>=.97))throw Error('T-pose')
  }
 }
 const root=new T.Group()
 root.add(scene)
 const scale=.9/height
 if(!Number.isFinite(scale)||scale<=0)throw Error('scale')
 root.scale.setScalar(scale)
 const rest=new Map([...required].map(k=>{
  const node=nodes.get(k)
  return [k,{node,local:node.quaternion.clone(),world:node.getWorldQuaternion(new T.Quaternion())}]
 }))
 const delta=new T.Quaternion()
 return {root,dispose:()=>dispose(scene),pose(frame){
  root.position.fromArray(frame[0]).addScaledVector(hip,-scale)
  for(const [name,q] of Object.entries(rotations(frame))){
   const {node,local,world}=rest.get(name)
   delta.copy(world).invert().multiply(q).multiply(world)
   node.quaternion.copy(local).multiply(delta)
  }
 }}
}
