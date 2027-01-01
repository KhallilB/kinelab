const nav = document.querySelector('nav')
const controls = [...nav.querySelectorAll('select')]
const follow = document.querySelector('#follow')
const back = document.querySelector('#back')
const selection = document.querySelector('#selection')
const reversal = 'turn-last-exit'
let current

function selectPin(key, focus = false) {
  const values = key.split('-')
  controls.forEach((control, i) => { control.value = values[i] })
  for (const pin of document.querySelectorAll('.pin')) pin.hidden = pin.id !== key
  current = document.getElementById(key)
  const title = current.querySelector('h2')
  follow.hidden = key === reversal || !back.hidden
  selection.textContent = ''
  if (!focus) selection.textContent = title.textContent
  if (focus) title.focus()
}

nav.hidden = false
function selectFromControls() {
  selectPin(controls.map(control => control.value).join('-'))
}
nav.onchange = selectFromControls
selectFromControls()
selection.textContent = ''

function visit(key) {
  if (current.id !== key && back.hidden) {
    back.dataset.pin = current.id
    back.textContent = 'Return to ' + current.querySelector('h2').textContent
    back.hidden = false
  }
  selectPin(key, true)
}

follow.onclick = () => visit(reversal)
for (const button of document.querySelectorAll('[data-pin]')) {
  button.hidden = false
  button.onclick = () => visit(button.dataset.pin)
}
back.onclick = () => {
  back.hidden = true
  selectPin(back.dataset.pin, true)
}

function reasonError(text) {
  // Python str.isprintable accepts ordinary spaces, but no other separators or controls.
  const invalid = text.match(/(?! )[\p{C}\p{Z}]/u)
  if (!invalid) return ''
  const code = invalid[0].codePointAt(0).toString(16).toUpperCase().padStart(4, '0')
  const position = [...text.slice(0, invalid.index)].length + 1
  return `Replace character ${position} (U+${code}) with a regular space or printable text.`
}

for (const editor of document.querySelectorAll('.editor')) {
  const form = editor.querySelector('form')
  const summary = editor.querySelector('summary')
  const status = editor.querySelector('[role=status]')
  const note = form.elements.note
  const pending = () => note.value.trim() || form.elements.choice.value

  form.oninput = () => {
    summary.textContent = pending() ? 'Unfinished note' : 'Add a note'
    status.textContent = reasonError(note.value)
    note.setCustomValidity(status.textContent)
  }
  form.querySelector('[type=button]').onclick = () => {
    if (pending() && !confirm('Discard this unfinished note? Saved reasons stay in history.')) return
    form.reset()
    form.oninput()
    editor.open = false
    summary.focus()
    selection.textContent = 'Note canceled. History is unchanged.'
  }
  form.onsubmit = event => {
    event.preventDefault()
    const draft = {...JSON.parse(form.dataset.base), ...Object.fromEntries(new FormData(form))}
    const file = new Blob([JSON.stringify(draft)], {type:'application/json'})
    const link = document.createElement('a')
    link.href = URL.createObjectURL(file)
    link.download = form.closest('.pin').id + '.json'
    link.click()
    setTimeout(() => URL.revokeObjectURL(link.href), 30000)
    status.textContent = 'Download requested. Check your file and import it to save this choice.'
    document.querySelector('#instructions').open = true
  }
  editor.hidden = false
}
