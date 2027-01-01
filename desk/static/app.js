// The one page. The server decides what it shows, and this keeps it live.
const $ = (id) => document.getElementById(id);
const body = document.body;
const csrf = document.querySelector('[name=csrfmiddlewaretoken]').value;
const words = $('words');
const steps = $('steps');
const screen_ = $('screen');
let now = JSON.parse($('now').textContent);

// ——— The text box: one place to write, with one meaning at a time.
const USES = {
  start: ['اكتب المطلوب منه', 'ابدأ'],
  tell: ['وجّهه وهو شغال', 'قوله'],
  answer: ['جاوبه على سؤاله', 'جاوب'],
  correct: ['عايز تعديل؟ قوله يغيّر إيه', 'صحّح له'],
};
const key = (data) => [data.mode, data.mission, data.move].join(':');
let written = null; // The situation in which the owner began to write.
let sending = false;
function showBox() {
  const fits = !written || key(written) === key(now);
  const use = written && !fits ? written : now;
  $('say').hidden = !now.mode;
  $('moved').hidden = fits;
  if (!now.mode) return;
  const [label, action] = USES[use.mode];
  $('sayLabel').textContent = label;
  $('saySend').textContent = sending ? 'لحظة…' : action;
  $('saySend').disabled = sending || !fits || !words.value.trim();
  $('teach').hidden = use.mode === 'start';
  $('lesson').hidden = !$('remember').checked;
}
words.oninput = () => {
  written = words.value.trim() ? (written ?? now) : null;
  $('problem').textContent = '';
  showBox();
};
$('keepWords').onclick = () => {
  written = now;
  showBox();
  words.focus();
};
$('remember').onchange = () => {
  if ($('remember').checked && !$('lesson').value) $('lesson').value = words.value.trim();
  showBox();
  if ($('remember').checked) $('lesson').focus();
};
words.onkeydown = (event) => {
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    if (!$('saySend').disabled) $('say').requestSubmit();
  }
};
$('say').onsubmit = async (event) => {
  event.preventDefault();
  if ($('saySend').disabled) return;
  const lesson = now.mode !== 'start' && $('remember').checked ? $('lesson').value : '';
  const data = { text: words.value, lesson };
  if (await act(written.mode, data, written)) {
    words.value = $('lesson').value = '';
    $('remember').checked = false;
    written = null;
    showBox();
    toEnd();
  }
};

// ——— Decisions.
let order = 0; // An answer that started earlier never replaces a later one.
function signedOut(response) {
  if (!response.redirected) return false;
  location.reload();
  return true;
}
async function act(action, data = {}, about = now) {
  if (sending) return false;
  sending = true;
  $('problem').textContent = '';
  showBox();
  for (const button of screen_.querySelectorAll('button')) button.disabled = true;
  let done = false;
  const turn = ++order;
  try {
    const response = await fetch(body.dataset.act, {
      method: 'POST',
      headers: { 'X-CSRFToken': csrf },
      body: new URLSearchParams({ action, mission: about.mission, move: about.move, ...data }),
    });
    if (signedOut(response)) return false;
    const result = await response.json();
    done = response.ok;
    if (done) show(result, turn);
    else $('problem').textContent = result.error;
  } catch {
    $('problem').textContent = 'مفيش اتصال بنَسَق. جرّب تاني.';
  } finally {
    sending = false;
    for (const button of screen_.querySelectorAll('button')) button.disabled = false;
    showBox();
    if (!done) refresh();
  }
  return done;
}
screen_.onclick = (event) => {
  const button = event.target.closest('button');
  if (!button) return;
  // The decision is about what is on the screen, even if something newer just arrived.
  const shown = button.closest('[data-mission]')?.dataset;
  if (button.dataset.act) act(button.dataset.act, {}, { mission: shown?.mission ?? now.mission, move: shown?.move ?? now.move });
  if ('write' in button.dataset) words.focus();
  if ('example' in button.dataset) {
    words.value = button.textContent;
    words.dispatchEvent(new Event('input'));
    words.focus();
  }
};

