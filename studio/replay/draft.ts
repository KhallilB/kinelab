import type {Pose} from './scene'

type Preview = {
  saved:string, text:string, frame:Pose|null,
  selection:{seconds:string,sample:number|null}
}
const get=(id:string)=>document.getElementById(id)!
const input=(id:string)=>get(id) as HTMLInputElement

export function editing(rows:Preview[],previous:HTMLButtonElement,next:HTMLButtonElement,between:HTMLButtonElement,
  resume:()=>void, paint:(pose:Pose)=>void) {
  const previews=rows.map(row=>({...row,settings:JSON.parse(row.saved).settings}))
  const lean=input('lean'), width=input('width'), open=input('open')
  const status=get('draft-status')
  let seconds='', editing=false, revision=0
  function current(){
    return previews.find(row=>row.selection.seconds===seconds&&
      row.settings.lean===Number(lean.checked)&&row.settings.width===Number(width.checked))!
  }
  function show(){
    const row=current()
    const sample=row.selection.sample
    get('moment').textContent=(sample?'Paused · Sample '+sample:'Between samples · No measurement')+' · '+seconds+' s'
    get('difference').textContent=row.text
    previous.disabled=sample===7
    next.disabled=sample===9
    get('player').hidden=!row.frame||!document.querySelector('canvas')
    if(row.frame) paint(row.frame)
  }
  function update(time=seconds){
    revision++
    seconds=time
    status.textContent=''
    show()
  }
  function step(direction:number){
    const samples=previews.filter(row=>row.selection.sample!==null&&
      row.settings.lean===Number(lean.checked)&&row.settings.width===Number(width.checked))
    const here=current().selection.sample
    const destination=here===null ? (direction<0?0:1) :
      samples.findIndex(row=>row.selection.sample===here)+direction
    update(samples[destination].selection.seconds)
  }
  lean.onchange=width.onchange=()=>update()
  get('reset').onclick=()=>{
    lean.checked=width.checked=false
    update()
  }
  const save=get('download')
  save.onclick=()=>{
    revision++
    const url=URL.createObjectURL(new Blob([current().saved],{type:'application/json'}))
    const link=document.createElement('a')
    link.download='courier.json'
    link.href=url
    link.click()
    setTimeout(()=>URL.revokeObjectURL(url),60000)
    status.textContent='Download requested. Check your downloads for courier.json.'
  }
  open.onchange=async()=>{
    const file=open.files?.[0]
    open.value=''
    if(!file) return
    const at=++revision
    const text=file.size<=8192?await file.text().catch(()=>''):''
    if(at!==revision) return
    const row=previews.find(row=>row.saved===text)
    if(!row){
      status.textContent='Could not open this file. Your draft is unchanged. Use a draft saved at this stop with the current citation.'
      return
    }
    lean.checked=Boolean(row.settings.lean)
    width.checked=Boolean(row.settings.width)
    update(row.selection.seconds)
    status.textContent='Opened the draft at '+seconds+' s.'
  }
  function toggle(active:boolean){
    revision++
    editing=active
    between.hidden=!active
    for(const id of ['try','camera','actors','recording','facts']) get(id).hidden=active
    for(const id of ['edit','draft']) get(id).hidden=!active
    const labels=document.querySelectorAll('.frames b')
    labels[0].textContent=active?'Original':'Baseline'
    labels[1].textContent=active?'Draft':'Candidate'
  }
  get('back').onclick=()=>{
    toggle(false)
    resume()
    get('try').focus()
  }
  return {
    enter:(time:string)=>{
      toggle(true)
      document.querySelector('h1')!.textContent='How does the courier change?'
      get('legend').textContent='Synthetic poses · Blue courier, teal partner. Both views use the recorded ball position.'
      update(seconds||time)
      lean.focus()
    },
    active:()=>editing,step,update,
    show
  }
}
