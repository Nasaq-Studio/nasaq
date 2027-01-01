import { mountAvatar } from './avatar.js';
import { speak, silence, capture, voiceFor, prepareAudio } from './speech.js';

const $ = (id) => document.getElementById(id);
const api = $('conversation').dataset;
const csrf = document.querySelector('[name=csrfmiddlewaretoken]').value;
const input = $('message');
const picker = $('model');
const models = JSON.parse($('models').textContent);
const persona = JSON.parse($('persona').textContent);
let defaults = JSON.parse($('defaults').textContent);
// The studio choice answers chat and drafts. Otherwise each use has its own default.
const picked = () => models.find((item) => String(item.id) === picker.value);
const chatModel = () => picked() || defaults.chat;
try {
  const saved = localStorage.getItem('nasaq.model');
  if (models.some((item) => String(item.id) === saved)) picker.value = saved;
} catch {
  /* Storage is optional. */
}
function showRoute() {
  const place = (item) => item.title + (item.on_device ? ' (على جهازك)' : '');
  const chat = chatModel();
  const draft = picked() || defaults.draft;
  $('setup').hidden = Boolean(chat && draft);
  const text =
    chat && chat.id === draft?.id
      ? place(chat)
      : `الكلام: ${chat ? place(chat) : 'لسه'} · المسودات: ${draft ? place(draft) : 'لسه'}`;
  if ($('routeInfo').textContent !== text) $('routeInfo').textContent = text;
}
picker.onchange = () => {
  stop();
  try {
    localStorage.setItem('nasaq.model', picker.value);
  } catch {
    /* Private browser. */
  }
  refresh();
};
const state = {
  speaking: false,
  thinking: false,
  listening: false,
  starting: false,
  transcribing: false,
  ready: false,
};
let recording,
  sound = true,
  lastSnapshot,
  retry,
  ownDraft,
  checked = false;
let session = 0,
  followTimer;
