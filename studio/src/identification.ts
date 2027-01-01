import { button, playback, post, status, view } from './playback'
import './identification.css'

const root = document.getElementById('study')!
const roster = ['Ash','Birch','Cedar','Elm','Maple','Oak']

function resume(message:string) {
  root.replaceChildren()
  status.textContent = message
  button(root,'Resume',()=>load(),true).focus()
}

async function load(reference?:string){
  root.replaceChildren()
  status.textContent = 'Checking progress…'
  try {
    const {token,count,labels,pair} = await post('/identify',reference?{reference}:{})
    if (!Number.isSafeInteger(count) || count<0 || count>12) throw Error()
    if (token===null && count===12) {
      status.textContent='12 saved. Study complete. You can close this tab.'
      status.focus()
      return
    }
    const practice=token==='practice'
    if (!(practice ? count===0 : /^[0-9a-f]{32}$/.test(token)) ||
      !Array.isArray(labels) || labels.length!==6 || !roster.every(label=>labels.includes(label))) throw Error()
    status.textContent = practice ?
      'Practice · Watch '+(reference??labels[0])+' reach on the left and dip on the right. Your choice won’t be saved.' :
      'Movement '+(count+1)+' of 12 · '+count+' saved. Compare the reach and dip.'
    const stop=playback(root,pair)
    view.canvas.setAttribute('aria-label','One figure reaching on the left and dipping on the right.')
    function leave(){
      view.canvas.removeEventListener('webglcontextlost',lost)
      stop()
      root.replaceChildren()
    }
    function lost(){
      leave()
      status.textContent='Graphics stopped. No answer sent.'
      button(root,'Reload',()=>location.reload(),true).focus()
    }
    view.canvas.addEventListener('webglcontextlost',lost)
    if (view.lost()) return lost()
    if(practice) button(root.querySelector<HTMLElement>('.controls')!,'Next subject',()=>{
      leave()
      load(labels[(labels.indexOf(reference??labels[0])+1)%6])
    })
    const field = document.createElement('fieldset')
    field.className='kb-fieldset'
    field.innerHTML='<legend>Choose a subject or select Not sure to abstain</legend>'
    for(const name of [...labels,'Not sure']){
      const label=document.createElement('label')
      const radio=document.createElement('input')
      radio.type='radio'
      radio.name='subject'
      radio.value=name
      label.append(radio,name)
      field.append(label)
    }
    root.append(field)
    const submit=button(field,practice?'Finish practice':'Save choice',async ()=>{
      if(view.lost())return lost()
      const name=field.querySelector<HTMLInputElement>(':checked')!.value
      const choice=name==='Not sure'?null:name
      leave()
      status.textContent='Checking progress…'
      try {
        const saved=await post('/identify',{token,choice})
        if(saved.token!==token || saved.choice!==choice)throw Error()
        if(practice)return load()
        status.textContent=(count+1)+' saved. '+(choice?'You chose '+choice+'.':'You abstained.')
        if(count===11){
          status.textContent+=' Study complete.'
          status.focus()
        } else button(root,'Next movement',()=>load(),true).focus()
      } catch {
        resume('Couldn’t confirm your answer. Resume to check what was saved.')
      }
    },true)
    submit.disabled=true
    field.onchange=()=>{submit.disabled=false}
    button(field,'Take a break',()=>{
      leave()
      resume('No answer sent. Resume here or close this tab to exit.')
    })
  } catch {
    resume('Couldn’t load this movement. Check the study host and graphics support.')
  }
}

load()
