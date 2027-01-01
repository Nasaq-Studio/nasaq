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
  const place = (item) => item.title + (item.on_device ? ' (local)' : '');
  const chat = chatModel();
  const draft = picked() || defaults.draft;
  $('setup').hidden = Boolean(chat && draft);
  const text =
    chat && chat.id === draft?.id
      ? place(chat)
      : `Chat: ${chat ? place(chat) : 'not set'} · Drafts: ${draft ? place(draft) : 'not set'}`;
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
    permission: 'Waiting for microphone',
    listening: 'Listening',
    thinking: 'Thinking',
    preparing: 'Preparing voice',
    transcribing: 'Transcribing',
    speaking: 'Speaking',
    ready: 'Ready',
    starting: checked ? 'No chat model' : 'Starting',
  }[phase];
  if (state.speaking && state.charIndex) {
    const el = $('caption');
    el.scrollTop =
      (state.charIndex / Math.max(1, state.phrase.length)) * el.scrollHeight -
      el.clientHeight * 0.42;
  }
  $('talk').querySelector('span').textContent = state.listening
    ? 'Finish turn'
    : state.speaking
      ? 'Interrupt & talk'
      : 'Talk to ' + persona.name.en;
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
    ? 'Mic on · Pause to send'
    : !sound
      ? 'Muted · Mic off'
      : voiceText() + ' · Mic off';
}
function voiceText() {
  // A reply can be in the other language than the one chosen for the next message.
  const language = state.preparing || state.speaking ? state.spoken : lang();
  const title = persona.titles[language];
  const local = language === 'ar' || voiceFor('en') ? 'Local voice' : 'Text only, no local voice';
  if (!title) return local;
  if (state.voice === 'private') return local + ', this reply stays on your computer';
  if (state.voice === 'failed') return local + ', the chosen voice is unavailable';
  return title;
}
// `turn` lets the server check where the text came from before a provider reads it.
function read(text, language, voiceSession, turn) {
  if (!sound || document.hidden) return;
  speak(
    state,
    text,
    language,
    display,
    () => alertUser('Speech unavailable. Try Test voice again or check your sound settings.'),
    () => {
      if (voiceSession !== session || !$('follow').checked) return;
      followTimer = setTimeout(() => {
        followTimer = null;
        if (
          voiceSession === session &&
          $('follow').checked &&
          !document.hidden &&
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
function showChat(chat) {
  $('thread').hidden = !chat;
  $('composer').hidden = !chat;
  $('activity').hidden = chat;
  $('chatTab').setAttribute('aria-pressed', chat);
  $('activityTab').setAttribute('aria-pressed', !chat);
  if (chat) $('thread').scrollTop = $('thread').scrollHeight;
}
function addBubble(text, role, language, brief, kind, source, sharedNotes, fallback, id) {
  const block = document.createElement('div');
  block.className = 'bubble ' + role;
  if (role === 'ai') {
    const title = document.createElement('div');
    title.className = 'speaker';
    title.textContent =
      kind === 'draft'
        ? persona.name.en + ' · Draft ready'
        : kind === 'team'
          ? persona.name.en + ' · Team at work'
        : kind === 'memory'
          ? persona.name.en + ' · Memory saved'
          : persona.name.en;
    if (source) {
      const info = document.createElement('span');
      info.className = fallback ? 'source fallback' : 'source';
      info.textContent =
        source + (fallback ? ' · Fallback' : '') + (sharedNotes ? ' · Notes shared' : '');
      title.append(info);
    }
    const replay = document.createElement('button');
    replay.textContent = '▶ Listen';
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
    a.textContent = 'Follow the work ↗';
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
    a.textContent = 'Review saved draft ↗';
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
  invalid: 'Please check your message and try again.',
  paused: 'The worker is paused. Resume it in Workspace before requesting a draft.',
  memory_length: 'Keep a memory note to 360 characters or fewer.',
  stale: 'Project notes changed during this turn. Please retry.',
  busy: 'Another request is still being answered. Please try again shortly.',
  silence: 'I didn’t catch that. Try speaking closer to your microphone.',
  audio: 'Please record a short message of up to 28 seconds.',
  voice: 'Voice input is unavailable. You can still type.',
  unrouted: 'No model is set for this yet. Choose one in Manage AI models.',
  disabled: 'The selected model is disabled. Choose another or enable it in Manage AI models.',
  vault: 'The provider key could not be read. Enter it again in Manage AI models.',
  auth: 'The provider rejected the key or sign-in. Check it in Manage AI models.',
  quota: 'The provider account has no credit left.',
  rate_limited: 'The provider is receiving too many requests. Try again shortly.',
  timeout: 'The model took too long to answer. Try again.',
  unavailable: 'The provider could not be reached. Try again shortly.',
  invalid_request: 'The provider rejected the request. Test the model in Manage AI models.',
  spend_cap: 'This message could exceed the provider’s monthly spending limit, so it was not sent.',
  unpriced: 'Set the model’s prices in Manage AI models first.',
  run_cap: 'Planning this could exceed the cost limit for one request. Raise it in Team.',
  bad_plan: 'The orchestrator did not write a valid plan. Try again or choose a stronger model.',
  team_busy: 'Your team is already working on a request in this project.',
  blocked: 'A model is disabled or may no longer see this request. Check Team.',
  too_long: 'A result was too long. Ask for a shorter one or split the request.',
  lost: 'The worker stopped during a step. The provider may have billed it.',
  deadline: 'The request took longer than 10 minutes.',
  off: 'The orchestrator was turned off during the work.',
  internal: 'Something went wrong in the app. Check the worker log.',
  run_changed: 'This request has changed. Check its latest state.',
  bridge: 'The subscription service is not running on this computer. Run start.ps1 -Subscriptions.',
  not_installed: 'The subscription program was not found on this computer.',
  tool_use: 'The model tried to use a tool, so its answer was rejected. Try again.',
  refused: 'The model declined to answer this message.',
  incomplete: 'The model returned an incomplete answer. Please try again.',
};
async function post(url, body) {
  const response = await fetch(url, { method: 'POST', body, headers: { 'X-CSRFToken': csrf } });
  if (response.redirected) {
    location.replace('/login/');
    throw Error('Please sign in again.');
  }
  const result = await response.json();
  if (!response.ok) throw Error(result.detail || errors[result.error] || 'The request failed. Please try again.');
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
  showChat(true);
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
    const warning = e.message || 'Could not reach the studio.';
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
  if (!pcm || id !== session || document.hidden) {
    subtitles(failed ? 'I couldn’t decode the recording.' : 'Recording discarded.');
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
    if (id !== session || document.hidden) {
      subtitles('Recording discarded.');
      return;
    }
    state.transcribing = false;
    display();
    if (input.value.trim()) {
      input.value += ' ' + result.text;
      subtitles('Your transcript was added to the unsent message.');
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
        if (id !== session || document.hidden) {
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
    const warning = 'Microphone unavailable. Allow access on this device or type a message.';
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
  const label = sound ? 'Mute spoken responses' : 'Enable spoken responses';
  $('sound').setAttribute('aria-pressed', sound);
  $('sound').setAttribute('aria-label', label);
  $('sound').title = label;
  display();
};
$('expand').onclick = () => {
  $('expand').setAttribute('aria-pressed', document.body.classList.toggle('focus'));
  if (!document.body.classList.contains('focus')) showChat(true);
};
document.addEventListener('keydown', (event) => {
  if (event.key === 'Escape') {
    stop();
    if (document.body.classList.contains('focus')) $('expand').click();
  }
});
window.addEventListener('pagehide', stop);
$('project').onchange = () => {
  location.assign('/?project=' + $('project').value);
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
$('chatTab').onclick = () => showChat(true);
$('activityTab').onclick = () => {
  showChat(false);
  refresh();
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
    `Say something to ${persona.name.en}…`,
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
  $('teamLink').textContent = wording('Details ↗', 'التفاصيل ↗');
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
  if (document.hidden) return;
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
    for (const key of ['queued', 'review', 'memory']) $(key).textContent = info[key];
    $('suggested').hidden = !info.suggested;
    $('suggested').textContent = `Suggested notes to review: ${info.suggested} ↗`;
    $('activityStatus').textContent =
      (info.paused
        ? 'Worker paused'
        : info.online
          ? 'Worker online'
          : 'No recent worker heartbeat') +
      ' · ' +
      (state.ready ? 'Chat model set' : 'No chat model');
    if (info.latest) {
      const labels = {
        queued: 'Queued',
        review: 'Needs review',
        accepted: 'Approved internally',
        rejected: 'Rejected',
        failed: 'Needs attention',
      };
      $('latest').textContent = info.latest.reference + ' · ' + labels[info.latest.state] + ' ↗';
      $('latest').href = '/requests/' + info.latest.id + '/';
    }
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
    $('activityStatus').textContent = 'Workspace unavailable';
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
document.addEventListener('visibilitychange', () => {
  if (document.hidden) stop();
  else refresh();
});
mountAvatar($('stage'), state).catch(() => {
  $('stage').classList.add('fallback');
  alertUser('3D view unavailable. The conversation is still active.');
});
