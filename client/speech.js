// Only voices advertised by the browser as local may read private workspace data. The
// server decides whether a provider's voice may read a reply. See desk/voices.py.
const synth = window.speechSynthesis;
let token = 0;
let playback, audioContext;

// Unlock Web Audio on the original gesture, before transcription or model latency.
export function prepareAudio() {
  if (!window.AudioContext) return;
  audioContext ??= new AudioContext();
  if (audioContext.state === 'suspended') audioContext.resume().catch(() => {});
}

export function voiceFor(language) {
  const voices =
    synth?.getVoices().filter((v) => v.localService && v.lang.startsWith(language)) || [];
  return (
    voices.find((v) => /David|Mark|Guy|Daniel|Alex|Omar|Hamed|Maged/i.test(v.name)) || voices[0]
  );
}

export function silence(state) {
  ++token;
  playback?.abort();
  playback = undefined;
  synth?.cancel();
  state.preparing = false;
  state.audioLevel = undefined;
  state.speaking = false;
}

// Start the first sentence promptly and prepare only one more while it plays.
function phrases(text, first = 0) {
  const parts = [];
  while (first < text.length) {
    const head = text.slice(first, first + 180);
    let size = head.search(/[؟!\.\n](?=\s|$)/u) + 1;
    if (!size) size = head.length === 180 ? head.lastIndexOf(' ') : head.length;
    if (size < 1) size = head.length;
    const value = head.slice(0, size);
    if (/[\p{L}\p{N}]/u.test(value)) parts.push({ value, first });
    first += size;
  }
  return parts;
}

// A provider that takes the whole reply sends the sound while it is being made. Returns
// where to continue from with phrases, or nothing once everything was heard.
async function speakWhole(state, text, render, options, signal) {
  prepareAudio();
  const context = audioContext;
  if (!context) return 0;
  state.preparing = true;
  state.phrase = text;
  state.charIndex = 0;
  render();
  const response = await fetch(options.url, {
    method: 'POST',
    signal,
    redirect: 'error',
    cache: 'no-store',
    headers: { 'X-CSRFToken': options.csrf },
    body: new URLSearchParams({
      text,
      whole: 1,
      language: options.language,
      turn: options.turn || '',
    }),
  });
  if (!response.ok) return 0;
  const reader = response.body.getReader();
  const RATE = 24000;
  const playing = new Set();
  const levels = []; // The loudness of each scheduled piece, for the mouth.
  let odd = new Uint8Array(0);
  let begin = 0,
    next = 0,
    heard = 0,
    broken = false,
    complete = false,
    frame;
  const cancel = () => playing.forEach((source) => source.stop());
  signal.addEventListener('abort', cancel, { once: true });
  // The length is unknown until the end, so the position starts as an estimate.
  const position = (now) => {
    const length = complete ? heard : Math.max(heard, text.length / 14);
    return Math.min(text.length - 1, Math.floor((text.length * (now - begin)) / length));
  };
  function progress() {
    if (signal.aborted) return;
    const now = context.currentTime;
    while (levels.length && levels[0].end < now) levels.shift();
    state.audioLevel = levels[0]?.start <= now ? levels[0].level : 0;
    const index = Math.max(state.charIndex, position(now));
    state.wordTime = performance.now();
    if (index !== state.charIndex) {
      state.charIndex = index;
      render();
    }
    frame = requestAnimationFrame(progress);
  }
  function play(samples) {
    const buffer = context.createBuffer(1, samples.length, RATE);
    buffer.copyToChannel(samples, 0);
    const source = context.createBufferSource();
    source.buffer = buffer;
    source.connect(context.destination);
    if (!begin) {
      begin = next = context.currentTime + 0.15;
      state.voice = 'provider';
      state.preparing = false;
      state.speaking = true;
      render();
      progress();
    }
    // After a gap in the network the sound goes on a moment later.
    const late = context.currentTime + 0.05 - next;
    if (late > 0) {
      next += late;
      begin += late;
    }
    for (let i = 0; i < samples.length; i += 1200) {
      const part = samples.subarray(i, i + 1200);
      const energy = part.reduce((sum, x) => sum + x * x, 0) / part.length;
      const start = next + i / RATE;
      levels.push({
        start,
        end: start + part.length / RATE,
        level: Math.min(1, Math.sqrt(energy) * 10),
      });
    }
    playing.add(source);
    source.onended = () => {
      source.disconnect();
      playing.delete(source);
    };
    source.start(next);
    next += buffer.duration;
    heard += buffer.duration;
  }
  try {
    for (;;) {
      let piece;
      try {
        piece = await reader.read();
      } catch {
        broken = true;
        break;
      }
      if (signal.aborted) return;
      if (context.state !== 'running') throw Error('Cannot play audio');
      if (piece.done) break;
      const bytes = new Uint8Array(odd.length + piece.value.length);
      bytes.set(odd);
      bytes.set(piece.value, odd.length);
      const size = bytes.length - (bytes.length % 2);
      odd = bytes.slice(size);
      if (!size) continue;
      const view = new DataView(bytes.buffer, 0, size);
      const samples = new Float32Array(size / 2);
      for (let i = 0; i < samples.length; i++) samples[i] = view.getInt16(i * 2, true) / 32768;
      play(samples);
    }
    if (signal.aborted) return;
    if (!begin) return 0;
    complete = !broken;
    const end = broken ? position(next) : undefined;
    while (!signal.aborted && context.currentTime < next)
      await new Promise((resolve) => setTimeout(resolve, 40));
    // The rest is read by phrases, from the start of the word that was cut.
    return end === undefined ? undefined : Math.max(0, text.lastIndexOf(' ', end));
  } finally {
    cancelAnimationFrame(frame);
    signal.removeEventListener('abort', cancel);
    if (!signal.aborted) state.audioLevel = 0;
  }
}

