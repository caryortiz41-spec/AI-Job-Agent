'use strict';
(() => {
  // Anchors keep native Enter, click, touch and modified-click behavior.
  document.addEventListener('keydown', event => {
    if (event.key !== ' ' || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    const card = event.target.closest('a.summary-card,a.metric-card');
    if (!card || event.target !== card) return;
    event.preventDefault();
    if (!event.repeat) card.click();
  });
  const toggle = document.getElementById('settings-toggle');
  const menu = document.getElementById('settings-menu');
  if (!toggle || !menu) return;
  const links = () => Array.from(menu.querySelectorAll('a'));
  function close(restoreFocus = false) {
    const focusWasInside = menu.contains(document.activeElement);
    menu.hidden = true; toggle.setAttribute('aria-expanded', 'false');
    if (restoreFocus || focusWasInside) toggle.focus();
  }
  function open() {
    menu.hidden = false; toggle.setAttribute('aria-expanded', 'true'); links()[0]?.focus();
  }
  toggle.addEventListener('click', () => menu.hidden ? open() : close(true));
  toggle.addEventListener('keydown', event => {
    if (event.key === 'ArrowDown') { event.preventDefault(); open(); }
    if (event.key === 'Escape') { event.preventDefault(); close(true); }
  });
  menu.addEventListener('keydown', event => {
    const items = links(); const index = items.indexOf(document.activeElement);
    if (event.key === 'Escape') { event.preventDefault(); close(true); }
    if (['ArrowDown','ArrowUp','Home','End'].includes(event.key)) {
      event.preventDefault();
      const next = event.key === 'Home' ? 0 : event.key === 'End' ? items.length-1 : (index + (event.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length;
      items[next]?.focus();
    }
  });
  document.addEventListener('click', event => { if (!event.target.closest('.settings-dropdown')) close(); });
  document.addEventListener('focusin', event => { if (!event.target.closest('.settings-dropdown')) close(); });
  menu.addEventListener('click', event => { if (event.target.closest('a')) close(); });
})();

// The visible Update View button remains available without JavaScript.
(() => {
  const size = document.getElementById('jobs-page-size');
  size?.addEventListener('change', () => size.form.requestSubmit());
})();