// ——— Live updates. Only what changed is replaced.
function parse(html) {
  const holder = document.createElement('template');
  holder.innerHTML = html;
  return holder.content;
}
function keepOpen(from, to) {
  for (const item of from.querySelectorAll('details[open][id]'))
    to.querySelector('#' + item.id)?.setAttribute('open', '');
}
const drawn = new Map(); // What the server sent for each message.
function showSteps(html) {
  const before = steps.childElementCount;
  const next = [...parse(html).children];
  const ids = new Set(next.map((item) => item.id));
  for (const item of [...steps.children]) if (!ids.has(item.id)) item.remove(), drawn.delete(item.id);
  next.forEach((item, place) => {
    const sent = item.outerHTML;
    const old = steps.children[place];
    if (old?.id === item.id && drawn.get(item.id) === sent) return;
    drawn.set(item.id, sent);
    const current = [...steps.children].find((row) => row.id === item.id);
    if (current) {
      keepOpen(current, item);
      current.remove();
    }
    steps.insertBefore(item, steps.children[place] ?? null);
  });
  if (atEnd) toEnd();
  else if (steps.childElementCount > before) $('newer').hidden = false;
}
let atEnd = true; // Until the owner scrolls up to read.
const toEnd = () => (steps.scrollTop = steps.scrollHeight);
$('newer').onclick = toEnd;
steps.onscroll = () => {
  atEnd = steps.scrollHeight - steps.scrollTop - steps.clientHeight < 60;
  if (atEnd) $('newer').hidden = true;
};
// The text box grows and fonts arrive late. Both would hide the newest message.
new ResizeObserver(() => atEnd && toEnd()).observe(steps);
document.fonts.ready.then(() => atEnd && toEnd());
let shownScreen, shownState;
async function showScreen(data, turn) {
  if (data.screen === shownScreen) return;
  const next = parse(data.screen);
  // Load the new picture first, so the screen never flashes.
  const picture = next.querySelector('.shot img');
  if (picture && shownScreen) await Object.assign(new Image(), { src: picture.src }).decode().catch(() => {});
  if (turn < order) return;
  const same = shownState === data.state;
  if (same) keepOpen(screen_, next);
  screen_.replaceChildren(next);
  if (!same) screen_.scrollTop = 0;
  shownScreen = data.screen;
  shownState = data.state;
}
const SAID = {
  ask: 'بيسألك سؤال',
  approve: 'مستني موافقتك',
  done: 'خلّص المهمة',
  failed: 'وقف ومحتاج مساعدتك',
};
function show(data, turn) {
  if (turn < order) return;
  const before = now;
  now = data;
  body.dataset.state = data.state;
  showSteps(data.steps);
  showScreen(data, turn);
  showBox();
  const waits = data.state === 'ask' || data.state === 'approve';
  $('calls').hidden = !waits;
  document.title = (waits ? '● مستنيك · ' : '') + name;
  const said = SAID[data.state] ?? '';
  if (before.state !== data.state || before.move !== data.move) $('spoken').textContent = said;
  $('drafts').hidden = !data.drafts;
  $('drafts').textContent = `مسودات للمراجعة · ${data.drafts}`;
}
const name = document.title;
async function refresh() {
  const turn = ++order;
  try {
    const response = await fetch(body.dataset.live, { cache: 'no-store' });
    if (signedOut(response)) return;
    if (response.ok) show(await response.json(), turn);
    if ($('problem').dataset.lost) $('problem').textContent = $('problem').dataset.lost = '';
  } catch {
    if (!$('problem').textContent) {
      $('problem').textContent = 'مفيش اتصال بنَسَق. بحاول تاني.';
      $('problem').dataset.lost = '1';
    }
  }
}
(function poll() {
  setTimeout(
    async () => {
      if (!document.hidden && !sending) await refresh();
      poll();
    },
    now.state === 'active' && !now.paused ? 1500 : 4000,
  );
})();
document.addEventListener('visibilitychange', () => document.hidden || refresh());

// ——— Work or talk. The character loads when it is first needed.
let loaded = false;
function talk(on) {
  $('workPane').hidden = on;
  $('talkPane').hidden = !on;
  $('toWork').setAttribute('aria-pressed', !on);
  $('toTalk').setAttribute('aria-pressed', on);
  if (on && !loaded) {
    loaded = true;
    document.head.append(Object.assign(document.createElement('script'), { src: body.dataset.talk }));
  } else document.dispatchEvent(new Event(on ? 'talk:enter' : 'talk:leave'));
}
if ($('toTalk')) {
  $('toTalk').onclick = () => talk(true);
  $('toWork').onclick = () => talk(false);
}

