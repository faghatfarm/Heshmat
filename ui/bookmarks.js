/* Heshmat Bookmarks — loaded into the existing Reading workspace. */
(() => {
  if (window.__heshmatBookmarksInstalled) return;
  window.__heshmatBookmarksInstalled = true;

  const $ = (id) => document.getElementById(id);
  let cachedBookId = null;
  let cachedBookmarks = [];
  let activeSideTab = 'contents';
  let sortMode = 'page';
  let currentPage = null;

  const style = document.createElement('style');
  style.textContent = `
    #bookmarkToggle{height:32px;width:34px;min-width:34px;padding:0;display:inline-flex;align-items:center;justify-content:center;border:1px solid var(--line);border-radius:6px;background:transparent;color:var(--muted);cursor:pointer;transition:background .15s,color .15s,border-color .15s,box-shadow .15s}
    #bookmarkToggle:hover{background:var(--green2);color:var(--green);border-color:var(--line2)}
    #bookmarkToggle.is-bookmarked{color:var(--green3,var(--green)); background:color-mix(in srgb,var(--green2) 75%,transparent); border-color:color-mix(in srgb,var(--green) 45%,var(--line)); box-shadow:inset 0 0 0 1px color-mix(in srgb,var(--green) 30%,transparent);
}
    #bookmarkToggle.is-bookmarked svg{fill:currentColor;fill-opacity:.28;stroke-width:1.5}
    #bookmarkToggle svg{width:16px;height:16px;fill:none;stroke:currentColor;stroke-width:1.7;stroke-linecap:round;stroke-linejoin:round}
    .bookmark-panel{padding-top:2px}.bookmark-panel[hidden],.bookmark-panel .bookmark-empty[hidden]{display:none!important}
    .bookmark-heading{display:flex;align-items:center;justify-content:space-between;gap:8px;margin:0 0 12px;color:var(--ink);font-size:11px;font-weight:600}
    .bookmark-heading-tools{display:flex;align-items:center;gap:7px;min-width:0}
    .bookmark-sort{max-width:112px;padding:4px 5px;border:1px solid var(--line);border-radius:5px;background:var(--panel);color:var(--muted);font:9px 'Segoe UI',Arial,sans-serif}
    .bookmark-count{font-size:9px;color:var(--muted);font-weight:400;flex:0 0 auto}
    .bookmark-list{display:flex;flex-direction:column;gap:6px}
    .bookmark-row{display:flex;align-items:flex-start;gap:7px;padding:9px 7px;border:1px solid var(--line);border-radius:6px;background:var(--panel);min-width:0;flex-wrap:wrap;transition:background .15s,border-color .15s}
    .bookmark-row.is-current{background:var(--green2);border-color:var(--green)}
    .bookmark-open{display:flex;align-items:flex-start;gap:8px;flex:1;min-width:0;padding:0;border:0;background:transparent;color:var(--ink);text-align:left;cursor:pointer}
    .bookmark-open:hover .bookmark-name{color:var(--green)}
    .bookmark-mark{width:14px;height:17px;flex:0 0 14px;margin-top:1px;color:var(--green)}
    .bookmark-mark svg{width:14px;height:17px;fill:none;stroke:currentColor;stroke-width:1.6;stroke-linecap:round;stroke-linejoin:round}
    .bookmark-meta{min-width:0;display:block;flex:1}
    .bookmark-name{display:block;font-size:10px;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;cursor:text;border-radius:3px}
    .bookmark-name:hover{text-decoration:underline;text-decoration-style:dotted;text-underline-offset:3px}
    .bookmark-rename-input{width:100%;min-width:0;box-sizing:border-box;padding:3px 5px;border:1px solid var(--line2);border-radius:4px;background:var(--panel);color:var(--ink);font:600 10px 'Segoe UI',Arial,sans-serif;outline:none}
    .bookmark-page{display:block;margin-top:3px;color:var(--muted);font-size:9px}
    .bookmark-description-wrap{display:flex;align-items:flex-start;gap:4px;margin-top:5px;min-width:0}
    .bookmark-description{display:block;min-width:0;color:var(--muted);font-size:9px;line-height:1.45;white-space:pre-wrap;overflow-wrap:anywhere}
    .bookmark-description[hidden]{display:none!important}
    .bookmark-expand{width:16px;height:16px;flex:0 0 16px;padding:0;border:0;border-radius:3px;background:transparent;color:var(--muted);cursor:pointer;display:inline-grid;place-items:center}
    .bookmark-expand svg{width:11px;height:11px;fill:none;stroke:currentColor;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round;transition:transform .15s}
    .bookmark-expand[aria-expanded="true"] svg{transform:rotate(180deg)}
    .bookmark-action{width:25px;height:25px;flex:0 0 25px;border:0;border-radius:4px;background:transparent;color:var(--muted);font-size:13px;cursor:pointer}
    .bookmark-action:hover,.bookmark-expand:hover{background:var(--green2);color:var(--green)}
    .bookmark-editor{display:flex;flex:0 0 100%;flex-direction:column;gap:6px;padding:3px 0 0 22px}
    .bookmark-editor textarea{width:100%;min-height:54px;box-sizing:border-box;resize:vertical;padding:7px;border:1px solid var(--line2);border-radius:5px;background:var(--panel);color:var(--ink);font:10px 'Segoe UI',Arial,sans-serif;outline:none}
    .bookmark-editor-actions{display:flex;justify-content:flex-end;gap:5px}
    .bookmark-editor-actions button{padding:4px 9px;border:1px solid var(--line);border-radius:4px;background:transparent;color:var(--ink);font:9px 'Segoe UI',Arial,sans-serif;cursor:pointer}
    .bookmark-editor-actions button.primary{background:var(--green2);border-color:var(--line2);color:var(--green)}
    .bookmark-empty{padding:24px 12px;text-align:center;border:1px dashed var(--line2);border-radius:6px;color:var(--muted);font-size:10px;line-height:1.6}
    .bookmark-hint{margin:0 0 12px;color:var(--muted);font-size:9px;line-height:1.5}
    .darkmode #bookmarkToggle.is-bookmarked{color:#8bd1ad; background:rgba(37,75,59,0.65); border-color:rgba(114,201,156,0.45); box-shadow:inset 0 0 0 1px rgba(114,201,156,0.30);}
    .darkmode .bookmark-row.is-current{background:#294b3d;border-color:#72c99c}
    .sepiaMode #bookmarkToggle.is-bookmarked{color:#fff2dc; background:rgba(118,84,47,0.88); border-color:rgba(101,69,34,0.75); box-shadow:inset 0 0 0 1px rgba(101,69,34,0.55);}}
    .sepiaMode #bookmarkToggle.is-bookmarked svg{fill:#fff2dc;stroke:#fff2dc}
    .sepiaMode .bookmark-row.is-current{background:#e2cba8;border-color:#96734b;box-shadow:inset 3px 0 0 #76542f}
    .sepiaMode .bookmark-row.is-current .bookmark-mark{color:#76542f}
  `;
  document.head.append(style);

  function notify(message) {
    const node = $('toast');
    if (!node) return;
    node.textContent = message;
    node.hidden = false;
    clearTimeout(window.__heshmatBookmarkToastTimer);
    window.__heshmatBookmarkToastTimer = setTimeout(() => { node.hidden = true; }, 3200);
  }
  function api(name, ...args) {
    if (window.pywebview?.api && typeof window.pywebview.api[name] === 'function') return window.pywebview.api[name](...args);
    return Promise.reject(new Error('Desktop bridge is not ready yet.'));
  }
  async function getContext() {
    const result = await api('get_bookmark_context');
    return result?.ok ? result : null;
  }
  function makeBookmarkButton() {
    const tools = document.querySelector('.readingtools');
    if (!tools || $('bookmarkToggle')) return;
    const button = document.createElement('button');
    button.id = 'bookmarkToggle'; button.type = 'button';
    button.title = 'Add bookmark for this page'; button.setAttribute('aria-label', button.title);
    button.innerHTML = '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M5 3.5h10v13l-5-3.2-5 3.2z"/></svg>';
    button.addEventListener('click', toggleCurrentBookmark);
    tools.insertBefore(button, $('readerThemes') || tools.firstChild);
  }
  function setupSidePanel() {
    const panel = document.querySelector('.sidepanel');
    const tabs = panel?.querySelector('.tabs'); const inner = panel?.querySelector('.sideinner');
    if (!tabs || !inner || $('marksPanel')) return;
    [...tabs.querySelectorAll('button')].forEach((button, index) => { button.dataset.sideTab = ['contents','marks','notes'][index] || 'contents'; button.type='button'; });
    const contents=document.createElement('div'); contents.id='contentsPanel';
    while(inner.firstChild) contents.append(inner.firstChild); inner.append(contents);
    const marks=document.createElement('section'); marks.id='marksPanel'; marks.className='bookmark-panel'; marks.hidden=true;
    marks.innerHTML='<div class="bookmark-heading"><span>Marks</span><span class="bookmark-heading-tools"><select class="bookmark-sort" id="bookmarkSort" aria-label="Sort bookmarks"><option value="page">Sort by: Page</option><option value="date">Sort by: Date added</option><option value="name">Sort by: Name</option></select><span class="bookmark-count" id="bookmarkCount">0</span></span></div><p class="bookmark-hint">Click a page name to rename it. Use the description icon to add an optional note.</p><div class="bookmark-list" id="bookmarkList"></div><div class="bookmark-empty" id="bookmarkEmpty">Open a book and add a bookmark to keep a page here.</div>';
    inner.append(marks);
    const notes=document.createElement('section'); notes.id='notesPanel'; notes.className='bookmark-panel'; notes.hidden=true;
    notes.innerHTML='<div class="bookmark-heading">Notes</div><div class="bookmark-empty">Notes will be connected in a later stage.</div>'; inner.append(notes);
    tabs.addEventListener('click',(event)=>{const button=event.target.closest('button[data-side-tab]');if(button)setSideTab(button.dataset.sideTab);});
    $('bookmarkSort')?.addEventListener('change',(event)=>{sortMode=event.target.value;renderBookmarks(cachedBookmarks);});
    setSideTab('contents');
  }
  function sortedBookmarks(items) {
    const copy=[...items];
    if(sortMode==='name') return copy.sort((a,b)=>String(a.title||'').localeCompare(String(b.title||''),undefined,{sensitivity:'base'}));
    if(sortMode==='date') return copy.sort((a,b)=>String(b.created_at||'').localeCompare(String(a.created_at||'')));
    return copy.sort((a,b)=>Number(a.page)-Number(b.page));
  }
  async function saveRename(item,input) {
    const next=input.value.trim();
    if(!next){notify('Bookmark title cannot be empty.');input.focus();return;}
    if(next===(item.title||`Page ${Number(item.page)+1}`)){await loadBookmarks();return;}
    try{const result=await api('rename_bookmark',cachedBookId,item.id,next);if(!result.ok)throw new Error(result.error||'Could not rename bookmark.');await loadBookmarks();notify('Bookmark renamed.');}
    catch(error){notify(error.message||'Could not rename bookmark.');}
  }
  async function saveDescription(item,textarea) {
    try{const result=await api('update_bookmark_description',cachedBookId,item.id,textarea.value);if(!result.ok)throw new Error(result.error||'Could not save description.');await loadBookmarks();notify('Description saved.');}
    catch(error){notify(error.message||'Could not save description.');}
  }
  function renderBookmarks(items) {
    const list=$('bookmarkList'); if(!list)return; list.replaceChildren();
    const sorted=sortedBookmarks(items); $('bookmarkCount').textContent=String(sorted.length); $('bookmarkEmpty').hidden=sorted.length>0;
    sorted.forEach((item)=>{
      const row=document.createElement('div');row.className='bookmark-row';
      if(currentPage!==null && Number(item.page)===currentPage) row.classList.add('is-current');
      const open=document.createElement('button');open.type='button';open.className='bookmark-open';open.title=`Go to page ${Number(item.page)+1}`;
      const icon=document.createElement('span');icon.className='bookmark-mark';icon.innerHTML='<svg viewBox="0 0 16 19" aria-hidden="true"><path d="M3 2.5h10v14l-5-3.1-5 3.1z"/></svg>';
      const meta=document.createElement('span');meta.className='bookmark-meta';
      const title=document.createElement('span');title.className='bookmark-name';title.textContent=item.title||`Page ${Number(item.page)+1}`;title.title='Click to rename';
      title.addEventListener('click',(event)=>{event.preventDefault();event.stopPropagation();if(meta.querySelector('.bookmark-rename-input'))return;const input=document.createElement('input');input.className='bookmark-rename-input';input.type='text';input.maxLength=120;input.value=item.title||`Page ${Number(item.page)+1}`;input.setAttribute('aria-label','Bookmark name');title.replaceWith(input);input.addEventListener('click',e=>e.stopPropagation());input.focus();input.select();let committed=false;const commit=async()=>{if(committed)return;committed=true;await saveRename(item,input);};input.addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();input.blur();}if(e.key==='Escape'){e.preventDefault();committed=true;loadBookmarks();}});input.addEventListener('blur',commit);});
      const page=document.createElement('span');page.className='bookmark-page';page.textContent=`Page ${Number(item.page)+1}`;meta.append(title,page);
      if(item.description){const wrap=document.createElement('span');wrap.className='bookmark-description-wrap';const expand=document.createElement('button');expand.type='button';expand.className='bookmark-expand';expand.setAttribute('aria-label','Expand description');expand.setAttribute('aria-expanded','false');expand.innerHTML='<svg viewBox="0 0 12 12" aria-hidden="true"><path d="m2.5 4.5 3.5 3 3.5-3"/></svg>';const desc=document.createElement('span');desc.className='bookmark-description';desc.textContent=item.description;desc.hidden=true;expand.addEventListener('click',e=>{e.preventDefault();e.stopPropagation();const expanded=expand.getAttribute('aria-expanded')==='true';expand.setAttribute('aria-expanded',String(!expanded));expand.setAttribute('aria-label',expanded?'Expand description':'Collapse description');desc.hidden=expanded;});wrap.append(expand,desc);meta.append(wrap);}
      open.append(icon,meta);
      open.addEventListener('click',()=>{try{document.querySelector('.nav[data-page="reading"]')?.click();const input=$('pageInput');const go=$('goPage');if(input&&go){input.value=Number(item.page)+1;go.click();}}catch(error){notify(error.message||'Could not open this page.');}});
      const describe=document.createElement('button');describe.type='button';describe.className='bookmark-action';describe.title='Add or edit description';describe.setAttribute('aria-label','Add or edit description');describe.innerHTML='<svg viewBox="0 0 20 20" width="15" height="15" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M4 4.5h12a1.5 1.5 0 0 1 1.5 1.5v7a1.5 1.5 0 0 1-1.5 1.5H9l-4.5 3v-3H4A1.5 1.5 0 0 1 2.5 13V6A1.5 1.5 0 0 1 4 4.5Z"/><path d="M6 8h8M6 11h6"/></svg>';
      describe.addEventListener('click',()=>{if(row.querySelector('.bookmark-editor')){row.querySelector('textarea')?.focus();return;}const editor=document.createElement('div');editor.className='bookmark-editor';const textarea=document.createElement('textarea');textarea.maxLength=1000;textarea.placeholder='Write an optional description for this bookmark…';textarea.value=item.description||'';const actions=document.createElement('div');actions.className='bookmark-editor-actions';const cancel=document.createElement('button');cancel.type='button';cancel.textContent='Cancel';cancel.addEventListener('click',()=>editor.remove());const save=document.createElement('button');save.type='button';save.className='primary';save.textContent='Save';save.addEventListener('click',()=>saveDescription(item,textarea));actions.append(cancel,save);editor.append(textarea,actions);row.append(editor);textarea.focus();});
      const remove=document.createElement('button');remove.type='button';remove.className='bookmark-action';remove.title='Remove bookmark';remove.setAttribute('aria-label','Remove bookmark');remove.textContent='×';remove.addEventListener('click',async()=>{try{const result=await api('remove_bookmark',cachedBookId,item.id);if(!result.ok)throw new Error(result.error||'Could not remove bookmark.');await loadBookmarks();await updateBookmarkButton();notify('Bookmark removed.');}catch(error){notify(error.message);}});
      row.append(open,describe,remove);list.append(row);
    });
  }
  function setSideTab(name){activeSideTab=name;document.querySelectorAll('.sidepanel .tabs button[data-side-tab]').forEach(button=>{const selected=button.dataset.sideTab===name;button.classList.toggle('active',selected);button.setAttribute('aria-selected',String(selected));});if($('contentsPanel'))$('contentsPanel').hidden=name!=='contents';if($('marksPanel'))$('marksPanel').hidden=name!=='marks';if($('notesPanel'))$('notesPanel').hidden=name!=='notes';if(name==='marks')loadBookmarks();}
  async function loadBookmarks(){let context=null;try{context=await getContext();}catch(_){}const bookId=context?.book_id||null;currentPage=context?Number(context.page):null;cachedBookId=bookId;if(!bookId){cachedBookmarks=[];renderBookmarks([]);return;}try{const result=await api('get_bookmarks',bookId);if(!result.ok)throw new Error(result.error||'Could not load bookmarks.');if(cachedBookId!==bookId)return;cachedBookmarks=result.bookmarks||[];renderBookmarks(cachedBookmarks);await updateBookmarkButton();}catch(error){notify(error.message||'Could not load bookmarks.');}}
  async function updateBookmarkButton(){const button=$('bookmarkToggle');if(!button)return;let context=null;try{context=await getContext();}catch(_){}const bookId=context?.book_id||null;const page=Number(context?.page||0);if(!bookId){button.disabled=true;button.classList.remove('is-bookmarked');button.title='Add bookmark for this page';button.setAttribute('aria-label',button.title);return;}button.disabled=false;if(cachedBookId!==bookId){try{const result=await api('get_bookmarks',bookId);cachedBookId=bookId;cachedBookmarks=result.ok?(result.bookmarks||[]):[];}catch(_){cachedBookmarks=[];}}const exists=cachedBookmarks.some(item=>Number(item.page)===page);button.classList.toggle('is-bookmarked',exists);button.title=exists?'Remove bookmark for this page':'Add bookmark for this page';button.setAttribute('aria-label',button.title);}
  async function toggleCurrentBookmark(){let context=null;try{context=await getContext();}catch(_){}const bookId=context?.book_id||null;if(!bookId){notify('Open a book first.');return;}const page=Number(context.page||0);try{if(cachedBookId!==bookId)await loadBookmarks();const existing=cachedBookmarks.find(item=>Number(item.page)===page);if(existing){const result=await api('remove_bookmark',bookId,existing.id);if(!result.ok)throw new Error(result.error||'Could not remove bookmark.');notify('Bookmark removed.');}else{const result=await api('add_bookmark',bookId,page,`Page ${page+1}`);if(!result.ok)throw new Error(result.error||'Could not add bookmark.');notify('Bookmark added.');}await loadBookmarks();}catch(error){notify(error.message||'Bookmark action failed.');}}
  function install(){makeBookmarkButton();setupSidePanel();const pageLabel=$('pageCountLabel');if(pageLabel)new MutationObserver(()=>updateBookmarkButton()).observe(pageLabel,{childList:true,characterData:true,subtree:true});const title=$('readingTitle');if(title)new MutationObserver(()=>{if(activeSideTab==='marks')loadBookmarks();updateBookmarkButton();}).observe(title,{childList:true,characterData:true,subtree:true});updateBookmarkButton();}
  if(window.pywebview?.api)install();else window.addEventListener('pywebviewready',install,{once:true});
})();