async function speakReply(state, text, render, options, signal) {
  let first = 0;
  if (options.titles[options.language])
    first = await speakWhole(state, text, render, options, signal);
  if (first === undefined || signal.aborted) return;
  await speakFromServer(state, text, render, options, signal, first);
}

async function speakFromServer(state, text, render, options, signal, from = 0) {
  prepareAudio();
  const context = audioContext;
  if (!context) throw Error('No audio context');
  const chunks = phrases(text, from);
  if (!chunks.length) {
    if (from) return;
    throw Error('No speech');
  }
  async function load(chunk) {
    const response = await fetch(options.url, {
      method: 'POST',
      signal,
      redirect: 'error',
      cache: 'no-store',
      headers: { 'X-CSRFToken': options.csrf },
      body: new URLSearchParams({
        text: chunk.value,
        language: options.language,
        turn: options.turn || '',
      }),
    });
    if (!response.ok) {
      const { source } = await response.json();
      throw Object.assign(Error('Speech unavailable'), { source });
    }
    const buffer = await context.decodeAudioData(await response.arrayBuffer());
    return { buffer, source: response.headers.get('X-Voice') };
  }
  state.preparing = true;
  state.phrase = text;
  state.charIndex = from;
  render();
  let pending = load(chunks[0]);
  for (const [index, chunk] of chunks.entries()) {
    let loaded;
    try {
      loaded = await pending;
      if (signal.aborted) return;
      if (context.state !== 'running') throw Error('Cannot play audio');
    } catch (error) {
      error.first = chunk.first; // The browser's voice continues from here.
      throw error;
    }
    const { buffer } = loaded;
    state.voice = loaded.source;
    if (chunks[index + 1]) {
      pending = load(chunks[index + 1]);
      pending.catch(() => {}); // Reported when its turn comes.
    }
    const source = context.createBufferSource();
    source.buffer = buffer;
    source.connect(context.destination);
    const samples = buffer.getChannelData(0);
    const start = context.currentTime;
    state.preparing = false;
    state.speaking = true;
    let frame,
      lastIndex = -1;
    function progress() {
      if (signal.aborted) return;
      const elapsed = context.currentTime - start;
      const offset = Math.floor(elapsed * buffer.sampleRate);
      let energy = 0;
      for (let i = offset; i < Math.min(offset + 512, samples.length); i++)
        energy += samples[i] ** 2;
      state.audioLevel = Math.min(1, Math.sqrt(energy / 512) * 10);
      state.charIndex = chunk.first + Math.floor((chunk.value.length * elapsed) / buffer.duration);
      state.wordTime = performance.now();
      if (lastIndex !== state.charIndex) {
        lastIndex = state.charIndex;
        render();
      }
      frame = requestAnimationFrame(progress);
    }
    await new Promise((resolve) => {
      const cancel = () => source.stop();
      signal.addEventListener('abort', cancel, { once: true });
      source.onended = () => {
        signal.removeEventListener('abort', cancel);
        cancelAnimationFrame(frame);
        source.disconnect();
        resolve();
      };
      source.start();
      progress();
    });
    if (signal.aborted) return;
    state.audioLevel = 0;
  }
}