// ——— The panel shows every other page over this one.
const panel = $('panel');
const inside = $('panelBody').attachShadow({ mode: 'open' });
let address, wanted = 0, watch;
function local(url) {
  return url.origin === location.origin && !/^\/(auth|login|static)\//.test(url.pathname);
}
async function openPanel(target, options = {}) {
  const url = new URL(target, address ?? location.href);
  const mine = ++wanted;
  clearTimeout(watch);
  if (!panel.open) {
    panel.showModal();
    history.pushState({ panel: true }, '');
  }
  if (!options.quiet) panel.setAttribute('aria-busy', 'true');
  try {
    const response = await fetch(url, { cache: 'no-store', ...options, headers: { 'X-Panel': '1' } });
    if (mine !== wanted) return;
    if (response.status === 401) {
      // Idenplane asks for the password again, then comes back to this page.
      location.assign((await response.json()).sign_in);
      return;
    }
    const final = new URL(response.url);
    if (final.pathname === '/login/') return location.reload();
    if (final.pathname === '/') return panel.close();
    const page = new DOMParser().parseFromString(await response.text(), 'text/html');
    const main = page.querySelector('main');
    if (!main) throw Error('page');
    const live = main.querySelector('[data-live]');
    const old = inside.querySelector('[data-version]');
    if (live) watch = setTimeout(() => panel.open && openPanel(address, { quiet: true }), 4000);
    if (options.quiet && main.querySelector('[data-version]')?.dataset.version === old?.dataset.version) return;
    address = final.href;
    const style = Object.assign(document.createElement('link'), { rel: 'stylesheet', href: body.dataset.panelCss });
    if (!inside.querySelector('link')) inside.append(style);
    inside.querySelector('main')?.remove();
    inside.append(main);
    listenTo(main, address);
    const settings = final.pathname.startsWith('/admin/');
    $('panelTitle').textContent = settings ? 'الإعدادات' : 'شغله';
    for (const nav of panel.querySelectorAll('nav')) nav.hidden = (nav.dataset.group === 'settings') !== settings;
    const links = [...panel.querySelectorAll('nav:not([hidden]) a')];
    const best = links
      .filter((a) => final.pathname.startsWith(a.pathname))
      .sort((a, b) => b.pathname.length - a.pathname.length)[0];
    for (const a of links) a === best ? a.setAttribute('aria-current', 'page') : a.removeAttribute('aria-current');
    if (!options.quiet) {
      const mark = (url.hash || final.hash).slice(1);
      const place = mark && inside.getElementById(mark);
      if (place) place.scrollIntoView();
      else $('panelBody').scrollTop = 0;
      const first = main.querySelector('[role=status],[role=alert],.errorlist');
      if (first && options.method) first.scrollIntoView({ block: 'nearest' });
    }
  } catch {
    if (mine !== wanted || options.quiet) return;
    const note = Object.assign(document.createElement('main'), { textContent: 'الصفحة ماتفتحتش. اقفل اللوحة وجرّب تاني.' });
    inside.querySelector('main')?.remove();
    inside.append(note);
  } finally {
    if (mine === wanted) panel.removeAttribute('aria-busy');
  }
}
function follow(event) {
  const link = event.target.closest('a[href]');
  if (!link || event.defaultPrevented || event.ctrlKey || event.metaKey || event.shiftKey || event.button) return;
  // A link inside the panel belongs to the page that it came from.
  const url = new URL(link.getAttribute('href'), link.getRootNode() === inside ? address : location.href);
  if (!local(url) || url.pathname === '/' || link.target || link.hasAttribute('download')) return;
  event.preventDefault();
  openPanel(url.href);
}
document.addEventListener('click', follow);
inside.addEventListener('click', follow);
inside.addEventListener('submit', (event) => {
  event.preventDefault();
  const form = event.target;
  const url = new URL(form.getAttribute('action') || address, address);
  const data = new URLSearchParams(new FormData(form, event.submitter));
  if (form.method === 'get') {
    url.search = data;
    openPanel(url.href);
  } else if (!panel.hasAttribute('aria-busy')) openPanel(url.href, { method: 'POST', body: data });
});
$('closePanel').onclick = () => panel.close();
panel.onclick = (event) => {
  if (event.target === panel) panel.close(); // Outside the panel.
};
panel.onclose = () => {
  ++wanted;
  clearTimeout(watch);
  address = undefined;
  inside.querySelector('main')?.remove();
  panel.removeAttribute('aria-busy');
  if (history.state?.panel) history.back();
  refresh(); // Settings may have changed.
};
addEventListener('popstate', () => panel.open && panel.close());

show(now, ++order);
{
  const query = new URLSearchParams(location.search);
  const asked = query.get('panel');
  if (query.has('talk') && $('toTalk')) talk(true);
  if (location.search) history.replaceState(null, '', '/');
  if (asked) {
    const url = new URL(asked, location.href);
    if (local(url) && url.pathname !== '/') openPanel(url.href);
  }
}
