import * as THREE from 'three';
import { FBXLoader } from 'three/addons/loaders/FBXLoader.js';

// Keep the animation rig independent of how voice is produced.
const shapes = [
  'aa',
  'E',
  'I',
  'O',
  'U',
  'PP',
  'FF',
  'SS',
  'TH',
  'CH',
  'DD',
  'RR',
  'KK',
  'nn',
  'MouthSmileLeft',
  'MouthSmileRight',
  'EyeBlinkLeft',
  'EyeBlinkRight',
  'BrowInnerUp',
  'JawOpen',
  'EyeLookOutLeft',
  'EyeLookInRight',
  'EyeLookOutRight',
  'EyeLookInLeft',
  'EyeLookDownLeft',
  'EyeLookDownRight',
];
const phonemes = {
  aa: 'aاَ',
  E: 'eيه',
  I: 'iyِ',
  O: 'oو',
  U: 'uُ',
  PP: 'bmpبم',
  FF: 'fvف',
  SS: 'szسزص',
  TH: 'ثذ',
  CH: 'jcxشج',
  DD: 'dtطتدض',
  RR: 'rر',
  KK: 'gkqقكغ',
  nn: 'lnلن',
};
function viseme(letter) {
  return Object.keys(phonemes).find((k) => phonemes[k].includes(letter)) || 'aa';
}

function trimMorphs(mesh) {
  const keep = Object.entries(mesh.morphTargetDictionary)
    .map(([label, index]) => [label.split('_').pop(), index])
    .filter(([name]) => shapes.includes(name));
  for (const [attr, targets] of Object.entries(mesh.geometry.morphAttributes)) {
    mesh.geometry.morphAttributes[attr] = keep.map(([name, i]) => {
      targets[i].name = name;
      return targets[i];
    });
  }
  mesh.updateMorphTargets();
}

function rotateWorld(bone) {
  const rest = bone.quaternion.clone();
  const basis = bone.parent.getWorldQuaternion(new THREE.Quaternion());
  const inverse = basis.clone().invert();
  const euler = new THREE.Euler();
  const q = new THREE.Quaternion();
  return (pitch, yaw, roll) => {
    q.setFromEuler(euler.set(pitch, yaw, roll));
    bone.quaternion.copy(inverse).multiply(q).multiply(basis).multiply(rest);
  };
}

// Move the points of the face to where they were fitted to the owner's photo.
export function reshape(mesh, shape) {
  const { position } = mesh.geometry.attributes;
  if (shape.length !== position.count * 3) return; // Made for another figure.
  for (let i = 0; i < shape.length; i++) position.array[i] += shape[i];
  position.needsUpdate = true;
}

