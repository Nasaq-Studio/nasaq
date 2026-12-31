// Only voices advertised by the browser as local may read private workspace data.
const synth = window.speechSynthesis;
let token = 0;
let arabicPlayback, audioContext;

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
  arabicPlayback?.abort();
  arabicPlayback = undefined;
  synth?.cancel();
  state.preparing = false;
  state.audioLevel = undefined;
  state.speaking = false;
}

// Start the first sentence promptly and prepare only one more while it plays.
function phrases(text) {
  const parts = [];
  let first = 0;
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

async function speakArabic(state, text, render, options, signal) {
  prepareAudio();
  const context = audioContext;
  if (!context) throw Error('No audio context');
  const chunks = phrases(text);
  if (!chunks.length) throw Error('No speech');
  async function load(chunk) {
    const response = await fetch(options.url, {
      method: 'POST',
      signal,
      redirect: 'error',
      cache: 'no-store',
      headers: { 'X-CSRFToken': options.csrf },
      body: new URLSearchParams({ text: chunk.value }),
    });
    if (!response.ok) throw Error('Speech unavailable');
    const buffer = await context.decodeAudioData(await response.arrayBuffer());
    return buffer;
  }
  state.preparing = true;
  state.phrase = text;
  state.charIndex = 0;
  render();
  let pending = load(chunks[0]);
  for (const [index, chunk] of chunks.entries()) {
    const buffer = await pending;
    if (signal.aborted) return;
    if (!buffer || context.state !== 'running') throw Error('Cannot play audio');
    if (chunks[index + 1]) pending = load(chunks[index + 1]).catch(() => null);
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
  if (language === 'ar' && /\p{Script=Arabic}/u.test(text)) {
    arabicPlayback = new AbortController();
    speakArabic(state, text, render, options, arabicPlayback.signal)
      .then(() => {
        if (myToken !== token) return;
        silence(state);
        render();
        ended?.();
      })
      .catch(() => {
        if (myToken !== token) return;
        silence(state);
        render();
        if (voiceFor('ar')) speakNative(state, text, 'ar', render, failed, ended);
        else failed();
      });
    return;
  }
  speakNative(state, text, language === 'ar' ? 'en' : language, render, failed, ended);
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
