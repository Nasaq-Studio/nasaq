// Play a voice before it is saved.
let context, playing;
function listenTo(root, page) {
  for (const form of root.querySelectorAll('[data-voice]')) {
    const button = form.querySelector('[value=listen]');
    const status = form.querySelector('[role=status]');
    button.hidden = false;
    button.addEventListener('click', async (event) => {
      event.preventDefault();
      playing?.stop();
      context ??= new AudioContext();
      context.resume(); // Allowed only while the click is handled.
      const body = new URLSearchParams(new FormData(form));
      body.set('action', 'listen');
      button.disabled = true;
      status.textContent = 'لحظة…';
      try {
        const response = await fetch(page, { method: 'POST', body, redirect: 'manual' });
        if (response.type === 'opaqueredirect') {
          status.textContent = 'انتهت مدة التأكيد. أعد تحميل الصفحة ثم استمع.';
        } else if (!response.ok) {
          status.textContent = (await response.json()).error;
        } else {
          playing = context.createBufferSource();
          playing.buffer = await context.decodeAudioData(await response.arrayBuffer());
          playing.connect(context.destination);
          playing.start();
          status.textContent = '';
        }
      } catch {
        status.textContent = 'تعذّر تشغيل الصوت. أعد المحاولة.';
      }
      button.disabled = false;
    });
  }
}
