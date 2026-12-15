/* Heshmat — Text & OCR page, page text source and background OCR status.
   All recognition runs in Python (Tesseract / PaddleOCR in isolated worker processes);
   this file only shows state and sends the user's choices. */
(()=>{
let st=null,job=null,info=null,bookKey=null,pollTimer=null,pageTimer=null,confirmKind=null,confirmPage=null,textRevision=0;
const CONFIRM_BOXES=['ocrConfirm','readOcrConfirm'];   // Text & OCR tab, Reading tab
const ENGINES=['tesseract','paddle'];
const RUN_BUTTONS=['ocrRunHeader','ocrRunCurrent','ocrRunMissing','ocrRunAll'];
const cap=s=>s.charAt(0).toUpperCase()+s.slice(1);
const isPdf=()=>!!(activeBook&&st&&st.book&&st.book.is_pdf);
const narratorBusy=()=>{const s=$('narratorState');return !!s&&s.textContent!=='Ready'};

/* ---------- state ---------- */
async function refresh(force){
  if(!apiReady())return;
  try{
    const r=await callApi('ocr_state',!!force);
    if(!r||!r.ok)throw new Error((r&&r.error)||'Could not read the OCR state.');
    st=r;renderLanguage();renderEngines();renderOverview();renderJob(r.job);renderBackground(r.background);renderPageInfo();
  }catch(e){toast(e.message)}
}
async function refreshPage(){
  if(!apiReady()||!activeBook||!st||!st.book||!st.book.is_pdf){info=null;renderPageInfo();return}
  try{info=await callApi('ocr_page_info',currentPage)}catch(e){info=null}
  renderPageInfo();
}
function schedulePage(){clearTimeout(pageTimer);pageTimer=setTimeout(refreshPage,120)}

/* ---------- rendering ---------- */
function renderLanguage(){
  const sel=$('ocrLanguage');
  if(!sel.options.length)for(const l of st.languages){const o=document.createElement('option');o.value=l.id;o.textContent=l.label;sel.append(o)}
  sel.value=st.settings.language;
}
function renderEngines(){
  for(const id of ENGINES){
    const card=$('engine'+cap(id)),e=st.engines[id]||{ready:false,message:''};
    const active=st.settings.engine===id;
    card.classList.toggle('active',active);card.setAttribute('aria-checked',String(active));
    const tag=$('engine'+cap(id)+'Tag');
    tag.textContent=e.ready?(active?'Ready · selected':'Ready'):'Not ready';
    tag.className='tag '+(e.ready?'ok':'warn');
    $('engine'+cap(id)+'Note').textContent=e.ready
      ?(id==='paddle'?'More accurate on difficult scans and two-column pages. Models download on first use.':'Fast and fully offline, with Persian and English models.')
      :e.message;
  }
  const on=!!st.settings.auto_ocr,sw=$('ocrAutoSwitch');
  sw.classList.toggle('is-on',on);sw.setAttribute('aria-checked',String(on));
  sw.title=on?'Background OCR on':'Background OCR off';
}
function renderOverview(){
  const b=st.book||{};
  const tag=$('ocrHeaderTag');
  tag.textContent=!activeBook?'No book open':b.is_pdf?`${b.ocr_pages||0} of ${b.page_count||0} pages OCR`:'OCR is for PDF books';
  const list=$('ocrPageList');list.innerHTML='';
  const rows=b.pages||[];
  $('ocrListHead').hidden=!rows.length;
  if(rows.length)$('ocrListHead').textContent=`Pages with OCR text (${rows.length})`;
  rows.slice(0,200).forEach(r=>{
    const row=document.createElement('button');row.type='button';row.className='ocr-pagerow';
    const n=document.createElement('span');n.textContent='Page '+r.page;
    const t=document.createElement('span');t.className='tag '+((r.kind==='ocr'&&!r.partial)||r.kind==='edited'?'ok':'warn');
    t.textContent=r.label+(r.partial?' · partial':'');
    row.append(n,t);row.addEventListener('click',()=>{goToPage(r.page)});list.append(row);
  });
  if(rows.length>200){const more=document.createElement('div');more.className='muted';more.textContent=`…and ${rows.length-200} more`;list.append(more)}
  const can=isPdf()&&!(job&&job.active);
  RUN_BUTTONS.forEach(id=>{$(id).disabled=!can});
}
function renderPageInfo(){
  const pdf=isPdf();
  $('ocrModeNative').disabled=$('ocrModeOcr').disabled=!pdf;
  if(!activeBook||!pdf||!info||!info.ok){
    $('ocrPreview').hidden=true;$('ocrPreviewTag').textContent='Preview';
    $('ocrPageLine').textContent=activeBook&&st&&!pdf?'This book is not a PDF, so it has no OCR.':'Open a PDF in Reading to see where its text comes from.';
    $('ocrPreviewHead').textContent=activeBook&&!pdf?'OCR and text sources apply to PDF books.':'Open a PDF to preview the text of the page shown in Reading.';
    $('sideTextSource').textContent=activeBook&&!pdf?'Book text':'Open a PDF to see it';
    return;
  }
  const label=info.source.label,page=info.page+1;
  // Pages without any OCR record keep Heshmat's own wording ("Native", "Scanned / OCR needed").
  const header=info.header_source||label;
  $('ocrBookStatus').textContent=header;
  const headerTag=$('sourceTag');if(headerTag)headerTag.textContent='● '+header;
  $('sideTextSource').textContent=`Page ${page}: ${label}`;
  $('ocrPreviewTag').textContent='Page '+page;
  $('ocrModeNative').classList.toggle('active',info.source.kind!=='ocr'&&info.source.kind!=='edited');
  $('ocrModeOcr').classList.toggle('active',info.source.kind==='ocr');
  $('ocrPageLine').textContent=info.chars?`Page ${page} is read from ${label}.`:`Page ${page} has no readable text yet. Use OCR for this page, or Run OCR for the whole book.`;
  $('ocrPreviewHead').textContent=info.chars?`${info.chars.toLocaleString()} characters · ${info.lines} lines${info.truncated?' · first part shown':''}`:'No readable text on this page.';
  const pre=$('ocrPreview');pre.hidden=!info.chars;pre.textContent=info.text||'';
}
function renderJob(j){
  job=j||null;
  const active=!!(j&&j.active);
  $('ocrProgress').hidden=!active;$('ocrCancel').hidden=!active;
  $('ocrCancel').disabled=!!(j&&j.state==='cancelling');
  const can=isPdf()&&!active;RUN_BUTTONS.forEach(id=>{$(id).disabled=!can});
  const tool=$('ocrRunCurrent');tool.classList.toggle('is-busy',active);
  tool.title=active?'OCR is running… (Cancel is on the OCR tab)':'OCR This Page';tool.setAttribute('aria-busy',String(active));
  const bar=$('ocrBar'),wrap=bar.parentElement;
  if(active){
    const determinate=j.total>0&&j.state==='running';
    wrap.classList.toggle('indeterminate',!determinate);
    bar.style.width=determinate?Math.round(Math.min(100,j.completed/j.total*100))+'%':'';
    $('ocrProgressText').textContent=`${j.engine_label} · ${j.message||''}`;
  }
  const box=$('ocrSummary');
  if(!active&&j&&(j.summary||j.message)){
    box.hidden=false;box.textContent=j.state==='error'?j.message:(j.summary||j.message);
    box.classList.toggle('warn',j.state==='error');
  }else if(active){box.hidden=true}
}
function renderBackground(bg){
  const side=$('sideBgOcr');
  if(job&&job.active){side.textContent='Manual OCR is running';return}
  if(bg&&(bg.active||bg.message)&&!bg.error){side.textContent=bg.message||'Working…'}
  else if(bg&&bg.error){side.textContent=bg.error.length>90?bg.error.slice(0,88)+'…':bg.error}
  else side.textContent='Idle · prepares the next page while Narrator reads';
}

/* ---------- polling ---------- */
let lastBgMessage='';
async function tick(){
  clearTimeout(pollTimer);
  let fast=false;
  if(apiReady()&&activeBook){
    try{
      const r=await callApi('ocr_status');
      if(r&&r.ok){
        const was=!!(job&&job.active);
        const changed=r.text_revision!==textRevision;   // Python starts at 0 too
        textRevision=r.text_revision;
        renderJob(r.job);renderBackground(r.background);
        fast=!!(r.job&&r.job.active)||!!(r.background&&r.background.active);
        if(was&&!(r.job&&r.job.active)){
          await refresh(false);await refreshPage();
          if(r.job&&r.job.state==='done')toast('OCR finished. Results are saved for this book.');
          else if(r.job&&r.job.state==='error')toast(r.job.message);
        }else if(changed){
          await refresh(false);await refreshPage();
        }else{
          const msg=r.background?r.background.message:'';
          if(msg!==lastBgMessage&&/ready|no readable|failed/i.test(msg||'')){lastBgMessage=msg;await refresh(false);await refreshPage()}
          lastBgMessage=msg;
        }
      }
    }catch(e){}
  }
  pollTimer=setTimeout(tick,fast||narratorBusy()?900:3500);
}

/* ---------- actions ---------- */
async function setSetting(key,value){
  try{
    const r=await callApi('ocr_set',key,value);
    if(!r.ok)throw new Error(r.error||'Could not save the OCR setting.');
    await refresh(key!=='auto_ocr');
  }catch(e){toast(e.message)}
}
function showMessage(text,warn){const box=$('ocrSummary');box.hidden=false;box.textContent=text;box.classList.toggle('warn',!!warn)}
async function runScope(scope,confirmed){
  hideConfirm();
  if(!activeBook){toast('Open a PDF first.');return}
  const corrected=(st&&st.book&&st.book.edited_count)||0;
  if(scope==='all'&&corrected&&!confirmed){
    showConfirm('all',`You edited the text of ${corrected} page${corrected===1?'':'s'}. OCR on all pages replaces your text with the newly read text.`,'Run OCR and replace');return;
  }
  try{
    const r=await callApi('ocr_run',scope,currentPage);
    if(!r.ok){showMessage(r.error||'OCR could not start.',true);toast(r.error||'OCR could not start.');return}
    renderJob(r.job);clearTimeout(pollTimer);pollTimer=setTimeout(tick,400);
  }catch(e){toast(e.message)}
}
function showConfirm(kind,text,yes){
  hideConfirm();
  const box=$('reading').classList.contains('active')?'readOcrConfirm':'ocrConfirm';
  confirmKind=kind;confirmPage=currentPage;
  $(box+'Text').textContent=text;$(box+'Yes').textContent=yes;$(box).hidden=false;
  $(box).scrollIntoView?.({block:'nearest'});
}
function hideConfirm(){confirmKind=null;CONFIRM_BOXES.forEach(id=>{$(id).hidden=true})}
async function requestOcrCurrent(){
  if(!isPdf()){toast('Open a PDF book first.');return}
  if(!info||!info.ok||info.page!==currentPage)await refreshPage();   // ask about the page now shown
  if(info&&info.ok&&info.page===currentPage&&info.edited){
    showConfirm('ocr',`You edited the text of page ${info.page+1}. OCR replaces your text with the newly read text.`,'Run OCR and replace');
  }else if(info&&info.ok&&info.has_native_text){
    showConfirm('ocr',`Page ${info.page+1} already has selectable text (${info.source.label}). The text OCR reads will replace it for this page; the Native button on the OCR tab brings the PDF text back.`,'Run OCR on this page');
  }else runScope('current');
}
async function useNative(confirmed){
  if(!isPdf()){toast('Open a PDF book first.');return}
  if(!confirmed&&info&&info.ok&&info.page===currentPage&&info.edited){
    showConfirm('native',`You edited the text of page ${info.page+1}. Switching to Native removes your text.`,'Use Native text');return;
  }
  hideConfirm();
  try{
    const r=await callApi('ocr_use_native',currentPage);
    if(!r.ok){toast(r.error);showMessage(r.error,true);return}
    toast(`Page ${currentPage+1} now uses its native PDF text.`);
    await refresh(false);await refreshPage();
  }catch(e){toast(e.message)}
}

ENGINES.forEach(id=>{
  const card=$('engine'+cap(id));
  const choose=()=>{if(st&&st.settings.engine!==id)setSetting('ocr_engine',id)};
  card.addEventListener('click',choose);
  card.addEventListener('keydown',e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();choose()}});
  card.querySelectorAll('button').forEach(b=>b.addEventListener('click',e=>e.stopPropagation()));
});
$('ocrLanguage').addEventListener('change',e=>setSetting('ocr_language',e.target.value));
$('ocrAutoSwitch').addEventListener('click',()=>{if(st)setSetting('auto_ocr',!st.settings.auto_ocr)});
$('tessChoose').addEventListener('click',async()=>{
  try{
    const r=await callApi('ocr_choose_tesseract');
    if(r.cancelled)return;
    if(!r.ok)throw new Error(r.error||'Could not save the Tesseract path.');
    toast('Tesseract location saved.');await refresh(true);
  }catch(e){toast(e.message)}
});
$('paddleDiag').addEventListener('click',async()=>{try{const r=await callApi('ocr_open_diagnostics');if(!r.ok)throw new Error(r.error)}catch(e){toast(e.message)}});
$('paddleReset').addEventListener('click',()=>{$('paddleConfirm').hidden=false});
$('paddleConfirmNo').addEventListener('click',()=>{$('paddleConfirm').hidden=true});
$('paddleConfirmYes').addEventListener('click',async()=>{
  $('paddleConfirm').hidden=true;
  try{
    const r=await callApi('ocr_reset_paddle');
    if(!r.ok)throw new Error(r.error);
    toast(r.removed.length?'PaddleOCR models removed. They download again on the next PaddleOCR run.':'No complete PaddleOCR models were found to reset.');
    await refresh(true);
  }catch(e){toast(e.message)}
});
$('ocrRunHeader').addEventListener('click',()=>runScope('missing'));
$('ocrRunMissing').addEventListener('click',()=>runScope('missing'));
$('ocrRunAll').addEventListener('click',()=>runScope('all'));
$('ocrRunCurrent').addEventListener('click',requestOcrCurrent);
$('ocrCancel').addEventListener('click',async()=>{try{const r=await callApi('ocr_cancel');renderJob(r.job)}catch(e){toast(e.message)}});
$('ocrModeNative').addEventListener('click',()=>useNative(false));
$('ocrModeOcr').addEventListener('click',requestOcrCurrent);
CONFIRM_BOXES.forEach(id=>{
  $(id+'Yes').addEventListener('click',()=>{
    if(confirmKind==='ocr')runScope('current');
    else if(confirmKind==='all')runScope('all',true);
    else if(confirmKind==='native')useNative(true);
  });
  $(id+'No').addEventListener('click',hideConfirm);
});

/* ---------- follow the reader ---------- */
const baseRenderPage=window.renderPage;
window.renderPage=function(data){
  baseRenderPage(data);
  if(!data||!data.ok)return;
  if(confirmKind&&data.page!==confirmPage)hideConfirm();   // currentPage is updated only after this
  const key=activeBook?activeBook.id:null;
  if(key!==bookKey){bookKey=key;info=null;hideConfirm();refresh(false).then(schedulePage)}
  else schedulePage();
};
document.querySelector('.nav[data-page="ocr"]').addEventListener('click',()=>{refresh(true).then(refreshPage)});
window.addEventListener('pywebviewready',()=>{refresh(false);tick()});
window.addEventListener('focus',()=>{if(activeBook)tick()});   // back from the page text window
if(apiReady()){refresh(false);tick()}
})();
