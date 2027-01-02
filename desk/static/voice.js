// Play a voice before it is saved.
let context, playing;
function listenTo(root, page) {
  for (const form of root.querySelectorAll('[data-voice]')) {
    const button = form.querySelector('[value=listen]');
    const status = form.querySelector('[role=status]');
    button.hidden = false;
    splitProviders(form.querySelector('select'));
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
        const response = await fetch(form.getAttribute('action') || page, { method: 'POST', body, redirect: 'manual' });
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

// The voices arrive in groups named `provider · group`. Show one provider at a time.
function splitProviders(voices) {
  const groups = [...voices.querySelectorAll('optgroup')];
  if (!groups.length) return;
  const device = voices.options[0];
  const owner = (group) => group.label.split(' · ')[0];
  const providers = document.createElement('select');
  providers.id = `${voices.id}-provider`;
  providers.add(new Option(device.text, ''));
  for (const name of new Set(groups.map(owner))) providers.add(new Option(name, name));
  const label = Object.assign(document.createElement('label'), {
    htmlFor: providers.id,
    textContent: 'المزوّد:',
  });
  const voiceLabel = voices.previousElementSibling;
  voiceLabel.before(label, providers);
  const names = new Map(groups.map((group) => [group, owner(group)]));
  for (const group of groups) group.label = group.label.split(' · ')[1] || group.label;
  const current = voices.selectedOptions[0]?.closest('optgroup');
  providers.value = current ? names.get(current) : '';
  function show(keep) {
    const shown = groups.filter((group) => names.get(group) === providers.value);
    voices.replaceChildren(...(providers.value ? shown : [device]));
    if (!keep) voices.selectedIndex = 0;
    for (const part of [voiceLabel, voices]) part.style.display = providers.value ? '' : 'none';
  }
  providers.addEventListener('change', () => show(false));
  show(true);
}