export function speak(state, text, language, render, failed, ended, options) {
  silence(state);
  const myToken = token;
  const arabic = language === 'ar' && /\p{Script=Arabic}/u.test(text);
  const spoken = arabic ? 'ar' : 'en';
  state.spoken = spoken;
  if (arabic || options.titles.en) {
    playback = new AbortController();
    speakReply(state, text, render, { ...options, language: spoken }, playback.signal)
      .then(() => {
        if (myToken !== token) return;
        silence(state);
        render();
        ended?.();
      })
      .catch((error) => {
        if (myToken !== token) return;
        silence(state);
        state.voice = error.source || 'failed';
        render();
        speakNative(state, text.slice(error.first || 0), spoken, render, failed, ended);
      });
    return;
  }
  state.voice = 'device';
  speakNative(state, text, 'en', render, failed, ended);
}

function speakNative(state, text, language, render, failed, ended) {
  const voice = voiceFor(language);
  if (!voice) return failed();
  const myToken = token;
  const line = new SpeechSynthesisUtterance(text.replace(/[*#_`]/g, ''));
  line.lang = voice.lang;
  line.voice = voice;
  line.rate = 0.99;
  const begin = (index) => {
    state.phrase = line.text;
    state.charIndex = index;
    state.wordTime = performance.now();
    state.speaking = true;
    render();
  };
  line.onstart = () => {
    if (myToken === token) begin(0);
  };
  line.onboundary = (e) => {
    if (myToken === token && e.name === 'word') begin(e.charIndex);
  };
  line.onend = () => {
    if (myToken === token) {
      state.speaking = false;
      render();
      ended?.();
    }
  };
  line.onerror = () => {
    if (myToken === token) {
      state.speaking = false;
      render();
      failed();
    }
  };
  synth.speak(line);
}

// Every turn owns a separate stream. Release all tracks before uploading.
export async function capture(onFinish, onReady) {
  const context = new AudioContext();
  let stream;
  try {
    await context.resume();
    stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
    });
    const input = context.createMediaStreamSource(stream);
    const meter = context.createAnalyser();
    meter.fftSize = 1024;
    input.connect(meter);
    const recorder = new MediaRecorder(stream);
    const parts = [];
    const data = new Float32Array(meter.fftSize);
    const started = performance.now();
    let lastVoice = 0,
      voicedFrames = 0,
      discard = false;
    recorder.ondataavailable = (e) => parts.push(e.data);
    const end = (cancel = false) => {
      if (recorder.state === 'inactive') return;
      discard = cancel;
      recorder.stop();
      clearInterval(timer);
      stream.getTracks().forEach((track) => track.stop());
    };
    const timer = setInterval(() => {
      meter.getFloatTimeDomainData(data);
      const now = performance.now();
      if (data.reduce((sum, x) => sum + x * x, 0) / data.length > 0.00015) {
        lastVoice = now;
        voicedFrames++;
      }
      if ((voicedFrames > 4 && now - lastVoice > 1250) || now - started > 28000) end();
      else if (voicedFrames === 0 && now - started > 9000) end();
    }, 70);
    recorder.onstop = async () => {
      clearInterval(timer);
      stream.getTracks().forEach((track) => track.stop());
      try {
        if (discard) {
          onFinish(null);
          return;
        }
        const blob = new Blob(parts, { type: recorder.mimeType });
        const decoded = await context.decodeAudioData(await blob.arrayBuffer());
        const offline = new OfflineAudioContext(1, Math.ceil(decoded.duration * 16000), 16000);
        const source = offline.createBufferSource();
        source.buffer = decoded;
        source.connect(offline.destination);
        source.start();
        const audio = await offline.startRendering();
        const pcm = Int16Array.from(audio.getChannelData(0), (x) =>
          Math.max(-32768, Math.min(32767, x * 32767)),
        );
        onFinish(pcm);
      } catch {
        onFinish(null, true);
      } finally {
        await context.close();
      }
    };
    try {
      recorder.start();
    } catch (error) {
      clearInterval(timer);
      throw error;
    }
    onReady(end);
  } catch (error) {
    stream?.getTracks().forEach((track) => track.stop());
    await context.close();
    throw error;
  }
}