const history = JSON.parse($('history').textContent);
const lang = () => $('language').value;
const ar = () => lang() === 'ar';
const wording = (en, arabic) => (ar() ? arabic : en);
// The owner may be working on the same page while the character is hidden.
const away = () => document.hidden || $('talkPane').hidden;
$('language').value = 'ar';
try {
  if (localStorage.getItem('nasaq.language') === 'en') $('language').value = 'en';
} catch {
  /* The selector still works without storage. */
}
function unlockSpeech() {
  if (sound && (ar() || persona.titles.en)) prepareAudio();
}
document.addEventListener('click', unlockSpeech, true);
document.addEventListener('keydown', unlockSpeech, true);
function alertUser(message) {
  $('alert').textContent = message;
}
function subtitles(text) {
  $('caption').textContent = text;
  $('caption').scrollTop = 0;
}
function showUnseenNotes() {
  const count = lastSnapshot?.memory || 0;
  const model = chatModel();
  const unseen = Boolean(model) && !model.share_notes && count > 0;
  $('notesUnseen').hidden = !unseen;
  const text = unseen
    ? wording(
        `${model.title} can’t see your saved notes (${count}). You can allow it in the provider’s settings.`,
        `ملاحظاتك المحفوظة (${count}) مش واصلة لـ ${model.title}. تقدر تسمح بيها من إعدادات البروفايدر.`,
      )
    : '';
  // Rewriting identical text would make screen readers repeat it.
  if ($('notesUnseen').textContent !== text) $('notesUnseen').textContent = text;
}
function display() {
  showRoute();
  showUnseenNotes();
  const phase = state.starting
    ? 'permission'
    : state.listening
      ? 'listening'
      : state.transcribing
        ? 'transcribing'
        : state.thinking
          ? 'thinking'
          : state.preparing
            ? 'preparing'
            : state.speaking
              ? 'speaking'
              : state.ready
                ? 'ready'
                : 'starting';
  $('stage').dataset.phase = phase;
  $('state').textContent = {
    permission: 'مستني الميكروفون',
    listening: 'بسمعك',
    thinking: 'بفكّر',
    preparing: 'بجهّز الصوت',
    transcribing: 'بحوّل الصوت لنص',
    speaking: 'بتكلم',
    ready: 'جاهز',
    starting: checked ? 'محتاج موديل للكلام' : 'لحظة',
  }[phase];
  if (state.speaking && state.charIndex) {
    const el = $('caption');
    el.scrollTop =
      (state.charIndex / Math.max(1, state.phrase.length)) * el.scrollHeight -
      el.clientHeight * 0.42;
  }
  $('talk').querySelector('span').textContent = state.listening
    ? 'خلصت كلامي'
    : state.speaking
      ? 'قاطعه واتكلم'
      : 'اتكلم مع ' + persona.name.ar;
  const busy = state.thinking || state.starting || state.transcribing;
  $('talk').disabled = busy;
  $('stop').disabled =
    !state.preparing &&
    !state.speaking &&
    !state.listening &&
    !state.starting &&
    !state.transcribing &&
    !followTimer &&
    !$('follow').checked;
  $('send').disabled = busy || state.listening;
  $('previewVoice').disabled = busy || state.listening;
  $('project').disabled =
    $('language').disabled =
    picker.disabled =
      busy || state.listening;
  $('voiceInfo').textContent = state.listening
    ? 'الميكروفون شغال. اسكت لحظة علشان يتبعت'
    : !sound
      ? 'الصوت مكتوم'
      : voiceText();
}
function voiceText() {
  // A reply can be in the other language than the one chosen for the next message.
  const language = state.preparing || state.speaking ? state.spoken : lang();
  const title = persona.titles[language];
  const local = language === 'ar' || voiceFor('en') ? 'صوت محلي' : 'كتابة بس، مفيش صوت محلي';
  if (!title) return local;
  if (state.voice === 'private') return local + '، والرد ده مابيخرجش من جهازك';
  if (state.voice === 'failed') return local + '، لأن الصوت المختار مش شغال';
  return title;
}
// `turn` lets the server check where the text came from before a provider reads it.
function read(text, language, voiceSession, turn) {
  if (!sound || away()) return;
  speak(
    state,
    text,
    language,
    display,
    () => alertUser('الصوت مش شغال. دوس «جرّب الصوت» أو راجع صوت الجهاز.'),
    () => {
      if (voiceSession !== session || !$('follow').checked) return;
      followTimer = setTimeout(() => {
        followTimer = null;
        if (
          voiceSession === session &&
          $('follow').checked &&
          !away() &&
          !input.value.trim() &&
          !$('talk').disabled &&
          !state.speaking &&
          !state.listening
        )
          startTurn();
      }, 450);
    },
    { url: api.speak, csrf, turn, titles: persona.titles },
  );
}
$('previewVoice').onclick = () => {
  if (!sound) $('sound').click();
  alertUser('');
  const sample = persona.lines.sample[lang()];
  subtitles(sample);
  read(sample, lang());
};
function stop() {
  ++session;
  clearTimeout(followTimer);
  followTimer = null;
  $('follow').checked = false;
  silence(state);
  if (recording) recording(true);
  display();
}
function addBubble(text, role, language, brief, kind, source, sharedNotes, fallback, id) {
  const block = document.createElement('div');
  block.className = 'bubble ' + role;
  if (role === 'ai') {
    const title = document.createElement('div');
    title.className = 'speaker';
    title.textContent =
      kind === 'draft'
        ? persona.name.ar + ' · المسودة جاهزة'
        : kind === 'team'
          ? persona.name.ar + ' · الفريق شغال'
        : kind === 'memory'
          ? persona.name.ar + ' · اتحفظت'
          : persona.name.ar;
    if (source) {
      const info = document.createElement('span');
      info.className = fallback ? 'source fallback' : 'source';
      info.textContent =
        source + (fallback ? ' · بديل' : '') + (sharedNotes ? ' · شاف الملاحظات' : '');
      title.append(info);
    }
    const replay = document.createElement('button');
    replay.textContent = '▶ اسمع';
    replay.onclick = () => {
      if (state.listening || state.thinking || state.transcribing || state.starting) return;
      if (!sound) $('sound').click();
      subtitles(text);
      read(text, /\p{Script=Arabic}/u.test(text) ? 'ar' : language, undefined, id);
    };
    title.append(replay);
    block.append(title);
  }
  const p = document.createElement('p');
  p.dir = 'auto';
  p.textContent = text;
  block.append(p);
  if (brief && kind === 'team') {
    const a = document.createElement('a');
    a.href = '/requests/' + Number(brief) + '/';
    a.textContent = 'تابع الشغل';
    block.append(a);
  } else if (brief) {
    const note = document.createElement('small');
    note.dir = 'auto';
    note.textContent =
      language === 'ar'
        ? 'راجع التفاصيل والافتراضات قبل الاعتماد.'
        : 'Check facts and assumptions before approving this draft.';
    const a = document.createElement('a');
    a.href = '/requests/' + Number(brief) + '/';
    a.textContent = 'راجع المسودة';
    block.append(note, a);
  }
  $('thread').append(block);
  $('thread').scrollTop = $('thread').scrollHeight;
  return block;
}

