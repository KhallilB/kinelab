import * as T from 'three'
import {rig} from '../src/stage'

type Point = [number,number,number]
type Track = {body:Point,object:Point,layers:{back:number|null}}
export type Pose = {original:Point[],draft:Point[],other:Point[],active:{width?:number},candidate:Track}
export type Frame = {
  baseline:Track, candidate:Track, illustration:Point[][], selection:string,
  hand:number, sample:number, seconds:string, source_tick:number, distance:number
}

export function scene() {
  const renderer=new T.WebGLRenderer({alpha:true,antialias:true})
  const canvas=renderer.domElement
  canvas.setAttribute('aria-hidden','true')
  const world=new T.Scene()
  const light=new T.DirectionalLight(0xfff4dd,2.4)
  light.position.set(-3,5,2)
  const grid=new T.GridHelper(10,20,0x899bb9,0xc5d0e1)
  world.add(light,new T.HemisphereLight(0xecf6ff,0x949ac9,2),grid)
  const camera=new T.OrthographicCamera(-2,2,2,-2,.1,30)
  function marker(color:number) {
    const mesh=new T.Mesh(new T.SphereGeometry(.12,24,16),new T.MeshStandardMaterial({color}))
    world.add(mesh)
    return mesh
  }
  const ball=marker(0xd84c09), runner=marker(0x1641bd)
  const ring=new T.Mesh(new T.TorusGeometry(.12,.013,12,36),new T.MeshBasicMaterial({color:0x606d8e}))
  world.add(ring)
  const figures=[1,-1].map(direction=>{
    const group=new T.Group()
    world.add(group)
    group.rotation.y=direction*Math.PI/2
    group.position.x=-direction*.62
    return {group,pose:rig(group,direction>0?0x2a58cc:0x087664)}
  })
  const platform=new T.GridHelper(2,4,0x899bb9,0xc5d0e1)
  world.add(platform)
  const actors=[0x2a58cc,0x087664].map(color=>{
    const group=new T.Group()
    world.add(group)
    return {group,pose:rig(group,color)}
  })
  function compare(frame:Pose){
    const w=Math.floor(canvas.clientWidth/2), h=canvas.clientHeight
    if(!w||!h) return
    renderer.setSize(w*2,h,false)
    camera.top=Math.max(2.23,2.45*h/w)
    camera.bottom=-camera.top
    camera.right=camera.top*w/h
    camera.left=-camera.right
    camera.position.set(7,3.2,4)
    camera.lookAt(2,1.95,0)
    camera.updateProjectionMatrix()
    platform.visible=true
    platform.position.fromArray(frame.candidate.body)
    grid.position.x=2
    runner.visible=ring.visible=false
    ball.visible=true
    ball.position.fromArray(frame.candidate.object)
    figures.forEach(({group})=>group.visible=false)
    actors.forEach(({group})=>group.visible=true)
    actors[1].pose(frame.other)
    renderer.setScissorTest(true)
    for(const [side,pose] of [frame.original,frame.draft].entries()){
      actors[0].pose(pose,side&&frame.active.width?1.5:1)
      renderer.setViewport(side*w,0,w,h)
      renderer.setScissor(side*w,0,w,h)
      renderer.render(world,camera)
    }
  }
  function draw(row:Frame, angle:number, zoom:number, exchange:boolean, subject:number) {
    const w=Math.floor(canvas.clientWidth/2), h=canvas.clientHeight
    if (!w||!h) return
    renderer.setSize(w*2,h,false)
    platform.visible=false
    actors.forEach(({group})=>group.visible=false)
    const x=exchange ? (subject<0?0:figures[subject].group.position.x) : 3.5
    const span=exchange ? (subject<0?1.28:1.05) : 1.95
    camera.top=Math.max(span,span*h/w)/zoom
    camera.bottom=-camera.top
    camera.right=camera.top*w/h
    camera.left=-camera.right
    camera.position.set(x+6*Math.sin(angle),2.1,6*Math.cos(angle))
    camera.lookAt(x,1,0)
    camera.updateProjectionMatrix()
    grid.position.x=exchange?0:3.5
    runner.visible=!exchange
    ball.visible=subject<0
    renderer.setScissorTest(true)
    for(const [side,track] of [row.baseline,row.candidate].entries()){
      ring.visible=!exchange
      ring.position.fromArray((side?row.baseline:row.candidate).object)
      ring.quaternion.copy(camera.quaternion)
      runner.position.fromArray(track.body)
      ball.position.fromArray(track.object)
      if(exchange) ball.position.set((row.sample-8)*.25,1.39,.19)
      figures.forEach(({group,pose},i)=>{
        group.visible=exchange&&(subject<0||subject===i)
        if(group.visible) pose(row.illustration[i===0&&side===1?2:i])
      })
      renderer.setViewport(side*w,0,w,h)
      renderer.setScissor(side*w,0,w,h)
      renderer.render(world,camera)
    }
  }
  return {canvas,draw,compare}
}
