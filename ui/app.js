const titles={library:'Library',reading:'Reading',audio:'Voice & playback',ocr:'Text & OCR',settings:'Settings'};
let allBooks=[], activeFilter='all', activeBook=null, lastBookId=null, currentPage=0, pageCount=0, zoom=1, appTheme='light', pageThemeEnabled=false, libraryLoading=false, libraryLoaded=false, libraryView='grid', windowMaximized=false, continueBookId=null;
const coverCache=new Map(), coverPending=new Set(), coverQueue=[]; let coverWorkerRunning=false;
const $=id=>document.getElementById(id);
function toast(message){const t=$('toast');t.textContent=message;t.hidden=false;clearTimeout(toast.timer);toast.timer=setTimeout(()=>t.hidden=true,3200)}
function apiReady(){return !!(window.pywebview&&window.pywebview.api)}
function callApi(name,...args){if(!apiReady())return Promise.reject(new Error('Desktop bridge is not ready yet.'));return window.pywebview.api[name](...args)}
function showPage(name){document.querySelectorAll('.nav').forEach(x=>x.classList.toggle('active',x.dataset.page===name));document.querySelectorAll('.page').forEach(x=>x.classList.toggle('active',x.id===name));$('topTitle').textContent=name==='reading'&&activeBook?(activeBook.title||'Untitled'):(titles[name]||name)}
document.querySelectorAll('.nav').forEach(n=>n.addEventListener('click',()=>showPage(n.dataset.page)));
function formatType(book){return (book.format||book.path?.split('.').pop()||'book').replace('.','').toUpperCase()}
function setCoverImage(cover,uri){if(!cover||!uri)return;let img=cover.querySelector('img.cover-img');if(!img){img=document.createElement('img');img.className='cover-img';img.alt='';img.draggable=false;img.addEventListener('load',()=>cover.classList.add('has-image'));img.addEventListener('error',()=>{img.remove();cover.classList.remove('has-image')});cover.append(img)}if(img.getAttribute('src')!==uri)img.src=uri}
function paintContinueCover(book){const cover=document.querySelector('#continueCard .cover');if(!cover)return;continueBookId=book?book.id:null;const uri=book?coverCache.get(book.id):null;if(uri){setCoverImage(cover,uri);return}const img=cover.querySelector('img.cover-img');if(img)img.remove();cover.classList.remove('has-image')}
function paintCover(id,uri){if(!uri)return;const card=Array.from($('booksGrid').children).find(el=>el.dataset?.id===id);if(card)setCoverImage(card.querySelector('.bookcover'),uri);if(continueBookId===id)paintContinueCover({id})}
function queueCovers(list){if(!apiReady())return;(list||[]).forEach(b=>{if(b&&b.id&&!coverCache.has(b.id)&&!coverPending.has(b.id)){coverPending.add(b.id);coverQueue.push(b.id)}});runCoverWorker()}
async function runCoverWorker(){if(coverWorkerRunning)return;coverWorkerRunning=true;try{while(coverQueue.length){const id=coverQueue.shift();let uri=null;try{const r=await callApi('get_cover',id);if(r&&r.ok&&r.cover)uri=r.cover}catch(e){}coverCache.set(id,uri);coverPending.delete(id);paintCover(id,uri)}}finally{coverWorkerRunning=false}}
function bookCard(book,index){const colors=['b1','b2','b3','b4','b5','b6'];const el=document.createElement('div');el.className='book';el.dataset.id=book.id;const cover=document.createElement('div');cover.className='bookcover '+colors[index%colors.length];cover.dataset.type=formatType(book);cover.textContent=(book.title||'H').trim().slice(0,1).toUpperCase();{const known=coverCache.get(book.id);if(known)setCoverImage(cover,known)}const title=document.createElement('h3');title.textContent=book.title||'Untitled';const author=document.createElement('div');author.className='author';author.textContent=book.author||book.source||'';const progress=document.createElement('div');progress.className='progress';const fill=document.createElement('i');fill.style.width=(book.progress||0)+'%';progress.append(fill);const meta=document.createElement('div');meta.className='muted';meta.textContent=book.page_count?`${book.progress||0}% · p. ${(book.page||0)+1} of ${book.page_count}`:(book.available?'Ready':'File missing');el.append(cover,title,author,progress,meta);el.addEventListener('click',()=>openBook(book));return el}
function filteredBooks(){let list=[...allBooks];if(activeFilter==='progress')list=list.filter(b=>Boolean(b.last_opened)||(b.page||0)>0);else if(activeFilter!=='all')list=list.filter(b=>(b.format||'').toLowerCase()===activeFilter);const q=$('bookSearch').value.trim().toLowerCase();if(q)list=list.filter(b=>`${b.title||''} ${b.author||''}`.toLowerCase().includes(q));if($('sortBooks').value==='title')list.sort((a,b)=>(a.title||'').localeCompare(b.title||''));else if($('sortBooks').value==='recent')list.sort((a,b)=>(b.last_opened||'').localeCompare(a.last_opened||''));else list.sort((a,b)=>(b.progress||0)-(a.progress||0));return list}
function updateBookProgressUI(book){
 const card=Array.from($('booksGrid').children).find(el=>el.dataset?.id===book.id);
 if(card){
  const fill=card.querySelector('.progress i');
  if(fill)fill.style.width=(book.progress||0)+'%';
  const meta=card.querySelector('.muted');
  if(meta)meta.textContent=book.page_count?`${book.progress||0}% · p. ${(book.page||0)+1} of ${book.page_count}`:(book.available?'Ready':'File missing');
 }
 if(activeBook?.id===book.id){
  $('continueTitle').textContent=book.title||'Untitled';
  $('continueMeta').textContent=`${book.author||book.source||'Your library'} · page ${(book.page||0)+1}${book.page_count?' of '+book.page_count:''}`;
  $('continueProgress').style.width=(book.progress||0)+'%';
  $('resumeBtn').disabled=!book.available;
  $('resumeBtn').onclick=()=>openBook(book);
  paintContinueCover(book);
 }
}
function renderLibrary(){const grid=$('booksGrid');grid.innerHTML='';grid.classList.toggle('list-view',libraryView==='list');const list=filteredBooks();$('bookCount').textContent=`${list.length} shown`;$('allCount').textContent=allBooks.length;$('librarySub').textContent=`${allBooks.length} books · shared Heshbil library is read-only`;
 if(!list.length){const e=document.createElement('div');e.className='empty';e.textContent=allBooks.length?'No books match this filter.':'Your library is empty. Import a book or add books to Heshbil first.';grid.append(e)}else list.forEach((b,i)=>grid.append(bookCard(b,i)));
 const candidate=activeBook?allBooks.find(b=>b.id===activeBook.id):(allBooks.find(b=>b.id===lastBookId)||allBooks.find(b=>Boolean(b.last_opened))||allBooks.find(b=>(b.page||0)>0));if(candidate){$('continueTitle').textContent=candidate.title||'Untitled';$('continueMeta').textContent=`${candidate.author||candidate.source||'Your library'} · page ${(candidate.page||0)+1}${candidate.page_count?' of '+candidate.page_count:''}`;$('continueProgress').style.width=(candidate.progress||0)+'%';$('resumeBtn').disabled=!candidate.available;$('resumeBtn').onclick=()=>openBook(candidate);paintContinueCover(candidate)}else{$('continueTitle').textContent='No book opened yet';$('continueMeta').textContent='Choose a book from your library to begin';$('continueProgress').style.width='0%';$('resumeBtn').disabled=true;paintContinueCover(null)}queueCovers(candidate?[...list,candidate]:list)}
