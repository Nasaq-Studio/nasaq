// Fits what an image model painted to the 3D head. Everything here runs in the owner's browser.
import { FilesetResolver, FaceLandmarker } from '@mediapipe/tasks-vision';

const SIZE = 1024;
const LIPS = new Set(
  '0 11 12 13 14 15 16 17 37 38 39 40 41 42 61 62 72 73 74 76 77 78 80 81 82 84 85 86 87 88 89 90 91 95 96 146 178 179 180 181 183 184 185 191 267 268 269 270 271 272 291 292 302 303 304 306 307 308 310 311 312 314 315 316 317 318 319 320 321 324 325 402 403 404 405 407 408 409 415'
    .split(' ')
    .map(Number),
);

let detector;
async function marks(image, files) {
  detector ??= await FaceLandmarker.createFromOptions(
    await FilesetResolver.forVisionTasks(files.wasm),
    { baseOptions: { modelAssetPath: files.model }, runningMode: 'IMAGE', numFaces: 1 },
  );
  const face = detector.detect(image).faceLandmarks[0];
  if (!face) throw Error('no-face');
  // Depth shares the scale of x.
  const w = image.width, h = image.height;
  return face.slice(0, 468).map(({ x, y, z }) => [x * w, y * h, z * w]);
}

/** Where the face is on a photo, as x, y, width and height, or nothing. */
export async function face(image, files) {
  try {
    const points = await marks(image, files);
    const [xs, ys] = [0, 1].map((k) => points.map((p) => p[k]));
    const x = Math.min(...xs), y = Math.min(...ys);
    return [x, y, Math.max(...xs) - x, Math.max(...ys) - y];
  } catch {
    return null;
  }
}

export async function load(url) {
  return createImageBitmap(await (await fetch(url)).blob());
}
function canvasOf(image, size = SIZE) {
  const canvas = new OffscreenCanvas(size, size);
  canvas.getContext('2d', { willReadFrequently: true }).drawImage(image, 0, 0, size, size);
  return canvas;
}

// How far each place moves: near a mark it follows that mark, and far away it stays.
function field(from, moves, reach) {
  return (...at) => {
    const sum = moves[0].map(() => 0);
    let total = 0, near = Infinity;
    for (let i = 0; i < from.length; i++) {
      let d = 0;
      for (let k = 0; k < at.length; k++) d += (at[k] - from[i][k]) ** 2;
      near = Math.min(near, d);
      const weight = 1 / (d + reach * reach * 0.02) ** 2;
      total += weight;
      for (let k = 0; k < sum.length; k++) sum[k] += weight * moves[i][k];
    }
    const fade = Math.exp(-near / (2 * reach * reach));
    return sum.map((value) => (value / total) * fade);
  };
}

// The painted face, moved so that its eyes, nose and mouth sit on those of the model.
function align(painted, now, wanted) {
  const source = canvasOf(painted).getContext('2d').getImageData(0, 0, SIZE, SIZE).data;
  const move = field(
    wanted.map(([x, y]) => [x, y]),
    wanted.map(([x, y], i) => [now[i][0] - x, now[i][1] - y]),
    60,
  );
  const step = 8, side = SIZE / step + 1;
  const grid = new Float32Array(side * side * 2);
  for (let y = 0; y < side; y++)
    for (let x = 0; x < side; x++) grid.set(move(x * step, y * step), (y * side + x) * 2);
  const result = new OffscreenCanvas(SIZE, SIZE);
  const context = result.getContext('2d');
  const out = context.createImageData(SIZE, SIZE);
  const mix = (a, b, t) => a + (b - a) * t;
  for (let y = 0; y < SIZE; y++)
    for (let x = 0; x < SIZE; x++) {
      const gx = Math.floor(x / step), gy = Math.floor(y / step);
      const tx = x / step - gx, ty = y / step - gy;
      const at = (k) => {
        const p = (gy * side + gx) * 2 + k;
        return mix(mix(grid[p], grid[p + 2], tx), mix(grid[p + side * 2], grid[p + side * 2 + 2], tx), ty);
      };
      const sx = Math.min(SIZE - 1.01, Math.max(0, x + at(0)));
      const sy = Math.min(SIZE - 1.01, Math.max(0, y + at(1)));
      const ix = Math.floor(sx), iy = Math.floor(sy), fx = sx - ix, fy = sy - iy;
      const p = (iy * SIZE + ix) * 4, o = (y * SIZE + x) * 4;
      for (let k = 0; k < 3; k++)
        out.data[o + k] = mix(
          mix(source[p + k], source[p + 4 + k], fx),
          mix(source[p + SIZE * 4 + k], source[p + SIZE * 4 + 4 + k], fx),
          fy,
        );
      out.data[o + 3] = 255;
    }
  context.putImageData(out, 0, 0);
  return result;
}

