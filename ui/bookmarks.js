/* Heshmat Bookmarks — loaded into the existing Reading workspace. */
(() => {
  if (window.__heshmatBookmarksInstalled) return;
  window.__heshmatBookmarksInstalled = true;

  const $ = (id) => document.getElementById(id);
  let cachedBookId = null;
  let cachedBookmarks = [];
  let activeSideTab = 'contents';

  const style = document.createElement('style');
  style.textContent = `
    #bookmarkToggle{height:32px;min-width:34px;padding:0 10px;display:inline-flex;align-items:center;justify-content:center;gap:6px;border:1px solid var(--line);border-radius:6px;background:transparent;color:var(--muted);font:11px 'Segoe UI',Arial,sans-serif;cursor:pointer;transition:background .15s,color .15s,border-color .15s}
    #bookmarkToggle:hover{background:var(--green2);color:var(--green);border-color:var(--line2)}
    #bookmarkToggle.is-bookmarked{color:var(--green);background:var(--green2)}
    #bookmarkToggle svg{width:15px;height:15px;fill:none;stroke:currentColor;stroke-width:1.7;stroke-linecap:round;stroke-linejoin:round}
    .bookmark-panel{padding-top:2px}
    .bookmark-panel[hidden],.bookmark-panel .bookmark-empty[hidden]{display:none!important}
    .bookmark-heading{display:flex;align-items:center;justify-content:space-between;margin:0 0 12px;color:var(--ink);font-size:11px;font-weight:600}
    .bookmark-count{font-size:9px;color:var(--muted);font-weight:400}
    .bookmark-list{display:flex;flex-direction:column;gap:6px}
    .bookmark-row{display:flex;align-items:center;gap:7px;padding:9px 7px;border:1px solid var(--line);border-radius:6px;background:var(--panel);min-width:0}
    .bookmark-open{display:flex;align-items:flex-start;gap:8px;flex:1;min-width:0;padding:0;border:0;background:transparent;color:var(--ink);text-align:left;cursor:pointer}
    .bookmark-open:hover .bookmark-name{color:var(--green)}
    .bookmark-mark{width:14px;height:17px;flex:0 0 14px;margin-top:1px;color:var(--green)}
    .bookmark-mark svg{width:14px;height:17px;fill:none;stroke:currentColor;stroke-width:1.6;stroke-linecap:round;stroke-linejoin:round}
    .bookmark-meta{min-width:0;display:block}
    .bookmark-name{display:block;font-size:10px;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
    .bookmark-page{display:block;margin-top:3px;color:var(--muted);font-size:9px}
    .bookmark-action{width:25px;height:25px;flex:0 0 25px;border:0;border-radius:4px;background:transparent;color:var(--muted);font-size:12px;cursor:pointer}
    .bookmark-action:hover{background:var(--green2);color:var(--green)}
    .bookmark-empty{padding:24px 12px;text-align:center;border:1px dashed var(--line2);border-radius:6px;color:var(--muted);font-size:10px;line-height:1.6}
    .bookmark-hint{margin:0 0 12px;color:var(--muted);font-size:9px;line-height:1.5}
    .darkmode .bookmark-row{background:#252a2f}
    .sepiaMode .bookmark-row{background:#f7eddd}
    @media(max-width:900px){#bookmarkToggle{font-size:0;min-width:32px;padding:0}}
  `;
  document.head.append(style);

  let currentContext = null;
  function notify(message) {
    const node = $('toast');
    if (!node) return;
    node.textContent = message;
    node.hidden = false;
    clearTimeout(window.__heshmatBookmarkToastTimer);
    window.__heshmatBookmarkToastTimer = setTimeout(() => { node.hidden = true; }, 3200);
  }
  function api(name, ...args) {
    if (window.pywebview && window.pywebview.api && typeof window.pywebview.api[name] === 'function') {
      return window.pywebview.api[name](...args);
    }
    return Promise.reject(new Error('Desktop bridge is not ready yet.'));
  }
  async function getContext() {
    const result = await api('get_bookmark_context');
    if (!result.ok) return null;
    currentContext = result;
    return result;
  }

  function makeBookmarkButton() {
    const tools = document.querySelector('.readingtools');
    if (!tools || $('bookmarkToggle')) return;
    const button = document.createElement('button');
    button.id = 'bookmarkToggle';
    button.type = 'button';
    button.title = 'Add bookmark for this page';
    button.setAttribute('aria-label', button.title);
    button.innerHTML = '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M5 3.5h10v13l-5-3.2-5 3.2z"/></svg><span>Bookmark</span>';
    button.addEventListener('click', toggleCurrentBookmark);
    const themeGroup = $('readerThemes');
    tools.insertBefore(button, themeGroup || tools.firstChild);
  }

  function setupSidePanel() {
    const panel = document.querySelector('.sidepanel');
    const tabs = panel?.querySelector('.tabs');
    const inner = panel?.querySelector('.sideinner');
    if (!tabs || !inner || $('marksPanel')) return;

    const oldButtons = [...tabs.querySelectorAll('button')];
    oldButtons.forEach((button, index) => {
      button.dataset.sideTab = ['contents', 'marks', 'notes'][index] || 'contents';
      button.type = 'button';
    });
    const contents = document.createElement('div');
    contents.id = 'contentsPanel';
    while (inner.firstChild) contents.append(inner.firstChild);
    inner.append(contents);

    const marks = document.createElement('section');
    marks.id = 'marksPanel';
    marks.className = 'bookmark-panel';
    marks.hidden = true;
    marks.innerHTML = '<div class="bookmark-heading"><span>Bookmarks</span><span class="bookmark-count" id="bookmarkCount">0</span></div><p class="bookmark-hint">Saved pages in this book. Select a bookmark to return to its page.</p><div class="bookmark-list" id="bookmarkList"></div><div class="bookmark-empty" id="bookmarkEmpty">Open a book and add a bookmark to keep a page here.</div>';
    inner.append(marks);

    const notes = document.createElement('section');
    notes.id = 'notesPanel';
    notes.className = 'bookmark-panel';
    notes.hidden = true;
    notes.innerHTML = '<div class="bookmark-heading">Notes</div><div class="bookmark-empty">Notes will be connected in a later stage.</div>';
    inner.append(notes);

    tabs.addEventListener('click', (event) => {
      const button = event.target.closest('button[data-side-tab]');
      if (!button) return;
      setSideTab(button.dataset.sideTab);
    });
    setSideTab('contents');
  }

  function setSideTab(name) {
    activeSideTab = name;
    document.querySelectorAll('.sidepanel .tabs button[data-side-tab]').forEach((button) => {
      const selected = button.dataset.sideTab === name;
      button.classList.toggle('active', selected);
      button.setAttribute('aria-selected', String(selected));
    });
    if ($('contentsPanel')) $('contentsPanel').hidden = name !== 'contents';
    if ($('marksPanel')) $('marksPanel').hidden = name !== 'marks';
    if ($('notesPanel')) $('notesPanel').hidden = name !== 'notes';
    if (name === 'marks') loadBookmarks();
  }

  function renderBookmarks(items) {
    const list = $('bookmarkList');
    if (!list) return;
    list.replaceChildren();
    const sorted = [...items].sort((a, b) => Number(a.page) - Number(b.page));
    $('bookmarkCount').textContent = String(sorted.length);
    $('bookmarkEmpty').hidden = sorted.length > 0;
    sorted.forEach((item) => {
      const row = document.createElement('div');
      row.className = 'bookmark-row';
      const open = document.createElement('button');
      open.type = 'button';
      open.className = 'bookmark-open';
      open.title = `Go to page ${Number(item.page) + 1}`;
      const icon = document.createElement('span');
      icon.className = 'bookmark-mark';
      icon.innerHTML = '<svg viewBox="0 0 16 19" aria-hidden="true"><path d="M3 2.5h10v14l-5-3.1-5 3.1z"/></svg>';
      const meta = document.createElement('span');
      meta.className = 'bookmark-meta';
      const title = document.createElement('span');
      title.className = 'bookmark-name';
      title.textContent = item.title || `Page ${Number(item.page) + 1}`;
      const page = document.createElement('span');
      page.className = 'bookmark-page';
      page.textContent = `Page ${Number(item.page) + 1}`;
      meta.append(title, page);
      open.append(icon, meta);
      open.addEventListener('click', async () => {
        try {
          document.querySelector('.nav[data-page="reading"]')?.click();
          const pageInput = $('pageInput');
          const goButton = $('goPage');
          if (pageInput && goButton) {
            pageInput.value = Number(item.page) + 1;
            goButton.click();
          }
        } catch (error) { notify(error.message || 'Could not open this page.'); }
      });
      const rename = document.createElement('button');
      rename.type = 'button';
      rename.className = 'bookmark-action';
      rename.title = 'Rename bookmark';
      rename.setAttribute('aria-label', 'Rename bookmark');
      rename.textContent = '✎';
      rename.addEventListener('click', async () => {
        const next = window.prompt('Bookmark title:', item.title || `Page ${Number(item.page) + 1}`);
        if (next === null) return;
        try {
          const result = await api('rename_bookmark', cachedBookId, item.id, next);
          if (!result.ok) throw new Error(result.error || 'Could not rename bookmark.');
          await loadBookmarks();
          notify('Bookmark renamed.');
        } catch (error) { notify(error.message); }
      });
      const remove = document.createElement('button');
      remove.type = 'button';
      remove.className = 'bookmark-action';
      remove.title = 'Remove bookmark';
      remove.setAttribute('aria-label', 'Remove bookmark');
      remove.textContent = '×';
      remove.addEventListener('click', async () => {
        try {
          const result = await api('remove_bookmark', cachedBookId, item.id);
          if (!result.ok) throw new Error(result.error || 'Could not remove bookmark.');
          await loadBookmarks();
          await updateBookmarkButton();
          notify('Bookmark removed.');
        } catch (error) { notify(error.message); }
      });
      row.append(open, rename, remove);
      list.append(row);
    });
  }

  async function loadBookmarks() {
    let context = null;
    try { context = await getContext(); } catch (_) {}
    const bookId = context?.book_id || null;
    cachedBookId = bookId;
    if (!bookId) {
      cachedBookmarks = [];
      renderBookmarks([]);
      return;
    }
    try {
      const result = await api('get_bookmarks', bookId);
      if (!result.ok) throw new Error(result.error || 'Could not load bookmarks.');
      if (cachedBookId !== bookId) return;
      cachedBookmarks = result.bookmarks || [];
      renderBookmarks(cachedBookmarks);
      await updateBookmarkButton();
    } catch (error) {
      notify(error.message || 'Could not load bookmarks.');
    }
  }

  async function updateBookmarkButton() {
    const button = $('bookmarkToggle');
    if (!button) return;
    let context = null;
    try { context = await getContext(); } catch (_) {}
    const bookId = context?.book_id || null;
    const page = Number(context?.page || 0);
    if (!bookId) {
      button.disabled = true;
      button.classList.remove('is-bookmarked');
      button.querySelector('span').textContent = 'Bookmark';
      return;
    }
    button.disabled = false;
    if (cachedBookId !== bookId) {
      try {
        const result = await api('get_bookmarks', bookId);
        cachedBookId = bookId;
        cachedBookmarks = result.ok ? (result.bookmarks || []) : [];
      } catch (_) { cachedBookmarks = []; }
    }
    const exists = cachedBookmarks.some((item) => Number(item.page) === page);
    button.classList.toggle('is-bookmarked', exists);
    button.querySelector('span').textContent = exists ? 'Bookmarked' : 'Bookmark';
    button.title = exists ? 'Remove bookmark for this page' : 'Add bookmark for this page';
    button.setAttribute('aria-label', button.title);
  }

  async function toggleCurrentBookmark() {
    let context = null;
    try { context = await getContext(); } catch (_) {}
    const bookId = context?.book_id || null;
    if (!bookId) { notify('Open a book first.'); return; }
    const page = Number(context.page || 0);
    try {
      if (cachedBookId !== bookId) await loadBookmarks();
      const existing = cachedBookmarks.find((item) => Number(item.page) === page);
      if (existing) {
        const result = await api('remove_bookmark', bookId, existing.id);
        if (!result.ok) throw new Error(result.error || 'Could not remove bookmark.');
        notify('Bookmark removed.');
      } else {
        const result = await api('add_bookmark', bookId, page, `Page ${page + 1}`);
        if (!result.ok) throw new Error(result.error || 'Could not add bookmark.');
        notify('Bookmark added.');
      }
      await loadBookmarks();
    } catch (error) { notify(error.message || 'Bookmark action failed.'); }
  }

  function install() {
    makeBookmarkButton();
    setupSidePanel();
    const pageLabel = $('pageCountLabel');
    if (pageLabel) new MutationObserver(() => updateBookmarkButton()).observe(pageLabel, { childList: true, characterData: true, subtree: true });
    const title = $('readingTitle');
    if (title) new MutationObserver(() => {
      if (activeSideTab === 'marks') loadBookmarks();
      updateBookmarkButton();
    }).observe(title, { childList: true, characterData: true, subtree: true });
    updateBookmarkButton();
  }

  if (window.pywebview && window.pywebview.api) install();
  else window.addEventListener('pywebviewready', install, { once: true });
})();