/** `files` holds the addresses of one look. `dress` may change it before it is shown. */
export async function mountAvatar(
  stage,
  state,
  files,
  dress,
  canvas = stage.querySelector('canvas'),
) {
  const renderer = new THREE.WebGLRenderer({
    canvas,
    alpha: true,
    antialias: true,
    powerPreference: 'low-power',
  });
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.12;
  let scale = 1; // How large the page shows it. Small places need fewer pixels.
  const sharpen = () => renderer.setPixelRatio(Math.min(1.75, devicePixelRatio * scale));
  sharpen();
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(28, 1, 1, 400);
  const manager = new THREE.LoadingManager();
  // The original FBX refers to authoring paths. Bind only the local, packaged maps.
  manager.addHandler(/.*/i, {
    setPath() {
      return this;
    },
    load: () => new THREE.Texture(),
  });
  manager.setURLModifier(() => 'data:image/gif;base64,R0lGODlhAQABAAD/ACwAAAAAAQABAAACADs=');
  const texture = new THREE.TextureLoader();
  const read = async (url) => {
    const r = await fetch(url);
    if (!r.ok) throw Error('Avatar asset unavailable');
    return r.arrayBuffer();
  };
  const [model, shape, body, face, hair, normal] = await Promise.all([
    read(files.model).then((b) => new FBXLoader(manager).parse(b, '')),
    files.shape && read(files.shape).then((b) => new Float32Array(b)),
    ...['body', 'face', 'hair', 'normal'].map((k) => files[k] && texture.loadAsync(files[k])),
  ]);
  [body, face, hair].filter(Boolean).forEach((map) => {
    map.colorSpace = THREE.SRGBColorSpace;
    map.anisotropy = 4;
  });
  let mesh;
  model.traverse((node) => {
    if (node.isSkinnedMesh) mesh = node;
  });
  trimMorphs(mesh);
  if (shape) reshape(mesh, shape);
  if (dress) await dress(mesh, face);
  const skin = new THREE.MeshStandardMaterial({
    map: face,
    normalMap: normal,
    normalScale: new THREE.Vector2(0.48, 0.48),
    roughness: 0.76,
  });
  const clothes = new THREE.MeshStandardMaterial({ map: body, roughness: 0.62 });
  // Flat on purpose: these are thin cards, and the edge lights would draw each one.
  const strands = new THREE.MeshBasicMaterial({
    map: hair,
    visible: Boolean(hair),
    side: THREE.DoubleSide,
    transparent: true,
    depthWrite: false,
    opacity: 0.7,
    alphaTest: 0.04,
    color: 0x59493a,
  });
  mesh.material = [mesh.material].flat().map(({ name }) =>
    /opacity/i.test(name) ? strands : /head/i.test(name) ? skin : clothes,
  );
  // His hair is modelled as shells. Without shine, the edge lights leave it one dark shape.
  skin.onBeforeCompile = (shader) => {
    shader.fragmentShader = shader.fragmentShader.replace(
      '#include <lights_fragment_end>',
      `#include <lights_fragment_end>
      float lit = smoothstep(.012, .07, dot(diffuseColor.rgb, vec3(.3, .6, .1)));
      reflectedLight.directSpecular *= lit;
      reflectedLight.directDiffuse *= mix(.55, 1., lit);`,
    );
  };
  scene.add(model);
  model.updateMatrixWorld(true);
  const rotate = (name) => rotateWorld(model.getObjectByName('Bip01_' + name));
  const head = rotate('Head'),
    neck = rotate('Neck'),
    spine = rotate('Spine2');
  rotate('L_UpperArm')(0, 0, -0.61);
  rotate('R_UpperArm')(0, 0, 0.61);
  // A studio portrait: one soft key, and two gold lights that only draw the edges.
  scene.add(new THREE.HemisphereLight(0xfff6ea, 0x2a2018, 0.75));
  for (const [color, power, x, y, z] of [
    [0xfff3e4, 1.9, 2.6, 2.6, 5],
    [0xffead0, 0.55, -4, 1, 4],
    [0xffc06a, 4.6, -5, 1.1, -4.4],
    [0xffd596, 3, 5, 1.3, -4.6],
  ]) {
    const light = new THREE.DirectionalLight(color, power);
    light.position.set(x, y, z);
    scene.add(light);
  }
  // People differ in height. The frame follows the eyes.
  const eyes = model.getObjectByName('Bip01_Head').getWorldPosition(new THREE.Vector3()).y + 7;
  function resize() {
    const w = stage.clientWidth,
      h = stage.clientHeight;
    if (!w || !h) return;
    renderer.setSize(w, h, false);
    camera.aspect = w / h;
    camera.position.set(0, eyes - 1, Math.max(138, 66 / camera.aspect));
    camera.lookAt(0, eyes - 6, 0);
    camera.updateProjectionMatrix();
  }
  const watcher = new ResizeObserver(resize);
  watcher.observe(stage);
  resize();

  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  let blinkAt = 1.7,
    last = -1,
    gaze = 0,
    gazeAt = 2,
    tilt = 0,
    active = 0;
  const target = {};
  let frame;
  function tick(ms) {
    frame = requestAnimationFrame(tick);
    const time = ms / 1000;
    if (time - last < 0.032 || document.hidden || state.still || !stage.clientWidth) return;
    const delta = Math.min(0.15, time - last);
    last = time;
    const talking = Boolean(state.speaking);
    const thinking = Boolean(state.thinking);
    const listen = Boolean(state.listening);
    const motion = reduced.matches ? 0 : 1;
    if (time > blinkAt + 0.19) blinkAt = time + 2.3 + Math.random() * 3.3;
    if (time > gazeAt) {
      gaze = (Math.random() - 0.5) * 0.24;
      gazeAt = time + 1 + Math.random() * 2.5;
    }
    const blink = Math.max(
      0,
      Math.sin(Math.min(1, Math.max(0, (time - blinkAt) / 0.19)) * Math.PI),
    );
    active += (Number(talking) - active) * Math.min(1, delta * 8);
    tilt += ((listen ? -0.11 : thinking ? 0.08 : 0) - tilt) * Math.min(1, delta * 4);
    const breath = Math.sin(2.1 * time);
    const nod = active * (0.02 * Math.sin(time * 5.7) + 0.008 * Math.sin(time * 10));
    spine(motion * breath * 0.007, 0, 0);
    neck((-0.015 + nod) * motion, Math.sin(time * 0.75) * 0.023 * motion, tilt * 0.36 * motion);
    head(
      (0.012 * breath + nod + 0.05 * Number(thinking)) * motion,
      (0.027 * Math.sin(time * 1.4) + gaze * 0.15) * motion,
      (tilt + 0.015 * Math.sin(time * 0.9)) * motion,
    );

    for (const key of shapes) target[key] = 0;
    target.MouthSmileLeft = target.MouthSmileRight = talking ? 0.12 : 0.36;
    target.EyeBlinkLeft = target.EyeBlinkRight = blink * motion;
    target.EyeLookInLeft = target.EyeLookOutRight = Math.max(0, -gaze) * motion;
    target.EyeLookInRight = target.EyeLookOutLeft = Math.max(0, gaze) * motion;
    target.EyeLookDownLeft = target.EyeLookDownRight = thinking ? 0.22 : 0;
    target.BrowInnerUp = 0.07 + (listen ? 0.32 : 0) + active * 0.1 * (1 + breath);
    if (talking) {
      const offset = Math.floor((ms - state.wordTime) / 72);
      const char = state.phrase[state.charIndex + offset] || ' ';
      if (state.audioLevel !== undefined) {
        const sound = viseme(char.toLowerCase());
        target[sound] = .62 * state.audioLevel;
        target.JawOpen = .16 * state.audioLevel;
      } else if (/[\p{L}\d]/u.test(char)) {
        const sound = viseme(char.toLowerCase());
        target[sound] = 0.45 + 0.25 * Math.sin(time * 19) ** 2;
        target.JawOpen = sound === 'PP' ? 0 : 0.09;
      }
    }
    for (const [name, index] of Object.entries(mesh.morphTargetDictionary)) {
      const speed = name.startsWith('EyeBlink') ? 42 : 23;
      mesh.morphTargetInfluences[index] +=
        (target[name] - mesh.morphTargetInfluences[index]) * Math.min(1, delta * speed);
    }
    renderer.render(scene, camera);
  }
  tick(performance.now());
  stage.classList.add('ready');
  return {
    detail(next) {
      if (next === scale) return;
      scale = next;
      sharpen();
      resize();
      renderer.render(scene, camera); // A resized canvas is empty until it is drawn.
    },
    /** A still picture of it, for the time before the 3D figure loads. */
    async snapshot(width, height) {
      renderer.setPixelRatio(1);
      renderer.setSize(width, height, false);
      camera.aspect = width / height;
      camera.position.z = Math.max(138, 66 / camera.aspect);
      camera.updateProjectionMatrix();
      renderer.render(scene, camera);
      return new Promise((done) => canvas.toBlob(done, 'image/webp', 0.92));
    },
    dispose() {
      cancelAnimationFrame(frame);
      watcher.disconnect();
      scene.traverse((node) => node.geometry?.dispose());
      for (const map of [body, face, hair, normal]) map?.dispose();
      for (const material of [skin, clothes, strands]) material.dispose();
      renderer.dispose();
    },
  };
}
