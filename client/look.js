// Makes a look from the owner's photo. Loaded only when it is needed.
import { face, fit, load } from './likeness.js';
import { reshape } from './avatar.js';

const files = { wasm: '/static/face', model: '/static/face/face_landmarker.task' };
const webp = (canvas, quality = 0.9) =>
  canvas.convertToBlob
    ? canvas.convertToBlob({ type: 'image/webp', quality })
    : new Promise((done) => canvas.toBlob(done, 'image/webp', quality));

function cut(image, x, y, width, height, longest) {
  const scale = Math.min(1, longest / Math.max(width, height));
  const canvas = new OffscreenCanvas(Math.round(width * scale), Math.round(height * scale));
  canvas.getContext('2d').drawImage(image, x, y, width, height, 0, 0, canvas.width, canvas.height);
  return canvas;
}

/** Check a photo on this computer, and cut it to what the drawing needs. */
async function prepare(file) {
  let image;
  try {
    image = await createImageBitmap(file, { imageOrientation: 'from-image' });
  } catch {
    throw Error('الملف ده مش صورة أقدر أفتحها. جرّب JPG أو PNG.');
  }
  const whole = cut(image, 0, 0, image.width, image.height, 1400);
  const found = await face(whole, files);
  if (!found) throw Error('مش لاقي وش واضح في الصورة. جرّب صورة من قدام ونورها كويس.');
  const scale = image.width / whole.width;
  const [x, y, width, height] = found.map((value) => value * scale);
  if (width < 60) throw Error('الوش صغير في الصورة. جرّب صورة أقرب أو أوضح.');
  // The whole head with its hair, beard and neck, as a square inside the photo.
  const side = Math.min(image.width, image.height, Math.max(width, height) * 2);
  const left = Math.min(image.width - side, Math.max(0, x + width / 2 - side / 2));
  const top = Math.min(image.height - side, Math.max(0, y + height * 0.42 - side / 2));
  const close = cut(image, left, top, side, side, 1024);
  return { photo: await webp(whole), close: await webp(close, 0.94) };
}

/** Fit the finished drawings to the figure and send back the result. */
async function finish(making, csrf) {
  const at = (part) => `/look/${making.id}/${part}/`;
  const send = async (data) => {
    const response = await fetch(at('fitted'), {
      method: 'POST',
      headers: { 'X-CSRFToken': csrf },
      body: data,
    });
    return response.ok ? (await response.json()).files : null;
  };
  const stage = document.createElement('div');
  stage.style.cssText = 'position:fixed;left:-3000px;top:0;width:1100px;height:860px';
  stage.innerHTML = '<canvas style="width:100%;height:100%"></canvas>';
  document.body.append(stage);
  let figure, result;
  try {
    const [photo, painted, base, body] = await Promise.all([
      load(at('close')),
      load(at('head')),
      load(making.base.face),
      load(at('body')),
    ]);
    const clothes = await webp(cut(body, 0, 0, body.width, body.height, 1024), 0.9);
    const dress = async (mesh, map) => {
      const names = [mesh.material].flat().map((material) => material.name);
      const { geometry } = mesh;
      const groups = geometry.groups.filter((g) => /head/i.test(names[g.materialIndex]));
      result = await fit({ photo, painted, base, geometry, groups, files });
      reshape(mesh, result.shape);
      map.image = result.texture;
      map.needsUpdate = true;
    };
    const address = URL.createObjectURL(clothes);
    figure = await window.nasaq.mountAvatar(stage, {}, { ...making.base, body: address }, dress);
    await new Promise((done) => setTimeout(done, 400)); // The arms come down and it blinks.
    const data = new FormData();
    data.append('head', await webp(result.texture, 0.93), 'head.webp');
    data.append('body', clothes, 'body.webp');
    data.append('portrait', await figure.snapshot(1100, 860), 'portrait.webp');
    data.append('shape', new Blob([result.shape.buffer]), 'shape.bin');
    URL.revokeObjectURL(address);
    return await send(data);
  } catch (error) {
    console.error(error);
    const data = new FormData();
    data.append('error', '1');
    await send(data).catch(() => {});
    return null;
  } finally {
    figure?.dispose();
    stage.remove();
  }
}

window.nasaqLook = { prepare, finish };
