import * as T from 'three'
import {LineSegments2} from 'three/examples/jsm/lines/LineSegments2.js'
import {LineSegmentsGeometry} from 'three/examples/jsm/lines/LineSegmentsGeometry.js'
import {LineMaterial} from 'three/examples/jsm/lines/LineMaterial.js'
import {pose} from './pose.js'

const up = new T.Vector3(0,1,0)

function outline(frame) {
  const p = pose(frame), bones = [], guides = []
  function path(list, ...points) {
    for (let i=1;i<points.length;i++) list.push(...points[i-1],...points[i])
  }
  function bone(lines,a,b) {
    const axis = b.clone().sub(a)
    const width = Math.min(.036,axis.length()*.14)
    const turn = new T.Quaternion().setFromUnitVectors(up,axis.normalize())
    const center = a.clone().lerp(b,.25)
    const rim = [[width,0],[0,width],[-width,0],[0,-width]].map(([x,z])=>
      new T.Vector3(x,0,z).applyQuaternion(turn).add(center))
    for (const point of rim) path(lines,a,point,b)
    path(guides,...rim,rim[0])
  }
  function chain(lines,...names) {
    for (let i=1;i<names.length;i++) bone(lines,p[names[i-1]],p[names[i]])
  }
  // These outlines show volume only. They add no observations.
  function contour(origin, points) {
    const vertices = points.map(v=>new T.Vector3(...v).add(origin))
    path(guides,...vertices,vertices[0])
  }
  chain(guides,'hips','spine','chest','upperChest','neck','head')
  if(frame.length===17){
    for(const plane of ['x','z']){
      const circle=Array.from({length:12},(_,i)=>{
        const a=i*Math.PI/6, point=p.head.clone()
        point[plane]+=.1*Math.cos(a)
        point.y+=.12*Math.sin(a)
        return point
      })
      path(guides,...circle,circle[0])
    }
  }else{
  contour(p.head,[[-.036,.01,.073],[-.076,.06,.04],[-.09,.16,0],[-.055,.22,0],
    [.055,.22,0],[.09,.16,0],[.076,.06,.04],[.036,.01,.073]])
  contour(p.head,[[0,.01,.073],[0,.105,.12],[0,.22,.065],[0,.22,-.05],
    [0,.145,-.1],[0,.05,-.075],[0,0,0]])
  path(guides,p.head,new T.Vector3(0,.08,-.035).add(p.head))
  }
  for (const side of ['left','right']) {
    const s = side==='left'?1:-1
    chain(guides,'upperChest',side+'Shoulder')
    chain(bones,side+'Shoulder',side+'UpperArm',side+'LowerArm',side+'Hand')
    chain(bones,'hips',side+'UpperLeg',side+'LowerLeg',side+'Foot')
    chain(guides,side+'Foot',side+'Toes')
    if(frame.length===17){
      path(guides,p[side+'UpperArm'],p[side+'UpperLeg'],p.hips,p[side+'UpperArm'])
      continue
    }
    contour(p.hips,[[0,.48,.11],[s*.18,.48,0],[s*.145,.29,0],[0,.24,.095]])
    contour(p.hips,[[0,.48,-.09],[s*.18,.48,0],[s*.145,.29,0],[0,.24,-.085]])
    contour(p.hips,[[0,.1,.075],[s*.16,.06,0],[s*.15,-.035,0],[0,-.08,.065]])
    contour(p[side+'Foot'],[[0,0,0],[-.05,-.065,-.055],[-.05,-.065,.17],
      [.05,-.065,.17],[.05,-.065,-.055]])
    const wrist = p[side+'Hand']
    const reach = wrist.clone().sub(p[side+'LowerArm']).normalize()
    const tip = wrist.clone().addScaledVector(reach,.14)
    const edge = wrist.clone().lerp(tip,.45)
    path(guides,wrist,edge.clone().setX(edge.x-.043),tip.clone().setX(tip.x-.025),
      tip.clone().setX(tip.x+.025),edge.clone().setX(edge.x+.043),wrist)
  }
  return [bones,guides]
}

export function wire(world,color) {
  const group = new T.Group()
  world.add(group)
  const lines = [1.45,1.2].map((linewidth,i)=>{
    const material = new LineMaterial({color,linewidth,transparent:true,opacity:i ? .73 : 1})
    const line = new LineSegments2(new LineSegmentsGeometry(),material)
    group.add(line)
    return line
  })
  return {group, draw(frame) {
    outline(frame).forEach((points,i)=>{
      const geo = lines[i].geometry
      const buffer = geo.attributes.instanceStart?.data
      if (!buffer) geo.setPositions(points)
      else {
        buffer.array.set(points)
        buffer.needsUpdate = true
        geo.computeBoundingSphere()
      }
    })
  }}
}
