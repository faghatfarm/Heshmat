/* Heshmat — Narrator highlight. Marks only the word the voice is saying right now.
   Python reports that word from the sound card's real play position; nothing here
   is timed or estimated. Off means off: no polling, no marks, no page following. */
(()=>{
const button=$('highlightToggle'),content=$('paperContent');
const NAME='heshmat-narrator',POLL_MS=80,SCROLL_GRACE_MS=4000;
let enabled=true,playing=false,running=false,run=0,timer=null,saving=Promise.resolve();
let narratorPage=null,shownKey='',boxes=[],lastScrollByUser=-SCROLL_GRACE_MS;
const warned=new Set();

function paintButton(){
  button.classList.toggle('is-on',enabled);
  button.setAttribute('aria-pressed',String(enabled));
  button.title=enabled?'Highlight: on (click to turn off)':'Highlight: off (click to turn on)';
}
function clear(){
  boxes.forEach(box=>box.remove());boxes=[];
  if(window.CSS&&CSS.highlights)CSS.highlights.delete(NAME);
  shownKey='';
}
function warnOnce(key,message){if(!warned.has(key)){warned.add(key);toast(message)}}

/* ---------- drawing ---------- */
function drawBoxes(r){
  const wrap=content.querySelector('.pdf-page-wrap');
  if(!wrap||Number(wrap.dataset.page)!==r.page||!r.rects.length){clear();return null}
  while(boxes.length>r.rects.length)boxes.pop().remove();
  r.rects.forEach((rect,i)=>{
    const [x0,y0,x1,y1]=rect;
    let box=boxes[i];
    if(!box){box=document.createElement('div');box.className='narrator-hl';box.setAttribute('aria-hidden','true');boxes[i]=box}
    // Glide along one printed line; jump (no flying box) to a new line or page.
    box.classList.toggle('glide',box.parentNode===wrap&&Math.abs(Number(box.dataset.y)-y0)<(y1-y0)*0.6);
    box.dataset.y=y0;
    box.style.left=`calc(${x0*100}% - 2px)`;box.style.width=`calc(${(x1-x0)*100}% + 4px)`;
    box.style.top=`${y0*100}%`;box.style.height=`${(y1-y0)*100}%`;
    if(box.parentNode!==wrap)wrap.append(box);
  });
  const image=wrap.querySelector('img');
  if(!image||!image.complete||!image.naturalWidth)return null;      // not laid out yet: retry next poll
  const [x0,y0,x1,y1]=r.rects[0];
  // Where the word is going to be (a gliding box is still on its way there).
  return ()=>{const page=wrap.getBoundingClientRect();return {top:page.top+y0*page.height,bottom:page.top+y1*page.height,
    left:page.left+x0*page.width,right:page.left+x1*page.width,height:(y1-y0)*page.height}};
}
function drawText(r){
  const holder=content.querySelector('[data-text-page]');
  const node=holder&&holder.firstChild;
  if(!node||Number(holder.dataset.textPage)!==r.page||!r.ranges.length||!(window.CSS&&CSS.highlights)){clear();return null}
  const ranges=r.ranges.filter(([a,b])=>b<=node.length).map(([a,b])=>{const range=new Range();range.setStart(node,a);range.setEnd(node,b);return range});
  if(!ranges.length){clear();return null}
  CSS.highlights.set(NAME,new Highlight(...ranges));
  return ()=>ranges[0].getBoundingClientRect();
}

/* ---------- following ---------- */
function keepInView(rect){
  if(pagePan||performance.now()-lastScrollByUser<SCROLL_GRACE_MS)return;
  const view=content.getBoundingClientRect(),word=rect();
  if(!view.height||!word.height)return;
  let top=content.scrollTop,left=content.scrollLeft,move=false;
  if(word.top<view.top+view.height*0.08||word.bottom>view.bottom-view.height*0.15){top+=word.top-view.top-view.height*0.3;move=true}
  if(word.left<view.left+8||word.right>view.right-8){left+=word.left-view.left-view.width*0.25;move=true}
  if(move)content.scrollTo({top,left,behavior:'smooth'});
}
async function followPage(page){
  // Turn the page only when the voice moves to another one, so browsing ahead is possible meanwhile.
  if(page===narratorPage)return;
  narratorPage=page;
  if(page===currentPage)return;
  clear();
  await goToPage(page+1);
  content.scrollTop=0;content.scrollLeft=0;
}

async function show(r,token){
  if(!activeBook||String(activeBook.id)!==r.book){clear();return}
  if(r.page===undefined||r.page===null){clear();return}     // silence or not started: nothing marked
  await followPage(r.page);
  if(token!==run)return;
  if(r.untimed){clear();warnOnce('untimed','This voice did not report word timing, so there is nothing to highlight.');return}
  if(r.pending){clear();return}
  if(r.unavailable){clear();warnOnce(`${r.book}:${r.page}`,`Highlight is not available on page ${r.page+1}: no word positions.`);return}
  const rect=r.kind==='text'?drawText(r):drawBoxes(r);
  if(!rect||r.key===shownKey)return;                          // scroll once per new word
  shownKey=r.key;
  keepInView(rect);
}

async function tick(token){
  let wait=POLL_MS;
  try{
    const r=await callApi('narrator_position');
    if(token!==run)return;
    if(!r.active){clear();wait=300}
    else{await show(r,token);if(r.paused)wait=250}
  }catch(e){wait=1000}
  if(token===run)timer=setTimeout(()=>tick(token),wait);
}
function start(){if(running||!enabled||!playing)return;running=true;narratorPage=null;tick(++run)}
function stop(){running=false;run++;clearTimeout(timer);clear()}

document.addEventListener('heshmat:narrator',e=>{
  playing=e.detail.state!=='stopped';
  if(playing)start();else stop();
});

button.addEventListener('click',()=>{
  enabled=!enabled;paintButton();
  const value=enabled;
  if(!value)stop();
  // Saved in order; turning on starts only after Python knows, then syncs at once.
  saving=saving.then(async()=>{
    try{await callApi('narrator_highlight',value);if(value&&enabled)start()}
    catch(e){toast(e.message)}
  });
});

// Never fight the reader: after scrolling or dragging the page, wait before following again.
for(const type of ['wheel','pointerdown','touchstart'])content.addEventListener(type,()=>{lastScrollByUser=performance.now()},{passive:true});

async function load(){
  try{const r=await callApi('narrator_highlight');if(r&&r.ok){enabled=!!r.enabled;paintButton();if(!enabled)stop();else start()}}catch(e){}
}
paintButton();
window.addEventListener('pywebviewready',load);
if(apiReady())load();
})();
