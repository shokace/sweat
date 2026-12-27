"""The local HTTP view of the same field bindings as the AppKit and Tk panels."""

import json

PAGE = b"""<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Sweat panel</title><link rel="stylesheet" href="/panel.css">
<main><header>SWEAT &middot; LOCAL PANEL</header><h1>Loading</h1>
<section></section><footer role="status"></footer></main>
<script src="/panel.js" defer></script></html>"""

CSS = b"""
:root{color-scheme:dark;--blue:#85d4ff;font:16px/1.5 system-ui;color:#eee;background:#131619}
main{width:min(36rem,89%);margin:10vh auto}header,footer{font:13px/1.6 monospace;color:var(--blue)}
h1{font-size:clamp(24px,5vw,36px);line-height:1.1;margin:.6em 0 1.4em}
label{display:flex;align-items:center;justify-content:space-between;gap:1em;border-top:1px solid #393d42;padding:16px 0}
input,progress{max-width:45%;accent-color:var(--blue)}output,button,input{font:inherit}
output{color:var(--blue);font-variant-numeric:tabular-nums}button,input[type=number]{border:1px solid #555f65;border-radius:.5em;padding:.6em .9em}
button{color:#10202c;background:var(--blue);cursor:pointer}button:active{transform:translateY(1px)}footer{margin-top:24px}
"""
JS = b"""
const section=document.querySelector('section'), footer=document.querySelector('footer');
let revision=null, serial=-1, layout=null, waiting=false, queue=[], controls=[];
function display(data){
  const shape=JSON.stringify([data.title,data.controls]);
  revision=data.revision;
  serial=data.serial;
  if(layout!==shape){
    layout=shape;
    controls=[];
    section.replaceChildren();
    document.querySelector('h1').textContent=document.title=data.title;
    data.controls.forEach(({kind,caption,min,max},i)=>{
      const label=document.createElement('label');
      const el=document.createElement(({button:'button',value:'output',progress:'progress'})[kind]||'input');
      if(kind==='button'){
        el.textContent=caption;
        el.onclick=()=>post(i,1);
      }else{
        label.append(document.createTextNode(caption));
        if(el.tagName==='INPUT'){
          el.type=({slider:'range',number:'number',toggle:'checkbox'})[kind];
          el.min=min;el.max=max;el.step=1;
          el.addEventListener(kind==='slider'?'input':'change',()=>{
            if(kind==='toggle')post(i,Number(el.checked));
            else if(el.value && el.checkValidity())post(i,el.valueAsNumber);
          });
        }
        if(kind==='progress')el.max=max;
      }
      controls.push(el);label.append(el);section.append(label);
    });
  }
  data.values.forEach((v,i)=>{
    const el=controls[i];
    if(queue.some(e=>e.row===i))return;
    if(el.type==='number' && el===document.activeElement && !el.checkValidity())return;
    if(el.type==='checkbox')el.checked=Boolean(v);
    else if(el.tagName!=='BUTTON')el.value=v;
  });
  const summary='Revision '+revision.slice(0,12)+' / '+data.swaps+' live update'+(data.swaps===1?'':'s');
  if(footer.textContent!==summary)footer.textContent=summary;
}
async function request(event){
  const response=await fetch('/state',event?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(event)}:{});
  if(!response.ok)throw Error('Panel request failed. Check the local terminal.');
  const result=await response.json();
  if(!event && revision===result.revision && serial===result.serial)return;
  display(result);
}
async function flush(){
  if(waiting)return;
  waiting=true;
  try{
    if(!queue.length)await request();
    while(queue.length)await request(queue.shift());
  }catch(e){serial=-1;footer.textContent=e.message}
  finally{waiting=false}
}
function post(row,value){
  if(controls[row].type==='range' && queue.length && queue[queue.length-1].row===row)queue.pop();
  queue.push({row,value});flush();
}
document.addEventListener('visibilitychange',()=>{if(!document.hidden)flush()});
flush();setInterval(()=>{if(!document.hidden)flush()},1000);
"""
ASSETS = {
    "/": ("text/html; charset=utf-8", PAGE),
    "/panel.css": ("text/css", CSS),
    "/panel.js": ("application/javascript", JS),
}


def state(live):
    idx = live.current.index
    return json.dumps(
        dict(
            title=idx.title,
            revision=live.current.revision,
            serial=live.count,
            swaps=live.swaps,
            values=live.values(),
            controls=[
                dict(kind=v.op, min=v.args[2], max=v.args[3], caption=v.args[5])
                for v in idx.controls
            ],
        ),
        separators=(",", ":"),
    ).encode()
