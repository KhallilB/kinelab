"""Build a local, self-contained replay from verified MP4 bytes."""

import base64
import hashlib
from html import escape
from string import Template

from .films.review import Film, RolloutPrediction


def verify_movie(film: Film, movie: bytes) -> None:
    pred = film.prediction
    if isinstance(pred, RolloutPrediction):
        raise TypeError("studio_required")
    expected = pred.movie_sha256 if pred else film.source_sha256
    if not movie or hashlib.sha256(movie).hexdigest() != expected:
        raise ValueError("movie_changed")


def film_page(
    film: Film, movie: bytes, *, other: Film | None = None, connected: bool = False
) -> str:
    film = Film.model_validate(film)
    verify_movie(film, movie)
    pred = film.prediction
    link = ""
    if other:
        other = Film.model_validate(other)
        link = f'<a href="{other.viewer}">Watch {escape(other.play_id)} →</a>'
    caption = "Original footage only. No prediction is available for this play."
    if pred:
        start = float(pred.first_frame / film.fps)
        caption = f"Original left · Model right. The prediction starts at {start:.2f} s."
    marks = []
    for sample in sorted(film.events.samples, key=lambda s: s.displayed_sample):
        for event in sample.actions:
            label = escape(event.action.kind.replace("-", " "))
            marks.append(
                f'<button data-frame="{sample.displayed_sample}">{float(sample.seconds):.2f}s · {label}</button>'
            )
    return _PAGE.substitute(
        title=escape(film.title),
        play=film.play_id,
        link=link,
        movie=base64.b64encode(movie).decode("ascii"),
        caption=caption,
        description=escape(film.description),
        finding=escape(film.finding),
        marks="".join(marks),
        fps=float(film.fps),
        frames=film.frames,
        controls=_CONNECTED if connected else _COPY,
        bridge=_SYNC
        if connected
        else _CLIPBOARD.substitute(play=film.play_id, ref=film.review_ref),
        connect=" connect-src 'self';" if connected else "",
        action="Pause for chat" if connected else "Pause and mark",
        notice="Ask chat to save your observation at the current pause."
        if connected
        else "This is a saved local review. Ask chat to recheck the reference before relying on it.",
    )


_PAGE = Template(r"""<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none';$connect media-src data:; style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>$title · Kinelab</title>
<style>
*{box-sizing:border-box}html{background:#101919;color:#f3f4ed;font:16px/1.5 system-ui}
body{max-width:1440px;padding:clamp(14px,3vw,44px);margin:auto}
header,.row{display:flex;gap:10px;align-items:center;flex-wrap:wrap}
header{justify-content:space-between;color:#a6c6be;font-size:14px}
a{color:#9fead4}h1{font-size:clamp(24px,4vw,40px);letter-spacing:-.035em;margin:18px 0 4px}
p{color:#c0d1cd;margin:6px 0 14px;max-width:84ch}
video{display:block;width:100%;max-height:61vh;background:#060c0c;border-radius:10px;margin:12px 0}
button,textarea{font:inherit;border:1px solid #49645f;border-radius:9px;padding:10px 14px;color:inherit;background:#1d3030}
button,summary{cursor:pointer}button:hover{background:#2c4542}button:first-child#replay{background:#a1ebca;color:#0a3020;font-weight:650}
:focus-visible{outline:3px solid #ffe994;outline-offset:3px}
label,summary{display:block;font-weight:600;margin:18px 0 9px}
summary{display:list-item;color:#adedd9}textarea{width:100%;display:block;resize:vertical;margin:8px 0}
details{border-top:1px solid #344646;margin-top:20px}small,output{color:#b6cec9}
#draft{font-size:14px}#evidence button{font-size:14px}
</style>
<header><b>KINELAB &nbsp; / &nbsp; $play</b>$link</header>
<h1>$title</h1><p>$caption</p>
<video controls muted playsinline autoplay preload="auto" aria-label="$caption" src="data:video/mp4;base64,$movie"></video>
<div class="row"><button id="replay">Replay at 1×</button><button id="mark">$action</button>
<output id="position">Whole play</output></div>
$controls<details><summary>Show evidence and replay moments</summary>
<p>$description</p><p>$finding</p><div class="row" id="evidence">$marks</div>
<p><small>$notice</small></p></details>
<script>
const el=id=>document.getElementById(id), v=document.querySelector('video'), fps=$fps, count=$frames;
let selected=null;
function mark(frame){
 v.pause(); selected=frame; v.currentTime=(frame+.25)/fps;
 el('position').textContent='Marked '+(frame/fps).toFixed(2)+' s · frame '+frame;
}
function jump(){
 const raw=new URLSearchParams(location.hash.slice(1)).get('frame');
 if(raw===null)return;
 v.autoplay=false;v.pause();
 if(!/^\d+$$/.test(raw)||Number(raw)>=count){el('position').textContent='Moment unavailable. Replay the whole play.';return}
 mark(Number(raw));
}
if(location.hash)v.autoplay=false;
if(v.readyState)jump();else v.addEventListener('loadedmetadata',jump,{once:true});
window.addEventListener('hashchange',jump);
el('replay').onclick=()=>{
 selected=null;el('position').textContent='Whole play';v.playbackRate=1;v.currentTime=0;v.play();
};
el('mark').onclick=()=>mark(Math.min(count-1,Math.floor(v.currentTime*fps)));
for(const b of document.querySelectorAll('[data-frame]'))b.onclick=()=>mark(Number(b.dataset.frame));
$bridge</script></html>""")