// Where a place on the texture is on the model.
function locate(geometry, groups, spots) {
  const { position, uv } = geometry.attributes;
  const order = geometry.index?.array;
  const found = spots.map(() => null);
  for (const t of groups.flatMap((g) => Array.from({ length: g.count / 3 }, (_, n) => g.start + n * 3))) {
    const [a, b, c] = [0, 1, 2].map((k) => (order ? order[t + k] : t + k));
    const ax = uv.getX(a), ay = uv.getY(a);
    const ux = uv.getX(b) - ax, uy = uv.getY(b) - ay, vx = uv.getX(c) - ax, vy = uv.getY(c) - ay;
    const area = ux * vy - vx * uy;
    if (!area) continue;
    spots.forEach(([x, y], i) => {
      if (found[i]) return;
      const px = x / SIZE - ax, py = 1 - y / SIZE - ay;
      const s = (px * vy - vx * py) / area, r = (ux * py - px * uy) / area;
      if (s < -1e-4 || r < -1e-4 || s + r > 1.0001) return;
      found[i] = ['getX', 'getY', 'getZ'].map(
        (k) => position[k](a) * (1 - s - r) + position[k](b) * s + position[k](c) * r,
      );
    });
  }
  return found;
}

// The turn, size and place that bring one set of points closest to another (Horn).
function pose(from, to) {
  const mean = (set) => [0, 1, 2].map((k) => set.reduce((sum, p) => sum + p[k], 0) / set.length);
  const a = mean(from), b = mean(to);
  const S = [0, 1, 2].map((i) =>
    [0, 1, 2].map((j) => from.reduce((sum, p, n) => sum + (p[i] - a[i]) * (to[n][j] - b[j]), 0)),
  );
  const N = [
    [S[0][0] + S[1][1] + S[2][2], S[1][2] - S[2][1], S[2][0] - S[0][2], S[0][1] - S[1][0]],
    [S[1][2] - S[2][1], S[0][0] - S[1][1] - S[2][2], S[0][1] + S[1][0], S[2][0] + S[0][2]],
    [S[2][0] - S[0][2], S[0][1] + S[1][0], S[1][1] - S[0][0] - S[2][2], S[1][2] + S[2][1]],
    [S[0][1] - S[1][0], S[2][0] + S[0][2], S[1][2] + S[2][1], S[2][2] - S[0][0] - S[1][1]],
  ];
  const shift = N.flat().reduce((sum, v) => sum + Math.abs(v), 0);
  let q = [1, 0.1, 0.1, 0.1];
  for (let n = 0; n < 3000; n++) {
    q = N.map((row, i) => row.reduce((sum, v, j) => sum + v * q[j], 0) + shift * 0.25 * q[i]);
    const length = Math.hypot(...q);
    q = q.map((v) => v / length);
  }
  const [w, x, y, z] = q;
  const R = [
    [1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)],
    [2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)],
    [2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)],
  ];
  const turn = (p) => R.map((row) => row.reduce((sum, v, k) => sum + v * (p[k] - a[k]), 0));
  let over = 0, under = 0;
  from.forEach((p, n) => {
    const t = turn(p);
    for (let k = 0; k < 3; k++) (over += t[k] * (to[n][k] - b[k])), (under += t[k] ** 2);
  });
  const scale = over / under;
  return (p) => turn(p).map((v, k) => v * scale + b[k]);
}

/** `photo`, `painted` and `base` are images. Returns the fitted texture and how every vertex moves. */
export async function fit({ photo, painted, base, geometry, groups, files, strength = 0.55 }) {
  const wanted = await marks(canvasOf(base), files);
  const now = await marks(canvasOf(painted), files);
  const texture = align(painted, now, wanted);
  const face = (await marks(photo, files)).map(([x, y, z]) => [x, -y, -z]);
  const places = locate(geometry, groups, wanted);
  const use = places.map((p, i) => i).filter((i) => places[i] && !LIPS.has(i));
  const onto = pose(use.map((i) => face[i]), use.map((i) => places[i]));
  const from = use.map((i) => places[i]);
  const width = Math.hypot(...[0, 1, 2].map((k) => (places[234] ?? from[0])[k] - (places[454] ?? from.at(-1))[k]));
  const moves = use.map((i) => onto(face[i]).map((v, k) => (v - places[i][k]) * strength));
  const move = field(from, moves, width * 0.22);
  const { position } = geometry.attributes;
  const shape = new Float32Array(position.count * 3);
  const index = geometry.index?.array, seen = new Set();
  for (const t of groups.flatMap((g) => Array.from({ length: g.count }, (_, n) => g.start + n))) {
    const v = index ? index[t] : t;
    if (seen.has(v)) continue;
    seen.add(v);
    shape.set(move(position.getX(v), position.getY(v), position.getZ(v)), v * 3);
  }
  return { texture, shape, debug: { found: use.length, width, biggest: Math.max(...moves.map((m) => Math.hypot(...m))) } };
}