async function refreshLibrary(force=false){if(libraryLoading)return;if(libraryLoaded&&!force)return;libraryLoading=true;$('refreshBtn').disabled=true;$('refreshBtn').textContent='Loading…';try{const data=await callApi('get_library');allBooks=data.books||[];lastBookId=data.last_book_id||null;if(force)for(const [id,uri] of [...coverCache])if(uri===null)coverCache.delete(id);libraryLoaded=true;renderLibrary();$('libraryNotice').hidden=!data.warning;if(data.warning)$('libraryNotice').textContent=data.warning;if(!data.heshbil_library_found)toast('Heshbil library.json was not found. Import a book or add books to Heshbil first.')}catch(e){toast(e.message)}finally{libraryLoading=false;$('refreshBtn').disabled=false;$('refreshBtn').textContent='↻ Refresh'}}
async function importBooks(){try{const r=await callApi('import_files');if(r.cancelled)return;if(!r.ok)throw new Error(r.error||'Import failed');libraryLoaded=false;await refreshLibrary(true);toast(`${r.added||0} added · ${r.skipped||0} already in library. Heshbil was not changed.`);if(r.errors?.length)toast(r.errors.join(' · '))}catch(e){toast(e.message)}}
async function openBook(book, navigateToReading=true){if(!book.available){toast('The original file cannot be found: '+(book.path||''));return}try{const result=await callApi('open_book',book.id);if(!result.ok)throw new Error(result.error);activeBook=result.book;lastBookId=book.id;currentPage=result.page;pageCount=result.page_count;if(navigateToReading)showPage('reading');$('readingTitle').innerHTML='';const title=document.createElement('span');title.textContent=activeBook.title||'Untitled';const type=document.createElement('span');type.className='tag';type.textContent=formatType(activeBook);const source=document.createElement('span');source.className='tag green';source.id='sourceTag';source.textContent='● '+(result.render.source||'Ready');$('readingTitle').append(title,'　',type,' ',source);$('readingSubtitle').textContent=activeBook.author||' ';$('transportTitle').textContent=activeBook.title||'Untitled';renderPage(result.render);const idx=allBooks.findIndex(b=>b.id===activeBook.id);if(idx>=0){allBooks[idx].page=currentPage;allBooks[idx].last_opened=new Date().toISOString();const total=Number(allBooks[idx].page_count||0);if(total)allBooks[idx].progress=Math.round(Math.min(100,(currentPage+1)/total*100));updateBookProgressUI(allBooks[idx])}}catch(e){toast(e.message)}}
function renderPage(data){if(!data?.ok)return;$('pageCountLabel').textContent=`Page ${data.page+1} / ${data.page_count}`;$('pageInput').value=data.page+1;$('pageInput').max=data.page_count;$('transportPage').textContent=activeBook?.author||'PDF document';$('readingSubtitle').textContent=activeBook?.author||' ';$('sourceTag').textContent='● '+(data.source||'Native');$('paperHeader').textContent=(activeBook?.title||'HESHMAT READER').toUpperCase();$('paperAuthor').textContent=activeBook?.author||'';$('pageTrack').style.width=((data.page+1)/data.page_count*100)+'%';const content=$('paperContent');content.innerHTML='';if(data.image){const pageWrap=document.createElement('div');pageWrap.className='pdf-page-wrap';pageWrap.dataset.page=data.page;const img=document.createElement('img');img.alt=`Page ${data.page+1}`;img.src='data:image/png;base64,'+data.image;pageWrap.append(img);content.append(pageWrap)}else{const p=document.createElement('div');p.dataset.textPage=data.page;p.textContent=data.text||'No text found on this page.';content.append(p)}$('audioBookTitle').textContent=activeBook?.title||'No book selected';$('ocrBookStatus').textContent=data.source||'Native';applyZoom()}
async function goToPage(page){if(!activeBook)return;const n=Math.max(1,Math.min(page,pageCount))-1;try{const data=await callApi('set_page',n);renderPage(data);currentPage=data.page;const idx=allBooks.findIndex(b=>b.id===activeBook.id);if(idx>=0){allBooks[idx].page=currentPage;const total=Number(allBooks[idx].page_count||pageCount);if(total)allBooks[idx].progress=Math.round(Math.min(100,(currentPage+1)/total*100));updateBookProgressUI(allBooks[idx])}}catch(e){toast(e.message)}}
function applyZoom(){const content=$('paperContent');content.style.setProperty('--page-zoom',String(zoom));content.classList.toggle('zoomed',Math.abs(zoom-1)>0.001);if(zoom<=1){content.scrollLeft=0;content.scrollTop=0}$('zoomLabel').textContent=Math.round(zoom*100)+'%';$('zoomLabel').title=zoom===1?'Zoom is 100%':'Click to reset zoom to 100%'} 
// Pointer panning works whenever the rendered PDF page overflows its viewport,
// including large pages at 100% zoom. It is limited to the PDF image so text
// fallback pages remain selectable.
let pagePan=null;
const pageViewport=$('paperContent');
pageViewport.addEventListener('pointerdown',e=>{
 const pdfImage=e.target.closest?.('.pdf-page-wrap');
 const hasOverflow=pageViewport.scrollHeight>pageViewport.clientHeight+1 || pageViewport.scrollWidth>pageViewport.clientWidth+1;
 if(!pdfImage || !hasOverflow || e.button!==0)return;
 pagePan={x:e.clientX,y:e.clientY,left:pageViewport.scrollLeft,top:pageViewport.scrollTop,moved:false};
 pageViewport.classList.add('is-panning');
 pageViewport.setPointerCapture?.(e.pointerId);
});
pageViewport.addEventListener('pointermove',e=>{
 if(!pagePan)return;
 const dx=e.clientX-pagePan.x,dy=e.clientY-pagePan.y;
 if(Math.abs(dx)+Math.abs(dy)>3)pagePan.moved=true;
 pageViewport.scrollLeft=pagePan.left-dx;
 pageViewport.scrollTop=pagePan.top-dy;
 if(pagePan.moved)e.preventDefault();
});
function endPagePan(){pagePan=null;pageViewport.classList.remove('is-panning')}
pageViewport.addEventListener('pointerup',endPagePan);
pageViewport.addEventListener('pointercancel',endPagePan);
pageViewport.addEventListener('lostpointercapture',endPagePan);
// Horizontal mouse-wheel tilt works natively through overflow-x. Shift+wheel is a fallback.
pageViewport.addEventListener('wheel',e=>{
 if(e.shiftKey && Math.abs(e.deltaY)>0){pageViewport.scrollLeft+=e.deltaY;e.preventDefault()}
},{passive:false});

