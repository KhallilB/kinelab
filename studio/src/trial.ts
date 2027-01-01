import { initJsPsych, type JsPsych } from 'jspsych'
import { stage, type Pair } from './stage'
import '@kb.ui/css/styles.css'
import '../../examples/kinelab.css'
import './trial.css'

const status = document.querySelector<HTMLElement>('[role=status]')!
let view: ReturnType<typeof stage>
let practiced = false
let complete = false

async function post(path: string, body = {}) {
  const response = await fetch(path, {
    method:'POST', headers:{'Content-Type':'application/json'},
    body:JSON.stringify(body), signal:AbortSignal.timeout(15000), redirect:'error',
  })
  if (!response.ok) throw Error()
  return response.json()
}

function button(parent: HTMLElement, text: string, action: () => void, primary = false) {
  const control = document.createElement('button')
  control.className = 'kb-button'
  control.dataset.variant = primary ? 'primary' : 'secondary'
  control.textContent = text
  control.onclick = action
  parent.append(control)
  return control
}

function playback(root: HTMLElement, pair: Pair) {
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

class Reach {
  static info = { name:'reach', version:'1.0.0', parameters:{} }
  constructor(private study: JsPsych) {}

  trial(root: HTMLElement) {
    const advance = () => this.study.finishTrial()
    function recover(message: string) {
      root.replaceChildren()
      status.textContent = message
      button(root,'Check progress',advance,true).focus()
    }
    async function load() {
      const {status:state, next, saved_count:count} = await post('/resume')
      if (state !== 'ready' || !Number.isSafeInteger(count) || count < 0) throw Error()
      if (next === null) {
        status.textContent = count + ' saved. Study complete.'
        complete = true
        advance()
        return
      }
      if (!next.token || typeof next.token !== 'string' || next.token === 'practice') throw Error()
      const practice = !practiced && count === 0
      const token = practice ? 'practice' : next.token
      const pair: Pair = await post('/stimulus',{token})
      if (pair.fps !== 30 || ![pair.left,pair.right].every(side => side.length === 60 &&
        side.every(frame => frame.length === 15 && frame.every(point =>
          point.length === 3 && point.every(Number.isFinite))))) throw Error()
      status.textContent = practice ? 'Practice · Your choice won’t be recorded.' :
        'Pair ' + (count+1) + ' · ' + count + ' saved'
      const stop = playback(root,pair)
      function leave() {
        view.canvas.removeEventListener('webglcontextlost',lost)
        stop()
        root.replaceChildren()
      }
      function lost() {
        leave()
        status.textContent = 'Graphics stopped. No choice was sent. Reload to see both views.'
        button(root,'Reload',() => location.reload(),true).focus()
      }
      view.canvas.addEventListener('webglcontextlost',lost)
      if (view.lost()) return lost()
      const choices = document.createElement('fieldset')
      choices.className = 'kb-fieldset'
      choices.innerHTML = `<legend>Your choice</legend>
        <label><input type="radio" name="side" value="left"> Left</label>
        <label><input type="radio" name="side" value="right"> Right</label>`
      root.append(choices)
      const submit = button(choices,practice ? 'Finish practice' : 'Save choice',async () => {
        const choice = choices.querySelector<HTMLInputElement>(':checked')!.value
        if (view.lost()) return lost()
        leave()
        if (practice) {
          practiced = true
          advance()
          return
        }
        status.textContent = 'Saving…'
        try {
          const receipt = await post('/ratings',{token,choice})
          if (receipt.status !== 'saved' || receipt.choice !== choice || receipt.token !== token ||
              receipt.saved_count !== count+1 || (receipt.next !== null &&
                (!receipt.next?.token || receipt.next.token === token))) throw Error()
          const side = choice === 'right' ? 'Right' : 'Left'
          status.textContent = receipt.saved_count + ' saved. You chose ' + side + '.'
          complete = receipt.next === null
          if (complete) {
            status.textContent += ' Study complete.'
            advance()
          } else button(root,'Next pair',advance,true).focus()
        } catch {
          recover('Couldn’t confirm your choice. Check progress before trying again.')
        }
      },true)
      if (!practice) button(choices,'Skip and take a break',() => {
        leave()
        status.textContent = 'This pair is unanswered. Resume to return to this pair.'
        button(root,'Resume',advance,true).focus()
      })
      submit.disabled = true
      choices.onchange = () => { submit.disabled = false }
    }
    status.textContent = 'Checking progress…'
    load().catch(() => recover('Couldn’t load both views. Check your connection and try again.'))
  }
}

const study = initJsPsych({display_element:'study', on_finish:() => status.focus()})
study.run([{timeline:[{type:Reach}], loop_function:() => !complete}])
