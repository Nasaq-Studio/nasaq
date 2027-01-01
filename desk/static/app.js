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
  start: ['اكتبلي عايزني أعمل إيه…', 'ابدأ'],
  tell: ['وجّهني وأنا شغّال…', 'ابعت التوجيه'],
  answer: ['اكتب إجابتك…', 'ابعت الإجابة'],
  code: ['اكتب الكود اللي وصلك…', 'ابعت الكود'],
  correct: ['عايزني أغيّر إيه؟', 'ابعت التعديل'],
};
const key = (data) => [data.mode, data.mission, data.move].join(':');
let written = null; // The situation in which the owner began to write.
let sending = false;
let editing = false; // The owner asked to change what waits for approval.
function showBox() {
  // A sign-in code is never kept for another question.
  if (written?.mode === 'code' && key(written) !== key(now)) {
    words.value = '';
    written = null;
  }
  const fits = !written || key(written) === key(now);
  const use = written && !fits ? written : now;
  // Approving and reading a result need no writing, until the owner asks for it.
  const quiet = body.dataset.state === 'approve' ? !editing : ['done', 'failed'].includes(body.dataset.state);
  $('say').hidden = !now.mode || quiet;
  $('moved').hidden = fits;
  if (!now.mode) return;
  const [label, action] = USES[use.mode];
  words.placeholder = label;
  words.setAttribute('aria-label', label);
  $('saySend').title = action;
  $('saySend').setAttribute('aria-label', action);
  $('saySend').toggleAttribute('aria-busy', sending);
  $('saySend').disabled = sending || !fits || !words.value.trim();
  $('teach').hidden = ['start', 'code'].includes(use.mode);
  if ($('where')) $('where').hidden = use.mode !== 'start';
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
  editing = false;
  const lesson = !['start', 'code'].includes(now.mode) && $('remember').checked ? $('lesson').value : '';
  const data = { text: words.value, lesson };
  if ($('start-site')) data.site = $('start-site').value;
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
const decisions = () => $('workPane').querySelectorAll('[data-act],[data-sure],[data-write]');
async function act(action, data = {}, about = now) {
  if (sending) return false;
  sending = true;
  $('problem').textContent = '';
  showBox();
  for (const button of decisions()) button.disabled = true;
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
    for (const button of decisions()) button.disabled = false;
    showBox();
    if (!done) refresh();
  }
  return done;
}
let cancelling;
$('workPane').onclick = (event) => {
  const button = event.target.closest('button');
  if (!button) return;
  // The decision is about what is on the screen, even if something newer just arrived.
  const shown = button.closest('[data-mission]')?.dataset;
  const about = { mission: shown?.mission ?? now.mission, move: shown?.move ?? now.move };
  const always = button.dataset.act === 'approve' && $('head').querySelector('[data-always]')?.checked;
  const extra = button.dataset.text ? { text: button.dataset.text } : always ? { always: 1 } : {};
  if (button.dataset.act) act(button.dataset.act, extra, about);
  if ('sure' in button.dataset) {
    cancelling = about;
    $('sure').showModal();
  }
  if ('write' in button.dataset) {
    editing = true;
    showBox();
    place();
    words.focus();
  }
  if ('new' in button.dataset) rest();
  if (button.dataset.example) suggest(button.dataset.example);
};
$('sureYes').onclick = () => {
  $('sure').close();
  act('cancel', {}, cancelling);
};
$('sureNo').onclick = () => $('sure').close();
function suggest(text) {
  words.value = text;
  words.dispatchEvent(new Event('input'));
  words.focus();
}
// A finished mission leaves the desk when the owner has read it.
const RESTED = 'nasaq.rested';
let rested = localStorage.getItem(RESTED);
function rest() {
  localStorage.setItem(RESTED, (rested = String(now.last)));
  show(now, ++order);
  words.focus();
}
const resting = (data) =>
  ['idle', 'cancelled'].includes(data.state) ||
  (['done', 'failed'].includes(data.state) && rested === String(data.last));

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
function showHead(html) {
  if ($('head').dataset.sent === html) return;
  $('head').dataset.sent = html;
  $('head').innerHTML = html;
}
async function showScreen(data, turn) {
  if (data.screen === shownScreen) return;
  const next = parse(data.screen);
  // Load the new picture first, so the screen never flashes.
  const picture = next.querySelector('.shot img');
  if (picture && shownScreen) await Object.assign(new Image(), { src: picture.src }).decode().catch(() => {});
  if (turn < order) return;
  const same = shownState === body.dataset.state;
  if (same) keepOpen(screen_, next);
  screen_.classList.toggle('fresh', !same); // Only a new situation makes an entrance.
  screen_.replaceChildren(next);
  if (!same) screen_.scrollTop = 0;
  shownScreen = data.screen;
  shownState = body.dataset.state;
  place();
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
  const home = resting(data);
  const state = home ? 'idle' : data.state;
  if (state !== body.dataset.state || before.move !== data.move) editing = false;
  body.dataset.state = state;
  body.classList.toggle('paused', data.paused);
  showSteps(home ? '' : data.steps);
  showHead(home ? data.home : data.head);
  showScreen(home ? { ...data, screen: data.examples } : data, turn);
  window.nasaq?.wear(data.look.files);
  if (data.look.making?.state === 'fitting') makeLook(data.look.making);
  place();
  showBox();
  const waits = data.state === 'ask' || data.state === 'approve';
  $('calls').hidden = !waits;
  document.title = (waits ? '● مستنيك · ' : '') + name;
  const said = SAID[data.state] ?? '';
  if (before.state !== data.state || before.move !== data.move || before.last !== data.last) {
    $('spoken').textContent = said;
    alertOwner(said);
  }
  if (data.notice > (before.notice || 0) && data.notice_text) {
    $('spoken').textContent = data.notice_text;
    alertOwner(data.notice_text);
  }
  $('drafts').hidden = !data.drafts;
  $('drafts').textContent = data.drafts;
  $('drafts').title = `مسودات للمراجعة: ${data.drafts}`;
}
const name = document.title;

