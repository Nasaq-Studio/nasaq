import { mountAvatar } from './avatar.js';
import { speak, silence, capture, voiceFor, prepareAudio } from './speech.js';

const $ = (id) => document.getElementById(id);
const api = $('conversation').dataset;
const csrf = document.querySelector('[name=csrfmiddlewaretoken]').value;
const input = $('message');
const provider = $('provider');
const shareNotes = $('shareNotes');
const cloud = () => provider.value === 'dl';
try {
  if (localStorage.getItem('nasaq.model') === 'qwen') provider.value = 'qwen';
} catch {
  /* Storage is optional. */
}
function routeChanged() {
  shareNotes.checked = false;
  $('noteOption').hidden = !cloud();
  $('routeInfo').textContent = cloud()
    ? 'dl.new · Text + recent cloud chat'
    : 'Qwen · Chat stays on this device';
}
routeChanged();
shareNotes.onchange = display;
provider.onchange = () => {
  stop();
  routeChanged();
  try {
    localStorage.setItem('nasaq.model', provider.value);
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
  ownDraft;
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
  if (ar() && sound) prepareAudio();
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
  const unseen = cloud() && !shareNotes.checked && count > 0;
  $('notesUnseen').hidden = !unseen;
  const text = unseen
    ? wording(
        `DeepSeek can’t see your saved notes (${count}). Turn on Share project notes or use Qwen.`,
        `ملاحظاتك المحفوظة (${count}) مش واصلة لـ DeepSeek. فعّل Share project notes أو استخدم Qwen.`,
      )
    : '';
  // Rewriting identical text would make screen readers repeat it.
  if ($('notesUnseen').textContent !== text) $('notesUnseen').textContent = text;
}
function display() {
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
    starting: 'Model loading',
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
      : 'Talk to Nasaq';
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
    provider.disabled =
    shareNotes.disabled =
      busy || state.listening;
  $('voiceInfo').textContent = state.listening
    ? 'Mic on · Pause to send'
    : !sound
      ? 'Muted · Mic off'
      : ar()
        ? 'Arabic · Mic off'
        : voiceFor(lang())
          ? 'Local voice · Mic off'
          : 'Text only · No local voice for this language';
}
function read(text, language, voiceSession) {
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
    { url: api.speak, csrf },
  );
}
$('previewVoice').onclick = () => {
  if (!sound) $('sound').click();
  alertUser('');
  const sample = wording(
    'Hello, I’m Nasaq. How can I help you today?',
    'أهلاً بك، أنا نَسَق. كيف يمكنني مساعدتك اليوم؟',
  );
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
function addBubble(text, role, language, brief, kind, source, sharedNotes) {
  const block = document.createElement('div');
  block.className = 'bubble ' + role;
  if (role === 'ai') {
    const title = document.createElement('div');
    title.className = 'speaker';
    title.textContent =
      kind === 'draft'
        ? 'Nasaq · Draft ready'
        : kind === 'memory'
          ? 'Nasaq · Memory saved'
          : 'Nasaq';
    if (source) {
      const info = document.createElement('span');
      info.className = source === 'fallback' ? 'source fallback' : 'source';
      info.textContent =
        {
          dl: 'DeepSeek · dl.new',
          qwen: 'Qwen · Local',
          fallback: 'Qwen · Cloud unavailable',
          workspace: 'Workspace',
        }[source] + (sharedNotes ? ' · Notes shared' : '');
      title.append(info);
    }
    const replay = document.createElement('button');
    replay.textContent = '▶ Listen';
    replay.onclick = () => {
      if (state.listening || state.thinking || state.transcribing || state.starting) return;
      if (!sound) $('sound').click();
      subtitles(text);
      read(text, /\p{Script=Arabic}/u.test(text) ? 'ar' : language);
    };
    title.append(replay);
    block.append(title);
  }
  const p = document.createElement('p');
  p.dir = 'auto';
  p.textContent = text;
  block.append(p);
  if (brief) {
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

const errors = {
  invalid: 'Please check your message and try again.',
  paused: 'The worker is paused. Resume it in Workspace before requesting a draft.',
  memory_length: 'Keep a memory note to 360 characters or fewer.',
  stale: 'Project notes changed during this turn. Please retry.',
  busy: 'Nasaq is still answering another request. Please try again shortly.',
  silence: 'I didn’t catch that. Try speaking closer to your microphone.',
  audio: 'Please record a short message of up to 28 seconds.',
  voice: 'Voice input is unavailable. You can still type.',
  model: 'The model could not answer. Check Activity or try again shortly.',
  incomplete: 'The model returned an incomplete answer. Please try again.',
};
async function post(url, body) {
  const response = await fetch(url, { method: 'POST', body, headers: { 'X-CSRFToken': csrf } });
  if (response.redirected) {
    location.replace('/login/');
    throw Error('Please sign in again.');
  }
  const result = await response.json();
  if (!response.ok) throw Error(errors[result.error] || 'The request failed. Please try again.');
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
        provider: provider.value,
        share_notes: cloud() && shareNotes.checked ? '1' : '0',
      }),
    );
    retry = null;
    addBubble(turn.reply, 'ai', language, turn.brief, turn.kind, turn.provider, turn.shared_notes);
    if (turn.brief) ownDraft = turn.brief;
    const spoken = turn.brief
      ? wording('I saved a draft for your review. ', 'حفظت مسودة لمراجعتك. ') + turn.reply
      : turn.reply;
    subtitles(spoken);
    state.thinking = false;
    if (turnSession === session) read(spoken, language, voiceSession);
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
  input.placeholder = wording('Say something to Nasaq…', 'اكتب رسالة إلى نَسَق…');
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
    state.ready = info.ready || (cloud() && info.dl_enabled);
    for (const key of ['queued', 'review', 'memory']) $(key).textContent = info[key];
    $('activityStatus').textContent =
      (info.paused
        ? 'Worker paused'
        : info.online
          ? 'Worker online'
          : 'No recent worker heartbeat') +
      ' · ' +
      (info.ready ? 'Qwen ready' : 'Qwen unavailable') +
      (info.dl_enabled ? ' · dl.new configured' : ' · Local only');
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
      announce(wording('A draft is now waiting for your review.', 'المسودة جاهزة لمراجعتك.'));
    }
    lastSnapshot = info;
  } catch {
    state.ready = false;
    $('activityStatus').textContent = 'Workspace unavailable';
  }
  display();
}

function showGreeting() {
  const greeting = wording(
    'Hi, I’m Nasaq, your AI. Talk to me or type a message. I can remember project notes, prepare a draft, or tell you what I’m working on.',
    'أهلاً، أنا نَسَق، مساعدك بالذكاء الاصطناعي. تقدر تكلمني أو تكتب لي. أقدر أحفظ ملاحظاتك، وأجهز مسودة، وأقول لك بشتغل على إيه.',
  );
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
    addBubble(
      turn.reply,
      'ai',
      turn.language,
      turn.brief,
      turn.kind,
      turn.provider,
      turn.shared_notes,
    );
  }
  subtitles(history.at(-1).reply);
}
window.speechSynthesis?.addEventListener('voiceschanged', display);
refresh();
setInterval(refresh, 8000);
document.addEventListener('visibilitychange', () => {
  if (document.hidden) stop();
  else refresh();
});
mountAvatar($('stage'), state).catch(() => {
  $('stage').classList.add('fallback');
  alertUser('3D view unavailable. The conversation is still active.');
});