function addReply(turn) {
  const { id, reply, language, brief, kind, source, shared_notes, fallback } = turn;
  addBubble(reply, 'ai', language, brief, kind, source, shared_notes, fallback, id);
}

const errors = {
  invalid: 'راجع رسالتك وجرّب تاني.',
  paused: 'الشغل واقف مؤقتًا. كمّله من «شغله»، المسودات، قبل ما تطلب مسودة.',
  memory_length: 'الملاحظة لازم تبقى 360 حرف أو أقل.',
  stale: 'ملاحظات المشروع اتغيّرت وإحنا بنتكلم. جرّب تاني.',
  busy: 'لسه برد على طلب تاني. جرّب كمان لحظة.',
  silence: 'ماسمعتش كويس. قرّب من الميكروفون.',
  audio: 'سجّل رسالة قصيرة لحد 28 ثانية.',
  voice: 'التسجيل مش متاح دلوقتي. تقدر تكتب.',
  unrouted: 'لسه مفيش موديل للاستخدام ده. اختاره من الإعدادات، الموديلات.',
  disabled: 'الموديل المختار متعطل. اختار غيره أو فعّله من الإعدادات، الموديلات.',
  vault: 'مفتاح البروفايدر ماتقراش. اكتبه تاني في الإعدادات، الموديلات.',
  auth: 'البروفايدر رفض المفتاح أو تسجيل الدخول. راجعه في الإعدادات، الموديلات.',
  quota: 'رصيد البروفايدر خلص.',
  rate_limited: 'البروفايدر عليه ضغط. جرّب كمان شوية.',
  timeout: 'الموديل اتأخر في الرد. جرّب تاني.',
  unavailable: 'مفيش اتصال بالبروفايدر. جرّب كمان شوية.',
  invalid_request: 'البروفايدر رفض الطلب. اختبر الموديل من الإعدادات، الموديلات.',
  spend_cap: 'الرسالة ممكن تعدّي حد الصرف الشهري، فماتبعتتش.',
  unpriced: 'اكتب أسعار الموديل الأول في الإعدادات، الموديلات.',
  run_cap: 'تخطيط الطلب ده ممكن يعدّي حد التكلفة. زوّده من الإعدادات، الفريق.',
  bad_plan: 'الـ Orchestrator ماكتبش خطة سليمة. جرّب تاني أو اختار موديل أقوى.',
  team_busy: 'الفريق شغال على طلب في المشروع ده.',
  blocked: 'فيه موديل متعطل أو مابقاش مسموحله يشوف الطلب. راجع الإعدادات، الفريق.',
  too_long: 'النتيجة أطول من المسموح. اطلب حاجة أقصر أو قسّم الطلب.',
  lost: 'العامل وقف في نص خطوة. ممكن البروفايدر يكون حسبها.',
  deadline: 'الطلب أخد أكتر من 10 دقايق.',
  off: 'الـ Orchestrator اتقفل أثناء الشغل.',
  internal: 'حصلت مشكلة في البرنامج. راجع سجل العامل.',
  run_changed: 'الطلب اتغيّر. راجع آخر حالة.',
  bridge: 'خدمة الاشتراكات مش شغالة على الجهاز. شغّل start.ps1 -Subscriptions.',
  not_installed: 'برنامج الاشتراك مش موجود على الجهاز.',
  tool_use: 'الموديل حاول يستخدم أداة فرده اترفض. جرّب تاني.',
  refused: 'الموديل رفض يرد على الرسالة دي.',
  incomplete: 'الرد وصل ناقص. جرّب تاني.',
};
async function post(url, body) {
  const response = await fetch(url, { method: 'POST', body, headers: { 'X-CSRFToken': csrf } });
  if (response.redirected) {
    location.replace('/login/');
    throw Error('سجّل الدخول تاني.');
  }
  const result = await response.json();
  if (!response.ok) throw Error(result.detail || errors[result.error] || 'الطلب مانفعش. جرّب تاني.');
  return result;
}
async function send(message, voiceSession) {
  if (!message.trim() || $('send').disabled) return;
  if (voiceSession === undefined) ++session;
  const turnSession = session;
  const prompt = message.trim();
  const language = lang();
  const requestId =
    retry?.prompt === prompt && retry.language === language ? retry.id : crypto.randomUUID();
  silence(state);
  alertUser('');
  state.thinking = true;
  display();
  const bubble = addBubble(prompt, 'user', language);
  subtitles(wording('Thinking…', 'لحظة، أفكّر…'));
  input.value = '';
  try {
    const turn = await post(
      api.reply,
      new URLSearchParams({
        request_id: requestId,
        message: prompt,
        language,
        model: picker.value,
      }),
    );
    retry = null;
    addReply(turn);
    // A team's draft arrives later and is announced then.
    const drafted = turn.brief && turn.kind === 'draft';
    if (drafted) ownDraft = turn.brief;
    const spoken = drafted
      ? persona.lines.drafted[lang()] + ' ' + turn.reply
      : turn.reply;
    subtitles(spoken);
    state.thinking = false;
    if (turnSession === session) read(spoken, language, voiceSession, turn.id);
    refresh();
  } catch (e) {
    bubble.remove();
    retry = { id: requestId, prompt, language };
    if (!input.value) input.value = prompt;
    const warning = e.message || 'مفيش اتصال بنَسَق.';
    alertUser(warning);
    subtitles(warning);
  } finally {
    state.thinking = false;
    display();
  }
}

