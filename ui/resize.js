// Invisible resize handles for the frameless window. No visual change to the UI.
(() => {
  const style = document.createElement('style');
  style.textContent = `
.rz{position:fixed;z-index:2147483647;user-select:none;touch-action:none}
.rz-n,.rz-s{left:10px;right:10px;height:5px;cursor:ns-resize}
.rz-e,.rz-w{top:10px;bottom:10px;width:5px;cursor:ew-resize}
.rz-ne,.rz-nw,.rz-se,.rz-sw{width:10px;height:10px}
.rz-nw,.rz-se{cursor:nwse-resize}.rz-ne,.rz-sw{cursor:nesw-resize}
.rz-n,.rz-ne,.rz-nw{top:0}.rz-s,.rz-se,.rz-sw{bottom:0}
.rz-w,.rz-nw,.rz-sw{left:0}.rz-e,.rz-ne,.rz-se{right:0}
.rz-off .rz{display:none}`;
  document.head.append(style);
  for (const edge of ['n', 's', 'e', 'w', 'ne', 'nw', 'se', 'sw']) {
    const handle = document.createElement('div');
    handle.className = 'rz rz-' + edge;
    handle.addEventListener('mousedown', event => {
      event.preventDefault();
      event.stopPropagation();
      if (event.button !== 0 || !window.pywebview?.api?.start_resize) return;
      window.pywebview.api.start_resize(edge).catch(console.error);
    });
    document.body.append(handle);
  }
  // Hide the handles while the window is maximized. app.js reports the real window
  // state (data-maximized); the size comparison is only a fallback until it is known.
  const sync = () => {
    const known = document.documentElement.dataset.maximized;
    document.documentElement.classList.toggle('rz-off', known !== undefined
      ? known === '1'
      : window.innerWidth >= screen.availWidth && window.innerHeight >= screen.availHeight);
  };
  window.addEventListener('resize', sync);
  sync();
})();