// ——— A notice from the browser when he needs the owner and the page is not in view.
const ALERTS = 'nasaq.alerts';
const alerting = () =>
  'Notification' in window && Notification.permission === 'granted' && localStorage.getItem(ALERTS) === '1';
function alertOwner(said) {
  if (!said || !document.hidden || !alerting()) return;
  const notice = new Notification(name, { body: said, tag: 'nasaq', dir: 'rtl', lang: 'ar' });
  notice.onclick = () => {
    window.focus();
    view('work');
    notice.close();
  };
}
function showAlerts() {
  const blocked = !('Notification' in window) || Notification.permission === 'denied';
  $('alerts').disabled = blocked;
  $('alerts').setAttribute('aria-pressed', alerting());
  $('alerts').lastElementChild.textContent = blocked
    ? 'التنبيهات مقفولة من المتصفح'
    : alerting()
      ? 'التنبيهات شغالة · دوس تقفلها'
      : 'نبّهني لما يحتاجني';
}
$('alerts').onclick = async () => {
  if (alerting()) localStorage.removeItem(ALERTS);
  else if ((await Notification.requestPermission()) === 'granted') localStorage.setItem(ALERTS, '1');
  showAlerts();
};
showAlerts();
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
      if ((!document.hidden || alerting()) && !sending) await refresh();
      poll();
    },
    now.state === 'active' && !now.paused ? 1500 : 4000,
  );
})();
document.addEventListener('visibilitychange', () => document.hidden || refresh());

