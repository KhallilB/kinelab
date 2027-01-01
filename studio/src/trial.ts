import { initJsPsych, type JsPsych } from 'jspsych'
import type { Pair } from './stage'
import { button, playback, post, status, view } from './playback'

let practiced = false
let complete = false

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
      button(choices,practice ? 'Take a break' : 'Skip and take a break',() => {
        leave()
        const result = practice ? 'No practice choice was saved.' : 'This pair is unanswered.'
        status.textContent = result + ' Resume here or close the tab to leave. Saved choices remain. Contact the study organizer to withdraw.'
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
