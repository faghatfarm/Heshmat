/* Heshmat — smooth narrator highlight.
   The service reports the real playhead fraction inside the current spoken word.
   This UI reveals that word from its first character to its last, while retaining
   completed words until the paragraph changes. PDF fragments remain independent. */
(()=>{
const button=$('highlightToggle'),content=$('paperContent');
const NAME='heshmat-narrator',POLL_MS=40,SCROLL_GRACE_MS=4000;
let enabled=true,playing=false,running=false,run=0,timer=null,saving=Promise.resolve();
let needsFollow=false;
let narratorPage=null,currentWordKey='',paragraphKey='';
let permanentBoxes=[],activeBoxes=[],completedTextRanges=[],activeTextRanges=[];
let lastScrollByUser=-SCROLL_GRACE_MS,seekSerial=null;
const warned=new Set();

function paintButton(){
  button.classList.toggle('is-on',enabled);
  button.setAttribute('aria-pressed',String(enabled));
  button.title=enabled?'Highlight: on (click to turn off)':'Highlight: off (click to turn on)';
}
function removeBoxes(items){for(const item of items){const box=item.box||item;if(box&&box.parentNode)box.remove()}}
function clear(){
  removeBoxes(permanentBoxes);removeBoxes(activeBoxes);
  permanentBoxes=[];activeBoxes=[];completedTextRanges=[];activeTextRanges=[];
  if(window.CSS&&CSS.highlights)CSS.highlights.delete(NAME);
  currentWordKey='';paragraphKey='';needsFollow=true;
}
function commitCurrentWord(nextTextStart=null){
  // The next word has started, so the current word is now fully read.
  // Include only ordinary inter-word spaces; never bridge a line or paragraph break.
  if(activeTextRanges.length&&Number.isInteger(nextTextStart)){
    const last=activeTextRanges[activeTextRanges.length-1];
    if(nextTextStart>last.end&&nextTextStart-last.end<=8){
      const gap=last.node.textContent.slice(last.end,nextTextStart);
      if(/^[ \t\u00a0]+$/.test(gap))last.end=nextTextStart;
    }
  }
  for(const item of activeBoxes){setBoxProgress(item,1);permanentBoxes.push(item.box)}
  activeBoxes=[];
  for(const item of activeTextRanges){
    const range=makeRange(item.node,item.start,item.end);
    if(range)completedTextRanges.push(range);
  }
  activeTextRanges=[];
}
function warnOnce(key,message){if(!warned.has(key)){warned.add(key);toast(message)}}
function noteSeekSerial(value){
  if(value===undefined||value===null)return;
  const serial=Number(value);
  if(!Number.isFinite(serial))return;
  if(seekSerial===null||serial>seekSerial){seekSerial=serial;clear();}
}
function acceptPosition(r){
  // A seek starts a new highlight run: discard completed words from before the
  // jump, and ignore a poll that was already in flight when the seek happened.
  if(r&&r.seek!==undefined&&r.seek!==null){
    const serial=Number(r.seek);
    if(Number.isFinite(serial)){
      if(seekSerial!==null&&serial<seekSerial)return false;
      noteSeekSerial(serial);
    }
  }
  return true;
}
function clamp(value,min,max){return Math.max(min,Math.min(max,value))}
function charStep(progress,count){
  const n=Math.max(1,Number(count)||1);
  return clamp(Math.floor(clamp(progress,0,1)*n+1e-7)/n,0,1);
}

/* ---------- PDF image pages ---------- */
function orderedParts(rects,rtl){
  const parts=(rects||[]).map(rect=>({rect,weight:Math.max(0,Number(rect[2])-Number(rect[0]))}));
  parts.sort((a,b)=>{
    const ah=Math.max(.0001,a.rect[3]-a.rect[1]),bh=Math.max(.0001,b.rect[3]-b.rect[1]);
    const rowTolerance=Math.min(ah,bh)*.45;
    if(Math.abs(a.rect[1]-b.rect[1])>rowTolerance)return a.rect[1]-b.rect[1];
    return rtl ? b.rect[2]-a.rect[2] : a.rect[0]-b.rect[0];
  });
  return parts;
}
function setBoxProgress(item,fraction){
  const [x0,y0,x1,y1]=item.rect;
  const f=clamp(fraction,0,1),width=Math.max(0,(x1-x0)*f);
  const left=item.rtl?x1-width:x0;
  // A sub-pixel overlap hides seams between neighboring word cells without
  // expanding a highlight into a different line or text block.
  const seam=f>0?0.8:0;
  item.box.style.left=item.rtl?`calc(${left*100}% - ${seam}px)`:`${left*100}%`;
  item.box.style.width=`calc(${width*100}% + ${seam}px)`;
  item.box.style.top=`${y0*100}%`;
  item.box.style.height=`${(y1-y0)*100}%`;
  item.box.style.opacity=f>0?'1':'0';
}
function updatePdf(r,progress){
  const wrap=content.querySelector('.pdf-page-wrap');
  if(!wrap||Number(wrap.dataset.page)!==r.page||!Array.isArray(r.rects)||!r.rects.length)return null;
  const image=wrap.querySelector('img');
  if(!image||!image.complete||!image.naturalWidth)return null;

  const parts=orderedParts(r.rects,!!r.rtl);
  const total=parts.reduce((sum,p)=>sum+p.weight,0);
  if(!total)return null;
  const overall=charStep(progress,r.char_count);
  let remaining=overall*total;

  // Keep each physical fragment in its own overlay. Never draw a union between
  // distant positions, columns, or lines on the page.
  if(activeBoxes.length!==parts.length||activeBoxes.some(item=>item.box.parentNode!==wrap)){
    removeBoxes(activeBoxes);activeBoxes=[];
    for(const part of parts){
      const box=document.createElement('div');
      box.className='narrator-hl glide';
      box.style.borderRadius='0';
      box.setAttribute('aria-hidden','true');
      box.style.transition='left 45ms linear,width 45ms linear,opacity 45ms linear';
      wrap.append(box);
      activeBoxes.push({box,rect:part.rect,rtl:!!r.rtl});
    }
  }
  let firstVisible=null;
  parts.forEach((part,index)=>{
    const local=part.weight?clamp(remaining/part.weight,0,1):0;
    remaining=Math.max(0,remaining-part.weight);
    const item=activeBoxes[index];
    item.rect=part.rect;item.rtl=!!r.rtl;
    setBoxProgress(item,local);
    if(!firstVisible&&local>0)firstVisible=item;
  });
  if(!firstVisible)return null;
  return ()=>{
    const page=wrap.getBoundingClientRect(),box=firstVisible.box.getBoundingClientRect();
    return {top:box.top,bottom:box.bottom,left:box.left,right:box.right,height:box.height};
  };
}

/* ---------- EPUB / TXT / DOCX text pages ---------- */
function makeRange(node,start,end){
  if(!node||end<=start||start<0||end>node.length)return null;
  const range=new Range();range.setStart(node,start);range.setEnd(node,end);return range;
}
function updateText(r,progress){
  const holder=content.querySelector('[data-text-page]');
  const node=holder&&holder.firstChild;
  if(!node||Number(holder.dataset.textPage)!==r.page||!Array.isArray(r.ranges)||!r.ranges.length||!(window.CSS&&CSS.highlights))return null;
  if(activeTextRanges.length&&activeTextRanges[0].node!==node){activeTextRanges=[];completedTextRanges=[]}
  if(!activeTextRanges.length){
    activeTextRanges=r.ranges.filter(([a,b])=>b>a&&b<=node.length).map(([a,b])=>({node,start:a,end:b}));
  }
  if(!activeTextRanges.length)return null;
  const fraction=charStep(progress,activeTextRanges.reduce((n,item)=>n+item.end-item.start,0));
  const total=activeTextRanges.reduce((n,item)=>n+item.end-item.start,0);
  let remaining=Math.ceil(total*fraction),visible=[];
  for(const item of activeTextRanges){
    const length=item.end-item.start;
    const take=clamp(remaining,0,length);
    const range=makeRange(item.node,item.start,item.start+take);
    if(range)visible.push(range);
    remaining=Math.max(0,remaining-length);
  }
  CSS.highlights.set(NAME,new Highlight(...completedTextRanges,...visible));
  const first=visible[0];
  return first?()=>first.getBoundingClientRect():null;
}

/* ---------- following ---------- */
function keepInView(rect){
  if(pagePan||performance.now()-lastScrollByUser<SCROLL_GRACE_MS)return;
  const view=content.getBoundingClientRect(),word=rect();
  if(!view.height||!word.height)return;
  let top=content.scrollTop,left=content.scrollLeft,move=false;
  if(word.top<view.top+view.height*.08||word.bottom>view.bottom-view.height*.15){top+=word.top-view.top-view.height*.3;move=true}
  if(word.left<view.left+8||word.right>view.right-8){left+=word.left-view.left-view.width*.25;move=true}
  if(move)content.scrollTo({top,left,behavior:'smooth'});
}
async function followPage(page){
  if(page===narratorPage)return;
  const previousPage=narratorPage;
  narratorPage=page;
  if(page===currentPage){if(previousPage!==null)clear();return}
  clear();
  await goToPage(page+1);
  if(currentPage!==page){narratorPage=null;return}
  content.scrollTop=0;content.scrollLeft=0;
}

async function show(r,token){
  if(!acceptPosition(r))return;
  if(!activeBook||String(activeBook.id)!==r.book){clear();return}
  // A pause/silence between words does not erase any already-read text.
  if(r.page===undefined||r.page===null)return;
  await followPage(r.page);
  if(token!==run||!acceptPosition(r)||r.page!==currentPage)return;
  if(r.untimed){
    if(String(r.segment)!==paragraphKey)clear();
    warnOnce('untimed','Word timing unavailable for this passage. Highlighting resumes automatically.');
    return;
  }

  const paragraph=String(r.segment??String(r.key||'').split(':',1)[0]);
  if(!paragraph)return;
  if(paragraph!==paragraphKey){clear();paragraphKey=paragraph}
  if(r.pending)return;
  if(r.unavailable){warnOnce(`${r.book}:${r.page}`,`Highlight is not available on page ${r.page+1}: no word positions.`);return}
  if(!r.key)return;

  const newWord=r.key!==currentWordKey;
  if(newWord){
    const nextTextStart=r.kind==='text'&&Array.isArray(r.ranges)&&r.ranges.length?Number(r.ranges[0][0]):null;
    commitCurrentWord(Number.isInteger(nextTextStart)?nextTextStart:null);
    currentWordKey=r.key;needsFollow=true;
  }
  const progress=Number.isFinite(Number(r.progress))?clamp(Number(r.progress),0,1):1;
  const rect=r.kind==='text'?updateText(r,progress):updatePdf(r,progress);
  if(needsFollow&&rect){keepInView(rect);needsFollow=false}
}

async function tick(token){
  let wait=POLL_MS;
  try{
    const r=await callApi('narrator_position');
    if(token!==run)return;
    if(!acceptPosition(r))wait=POLL_MS;
    else if(!r.active){clear();wait=300}
    else{await show(r,token);if(r.paused)wait=120}
  }catch(e){wait=1000}
  if(token===run)timer=setTimeout(()=>tick(token),wait);
}
function start(){if(running||!enabled||!playing)return;running=true;narratorPage=null;seekSerial=null;tick(++run)}
function stop(){running=false;run++;clearTimeout(timer);clear();seekSerial=null}

document.addEventListener('heshmat:narrator',e=>{
  playing=e.detail.state!=='stopped';
  if(playing){
    start();
    const previous=seekSerial;
    noteSeekSerial(e.detail.seek);
    if(previous!==seekSerial&&previous!==null){
      lastScrollByUser=-SCROLL_GRACE_MS;
      narratorPage=null;
    }
  }else stop();
});
button.addEventListener('click',()=>{
  enabled=!enabled;paintButton();
  const value=enabled;
  if(!value)stop();
  saving=saving.then(async()=>{
    try{await callApi('narrator_highlight',value);if(value&&enabled)start()}
    catch(e){toast(e.message)}
  });
});
for(const type of ['wheel','pointerdown','touchstart'])content.addEventListener(type,()=>{lastScrollByUser=performance.now()},{passive:true});
async function load(){
  try{const r=await callApi('narrator_highlight');if(r&&r.ok){enabled=!!r.enabled;paintButton();if(!enabled)stop();else start()}}catch(e){}
}
paintButton();
window.addEventListener('pywebviewready',load);
if(apiReady())load();
})();