// ——— One figure. Each view keeps a seat for it, and it travels there.
function place() {
  const seat = $({ work: 'workPane', talk: 'talkPane', panel: 'panel' }[body.dataset.view]).querySelector('.seat');
  const { left, top, width } = seat.getBoundingClientRect();
  if (!width) return;
  const size = width * (Number(getComputedStyle(seat).getPropertyValue('--zoom')) || 1);
  const figure = document.querySelector('.figure');
  // Beside the other pages it stays in view while they scroll.
  const scrolled = getComputedStyle(figure.parentElement).position === 'fixed' ? 0 : scrollY;
  figure.style.transform =
    `translate3d(${left + (width - size) / 2}px,${top + scrolled}px,0) scale(${size / 700})`;
  window.nasaq?.detail(size / 700);
}
document.addEventListener('figure', place);
const seats = new ResizeObserver(place);
seats.observe($('desk'));
for (const seat of document.querySelectorAll('.seat')) seats.observe(seat);
requestAnimationFrame(() => requestAnimationFrame(() => body.classList.add('travel')));

// ——— The look is fitted to the figure here, whichever view is open.
let making;
function lookTools() {
  lookTools.ready ??= new Promise((done, fail) => {
    const script = document.createElement('script');
    script.src = body.dataset.look;
    script.onload = () => done(window.nasaqLook);
    script.onerror = () => {
      lookTools.ready = undefined;
      fail(Error('مقدرتش أحمّل أدوات الصورة. جرّب تاني.'));
    };
    document.head.append(script);
  });
  return lookTools.ready;
}
async function makeLook(look) {
  if (making === look.id || !window.nasaq) return;
  making = look.id;
  const files = await (await lookTools()).finish(look, csrf).catch(() => null);
  if (files) {
    window.nasaq.wear(files);
    notify('شكلك الجديد جاهز');
  } else making = undefined;
  refresh();
  if (body.dataset.view === 'panel' && address?.endsWith('/admin/look/')) openPanel(address);
}
let quietly;
function notify(text) {
  $('toast').textContent = text;
  $('toast').classList.add('show');
  clearTimeout(quietly);
  quietly = setTimeout(() => $('toast').classList.remove('show'), 3000);
}

