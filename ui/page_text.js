/* Heshmat — Check This Page's Text window (adapted from Heshbil's page preview).
   The page text, its storage and the page picture all come from Python; this file
   only shows them and sends the user's choices. */
(()=>{
const $=id=>document.getElementById(id);
const api=(name,...args)=>window.pywebview.api[name](...args);
const area=$('ptText'),viewport=$('ptViewport'),sheet=$('ptSheet'),image=$('ptImage');
const MAX_RENDER=4200,MAX_FIT_SCALE=2.5,POLL_MS=700;

let cur=null;                     // the page shown, as returned by page_text_load
let editing=false,busy=false,loadSeq=0,sentDirty=false,started=false;
let requestSeq=null,attentionSeen=null,pendingRequest=null,warnedDigest='',switchWarned=false;
let narrating=false;              // Narrator is playing or paused (from the reader's state)
let hintTimer=null;
// page picture and magnifier
let enlarged=false,magnifier=false,zoomed=false,level=200,fitWidth=0,lastAvail=0;
let pageSize=null,rendered={key:'',width:0},wanted={key:'',width:0},renderSeq=0,pan=null;

function toast(message){const t=$('toast');t.textContent=message;t.hidden=false;clearTimeout(toast.timer);toast.timer=setTimeout(()=>t.hidden=true,3000)}

/* ---------- banner (questions and warnings stay inside the window) ---------- */
function banner(text,yes,onYes,no,onNo){
  $('ptBannerText').textContent=text;
  const a=$('ptBannerYes'),b=$('ptBannerNo');
  a.textContent=yes;a.onclick=()=>{hideBanner();if(onYes)onYes()};
  b.hidden=!no;b.textContent=no||'';b.onclick=()=>{hideBanner();if(onNo)onNo()};
  $('ptBanner').hidden=false;
}
function hideBanner(){$('ptBanner').hidden=true}

/* ---------- editing ---------- */
const isDirty=()=>editing&&!!cur&&area.value!==cur.text;
function syncDirty(){
  const dirty=isDirty();
  if(dirty!==sentDirty){sentDirty=dirty;api('page_text_dirty',dirty).catch(()=>{})}
}
function setDirection(){
  const rtl=(area.value.match(/[\u0590-\u08FF\uFB1D-\uFDFF\uFE70-\uFEFF]/g)||[]).length;
  const ltr=(area.value.match(/[A-Za-z\u00C0-\u024F]/g)||[]).length;
  area.dir=rtl>ltr?'rtl':'ltr';
}
function setEditing(on){
  editing=!!on;area.readOnly=!editing;
  $('ptEdit').setAttribute('aria-pressed',String(editing));
  $('ptSave').hidden=$('ptCancel').hidden=!editing;
  paintButtons();syncDirty();
}
function paintButtons(){
  const ready=!!cur&&!busy;
  $('ptFind').disabled=!ready;
  $('ptPrev').disabled=!ready||cur.page<=0;
  $('ptNext').disabled=!ready||cur.page>=cur.page_count-1;
  $('ptEdit').disabled=$('ptSave').disabled=$('ptCopy').disabled=!ready;
  $('ptOriginal').disabled=!ready||editing||!cur.edited;
  $('ptOriginal').title=cur&&cur.edited?'Remove your changes to this page':'This page shows its original text';
  $('ptMagnifier').disabled=$('ptEnlarge').disabled=!cur;
}
function discardDraft(){closeFind(false);setEditing(false);if(cur)area.value=cur.text;setDirection()}
function cancelEdit(){discardDraft();hideBanner();afterDraft()}
/* Run an action that would leave this page, asking first if typing would be lost. */
function guard(action){
  if(!isDirty()){action();return}
  banner('You have unsaved changes on this page.','Discard changes',()=>{discardDraft();action()},'Keep editing',()=>area.focus());
}
/* After Save or Cancel: follow whatever the reader asked for in the meantime. */
function afterDraft(){
  const next=pendingRequest;pendingRequest=null;switchWarned=false;
  if(next)return load(next.book_id,next.page);
  if(cur)return load(cur.book_id,cur.page);
}
function askAboutDraft(text){banner(text,'Save',()=>save(false),'Discard changes',cancelEdit)}

/* ---------- loading a page ---------- */
function showEmpty(message){
  closeFind(false);
  loadSeq++;renderSeq++;cur=null;pageSize=null;rendered=wanted={key:'',width:0};
  setEditing(false);area.value='';area.placeholder=message;
  image.removeAttribute('src');
  $('ptPageLabel').textContent='Page — / —';$('ptSource').textContent='—';
  $('ptCount').textContent='';$('ptBookTitle').textContent='';
}
async function load(bookId,page){
  const seq=++loadSeq;busy=true;pendingRequest=null;switchWarned=false;hideBanner();paintButtons();
  try{
    const r=await api('page_text_load',bookId||'',page===undefined?null:page);
    if(seq!==loadSeq)return;
    if(!r.ok){
      if(r.reason==='book_changed'){busy=false;return load('',null)}
      showEmpty(r.error||'Could not load this page.');return;
    }
    const samePage=!!cur&&cur.book_id===r.book_id&&cur.page===r.page;
    closeFind(false);
    cur=r;warnedDigest='';
    const scroll=area.scrollTop;
    area.value=r.text;area.placeholder='No readable text on this page. Use OCR This Page in Reading, or press the Edit button and type it.';
    setDirection();area.scrollTop=samePage?scroll:0;
    setEditing(false);
    $('ptBookTitle').textContent=r.title||'';
    $('ptPageLabel').textContent=`Page ${r.page+1} / ${r.page_count}`;
    $('ptSource').textContent=r.source;
    $('ptCount').textContent=r.text?`${r.text.length.toLocaleString()} characters`:'';
    if(!samePage){zoomed=false;pageSize=null;viewport.scrollTop=viewport.scrollLeft=0;paintHint()}
    showPicture();
  }catch(e){
    toast(e.message||'Could not load this page.');
  }finally{
    if(seq===loadSeq){busy=false;paintButtons()}
  }
}

/* ---------- page picture ---------- */
const availableWidth=()=>Math.max(200,viewport.clientWidth-24);
function paintViewport(){
  viewport.classList.toggle('magnify',magnifier&&!zoomed);
  viewport.classList.toggle('zoomed',zoomed);
}
function layoutPicture(){
  if(!cur||!pageSize)return;
  lastAvail=availableWidth();
  fitWidth=Math.floor(Math.min(lastAvail,pageSize.w*MAX_FIT_SCALE));
  const width=Math.round(zoomed?fitWidth*level/100:fitWidth);
  image.style.width=width+'px';
  image.style.height=Math.round(width*pageSize.h/pageSize.w)+'px';
  paintViewport();
}
/* Draw the page, sharp enough for the largest zoom while the magnifier is on. */
async function showPicture(){
  if(!cur)return;
  layoutPicture();
  const key=cur.book_id+'/'+cur.page,dpr=window.devicePixelRatio||1;
  const fit=pageSize?Math.min(availableWidth(),pageSize.w*MAX_FIT_SCALE):availableWidth();
  const need=Math.round(Math.min(MAX_RENDER,fit*dpr*(magnifier?3:1)));
  if(wanted.key===key&&wanted.width>=need*.95)return;
  wanted={key,width:need};
  if(rendered.key!==key){image.removeAttribute('src');image.style.width=image.style.height=''}
  const seq=++renderSeq;
  try{
    const r=await api('page_text_render',cur.book_id,cur.page,need);
    if(seq!==renderSeq)return;
    if(!r.ok)throw new Error(r.error);
    pageSize={w:r.page_width,h:r.page_height};
    image.alt=`Page ${cur.page+1}`;image.src=r.image;rendered={key,width:need};
    layoutPicture();
  }catch(e){if(seq===renderSeq){wanted={key:'',width:0};toast(e.message||'Could not show this page.')}}
}

/* ---------- magnifier ---------- */
/* Where (0..1 across the page) a point of the viewport currently is. */
function pageFraction(x,y){
  return {x:(viewport.scrollLeft+x-sheet.offsetLeft)/(sheet.offsetWidth||1),
          y:(viewport.scrollTop+y-sheet.offsetTop)/(sheet.offsetHeight||1)};
}
function scrollToFraction(f,x,y){
  viewport.scrollLeft=sheet.offsetLeft+f.x*sheet.offsetWidth-x;
  viewport.scrollTop=sheet.offsetTop+f.y*sheet.offsetHeight-y;
}
/* Change the zoom and keep one spot of the page (by default the middle of the view) in the middle. */
function zoomTo(on,spot){
  if(!pageSize)return;
  const cx=viewport.clientWidth/2,cy=viewport.clientHeight/2;
  const f=spot||pageFraction(cx,cy);
  zoomed=on;layoutPicture();
  scrollToFraction({x:Math.min(1,Math.max(0,f.x)),y:Math.min(1,Math.max(0,f.y))},cx,cy);
  paintHint();
}
function paintHint(){
  const hint=$('ptHint');clearTimeout(hintTimer);
  hint.hidden=!magnifier;
  hint.textContent=zoomed?'Drag or scroll to move around · Esc turns the magnifier off':'Click the page to zoom in there · Esc turns the magnifier off';
  if(magnifier&&zoomed)hintTimer=setTimeout(()=>hint.hidden=true,3500);
}
function setMagnifier(on){
  magnifier=!!on;
  $('ptMagnifier').setAttribute('aria-pressed',String(magnifier));
  $('ptZoomLevels').hidden=!magnifier;
  if(!magnifier&&zoomed)zoomTo(false);
  paintViewport();paintHint();
  if(magnifier)showPicture();
}
function setLevel(value){
  level=value;
  document.querySelectorAll('[data-zoom]').forEach(b=>{const on=Number(b.dataset.zoom)===level;b.classList.toggle('sel',on);b.setAttribute('aria-pressed',String(on))});
  if(magnifier)zoomTo(true);
}
const onScrollbar=e=>{const box=viewport.getBoundingClientRect();return e.clientX-box.left>viewport.clientWidth||e.clientY-box.top>viewport.clientHeight};
viewport.addEventListener('pointerdown',e=>{
  if(e.button!==0||!cur||onScrollbar(e))return;
  pan={x:e.clientX,y:e.clientY,left:viewport.scrollLeft,top:viewport.scrollTop,moved:false,onPage:e.target===image};
  viewport.setPointerCapture?.(e.pointerId);
});
viewport.addEventListener('pointermove',e=>{
  if(!pan)return;
  const dx=e.clientX-pan.x,dy=e.clientY-pan.y;
  if(!pan.moved&&Math.abs(dx)+Math.abs(dy)<=3)return;
  pan.moved=true;viewport.classList.add('panning');
  viewport.scrollLeft=pan.left-dx;viewport.scrollTop=pan.top-dy;
});
function endPan(){pan=null;viewport.classList.remove('panning')}
viewport.addEventListener('pointerup',e=>{
  if(pan&&!pan.moved&&pan.onPage&&magnifier&&!zoomed){
    const box=viewport.getBoundingClientRect();
    zoomTo(true,pageFraction(e.clientX-box.left,e.clientY-box.top));
  }
  endPan();
});
viewport.addEventListener('pointercancel',endPan);
viewport.addEventListener('lostpointercapture',endPan);
viewport.addEventListener('wheel',e=>{
  if(e.shiftKey&&e.deltaY){viewport.scrollLeft+=e.deltaY;e.preventDefault()}
},{passive:false});
/* While editing, using the picture or its zoom buttons leaves the text cursor where it is. */
viewport.addEventListener('mousedown',e=>{if(editing&&!onScrollbar(e))e.preventDefault()});
document.querySelector('.pt-tools').addEventListener('mousedown',e=>{if(editing)e.preventDefault()});

new ResizeObserver(()=>{
  clearTimeout(showPicture.timer);
  showPicture.timer=setTimeout(()=>{
    if(!cur||!pageSize)return;
    if(Math.abs(availableWidth()-lastAvail)>2){const f=pageFraction(viewport.clientWidth/2,viewport.clientHeight/2);showPicture();if(zoomed)scrollToFraction(f,viewport.clientWidth/2,viewport.clientHeight/2)}
  },150);
}).observe(viewport);

/* ---------- actions ---------- */
/* Saving or restoring stops a running narration, but only after the user says so. */
function askStop(question,yes,onYes,no){
  banner(`Narrator is playing. ${question} Your reading position is kept.`,yes,onYes,no,()=>{if(editing)area.focus()});
}
async function save(stopNarration){
  if(!editing||busy||!cur)return;
  if(!isDirty()){cancelEdit();return}
  const askToStop=()=>askStop('Stop it and save this page?','Stop and save',()=>save(true),'Keep editing');
  if(narrating&&stopNarration!==true){askToStop();return}
  busy=true;paintButtons();
  let r;
  try{r=await api('page_text_save',cur.book_id,cur.page,area.value,stopNarration===true)}
  catch(e){r={ok:false,error:e.message}}
  busy=false;paintButtons();
  if(!r.ok){
    if(r.reason==='narrating'){askToStop();return}
    banner(r.error||'Could not save the text.','OK',()=>area.focus());return;
  }
  if(stopNarration===true)narrating=false;
  const page=cur.page+1;
  setEditing(false);hideBanner();
  await afterDraft();
  toast(`Saved. Narrator reads this text for page ${page}.`);
}
async function doRestore(target,stopNarration){
  try{
    const r=await api('page_text_restore',target.book_id,target.page,stopNarration);
    if(!r.ok){
      if(r.reason==='narrating'){askStop('Stop it and restore this page?','Stop and restore',()=>doRestore(target,true),'Keep my text');return}
      toast(r.error||'Could not restore the text.');return;
    }
    if(stopNarration)narrating=false;
    await load(target.book_id,target.page);
    toast('Original text restored.');
  }catch(e){toast(e.message)}
}
function restoreOriginal(){
  if(!cur||!cur.edited)return;
  const target=cur,stop=narrating;
  banner(`Restore the original text of page ${target.page+1}? Your changes to this page are removed.`+
         (stop?' Narration stops, and your reading position is kept.':''),
         stop?'Stop and restore':'Restore original',()=>doRestore(target,stop),'Keep my text');
}
async function copyAll(){
  const text=area.value;
  if(!text){toast('There is no text to copy on this page.');return}
  try{await navigator.clipboard.writeText(text)}
  catch(e){
    const helper=document.createElement('textarea');
    helper.value=text;helper.style.cssText='position:fixed;opacity:0';
    document.body.append(helper);helper.select();
    const copied=document.execCommand('copy');helper.remove();
    if(!copied){toast('Could not copy the text.');return}
  }
  toast(`Copied the text of page ${cur.page+1}.`);
}
async function closeWindow(){
  try{await api('page_text_dirty',false);sentDirty=false;await api('close_window')}catch(e){toast(e.message)}
}
const step=delta=>{if(cur&&!busy){const c=cur;guard(()=>load(c.book_id,c.page+delta))}};

$('ptPrev').addEventListener('click',()=>step(-1));
$('ptNext').addEventListener('click',()=>step(1));
$('ptEdit').addEventListener('click',()=>{
  if(!cur||busy)return;
  if(editing){guard(cancelEdit);return}
  setEditing(true);
  if(enlarged)setEnlarged(false);
  area.focus();area.setSelectionRange(0,0);area.scrollTop=0;
});
$('ptSave').addEventListener('click',()=>save(false));
$('ptCancel').addEventListener('click',cancelEdit);
$('ptOriginal').addEventListener('click',restoreOriginal);
$('ptCopy').addEventListener('click',copyAll);
$('ptClose').addEventListener('click',()=>guard(closeWindow));
area.addEventListener('input',()=>{setDirection();syncDirty()});
function setEnlarged(on){
  if(on)closeFind(false);
  enlarged=!!on;
  $('ptMain').classList.toggle('page-only',enlarged);
  $('ptEnlarge').setAttribute('aria-pressed',String(enlarged));
  $('ptEnlarge').textContent=enlarged?'Show text':'Enlarge page';
  requestAnimationFrame(()=>{showPicture();if(zoomed)zoomTo(true)});
}
$('ptEnlarge').addEventListener('click',()=>setEnlarged(!enlarged));
$('ptMagnifier').addEventListener('click',()=>setMagnifier(!magnifier));
document.querySelectorAll('[data-zoom]').forEach(b=>b.addEventListener('click',()=>setLevel(Number(b.dataset.zoom))));
/* Search the displayed draft. Native selection and undo belong to the textarea. */
const search=$('ptSearch'),query=$('ptQuery'),mirror=$('ptMatches');
let hits=[],active=-1,originalFocus=null;
function syncMirror(){
  if(mirror.hidden)return;
  mirror.scrollTop=area.scrollTop;
  mirror.scrollLeft=area.scrollLeft;
}
function fitMirror(){
  if(mirror.hidden)return;
  const css=getComputedStyle(area);
  mirror.dir=area.dir;
  // clientLeft includes the vertical scrollbar in an RTL editor.
  Object.assign(mirror.style,{
    left:area.clientLeft+'px',top:area.clientTop+'px',
    width:area.clientWidth+'px',height:area.clientHeight+'px',
    padding:css.padding,font:css.font,lineHeight:css.lineHeight,
    letterSpacing:css.letterSpacing,tabSize:css.tabSize,textAlign:css.textAlign
  });
  syncMirror();
}
function selectHit(index,reveal=true){
  if(active>=0)hits[active].classList.remove('current');
  active=hits.length?(index+hits.length)%hits.length:-1;
  $('ptHits').textContent=query.value?(active+1)+' / '+hits.length:'';
  $('ptUp').disabled=$('ptDown').disabled=active<0;
  if(active<0)return;
  const mark=hits[active];
  mark.classList.add('current');
  if(!reveal)return;
  const box=mark.getBoundingClientRect(),pane=mirror.getBoundingClientRect();
  if(box.top<pane.top||box.bottom>pane.bottom){
    area.scrollTop+=box.top-pane.top-area.clientHeight*.35;
    syncMirror();
  }
}
function refreshFind(reveal=true){
  if(search.hidden)return;
  const value=area.value,term=query.value;
  hits=[];active=-1;
  const content=document.createDocumentFragment();
  if(term){
    // Both substitutions preserve UTF-16 offsets. Never inject page HTML.
    const folded=s=>s.replace(/ي/g,'ی').replace(/ك/g,'ک');
    const literal=folded(term).replace(/[.*+?^{}$()|[\]\\]/g,'\\$&');
    let start=0;
    for(const match of folded(value).matchAll(new RegExp(literal,'giu'))){
      content.append(value.slice(start,match.index));
      const mark=document.createElement('mark');
      start=match.index+match[0].length;
      mark.textContent=value.slice(match.index,start);
      content.append(mark);
      hits.push(mark);
    }
    content.append(value.slice(start),'\u200b');
  }
  mirror.replaceChildren(content);
  mirror.hidden=!hits.length;
  fitMirror();
  selectHit(0,reveal);
}
function openFind(){
  if(!cur||busy)return;
  if(enlarged)setEnlarged(false);
  if(search.hidden){
    originalFocus=editing?area:document.activeElement;
    const selection=area.value.slice(area.selectionStart,area.selectionEnd);
    if(selection&&!selection.includes('\n'))query.value=selection;
    search.hidden=false;
    $('ptFind').setAttribute('aria-expanded','true');
    refreshFind();
  }
  query.focus();query.select();
}
function detachQueryUndo(){
  // Chromium keeps a document-wide undo stack. Detaching only the search
  // field discards its typing transactions, leaving editor undo/redo intact.
  query.remove();search.prepend(query);
}
function closeFind(restore=true){
  if(!restore)query.value='';
  if(search.hidden)return;
  search.hidden=mirror.hidden=true;
  detachQueryUndo();
  $('ptFind').setAttribute('aria-expanded','false');
  mirror.replaceChildren();hits=[];active=-1;
  if(restore)(editing?area:originalFocus)?.focus({preventScroll:true});
  originalFocus=null;
}
$('ptFind').onclick=()=>search.hidden?openFind():closeFind();
$('ptDismiss').onclick=()=>closeFind();
$('ptUp').onclick=()=>selectHit(active-1);
$('ptDown').onclick=()=>selectHit(active+1);
query.addEventListener('input',()=>refreshFind());
area.addEventListener('scroll',syncMirror);
area.addEventListener('focus',()=>{if(!search.hidden)detachQueryUndo()});
area.addEventListener('input',()=>refreshFind(false));
new ResizeObserver(fitMirror).observe(area);
document.addEventListener('keydown',e=>{
  if(e.isComposing)return;
  if((e.ctrlKey||e.metaKey)&&!e.altKey&&e.code==='KeyF'){
    e.preventDefault();openFind();return;
  }
  if(!search.hidden){
    if(e.key==='Escape'){e.preventDefault();closeFind();return}
    if((e.target===query&&e.key==='Enter')||e.key==='F3'){
      e.preventDefault();selectHit(active+(e.shiftKey?-1:1));return;
    }
  }

  if((e.ctrlKey||e.metaKey)&&e.code==='KeyS'){e.preventDefault();save(false);return}
  if(e.key!=='Escape')return;
  if(!$('ptBanner').hidden){hideBanner();if(editing)area.focus()}
  else if(magnifier)setMagnifier(false);
});

/* ---------- frameless window controls (as in the main window) ---------- */
function setMaximizedUI(maximized){
  const btn=$('maximizeWindow');
  btn.textContent=maximized?'❐':'□';btn.title=maximized?'Restore':'Maximize';
  btn.setAttribute('aria-label',btn.title);btn.setAttribute('aria-pressed',String(!!maximized));
  document.documentElement.dataset.maximized=maximized?'1':'0';
  document.documentElement.classList.toggle('rz-off',!!maximized);
}
async function syncWindowState(){try{const s=await api('window_state');if(s&&s.ok)setMaximizedUI(s.maximized)}catch(e){}}
async function toggleMaximize(){try{const r=await api('toggle_maximize');if(r&&typeof r.maximized==='boolean')setMaximizedUI(r.maximized)}catch(e){toast(e.message)}}
$('minimizeWindow').addEventListener('click',()=>api('minimize_window'));
$('maximizeWindow').addEventListener('click',toggleMaximize);
$('closeWindow').addEventListener('click',()=>guard(closeWindow));
window.addEventListener('resize',()=>{clearTimeout(syncWindowState.timer);syncWindowState.timer=setTimeout(syncWindowState,60)});
let lastPress={t:0,x:0,y:0};
$('titleBar').addEventListener('mousedown',e=>{
  if(e.button!==0||e.target.closest('.window-controls'))return;
  e.preventDefault();
  const now=performance.now(),dbl=now-lastPress.t<450&&Math.abs(e.screenX-lastPress.x)<6&&Math.abs(e.screenY-lastPress.y)<6;
  lastPress={t:dbl?0:now,x:e.screenX,y:e.screenY};
  if(dbl){toggleMaximize();return}
  api('start_window_drag').catch(()=>{});
});

/* ---------- follow the reader: theme, page requests, book switches, OCR results ---------- */
function applyTheme(theme,onPage){
  document.body.classList.toggle('darkmode',theme==='dark');
  document.body.classList.toggle('sepiaMode',theme==='sepia');
  sheet.classList.remove('pdf-theme-light','pdf-theme-sepia','pdf-theme-dark');
  if(onPage)sheet.classList.add('pdf-theme-'+theme);
  document.body.classList.remove('pt-loading');
}
function follow(r){
  if(requestSeq===null||r.request.seq!==requestSeq){        // the button in Reading was pressed
    const first=requestSeq===null;requestSeq=r.request.seq;
    if(!first&&isDirty()){
      pendingRequest=r.request;
      askAboutDraft(`Save or discard your changes to open page ${r.request.page+1}.`);
    }else load(r.request.book_id,r.request.page);
  }else if(!r.reader_is_pdf){
    if(cur&&!isDirty())showEmpty('Open a PDF book in Heshmat to check its text.');
  }else if(!cur){
    load('',null);
  }else if(r.reader_book!==cur.book_id){
    if(!isDirty())load('',null);
    else if(!switchWarned){
      switchWarned=true;pendingRequest={book_id:'',page:null};
      askAboutDraft(`Heshmat switched to another book. Your unsaved changes belong to page ${cur.page+1} of “${cur.title}”.`);
    }
  }else if(r.digest&&r.digest!==cur.digest){
    if(!editing)load(cur.book_id,cur.page);
    else if(warnedDigest!==r.digest){
      warnedDigest=r.digest;
      banner("This page's text changed while you were editing (for example, OCR finished). Saving replaces it with your version.",'OK',()=>area.focus());
    }
  }
}
async function poll(){
  try{
    const r=await api('page_text_state',cur?cur.book_id:'',cur?cur.page:0);
    if(r&&r.ok){
      applyTheme(r.theme,r.page_theme);
      narrating=!!r.narrating;
      if(!busy)follow(r);
      if(attentionSeen===null)attentionSeen=r.attention;
      else if(r.attention!==attentionSeen){
        attentionSeen=r.attention;
        if(isDirty())askAboutDraft('You have unsaved changes. Save or discard them before closing.');
      }
    }
  }catch(e){}
  finally{setTimeout(poll,POLL_MS)}
}
function start(){
  if(started||!window.pywebview?.api?.page_text_state)return;
  started=true;paintButtons();syncWindowState();poll();
}
window.addEventListener('pywebviewready',start);
start();
})();
