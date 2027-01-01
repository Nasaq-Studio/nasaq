// The one figure on the page. Work, talk and the look screen all use this same one.
import { mountAvatar } from './avatar.js';

const stage = document.getElementById('stage');
const person = document.getElementById('person');
const state = {
  speaking: false,
  thinking: false,
  listening: false,
  starting: false,
  transcribing: false,
  ready: false,
};
let figure, wanted, scale = 1, later;

/** Show one look. The still picture covers the time until the 3D figure is ready. */
async function wear(files) {
  const key = JSON.stringify(files);
  if (key === wanted) return;
  wanted = key;
  if (person.getAttribute('src') !== files.portrait) person.src = files.portrait;
  const canvas = document.createElement('canvas');
  const old = stage.querySelector('canvas');
  const before = figure;
  stage.classList.remove('ready');
  stage.append(canvas);
  try {
    const next = await mountAvatar(stage, state, files, null, canvas);
    if (key !== wanted) {
      next.dispose();
      canvas.remove();
      return;
    }
    figure = next;
    figure.detail(scale);
  } catch {
    canvas.remove(); // Without WebGL the picture stays, and everything else works.
    figure = undefined;
  }
  before?.dispose();
  old?.remove();
}

/** The page says how large the figure is, once it has arrived. */
function detail(next) {
  scale = Math.max(0.3, Math.ceil(next * 5) / 5);
  clearTimeout(later);
  later = setTimeout(() => figure?.detail(scale), 600);
}

window.nasaq = { state, wear, detail, mountAvatar };
document.dispatchEvent(new Event('figure'));
wear(JSON.parse(document.getElementById('now').textContent).look.files);