// ——— Work, talk, or one of the other pages.
const TABS = { work: 'toWork', talk: 'toTalk' };
function view(next) {
  const before = body.dataset.view;
  if (before === next) return;
  if (before === 'panel') closePanel();
  body.dataset.view = next;
  $('workPane').hidden = next !== 'work';
  if ($('talkPane')) $('talkPane').hidden = next !== 'talk';
  $('panel').hidden = next !== 'panel';
  mark(TABS[next]);
  scrollTo(0, 0);
  place();
  if (before === 'talk') document.dispatchEvent(new Event('talk:leave'));
  if (next === 'talk') document.dispatchEvent(new Event('talk:enter'));
  if (next === 'work') {
    if (atEnd) toEnd();
    refresh();
  }
}
function mark(tab) {
  for (const item of document.querySelectorAll('.top nav > *'))
    item.id === tab ? item.setAttribute('aria-current', 'page') : item.removeAttribute('aria-current');
}
$('home').onclick = $('toWork').onclick = () => view('work');
if ($('toTalk')) $('toTalk').onclick = $('talkInstead').onclick = () => view('talk');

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
  if (body.dataset.view !== 'panel') {
    view('panel');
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
    if (final.pathname === '/') return view('work');
    const page = new DOMParser().parseFromString(await response.text(), 'text/html');
    const main = page.querySelector('main');
    if (!main) throw Error('page');
    const live = main.querySelector('[data-live]');
    const old = inside.querySelector('[data-version]');
    if (live) watch = setTimeout(() => !panel.hidden && openPanel(address, { quiet: true }), 4000);
    if (options.quiet && main.querySelector('[data-version]')?.dataset.version === old?.dataset.version) return;
    address = final.href;
    const style = Object.assign(document.createElement('link'), { rel: 'stylesheet', href: body.dataset.panelCss });
    if (!inside.querySelector('link')) inside.append(style);
    inside.querySelector('main')?.remove();
    inside.append(main);
    listenTo(main, address);
    choosePhoto(main);
    const settings = final.pathname.startsWith('/admin/');
    $('panelTitle').textContent = settings ? 'الإعدادات' : 'شغله';
    mark(settings ? 'openSettings' : 'openWork');
    const links = [...panel.querySelectorAll('nav a')];
    const best = links
      .filter((a) => final.pathname.startsWith(a.pathname))
      .sort((a, b) => b.pathname.length - a.pathname.length)[0];
    for (const a of links) a === best ? a.setAttribute('aria-current', 'page') : a.removeAttribute('aria-current');
    if (!options.quiet) {
      const mark = (url.hash || final.hash).slice(1);
      const place = mark && inside.getElementById(mark);
      if (place) place.scrollIntoView();
      else scrollTo(0, 0);
      const first = main.querySelector('[role=status],[role=alert],.errorlist');
      if (first && options.method) first.scrollIntoView({ block: 'nearest' });
    }
  } catch {
    if (mine !== wanted || options.quiet) return;
    const note = Object.assign(document.createElement('main'), { textContent: 'الصفحة ماتفتحتش. جرّب تاني.' });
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
  for (const dialog of document.querySelectorAll('dialog[open]')) dialog.close();
  openPanel(url.href);
}
document.addEventListener('click', follow);
inside.addEventListener('click', follow);
inside.addEventListener('submit', (event) => {
  if (event.defaultPrevented) return;
  event.preventDefault();
  const form = event.target;
  const url = new URL(form.getAttribute('action') || address, address);
  const data = new URLSearchParams(new FormData(form, event.submitter));
  if (form.method === 'get') {
    url.search = data;
    openPanel(url.href);
  } else if (!panel.hasAttribute('aria-busy')) openPanel(url.href, { method: 'POST', body: data });
});
$('closePanel').onclick = () => view('work');
function closePanel() {
  ++wanted;
  clearTimeout(watch);
  address = undefined;
  inside.querySelector('main')?.remove();
  panel.removeAttribute('aria-busy');
  if (history.state?.panel) history.back();
}
addEventListener('popstate', () => body.dataset.view === 'panel' && view('work'));
for (const a of panel.querySelectorAll('nav a')) {
  const icon = parse('<svg class="icon" aria-hidden="true"><use/></svg>').firstChild;
  icon.firstChild.setAttribute('href', '#i-' + a.dataset.icon);
  a.prepend(icon);
}

// ——— A photo is checked and cut here, before anything is sent.
function choosePhoto(main) {
  const form = main.querySelector('#photoForm');
  if (!form) return;
  const note = form.querySelector('[role=status]');
  const go = form.querySelector('button[type=submit]');
  const preview = form.querySelector('.preview');
  let ready;
  const check = () => (go.disabled = !ready || !form.mine.checked);
  form.mine.onchange = check;
  form.photo.onchange = async () => {
    const file = form.photo.files[0];
    ready = null;
    check();
    if (!file) return;
    note.textContent = 'بدوّر على الوش في الصورة…';
    try {
      ready = await (await lookTools()).prepare(file);
      preview.src = URL.createObjectURL(ready.close);
      preview.hidden = false;
      note.textContent = 'الصورة مناسبة.';
    } catch (error) {
      preview.hidden = true;
      note.textContent = error.message;
    }
    check();
  };
  form.onsubmit = (event) => {
    event.preventDefault();
    if (!ready || panel.hasAttribute('aria-busy')) return;
    const data = new FormData(form, event.submitter);
    data.set('photo', ready.photo, 'photo.webp');
    data.set('close', ready.close, 'close.webp');
    openPanel(address, { method: 'POST', body: data }).then(refresh);
  };
}

