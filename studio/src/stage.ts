import * as T from 'three'

type Frame = [number, number, number][]
export type Pair = { left: Frame[], right: Frame[], fps: number }

export function stage() {
  const renderer = new T.WebGLRenderer({ alpha: true, antialias: true })
  const canvas = renderer.domElement
  canvas.setAttribute('role','img')
  canvas.setAttribute('aria-label','Two figures reach up and return together, shown side by side.')
  const camera = new T.OrthographicCamera(-1,1,1.25,-1.25,.1,20)
  const scene = new T.Scene()
  const key = new T.DirectionalLight(0xfff4dd,2.4)
  key.position.set(-3,5,2)
  const grid = new T.GridHelper(6,24,0x899bb9,0xc5d0e1)
  scene.add(key, new T.HemisphereLight(0xecf6ff,0x949ac9,2), grid)
  const figure = rig(scene,0x2a58cc)

  function draw(pair: Pair, frame: number, angle: number) {
    const width = Math.floor(canvas.clientWidth / 2)
    const height = canvas.clientHeight
    if (!width || !height) return
    if (canvas.width !== width*2 || canvas.height !== height) renderer.setSize(width*2,height,false)
    camera.right = camera.top * width / height
    camera.left = -camera.right
    camera.position.set(4*Math.sin(angle),1.8,4*Math.cos(angle))
    camera.lookAt(0,1,0)
    camera.updateProjectionMatrix()
    renderer.setScissorTest(true)
    for (const [side,pose] of [pair.left[frame],pair.right[frame]].entries()) {
      figure(pose)
      renderer.setViewport(side*width,0,width,height)
      renderer.setScissor(side*width,0,width,height)
      renderer.render(scene,camera)
    }
  }
  return {canvas,draw,lost: () => renderer.getContext().isContextLost()}
}

export function rig(scene: T.Object3D, color: number) {
  const suit = new T.MeshStandardMaterial({color})
  const joints = new T.MeshStandardMaterial({color:0x162d62})
  const sphere = new T.SphereGeometry(1,24,16)
  const bones = [[0,1],[1,2],[3,6],[1,3],[3,4],[4,5],[1,6],[6,7],[7,8],
                 [9,12],[0,9],[9,10],[10,11],[0,12],[12,13],[13,14]]
  const points = Array.from({length:15}, (_, i) => {
    const joint = new T.Mesh(sphere, i === 2 ? suit : joints)
    joint.scale.setScalar(i === 2 ? .115 : .057)
    if (i === 2) joint.scale.y = .145
    scene.add(joint)
    return joint.position
  })
  const up = new T.Vector3(0,1,0)
  const segments = bones.map(([a,b],i) => {
    const size = i === 0 ? .16 : i >= 9 ? .078 : .061
    const mesh = new T.Mesh(new T.CylinderGeometry(size,size*.76,1,20),suit)
    scene.add(mesh)
    const axis = new T.Vector3()
    return (width:number) => {
      if (i === 0) mesh.scale.x = mesh.scale.z = width
      axis.subVectors(points[b],points[a])
      mesh.position.lerpVectors(points[a],points[b],.5)
      mesh.scale.y = axis.length()
      mesh.quaternion.setFromUnitVectors(up,axis.normalize())
    }
  })

  return (pose:Frame,width=1) => {
    points.forEach((point,i) => point.fromArray(pose[i]))
    segments.forEach(place => place(width))
  }
}
