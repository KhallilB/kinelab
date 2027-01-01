import { stage, type Pair } from './stage'
import '@kb.ui/css/styles.css'
import '../../examples/kinelab.css'
import './trial.css'

export const status = document.querySelector<HTMLElement>('[role=status]')!
export let view: ReturnType<typeof stage>

export async function post(path: string, body = {}) {
  const response = await fetch(path, {
    method:'POST', headers:{'Content-Type':'application/json'},
    body:JSON.stringify(body), signal:AbortSignal.timeout(15000), redirect:'error',
  })
  if (!response.ok) throw Error()
  return response.json()
}

export function button(parent: HTMLElement, text: string, action: () => void, primary = false) {
  const control = document.createElement('button')
  control.className = 'kb-button'
  control.dataset.variant = primary ? 'primary' : 'secondary'
  control.textContent = text
  control.onclick = action
  parent.append(control)
  return control
}

export function playback(root: HTMLElement, pair: Pair) {
  if (pair.fps !== 30 || ![pair.left,pair.right].every(side => side.length === 60 &&
    side.every(frame => frame.length === 15 && frame.every(point =>
      point.length === 3 && point.every(Number.isFinite))))) throw Error()
  view ??= stage()
  root.innerHTML = `
    <div class="frames"><span></span><span></span></div>
    <div class="stage"></div>
    <input aria-label="Frame" type="range" min="0" max="59" value="0">
    <div class="controls"></div>`
  root.querySelector('.stage')!.append(view.canvas)
  const slider = root.querySelector('input')!
  const labels = root.querySelectorAll('span')
  const controls = root.querySelector<HTMLElement>('.controls')!
  let frame = 0, angle = 0, animation = 0
  function draw() {
    view.draw(pair,frame,angle)
    slider.value = String(frame)
    labels[0].textContent = 'Left · Frame ' + frame
    labels[1].textContent = 'Right · Frame ' + frame
  }
  function pause() {
    cancelAnimationFrame(animation)
    animation = 0
    play.textContent = 'Play'
  }
  function seek(value: number) {
    pause()
    frame = Math.max(0,Math.min(59,value))
    draw()
  }
  const play = button(controls,'Play',() => {
    if (animation) return pause()
    if (frame === 59) seek(0)
    play.textContent = 'Pause'
    const start = performance.now() - frame*1000/pair.fps
    function tick(now: number) {
      frame = Math.min(59,Math.max(frame, Math.floor((now-start)*pair.fps/1000)))
      draw()
      if (frame === 59) pause()
      else animation = requestAnimationFrame(tick)
    }
    animation = requestAnimationFrame(tick)
  },true)
  slider.oninput = () => seek(slider.valueAsNumber)
  button(controls,'Previous frame',() => seek(frame-1))
  button(controls,'Next frame',() => seek(frame+1))
  button(controls,'Reach at 1 s',() => seek(30))
  button(controls,'Turn left',() => { angle -= Math.PI/6; draw() })
  button(controls,'Turn right',() => { angle += Math.PI/6; draw() })
  button(controls,'Reset view',() => { angle = 0; draw() })
  const resize = new ResizeObserver(draw)
  resize.observe(view.canvas)
  draw()
  play.focus()
  return () => { pause(); resize.disconnect() }
}