// ——— Ctrl+K reaches every page and every action.
const palette = $('palette');
function commands() {
  const list = [['desk', 'المكتب', () => view('work')]];
  if ($('toTalk')) list.push(['audio', 'الكلام', () => view('talk')]);
  if (body.dataset.state === 'active')
    list.push(
      now.paused
        ? ['play', 'كمّل الشغل', () => act('resume-worker')]
        : ['pause', 'وقّف الشغل مؤقتًا', () => act('pause')],
    );
  if (body.dataset.state === 'idle')
    for (const item of parse(now.examples).querySelectorAll('[data-example]'))
      list.push(['plus', item.textContent.trim(), () => (view('work'), suggest(item.dataset.example))]);
  for (const a of panel.querySelectorAll('nav a'))
    list.push([a.dataset.icon, a.childNodes[1].textContent.trim(), () => openPanel(a.href)]);
  return list;
}
function openPalette() {
  $('find').value = '';
  $('results').replaceChildren(
    ...commands().map(([icon, label, run]) => {
      const button = parse('<button><svg class="icon" aria-hidden="true"><use/></svg></button>').firstChild;
      button.querySelector('use').setAttribute('href', '#i-' + icon);
      button.append(label);
      button.onclick = () => {
        palette.close();
        run();
      };
      return button;
    }),
  );
  $('nothing').hidden = true;
  palette.showModal();
}
const plain = (text) => text.replace(/[\u064b-\u0652]/g, '').replace(/[أإآ]/g, 'ا').toLowerCase().trim();
$('find').oninput = () => {
  const items = [...$('results').children];
  for (const item of items) item.hidden = !plain(item.textContent).includes(plain($('find').value));
  $('nothing').hidden = items.some((item) => !item.hidden);
};
palette.onkeydown = (event) => {
  const list = [...$('results').children].filter((item) => !item.hidden);
  if (event.key === 'Enter' && event.target === $('find')) {
    event.preventDefault();
    list[0]?.click();
  }
  const step = { ArrowDown: 1, ArrowUp: -1 }[event.key];
  if (!step) return;
  event.preventDefault();
  (list[list.indexOf(palette.ownerDocument.activeElement) + step] ?? $('find')).focus();
};
$('openPalette').onclick = openPalette;
$('openAccount').onclick = () => $('account').showModal();
$('nameForm').onsubmit = async (event) => {
  event.preventDefault();
  if (await act('name', { text: $('ownerName').value })) {
    const name = $('ownerName').value.trim();
    if (name) document.querySelector('.initial').textContent = [...name][0];
    $('account').close();
    notify(name ? 'تمام يا ' + name : 'اتحفظ');
  }
};
for (const dialog of document.querySelectorAll('dialog')) {
  // Behind a dialog the figure holds still, so the blur costs nothing.
  new MutationObserver(() => window.nasaq && (window.nasaq.state.still = dialog.open)).observe(dialog, {
    attributeFilter: ['open'],
  });
  dialog.onclick = (event) => event.target === dialog && dialog.close(); // Outside it.
}
document.addEventListener('keydown', (event) => {
  if ((event.ctrlKey || event.metaKey) && event.code === 'KeyK') {
    event.preventDefault();
    palette.open ? palette.close() : document.querySelector('dialog[open]') || openPalette();
  } else if (event.key === 'Escape' && !document.querySelector('dialog[open]')) view('work');
});

// ——— The first visit opens like a stage, once, and any key or press skips it.
if (!sessionStorage.getItem('nasaq.opened') && !matchMedia('(prefers-reduced-motion: reduce)').matches) {
  sessionStorage.setItem('nasaq.opened', '1');
  body.classList.add('opening');
  const skip = () => body.classList.remove('opening');
  addEventListener('pointerdown', skip, { once: true });
  addEventListener('keydown', skip, { once: true });
  setTimeout(skip, 1600);
}

mark('toWork');
show(now, ++order);
{
  const query = new URLSearchParams(location.search);
  const asked = query.get('panel');
  if (query.has('talk') && $('toTalk')) view('talk');
  if (location.search) history.replaceState(null, '', '/');
  if (asked) {
    const url = new URL(asked, location.href);
    if (local(url) && url.pathname !== '/') openPanel(url.href);
  }
}
