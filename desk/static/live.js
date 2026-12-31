// Refresh a request page while its work runs. Opened sections stay open.
const every = 4000;
async function update() {
  const live = document.querySelector('[data-live]');
  if (!live) return;
  try {
    if (!document.hidden) {
      const response = await fetch(location.href, { cache: 'no-store' });
      if (response.redirected) {
        location.reload(); // The session ended.
        return;
      }
      const page = new DOMParser().parseFromString(await response.text(), 'text/html');
      const next = response.ok && page.querySelector('#request');
      if (next && next.dataset.version !== live.dataset.version) {
        for (const item of live.querySelectorAll('details[open][id]')) {
          next.querySelector('#' + item.id)?.setAttribute('open', '');
        }
        live.replaceWith(next);
      }
    }
  } catch {
    // The next attempt may succeed.
  }
  setTimeout(update, every);
}
setTimeout(update, every);