async function finishAudio(id, pcm, failed) {
  recording = null;
  state.listening = false;
  display();
  if (!pcm || id !== session || away()) {
    subtitles(failed ? 'معرفتش أقرا التسجيل.' : 'التسجيل اتلغى.');
    return;
  }
  state.transcribing = true;
  display();
  subtitles(wording('Transcribing…', 'أحوّل الصوت إلى نص…'));
  try {
    const result = await post(
      api.hear + '?language=' + lang(),
      new Blob([pcm], { type: 'application/octet-stream' }),
    );
    if (id !== session || away()) {
      subtitles('التسجيل اتلغى.');
      return;
    }
    state.transcribing = false;
    display();
    if (input.value.trim()) {
      input.value += ' ' + result.text;
      subtitles('ضفت كلامك للرسالة اللي لسه ماتبعتتش.');
    } else await send(result.text, id);
  } catch (e) {
    alertUser(e.message);
    subtitles(e.message);
  } finally {
    state.transcribing = false;
    display();
  }
}

async function startTurn() {
  if (recording) {
    recording();
    return;
  }
  const id = ++session;
  silence(state);
  alertUser('');
  state.starting = true;
  display();
  try {
    await capture(
      (pcm, failed) => finishAudio(id, pcm, failed),
      (finish) => {
        if (id !== session || away()) {
          finish(true);
          return;
        }
        recording = finish;
        state.listening = true;
        subtitles(
          wording(
            'I’m listening. Pause to send, or press stop to discard.',
            'أتسمعك. توقّف قليلًا للإرسال أو اضغط إيقاف للإلغاء.',
          ),
        );
      },
    );
  } catch {
    const warning = 'الميكروفون مش متاح. اسمحله أو اكتب رسالة.';
    alertUser(warning);
    subtitles(warning);
  } finally {
    state.starting = false;
    display();
  }
}
$('talk').onclick = startTurn;
$('follow').onchange = () => {
  if ($('follow').checked) {
    if (!sound) $('sound').click();
    if (!recording && !$('talk').disabled && !state.speaking) startTurn();
  }
  display();
};
$('stop').onclick = stop;
$('sound').onclick = () => {
  sound = !sound;
  if (!sound) silence(state);
  const label = sound ? 'كتم صوته' : 'تشغيل صوته';
  $('sound').setAttribute('aria-pressed', sound);
  $('sound').setAttribute('aria-label', label);
  $('sound').title = label;
  display();
};
$('expand').onclick = () => {
  $('expand').setAttribute('aria-pressed', $('talkPane').classList.toggle('focus'));
};
document.addEventListener('keydown', (event) => {
  if (event.key === 'Escape' && !away() && !$('panel').open) {
    stop();
    if ($('talkPane').classList.contains('focus')) $('expand').click();
  }
});
window.addEventListener('pagehide', stop);
$('project').onchange = () => {
  location.assign('/?talk&project=' + $('project').value);
};
$('messageForm').onsubmit = (e) => {
  e.preventDefault();
  send(input.value);
};
input.onkeydown = (e) => {
  if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
    e.preventDefault();
    send(input.value);
  }
};
const suggestions = {
  en: { status: 'What are you doing?', draft: 'Draft ', remember: 'Remember ' },
  ar: { status: 'ماذا تفعل؟', draft: 'اكتب مسودة ', remember: 'تذكر ' },
};
function languageChanged() {
  silence(state);
  display();
  for (const button of $('actions').children) {
    const mode = button.dataset.mode;
    const text = suggestions[lang()][mode];
    button.textContent = text.trim() + (mode === 'status' ? '' : '…');
    button.onclick = () => {
      if ($('send').disabled) return;
      if (mode === 'status' && !input.value) {
        send(text);
        return;
      }
      input.value = text + input.value;
      input.focus();
    };
  }
  input.placeholder = wording(
    `اكتب رسالة بالإنجليزي إلى ${persona.name.ar}…`,
    `اكتب رسالة إلى ${persona.name.ar}…`,
  );
}
$('language').onchange = () => {
  stop();
  try {
    localStorage.setItem('nasaq.language', lang());
  } catch {
    /* Storage is optional. */
  }
  languageChanged();
  if (!history.length && $('thread').children.length === 1) showGreeting();
};
function announce(text) {
  if (
    state.listening ||
    state.thinking ||
    state.starting ||
    state.transcribing ||
    state.speaking ||
    state.preparing
  )
    return;
  subtitles(text);
  addBubble(text, 'ai', lang());
  read(text, lang());
}
const hiddenKey = 'nasaq.hidden:' + api.team;
let shownRun;
let runError = { text: '' };
function showTeam(run) {
  const failed = run && (run.state === 'failed' || run.state === 'cancelled');
  if (run?.state === 'active') localStorage.removeItem(hiddenKey);
  const visible = Boolean(
    run &&
      (run.state === 'active' || (failed && localStorage.getItem(hiddenKey) !== String(run.id))),
  );
  if (runError.state !== run?.state || runError.id !== run?.id) runError = { text: '' };
  // Rebuilding identical content would move focus and repeat announcements.
  const key = JSON.stringify([visible && run, lang(), runError.text]);
  if (key === shownRun) return;
  shownRun = key;
  const thread = $('thread');
  const atEnd = thread.scrollHeight - thread.scrollTop - thread.clientHeight < 40;
  $('team').hidden = !visible;
  // The card takes room from the thread. Keep the newest message in view.
  if (atEnd) requestAnimationFrame(() => (thread.scrollTop = thread.scrollHeight));
  if (!visible) return;
  const done = run.steps.filter((step) => step.state === 'done').length;
  $('teamTitle').textContent =
    run.state === 'cancelled'
      ? wording('Team request cancelled', 'أُلغي عمل الفريق')
      : failed
        ? wording('The team stopped', 'توقف عمل الفريق')
        : wording(
            `Team at work · ${done} of ${run.steps.length}`,
            `الفريق يعمل · ${done} من ${run.steps.length}`,
          );
  const kinds = {
    plan: wording('Planning', 'التخطيط'),
    combine: wording('Combining results', 'تجميع النتائج'),
  };
  const states = {
    pending: wording('Waiting', 'في الانتظار'),
    running: wording('Working…', 'يعمل الآن…'),
    done: wording('Done', 'اكتمل'),
    failed: wording('Failed', 'فشل'),
    lost: wording('Reply lost', 'ضاع الرد'),
  };
  $('team').dir = lang() === 'ar' ? 'rtl' : 'ltr';
  $('teamSteps').replaceChildren(
    ...run.steps.map((step) => {
      const row = document.createElement('li');
      row.className = step.state;
      const name = document.createElement('bdi');
      name.textContent = step.agent || kinds[step.kind];
      const status = document.createElement('small');
      status.textContent = { done: '✓', pending: '' }[step.state] ?? states[step.state];
      status.setAttribute('role', 'img');
      status.setAttribute('aria-label', states[step.state]);
      if (step.source) row.title = step.source;
      row.append(name, status);
      return row;
    }),
  );
  const problem = runError.text || (failed && run.error ? errors[run.error] || '' : '');
  $('teamProblem').textContent = problem;
  $('teamProblem').hidden = !problem;
  $('teamLink').href = '/requests/' + Number(run.brief) + '/';
  $('teamLink').textContent = wording('Details', 'التفاصيل');
  $('teamHide').hidden = !failed;
  $('teamHide').onclick = () => {
    localStorage.setItem(hiddenKey, run.id);
    showTeam(run);
  };
  $('teamAction').textContent = failed
    ? wording('Continue', 'أكمل')
    : wording('Cancel', 'إلغاء');
  $('teamAction').onclick = async () => {
    $('teamAction').disabled = true;
    runError = { text: '' };
    try {
      await post(
        api.team,
        new URLSearchParams({ run: run.id, action: failed ? 'continue' : 'cancel' }),
      );
    } catch (e) {
      runError = { text: e.message, id: run.id, state: run.state };
    }
    $('teamAction').disabled = false;
    await refresh();
  };
}
async function refresh() {
  if (away()) return;
  try {
    const r = await fetch(api.status, { cache: 'no-store' });
    if (r.redirected) {
      location.replace('/login/');
      return;
    }
    if (!r.ok) throw Error('status');
    const info = await r.json();
    defaults = info.defaults;
    persona.titles = info.voices;
    checked = true;
    state.ready = Boolean(chatModel());
    if (
      lastSnapshot &&
      info.latest?.state === 'review' &&
      info.latest.id !== ownDraft &&
      (lastSnapshot.latest?.id !== info.latest.id || lastSnapshot.latest.state === 'queued')
    ) {
      announce(persona.lines.ready[lang()]);
    }
    lastSnapshot = info;
    showTeam(info.run);
  } catch {
    state.ready = false;
  }
  display();
}

function showGreeting() {
  const greeting = persona.greeting[lang()];
  $('thread').replaceChildren();
  addBubble(greeting, 'ai', lang());
  subtitles(wording('I’m here. What would you like to work on?', 'أهلاً بك، نبدأ بإيه النهارده؟'));
}
languageChanged();
if (!history.length) {
  showGreeting();
} else {
  for (const turn of history) {
    addBubble(turn.prompt, 'user', turn.language);
    addReply(turn);
  }
  subtitles(history.at(-1).reply);
}
window.speechSynthesis?.addEventListener('voiceschanged', display);
refresh();
// Follow a working team more closely.
(function poll() {
  setTimeout(
    async () => {
      await refresh();
      poll();
    },
    lastSnapshot?.run?.state === 'active' ? 3000 : 8000,
  );
})();
document.addEventListener('talk:leave', stop);
document.addEventListener('talk:enter', () => {
  $('thread').scrollTop = $('thread').scrollHeight;
  refresh();
});
document.addEventListener('visibilitychange', () => {
  if (away()) stop();
  else refresh();
});
mountAvatar($('stage'), state).catch(() => {
  $('stage').classList.add('fallback');
  alertUser('الشكل ثلاثي الأبعاد مش شغال، والكلام شغال عادي.');
});
