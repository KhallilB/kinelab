import {Vector3} from 'three'

// Only the fixed upright reach has these proportions and sagittal motion.
export function pose(frame) {
  const points = frame.map(point=>new Vector3(...point))
  const [hips, chest, head] = points
  const along = t=>hips.clone().lerp(chest,t)
  const p = {hips, spine:along(.24), chest:along(.54), upperChest:along(.85),
    neck:chest.clone().lerp(head,.12), head:chest.clone().lerp(head,.45)}
  for (const [i,side] of ['right','left'].entries()) {
    const start = 3+i*3, leg = start+6
    p[side+'Shoulder'] = chest.clone().lerp(points[start],.34)
    p[side+'UpperArm'] = points[start]
    p[side+'LowerArm'] = points[start+1]
    p[side+'Hand'] = points[start+2]
    p[side+'UpperLeg'] = points[leg]
    p[side+'LowerLeg'] = points[leg+1]
    p[side+'Foot'] = points[leg+2]
    p[side+'Toes'] = points[leg+2].clone().add(new Vector3(0,-.045,.16))
  }
  return p
}