function syncPageTheme(){const paper=$('paper');paper.classList.remove('pdf-theme-light','pdf-theme-sepia','pdf-theme-dark');if(pageThemeEnabled)paper.classList.add('pdf-theme-'+appTheme);const toggle=$('applyThemeBtn');toggle.classList.toggle('is-on',pageThemeEnabled);toggle.setAttribute('aria-checked',String(pageThemeEnabled));toggle.title=pageThemeEnabled?'Reading theme applied to page':'Reading theme not applied to page'}
function setTheme(theme){appTheme=theme;document.body.classList.toggle('darkmode',theme==='dark');document.body.classList.toggle('sepiaMode',theme==='sepia');document.querySelectorAll('[data-app-theme]').forEach(x=>x.classList.toggle('active',x.dataset.appTheme===theme));document.querySelectorAll('[data-theme]').forEach(x=>x.classList.toggle('sel',x.dataset.theme===theme));syncPageTheme();if(apiReady())callApi('save_setting','theme',theme).catch(()=>{});}
document.querySelectorAll('[data-filter]').forEach(b=>b.addEventListener('click',()=>{activeFilter=b.dataset.filter;document.querySelectorAll('[data-filter]').forEach(x=>x.classList.toggle('active',x===b));renderLibrary()}));
document.querySelectorAll('[data-view]').forEach(b=>b.addEventListener('click',()=>{libraryView=b.dataset.view;document.querySelectorAll('[data-view]').forEach(x=>{const selected=x===b;x.classList.toggle('active',selected);x.setAttribute('aria-pressed',String(selected))});renderLibrary()}));
document.querySelectorAll('[data-app-theme]').forEach(b=>b.addEventListener('click',()=>setTheme(b.dataset.appTheme)));
document.querySelectorAll('[data-theme]').forEach(b=>b.addEventListener('click',()=>setTheme(b.dataset.theme)));
$('importBtn').addEventListener('click',importBooks);$('refreshBtn').addEventListener('click',()=>refreshLibrary(true));$('bookSearch').addEventListener('input',renderLibrary);$('sortBooks').addEventListener('change',renderLibrary);$('prevPage').addEventListener('click',()=>goToPage(currentPage));$('nextPage').addEventListener('click',()=>goToPage(currentPage+2));$('goPage').addEventListener('click',()=>goToPage(parseInt($('pageInput').value||'1',10)));$('pageInput').addEventListener('keydown',e=>{if(e.key==='Enter')goToPage(parseInt(e.target.value||'1',10))});$('zoomIn').addEventListener('click',()=>{zoom=Math.min(2.0,zoom+.1);applyZoom()});$('zoomOut').addEventListener('click',()=>{zoom=Math.max(.6,zoom-.1);applyZoom()});$('zoomLabel').addEventListener('click',()=>{zoom=1;applyZoom()});$('applyThemeBtn').addEventListener('click',()=>{if(!activeBook){toast('Open a book first.');return}pageThemeEnabled=!pageThemeEnabled;syncPageTheme();});$('openFolderBtn').addEventListener('click',async()=>{try{const r=await callApi('open_data_folder');if(!r.ok)throw new Error(r.error);toast('Opened Heshmat data folder.')}catch(e){toast(e.message)}});
$('minimizeWindow').addEventListener('click',()=>callApi('minimize_window'));$('maximizeWindow').addEventListener('click',toggleMaximize);$('closeWindow').addEventListener('click',()=>callApi('close_window'));
function setMaximizedUI(maximized){windowMaximized=!!maximized;const btn=$('maximizeWindow');btn.textContent=windowMaximized?'❐':'□';btn.title=windowMaximized?'Restore':'Maximize';btn.setAttribute('aria-label',btn.title);btn.setAttribute('aria-pressed',String(windowMaximized));btn.classList.toggle('is-active',windowMaximized);document.documentElement.dataset.maximized=windowMaximized?'1':'0';document.documentElement.classList.toggle('rz-off',windowMaximized)}
async function syncWindowState(){try{const s=await callApi('window_state');if(s&&s.ok)setMaximizedUI(s.maximized)}catch(e){}}
async function toggleMaximize(){try{const r=await callApi('toggle_maximize');if(r&&typeof r.maximized==='boolean')setMaximizedUI(r.maximized);else await syncWindowState()}catch(e){toast(e.message)}}
window.addEventListener('resize',()=>{clearTimeout(syncWindowState.timer);syncWindowState.timer=setTimeout(syncWindowState,60)});
let lastTitlePress={t:0,x:0,y:0};
$('titleBar').addEventListener('mousedown',e=>{if(e.button!==0||e.target.closest('.window-controls'))return;e.preventDefault();const now=performance.now();const dbl=now-lastTitlePress.t<450&&Math.abs(e.screenX-lastTitlePress.x)<6&&Math.abs(e.screenY-lastTitlePress.y)<6;lastTitlePress={t:dbl?0:now,x:e.screenX,y:e.screenY};if(dbl){toggleMaximize();return}callApi('start_window_drag').catch(()=>{})});
// Startup keeps Library visible, but silently restores the last book into the Reading view.
window.addEventListener('pywebviewready',async()=>{try{syncWindowState();const settings=await callApi('get_settings');setTheme(settings.theme||'light');await refreshLibrary(true);const lastBook=allBooks.find(book=>book.id===lastBookId);if(lastBook&&lastBook.available)await openBook(lastBook,false)}catch(e){toast(e.message)}});
