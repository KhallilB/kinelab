import {Vector3} from 'three'

// Only the fixed upright reach has these proportions and sagittal motion.
export function pose(frame) {
  const points = frame.map(point=>new Vector3(...point))
  const hips = points[0]
  const offset = (y,x=0)=>hips.clone().add(new Vector3(x,y,0))
  const p = {hips, spine:offset(.12), chest:offset(.26), upperChest:offset(.44),
    neck:offset(.54), head:offset(.62)}
  for (const [i,side] of ['right','left'].entries()) {
    const start = 3+i*3, leg = start+6
    p[side+'Shoulder'] = offset(.51,side==='left' ? .065 : -.065)
    p[side+'UpperArm'] = points[start]
    p[side+'LowerArm'] = points[start+1]
    p[side+'Hand'] = points[start+2]
    p[side+'UpperLeg'] = points[leg]
    p[side+'LowerLeg'] = points[leg+1]
    p[side+'Foot'] = points[leg+2]
    p[side+'Toes'] = points[leg+2].clone().add(new Vector3(0,-.045,.16))
  }
  if (points.length===17) {
    p.neck=points[1]
    p.head=points[2]
    for(const [name,t] of Object.entries({spine:.22,chest:.5,upperChest:.82}))
      p[name]=hips.clone().lerp(p.neck,t)
    for(const [i,side] of ['right','left'].entries()){
      p[side+'Shoulder']=p.neck.clone().lerp(p[side+'UpperArm'],.35)
      p[side+'Toes']=points[15+i]
    }
  }
  return p
}