_COPY = """<label for="note">What did you notice about the movement?</label>
<textarea id="note" rows="2" placeholder="Describe it in your own words."></textarea>
<div class="row"><button id="copy">Copy for chat</button><small id="status" role="status">Paste in chat to share. Nothing sends automatically.</small></div>
<textarea hidden id="draft" aria-label="Review text to copy" readonly rows="3" style="display:none"></textarea>
"""
_CLIPBOARD = Template(r"""el('copy').onclick=async()=>{
 const where=selected===null?'whole play':'frame '+selected;
 const text='${play} · '+where+' · review_ref ${ref}\n'+el('note').value;
 const draft=el('draft');draft.value=text;
 try{await navigator.clipboard.writeText(text);el('status').textContent='Copied. Paste in chat when ready.'}
 catch{draft.hidden=false;draft.style.display='block';draft.select();el('status').textContent='Copy the selected text and paste it in chat.'}
};
""")
_CONNECTED = """<p id="sync" role="status">Connecting to Kinelab…</p>
<small>Pause here, then describe the movement in chat. Ask to save your words with this moment.</small>
"""
_SYNC = r"""
const viewer=crypto.randomUUID().replaceAll('-',''), sync=el('sync');
let sequence=0, last, pending=Promise.resolve(), stopped=false;
function report(frame,force=false){
 if(stopped||(!force&&last===frame))return;
 last=frame;
 const seq=++sequence;
 const body=JSON.stringify({viewer,sequence:seq,frame});
 sync.textContent='Connecting to Kinelab…';
 pending=pending.then(async()=>{
   if(stopped)return;
   try{
     const response=await fetch(location.pathname,{method:'POST',headers:{'Content-Type':'application/json'},body,keepalive:true,signal:AbortSignal.timeout(7000)});
     if(!response.ok)throw Error();
     if(seq===sequence)sync.textContent=frame===null?'Connected · Pause to discuss this play.':'Paused at '+(frame/fps).toFixed(2)+' s · Ready for chat';
   }catch{
     stopped=true;
     sync.textContent='Connection lost or another play opened. Reload to reconnect.';
   }
 });
}
function reflect(force=false){
 if(v.seeking)return;
 const frame=v.paused&&!v.ended&&v.readyState>=2?Math.min(count-1,Math.floor(v.currentTime*fps)):null;
 if(frame!==null)el('position').textContent='Frame '+frame;
 else el('position').textContent='Whole play';
 report(frame,force);
}
report(null);
for(const name of ['play','pause','seeked','ended','loadeddata'])v.addEventListener(name,()=>reflect());
v.addEventListener('seeking',()=>{if(last!==null)report(null)});
window.addEventListener('pagehide',()=>report(null));
window.addEventListener('pageshow',event=>{if(event.persisted)location.reload()});
setInterval(()=>{if(last!==null)reflect(true)},20000);
"""


def sample_page(film, poses, joint, unit):
    """Show one verified coordinate pair without interpolating a skeleton."""
    points = [pose.positions[joint] for pose in poses]
    low, high = sorted(p[2] for p in points)
    marks = []
    rows = []
    for i, (label, (x, y, z)) in enumerate(zip(("Baseline", "Candidate"), points, strict=True)):
        cx = 130 + 260 * i
        cy = 120 if high == low else 64 if z == high else 176
        color = ("#abd5ff", "#8df3c2")[i]
        marks.append(
            f'<circle cx="{cx}" cy="{cy}" r="10" fill="{color}"/>'
            f'<text x="{cx}" y="{cy - 22}">{z:.5g}</text>'
            f'<text x="{cx}" y="227">{label}</text>'
        )
        rows.append(
            f'<tr><th scope="row">{label}</th><td>{x}</td><td>{y}</td><td>{z}</td></tr>'
        )
    return f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Joint comparison · Kinelab</title>
<style>
body{{margin:5vh auto;padding:0 5vw;max-width:48rem;background:#101919;color:#edf8f4;font:1rem/1.5 system-ui}}
svg,table{{width:100%;background:#182928}}text{{text-anchor:middle;fill:#edf8f4;font-size:18px}}
th,td{{padding:.6em;text-align:left;overflow-wrap:anywhere}}caption{{text-align:left;padding:1em 0}}
@media(max-width:520px){{th,td{{font-size:.875rem;padding:.5em .25em;white-space:nowrap}}td:last-child{{white-space:normal}}}}
p{{color:#bbd7d1}}h1{{overflow-wrap:anywhere}}
</style><main id="frame={poses[0].tick}">
<p>KINELAB · {escape(film.play_id)} · Frame {poses[0].tick}</p>
<h1>{escape(joint)} · Z position ({escape(unit)})</h1>
<svg aria-hidden="true" viewBox="0 0 520 250">
<path stroke="#527570" d="M30 64H490M30 176H490"/>{"".join(marks)}</svg>
<table><caption>Joint coordinates in {escape(unit)}</caption>
<thead><tr><th scope="col">Run</th><th scope="col">X</th><th scope="col">Y</th><th scope="col">Z</th></tr></thead>
<tbody>{"".join(rows)}</tbody></table>
<p>This saved view covers one sample. Reopen it in Kinelab to check current access and evidence.</p></main></html>"""
