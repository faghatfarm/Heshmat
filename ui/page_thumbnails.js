(() => {
  const counter = document.getElementById('pageCountLabel');
  if (!counter) return;

  const style = document.createElement('style');
  style.textContent = `
    #pageCountLabel { cursor:pointer; user-select:none; }
    #pageCountLabel:hover { color:var(--green, #39866b); }
    .page-thumbnails-panel {
      position:fixed; z-index:1000; left:50%; top:50%; transform:translate(-50%,-50%);
      width:min(940px, calc(100vw - 48px)); height:min(860px, calc(100vh - 64px));
      min-height:300px; display:flex; flex-direction:column; min-width:0; min-height:0;
      overflow:hidden; color:var(--ink, var(--text, #242824));
      background:var(--panel, #fff); border:1px solid var(--line, #dfe5df);
      border-radius:14px; box-shadow:0 18px 56px rgba(0,0,0,.28);
    }
    .page-thumbnails-head { display:flex; align-items:center; justify-content:space-between;
      flex:0 0 auto; padding:15px 20px; border-bottom:1px solid var(--line, #dfe5df); }
    .page-thumbnails-head strong { font-size:15px; }
    .page-thumbnails-head button { border:0; background:transparent; color:inherit;
      cursor:pointer; font-size:24px; line-height:1; padding:2px 7px; border-radius:5px; }
    .page-thumbnails-head button:hover { background:var(--green2, rgba(80,140,110,.12)); }
    .page-thumbnails-hint { flex:0 0 auto; padding:9px 20px; color:var(--muted, #777);
      font-size:11px; border-bottom:1px solid var(--line, #dfe5df); }
    .page-thumbnails-scroll {
      display:block; flex:1 1 0%; min-height:0; min-width:0; overflow-x:hidden; overflow-y:auto;
      padding:16px 20px 20px; overscroll-behavior:contain; scrollbar-width:thin;
      scrollbar-color:color-mix(in srgb,var(--muted,#887f73) 42%,transparent) transparent;
    }
    .page-thumbnails-scroll::-webkit-scrollbar { width:9px; height:9px; }
    .page-thumbnails-scroll::-webkit-scrollbar-track { background:transparent; border-radius:8px; margin:5px; }
    .page-thumbnails-scroll::-webkit-scrollbar-thumb {
      background:color-mix(in srgb,var(--muted,#887f73) 38%,transparent);
      border:2px solid transparent; background-clip:padding-box; border-radius:8px;
    }
    .page-thumbnails-scroll::-webkit-scrollbar-thumb:hover {
      background:color-mix(in srgb,var(--green,#185c4b) 58%,transparent);
      border:2px solid transparent; background-clip:padding-box;
    }
    .page-thumbnails-grid {
      display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); align-items:start;
      gap:18px; width:100%; min-height:100%;
    }
    .page-thumbnail {
      display:flex; flex-direction:column; align-items:stretch; min-width:0; width:100%;
      border:1px solid var(--line, #dfe5df); border-radius:9px; padding:10px;
      background:var(--paper, var(--panel, #fff)); color:inherit; cursor:pointer;
      text-align:center; transition:border-color .12s,background .12s,box-shadow .12s;
    }
    .page-thumbnail:hover { border-color:var(--green, #39866b); box-shadow:0 2px 10px rgba(0,0,0,.08); }
    .page-thumbnail.active { border:2px solid var(--green, #39866b); padding:9px;
      background:var(--green2, rgba(80,140,110,.10)); }
    .page-thumbnail img {
      display:block; width:100%; height:clamp(230px, 34vh, 360px); object-fit:contain;
      background:var(--bg, #f0f0ed); border:1px solid var(--line, #dfe5df); border-radius:4px;
    }
    .page-thumbnail span { display:block; margin-top:8px; font-size:12px; font-weight:600; }
    .page-thumbnails-status { grid-column:1/-1; padding:22px; text-align:center;
      color:var(--muted, #777); font-size:12px; }
    @media(max-width:700px) {
      .page-thumbnails-panel { width:calc(100vw - 24px); height:calc(100vh - 32px); }
      .page-thumbnails-grid { grid-template-columns:repeat(2,minmax(0,1fr)); gap:12px; }
      .page-thumbnails-scroll { padding:12px; }
      .page-thumbnail { padding:7px; }
      .page-thumbnail img { height:clamp(190px, 30vh, 280px); }
    }
    @media(max-width:420px) { .page-thumbnails-grid { grid-template-columns:1fr; } }
  `;
  document.head.append(style);

  let panel = null;
  let scrollArea = null;
  let grid = null;
  let firstLoaded = 0;
  let lastLoaded = 0;
  let totalPages = 0;
  let loadingBefore = false;
  let loadingAfter = false;
  let observer = null;

  function activePageIndex() {
    const match = counter.textContent.match(/Page\s+(\d+)\s*\//i);
    return match ? Math.max(0, Number(match[1]) - 1) : 0;
  }

  function markActivePage() {
    if (!grid) return;
    const active = activePageIndex();
    grid.querySelectorAll('.page-thumbnail').forEach(button => {
      const selected = Number(button.dataset.page) === active;
      button.classList.toggle('active', selected);
      if (selected) button.setAttribute('aria-current', 'page');
      else button.removeAttribute('aria-current');
    });
  }

  function makeThumbnail(item) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'page-thumbnail';
    button.dataset.page = String(item.page);
    button.setAttribute('aria-label', `Go to page ${item.page + 1}`);
    const image = document.createElement('img');
    image.alt = `Preview of page ${item.page + 1}`;
    image.loading = 'lazy';
    image.src = 'data:image/png;base64,' + item.image;
    const number = document.createElement('span');
    number.textContent = `Page ${item.page + 1}`;
    button.append(image, number);
    button.addEventListener('click', () => {
      if (typeof goToPage === 'function') {
        goToPage(item.page + 1);
        closePanel();
      }
    });
    return button;
  }

  async function requestBatch(start, prepend = false) {
    if (!window.pywebview?.api?.get_page_thumbnails) {
      showStatus('The PDF reader connection is not ready yet.');
      return null;
    }
    const result = await window.pywebview.api.get_page_thumbnails(start, 12);
    if (!result?.ok) throw new Error(result?.error || 'Could not load page thumbnails.');
    totalPages = result.page_count;
    grid.querySelector('.page-thumbnails-status')?.remove();
    const fragment = document.createDocumentFragment();
    (result.pages || []).forEach(item => fragment.append(makeThumbnail(item)));
    if (prepend) grid.prepend(fragment);
    else grid.append(fragment);
    if (result.pages?.length) {
      firstLoaded = Math.min(firstLoaded, result.start);
      lastLoaded = Math.max(lastLoaded, result.start + result.pages.length);
    }
    markActivePage();
    return result;
  }

  function showStatus(message) {
    if (!grid) return;
    grid.innerHTML = '';
    const status = document.createElement('div');
    status.className = 'page-thumbnails-status';
    status.textContent = message;
    grid.append(status);
  }

  async function loadPrevious() {
    if (loadingBefore || firstLoaded <= 0) return;
    loadingBefore = true;
    const oldHeight = scrollArea.scrollHeight;
    const oldTop = scrollArea.scrollTop;
    try {
      await requestBatch(Math.max(0, firstLoaded - 12), true);
      scrollArea.scrollTop = oldTop + (scrollArea.scrollHeight - oldHeight);
    } catch (error) {
      showStatus(error.message);
    } finally {
      loadingBefore = false;
    }
  }

  async function loadNext() {
    if (loadingAfter || lastLoaded >= totalPages) return;
    loadingAfter = true;
    try {
      await requestBatch(lastLoaded, false);
    } catch (error) {
      showStatus(error.message);
    } finally {
      loadingAfter = false;
    }
  }

  function handleScroll() {
    if (!scrollArea) return;
    if (scrollArea.scrollTop < 90) loadPrevious();
    if (scrollArea.scrollTop + scrollArea.clientHeight >= scrollArea.scrollHeight - 140) loadNext();
  }

  function closePanel() {
    if (observer) observer.disconnect();
    observer = null;
    panel?.remove();
    panel = null;
    scrollArea = null;
    grid = null;
    loadingBefore = false;
    loadingAfter = false;
  }

  async function openPanel() {
    if (panel) {
      closePanel();
      return;
    }
    panel = document.createElement('section');
    panel.className = 'page-thumbnails-panel';
    panel.setAttribute('aria-label', 'PDF page thumbnails');

    const header = document.createElement('div');
    header.className = 'page-thumbnails-head';
    const title = document.createElement('strong');
    title.textContent = 'Page thumbnails';
    const close = document.createElement('button');
    close.type = 'button';
    close.setAttribute('aria-label', 'Close thumbnails');
    close.textContent = '×';
    close.addEventListener('click', closePanel);
    header.append(title, close);

    const hint = document.createElement('div');
    hint.className = 'page-thumbnails-hint';
    hint.textContent = 'Select a page to jump directly to it. Scroll to load more pages.';
    scrollArea = document.createElement('div');
    scrollArea.className = 'page-thumbnails-scroll';
    grid = document.createElement('div');
    grid.className = 'page-thumbnails-grid';
    scrollArea.append(grid);
    panel.append(header, hint, scrollArea);
    document.body.append(panel);

    const current = activePageIndex();
    firstLoaded = Math.max(0, current - 5);
    lastLoaded = firstLoaded;
    totalPages = Number((counter.textContent.match(/\/\s*(\d+)/) || [])[1] || 0);
    showStatus('Loading thumbnails…');
    scrollArea.addEventListener('scroll', handleScroll, { passive:true });

    try {
      await requestBatch(firstLoaded, false);
      const selected = grid.querySelector(`[data-page="${current}"]`);
      if (selected) selected.scrollIntoView({ block:'center' });
      // If the initial range does not fill the viewport, continue loading until
      // there is enough content to scroll or the document's final page is reached.
      if (scrollArea.scrollHeight <= scrollArea.clientHeight + 4) await loadNext();
    } catch (error) {
      showStatus(error.message);
    }

    observer = new MutationObserver(markActivePage);
    observer.observe(counter, { childList:true, characterData:true, subtree:true });
  }

  counter.setAttribute('role', 'button');
  counter.setAttribute('tabindex', '0');
  counter.setAttribute('aria-label', 'Show page thumbnails');
  counter.title = 'Click to browse page thumbnails';
  counter.addEventListener('click', openPanel);
  counter.addEventListener('keydown', event => {
    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault();
      openPanel();
    }
  });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && panel) closePanel();
  });
})();
