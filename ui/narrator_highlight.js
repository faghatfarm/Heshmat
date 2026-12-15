/* Each timing sheet contains a paragraph prefix and one chunk's word marks.
   The device clock selects the word. Animation only fills the short interval
   between two clock samples and stops at the end of submitted audio. */
(()=>{
'use strict';
const button=$('highlightToggle'), toggle=$('hlSwitch'), panel=$('speechMarks');
const content=$('paperContent'), motion=matchMedia('(prefers-reduced-motion: reduce)');
const choices=[...panel.querySelectorAll('[aria-pressed]')];
const clamp=(x,lo=0,hi=1)=>Math.max(lo,Math.min(x,hi));
let enabled=true, style='soft', format='both', saving=Promise.resolve(), revision=0;
let state='stopped', run=0, timer=0, raf=0, seekSerial=null, narratorPage=null;
let sheet=null, layout=null, clock=null, layer=null, drawn=null, parts=[];
let lastManual=-Infinity, navigating=false, retryPageAt=0, warned=false;

function paintSettings(){
  button.classList.toggle('is-on',enabled);
  button.setAttribute('aria-pressed',String(enabled));
  button.title=enabled?'Turn off highlighting · Customize in Audio':'Turn on highlighting · Customize in Audio';
  toggle.setAttribute('aria-checked',String(enabled));
  toggle.classList.toggle('is-on',enabled);
  panel.classList.toggle('is-off',!enabled);
  panel.dataset.style=style;
  panel.dataset.format=format;
  for(const el of choices){
    const selected=el.dataset.hlStyle===style||el.dataset.hlFormat===format;
    el.setAttribute('aria-pressed',String(selected));
  }
}
function persist(name,...args){
  const version=++revision;
  saving=saving.then(async()=>{
    try{
      const result=await callApi(name,...args);
      if(!result?.ok)throw new Error(result?.error||'Could not save highlight settings.');
    }catch(error){
      toast(error.message);
      if(version===revision)await load();
    }
  });
  return saving;
}
function toggleEnabled(){
  enabled=!enabled;
  paintSettings();
  restart(false);
  persist('narrator_highlight',enabled).then(()=>{if(enabled)restart()});
}
button.addEventListener('click',toggleEnabled);
toggle.addEventListener('click',toggleEnabled);
for(const el of choices)el.addEventListener('click',()=>{
  if(el.getAttribute('aria-pressed')==='true')return;
  style=el.dataset.hlStyle||style;
  format=el.dataset.hlFormat||format;
  paintSettings();
  drawn=null;
  render();
  persist('save_setting','highlight_appearance',{style,format});
});
async function load(){
  const version=revision;
  try{
    const settings=await callApi('get_settings');
    if(version!==revision)return;
    const appearance=settings.highlight_appearance;
    enabled=settings.narrator_highlight!==false;
    style=appearance?.style==='silk'?'silk':'soft';
    format=['box','line','both'].includes(appearance?.format)?appearance.format:'both';
    paintSettings();
    restart();
  }catch(error){toast(error.message)}
}

// Geometry is only measured at a word boundary, on reflow or on a page swap.
const resize=new ResizeObserver(()=>{drawn=null;render()});
function erase(){
  resize.disconnect();
  layer?.remove();
  layer=drawn=null;
  parts=[];
}
function clear(){
  cancelAnimationFrame(raf);
  clock=layout=sheet=null;
  narratorPage=null;
  erase();
}
function noteSeekSerial(value){
  if(value==null)return;
  const serial=Number(value);
  if(!Number.isFinite(serial))return;
  if(seekSerial===null||serial>seekSerial){seekSerial=serial;clear();}
}
function acceptPosition(r){
  const serial=Number(r.seek);
  if(seekSerial!==null&&serial<seekSerial)return false;
  noteSeekSerial(serial);
  return true;
}
function keepInView(item){
  if(!item||pagePan||performance.now()-lastManual<4000)return;
  const view=content.getBoundingClientRect(), word=item.getBoundingClientRect();
  if(!view.height||!word.width)return;
  let top=content.scrollTop,left=content.scrollLeft;
  if(word.top<view.top+view.height*.08||word.bottom>view.bottom-view.height*.15)
    top+=word.top-view.top-view.height*.3;
  if(word.left<view.left+8||word.right>view.right-8)
    left+=word.left-view.left-view.width*.25;
  if(Math.abs(top-content.scrollTop)>1||Math.abs(left-content.scrollLeft)>1)
    content.scrollTo({top,left,behavior:motion.matches?'instant':'smooth'});
}
for(const type of ['wheel','pointerdown','touchstart'])
  content.addEventListener(type,()=>{lastManual=performance.now()},{passive:true});

function geometry(holder, page, entries){
  const pdf=layout.kind==='pdf', node=holder.firstChild;
  const bounds=holder.getBoundingClientRect(), w=bounds.width, h=bounds.height;
  if(!w||!h)return null;
  const range=new Range();
  const result=entries.map(([, ,number,rtl,locations],i)=>{
    const boxes=[];
    function add(x,y,right,bottom,source){
      x=clamp(x); y=clamp(y); right=clamp(right); bottom=clamp(bottom);
      if(right>x&&bottom>y)boxes.push({x,y,right,bottom,rtl,source});
    }
    if(number===page)for(const [j,loc] of locations.entries()){
      if(pdf)add(...loc,layout.sources?.[i]?.[j]);
      else if(node?.nodeType===3&&loc[0]>=0&&loc[1]>loc[0]&&loc[1]<=node.length){
        range.setStart(node,loc[0]);range.setEnd(node,loc[1]);
        for(const r of range.getClientRects())
          add((r.left-bounds.left)/w,(r.top-bounds.top)/h,(r.right-bounds.left)/w,(r.bottom-bounds.top)/h);
      }
    }
    return boxes;
  });
  return {result,w,h};
}
// Only adjacent physical runs may share whitespace. Never make a bounding
// rectangle across a wrap, a column gutter or a large initial/title.
function joins(a,b,w,h){
  if(!a||a.rtl!==b.rtl)return false;
  const [line,order]=a.source||[], [other,index]=b.source||[];
  const same=line!=null&&line===other;
  const adjacent=order!=null&&Math.abs(order-index)===1;
  const heightA=a.bottom-a.y, heightB=b.bottom-b.y;
  const small=Math.min(heightA,heightB), large=Math.max(heightA,heightB);
  const overlap=Math.min(a.bottom,b.bottom)-Math.max(a.y,b.y);
  if(overlap<.58*small||large>(same?2.45:1.75)*small)return false;
  // Measure spacing in the rendered word's units, independent of zoom.
  // OCR often gives a short letter a much smaller box than its neighbours.
  const gap=(a.rtl?a.x-b.right:b.x-a.right)*w;
  const em=large*h;
  if(gap < -Math.min(.24*em, .45*(b.right-b.x)*w))return false;
  if(same&&adjacent)return gap<=Math.min(.038*w,1.65*em);
  // Individual PDF words can be exported as separate lines/blocks.
  // Accept a normal justified space only if the baselines agree. Keep
  // a stricter bound when another source word lies between these boxes.
  const aligned=Math.abs(a.bottom-b.bottom)*h<.28*em;
  if(aligned&&(adjacent||!a.source||!b.source))
    return gap<=Math.min(.018*w,1.08*em);
  return gap<=Math.min(.009*w,.55*em);
}
function rebuild(holder,page,index,active){
  let entries=layout.prefix.concat(layout.cues.slice(0,index+1));
  // Text books can have several paragraphs in a single audio segment.
  if(layout.kind==='text'&&entries.length){
    const text=holder.firstChild?.textContent||'';
    for(let i=entries.length-1;i>0;i--){
      const end=entries[i-1][4].at(-1)?.[1], start=entries[i][4][0]?.[0];
      if(end!=null&&start!=null&&/\n[ \t\r]*\n/.test(text.slice(end,start))){
        entries=entries.slice(i);
        break;
      }
    }
  }
  const measured=geometry(holder,page,entries);
  if(!measured)return false;
  const {result,w,h}=measured, focus=active?result.pop():[];
  const rows=[];
  let row=null;
  for(const boxes of result){
    if(!boxes.length)row=null;
    for(const b of boxes){
      if(focus.some(f=>f.x===b.x&&f.y===b.y&&f.right===b.right&&f.bottom===b.bottom))continue;
      if(row&&row.x<=b.x&&row.right>=b.right&&row.y<=b.y&&row.bottom>=b.bottom)continue;
      if(joins(row,b,w,h)){
        row.x=Math.min(row.x,b.x);row.right=Math.max(row.right,b.right);
        row.y=Math.min(row.y,b.y);row.bottom=Math.max(row.bottom,b.bottom);
        row.source=b.source;
      }else{row={...b};rows.push(row)}
    }
  }
  if(focus.length&&joins(row,focus[0],w,h)){
    const first=focus[0];
    if(first.rtl)row.x=first.right;else row.right=first.x;
    first.joined=row.joined=true;
    first.y=row.y=Math.min(first.y,row.y);
    first.bottom=row.bottom=Math.max(first.bottom,row.bottom);
  }
  if(layer?.parentNode!==holder){
    erase();
    layer=document.createElement('div');
    layer.className='hl-layer';
    layer.setAttribute('aria-hidden','true');
    holder.append(layer);
    resize.observe(holder);
  }
  layer.dataset.style=style;
  const fragment=document.createDocumentFragment();
  function mark(b,kind,line=false){
    const el=document.createElement('i');
    el.className='narrator-hl '+kind+(b.joined?' hl-joined':'')+(b.rtl?' hl-rtl':'');
    el.style.left=b.x*100+'%';
    el.style.width=(b.right-b.x)*100+'%';
    el.style.top=(line?b.bottom:b.y)*100+'%';
    if(!line)el.style.height=(b.bottom-b.y)*100+'%';
    fragment.append(el);
    return el;
  }
  if(format!=='line')for(const b of rows)mark(b,'hl-read');
  parts=focus.map(b=>{
    const box=format!=='line'?mark(b,'hl-focus'):null;
    const track=format!=='box'&&style==='silk'?mark(b,'hl-track',true):null;
    const rule=format!=='box'?mark(b,'hl-rule',true):null;
    return {box,rule,track,rtl:b.rtl,width:b.right-b.x};
  });
  layer.replaceChildren(fragment);
  drawn={index,active,holder,total:parts.reduce((s,p)=>s+p.width,0),followed:-1};
  return true;
}
function animate(progress){
  let remaining=drawn.total*progress, current=0;
  for(const [i,p] of parts.entries()){
    if(remaining>0)current=i;
    const f=clamp(remaining/p.width);
    remaining-=p.width;
    if(i>0){
      const visibility=remaining+p.width>0?'visible':'hidden';
      for(const node of [p.box,p.rule,p.track])if(node)node.style.visibility=visibility;
    }
    if(style==='silk'&&!motion.matches){
      const amount=.09+.91*f;
      if(p.rule)p.rule.style.transform='scaleX('+amount+')';
      if(p.box){
        const clip=(1-amount)*100+'%';
        p.box.style.clipPath=p.rtl?'inset(0 0 0 '+clip+')':'inset(0 '+clip+' 0 0)';
      }
    }
  }
  if(parts.length&&drawn.followed!==current){
    drawn.followed=current;
    keepInView(parts[current].box||parts[current].rule);
  }
}
function cueIndex(cues,sample){
  let lo=0, hi=cues.length;
  while(lo<hi){
    const mid=(lo+hi)>>1;
    if(cues[mid][0]<=sample)lo=mid+1;else hi=mid;
  }
  return lo-1;
}
async function follow(page,token){
  if(navigating||narratorPage===page||performance.now()<retryPageAt)return;
  narratorPage=page;
  if(page===currentPage)return;
  navigating=true;
  erase();
  try{
    const book=activeBook;
    await goToPage(page+1,()=>token===run&&activeBook===book&&narratorPage===page);
    if(token!==run)return;
    if(currentPage===page){content.scrollTop=0;content.scrollLeft=0}
    else {narratorPage=null;retryPageAt=performance.now()+800}
  }finally{
    navigating=false;
    if(token!==run)narratorPage=null;
    render();
  }
}
function render(){
  cancelAnimationFrame(raf);
  if(!clock||!layout||!enabled)return;
  if(String(activeBook?.id)!==clock.book){erase();return}
  const elapsed=Math.max(0,performance.now()-clock.stamp);
  const delta=Math.min(elapsed*clock.rate/1000,clock.limit);
  const sample=clock.sample+delta;
  const index=cueIndex(layout.cues,sample);
  const cue=layout.cues[index];
  const page=cue?.[2]??layout.prefix.at(-1)?.[2]??layout.cues[0]?.[2]??layout.page;
  // Brief articulation gaps should not flicker. Never extend into a later
  // word, Smart Pause, or an untimed passage.
  const next=layout.cues[index+1];
  const end=cue&&next&&next[0]-cue[1]<=clock.rate*.08?next[0]:cue?.[1];
  const active=!!cue&&sample<end&&!clock.silence;
  follow(page,run);
  // Audio controls can change while Reading has no layout. Redraw once
  // the tab is visible instead of measuring zero-width text or PDF boxes.
  if(!$('reading').classList.contains('active'))return;
  const horizon=clock.sample+clock.limit;
  if(delta<clock.limit&&((active&&(end<=horizon||parts.length>1||(style==='silk'&&!motion.matches)))||next?.[0]<=horizon))
    raf=requestAnimationFrame(render);
  if(page!==currentPage||navigating)return;
  const holder=content.querySelector(layout.kind==='pdf'?'.pdf-page-wrap':'[data-text-page]');
  if(!holder||Number(holder.dataset.page??holder.dataset.textPage)!==page)return;
  if(layout.kind==='pdf'&&!holder.firstChild?.naturalWidth)return;
  if(drawn?.holder!==holder||drawn.index!==index||drawn.active!==active){
    if(!rebuild(holder,page,index,active))return;
  }
  if(active)animate(clamp((sample-cue[0])/Math.max(1,cue[1]-cue[0])));
}
function freeze(){
  cancelAnimationFrame(raf);
  if(clock){
    clock.sample+=clamp((performance.now()-clock.stamp)*clock.rate/1000,0,clock.limit);
    clock.limit=0;
  }
}
async function tick(token){
  const start=performance.now();
  let wait=45;
  try{
    const r=await callApi('narrator_frame',sheet);
    if(token!==run)return;
    if(!acceptPosition(r)||r.retry)wait=8;
    else if(!r.active||String(activeBook?.id)!==r.book){clear();wait=160}
    else if(r.waiting||r.pending){clear();wait=r.pending?110:35}
    else if(r.silence){
      if(clock&&layout.segment===r.segment){
        clock.silence=true;clock.limit=0;clock.sample=Infinity;render();
      }else clear();
      wait=60;
    }else{
      if(r.layout&&r.sheet!==sheet){sheet=r.sheet;layout=r.layout;drawn=null}
      if(!layout||r.sheet!==sheet){clear();wait=8}
      else{
        const now=performance.now();
        // Subtract alignment time from the round trip. A stalled bridge
        // cannot advance the UI beyond the last scheduled output sample.
        const transit=clamp((now-start-r.work_ms)/2,0,20);
        // Avoid a small backwards twitch from variable bridge latency.
        // Never carry this correction across a seek, a retime or a pause.
        const limit=Math.min(r.ahead,r.rate*.105);
        let stamp=now-transit;
        if(clock?.sheet===r.sheet&&!clock.silence&&!r.paused&&limit){
          const last=clock.sample+clamp((now-clock.stamp)*clock.rate/1000,0,clock.limit);
          const correction=clamp((last-r.sample)*1000/r.rate,0,20);
          stamp=Math.min(stamp,now-correction);
        }
        clock={...r,stamp,limit};
        render();
        if((!layout.cues.length||layout.unavailable)&&!warned){
          warned=true;
          toast(layout.unavailable?'No matching word positions for this passage.':'Word timing unavailable here. Highlighting resumes with the next timed passage.');
        }
        if(r.paused&&!r.ahead)wait=220;
      }
    }
  }catch(error){
    if(token!==run)return;
    freeze();
    if(!warned){warned=true;toast('Highlighting interrupted. Retrying…');console.warn(error)}
    wait=300;
  }
  if(token===run)timer=setTimeout(()=>tick(token),wait);
}
function restart(start=true){
  ++run;
  clearTimeout(timer);
  clear();
  if(start&&enabled&&state!=='stopped')tick(run);
}
document.addEventListener('heshmat:narrator',e=>{
  const before=state, previous=seekSerial;
  state=e.detail.state;
  if(state==='stopped'){seekSerial=null;warned=false;restart(false);return}
  noteSeekSerial(e.detail.seek);
  if(previous!==seekSerial)lastManual=-Infinity;
  if(enabled&&(before!==state||previous!==seekSerial)){
    clearTimeout(timer);freeze();tick(++run);
  }
});
new MutationObserver(()=>{
  if($('reading').classList.contains('active')&&enabled&&state!=='stopped'){
    drawn=null;
    clearTimeout(timer);
    tick(++run);
  }
}).observe($('reading'),{attributes:true,attributeFilter:['class']});
paintSettings();
if(apiReady())load();else window.addEventListener('pywebviewready',load,{once:true});
})();
