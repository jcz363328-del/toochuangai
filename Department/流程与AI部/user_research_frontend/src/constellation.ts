import { clamp, createPortrait, ease, rgba, sat } from './portrait';

export type ConstellationMode = 'portrait' | 'scatter' | 'cloud';
export type Scene = {
  mode: ConstellationMode;
  total: number;
  weights: number[];
  focused: boolean;
  playing: boolean;
  openCard: (offset: number, cluster: number) => void;
};
type Press = {
  pointerId: number;
  x: number;
  y: number;
  yaw: number;
  pitch: number;
  index: number;
  dragging: boolean;
};
type Transition = { from: number[][]; past: number; time: number; len: number };
const { cos, sin, PI: pi } = Math;
const full = pi * 2;
const mix = (a: number, b: number, t: number) => a + (b - a) * t;
const limit = 768;

// Keep label hit areas and the center of each particle group together.
function groups(count: number, small: boolean) {
  if (count === 1) return [[0.5, 0.48]];
  if (count === 2)
    return small
      ? [
          [0.5, 0.32],
          [0.5, 0.65],
        ]
      : [
          [0.28, 0.47],
          [0.72, 0.47],
        ];
  if (count === 3)
    return [
      [0.5, 0.3],
      [0.26, 0.65],
      [0.74, 0.65],
    ];
  if (count === 4)
    return [
      [0.26, 0.33],
      [0.74, 0.31],
      [0.26, 0.68],
      [0.74, 0.66],
    ];
  return small
    ? [
        [0.49, 0.49],
        [0.235, 0.28],
        [0.752, 0.245],
        [0.238, 0.7],
        [0.745, 0.721],
      ]
    : [
        [0.5, 0.485],
        [0.213, 0.281],
        [0.786, 0.269],
        [0.215, 0.71],
        [0.777, 0.7],
      ];
}

export function mountConstellation(canvas: HTMLCanvasElement, mesh: ArrayBuffer) {
  const room = canvas.parentElement!;
  const hint = room.querySelector<HTMLElement>('.vl-card-hint')!;
  const g = canvas.getContext('2d')!;
  const portrait = createPortrait(mesh);
  const { points: V, gain, deck, faces } = portrait;
  const N = V.length / 6;
  let seed = 201;
  const rand = () => (seed = (Math.imul(1664525, seed) + 1013904223) >>> 0) / 4294967296;
  let W = 0,
    H = 0,
    S = 0,
    CX = 0,
    CY = 0,
    D = 1,
    elapsed = 0,
    spin = 0,
    mode: ConstellationMode = 'portrait',
    focused = false,
    playing = false,
    visible = false,
    raf = 0,
    prev = 0;
  let yaw = 0,
    aim = 0,
    tilt = 0,
    pitch = 0,
    overX = -1000,
    overY = -1000,
    hold: Press | null = null;
  let highlighted = -1;
  let openCard: Scene['openCard'] | undefined;
  let head = 1,
    transition: Transition | null = null;
  let total = 0,
    coords: number[][] = [],
    weights: number[] = [];
  let members: HTMLElement[] = [],
    words: HTMLButtonElement[] = [];
  const cards = Array.from({ length: limit }, (_, i) => {
    let j;
    do {
      j = 6 * Math.floor(rand() * N);
    } while (V[j + 1] < -1.28);
    const a = rand() * full,
      r = rand(),
      f = rand(),
      z = rand() * 2 - 1;
    return {
      k: i % 5,
      offset: 0,
      j,
      a,
      r,
      f,
      z,
      u: rand(),
      v: rand(),
      w: rand(),
      l: rand(),
      x: 0,
      y: 0,
      size: 0,
      o: 0,
      t: 0,
    };
  });
  const bg = Array.from({ length: 570 }, () => [rand(), rand(), rand(), rand() * full]);

  function resize() {
    resetPointer();
    W = room.clientWidth;
    H = room.clientHeight;
    if (!W || !H) return;
    CX = W * 0.5;
    CY = H * 0.473;
    S = Math.min(H * 0.283, W * 0.33);
    // Bound full-screen buffers and keep the fixed point mesh dense on large displays.
    D = Math.min(clamp(1.5, devicePixelRatio || 1, 1.85), 315 / S, Math.sqrt(3_000_000 / (W * H)));
    canvas.width = Math.ceil(W * D);
    canvas.height = Math.ceil(H * D);
    portrait.resize(S, D);
    coords = groups(weights.length, W < 505);
    request();
  }

  // Sample fixed ranks in the current result. For a cloud, take the same
  // evenly spaced sample across the concatenated lists of label matches.
  // Each visible tile then has a valid position within its own list, even for
  // rare tags. A multi-select profile may legitimately occur in two groups.
  function update(scene: Scene) {
    resetPointer();
    const first = !total && !openCard;
    openCard = scene.openCard;
    const moving = scene.mode !== mode || focused !== scene.focused;
    const wasPlaying = playing;
    playing = scene.playing;
    if (playing !== wasPlaying) prev = 0;
    mode = scene.mode;
    focused = scene.focused;
    weights = scene.weights;
    coords = groups(weights.length, W < 505);
    words = Array.from(room.querySelectorAll<HTMLButtonElement>('.vl-word'));
    members = Array.from(room.querySelectorAll<HTMLElement>('.vl-member'));
    for (const thumb of room.querySelectorAll<HTMLCanvasElement>('.vl-member canvas')) {
      const i = Number(thumb.dataset.tone);
      const ctx = thumb.getContext('2d');
      ctx?.clearRect(0, 0, thumb.width, thumb.height);
      ctx?.drawImage(faces[i], 0, 0);
    }
    const grouped = mode === 'cloud' && !focused;
    const count = grouped ? weights.reduce((a, b) => a + b, 0) : scene.total;
    total = Math.min(limit, count);
    for (let i = 0; i < total; i++) {
      let offset = Math.floor(((i + 0.5) * count) / total);
      let k = 0;
      if (grouped) {
        while (k + 1 < weights.length && offset >= weights[k]) offset -= weights[k++];
      }
      cards[i].offset = offset;
      cards[i].k = mode === 'cloud' ? k : i % 5;
    }
    if (!playing) transition = null;
    else if (first) {
      transition = {
        time: -0.31,
        len: 2.15,
        past: 0.29,
        from: cards.map((p) => [p.u * W, p.l * H, 3 + p.w ** 3 * 34, 0.12 + 0.69 * p.r, p.a * 0.16]),
      };
    } else if (moving) {
      transition = { from: cards.map((p) => [p.x, p.y, p.size, p.o, p.t]), past: head, time: elapsed, len: 1.8 };
      aim = 0;
      pitch = 0;
    }
    request();
  }
  function background() {
    g.clearRect(0, 0, W, H);
    g.globalCompositeOperation = 'source-over';
    for (const a of bg) {
      g.fillStyle = rgba(a[3] < 3 ? 0 : 2, 0.12 + a[2] * 0.46);
      const x = a[0] * W + 4 * sin(spin * 0.26 + a[3]),
        y = a[1] * H + 7 * cos(spin * 0.18 + a[3]);
      const s = 0.35 + a[2] ** 4 * 1.35;
      g.fillRect(x, y, s, s);
    }
    if (head < 0.01) return;
    g.save();
    g.translate(CX, CY);
    g.rotate(-0.28);
    g.globalCompositeOperation = 'lighter';
    for (let i = 0; i < 14; i++) {
      g.beginPath();
      const angle = spin * (i % 2 ? 0.02 : -0.018) + 3.34 + i * 0.167;
      g.strokeStyle = rgba(i < 6 ? 0 : 2, head * (0.067 + 0.066 * sin(i + 2) ** 2));
      g.lineWidth = i % 4 ? 0.49 : 1;
      g.ellipse(0, 0, S * (1.58 + i * 0.092), S * (0.53 + i * 0.041), 0.032 * i, angle, angle + 3.4);
      g.stroke();
    }
    g.restore();
  }
  function render(tm: number) {
    raf = 0;
    if (!visible || !W || !openCard || document.hidden) return;
    if (playing && prev && tm - prev < 31) {
      request();
      return;
    }
    const dt = prev ? Math.min(0.08, (tm - prev) / 1000) : 0.016;
    prev = tm;
    if (playing) {
      spin += dt;
      elapsed += dt;
    }
    const amt = playing ? 1 - Math.exp(-dt * 6) : 1;
    yaw = mix(yaw, aim, amt);
    tilt = mix(tilt, pitch, amt);
    const yrot = -1.245 + sin(spin * 0.35) * 0.212 + yaw,
      rx = -0.136 + tilt + cos(spin * 0.25) * 0.032;
    const co = cos(yrot),
      si = sin(yrot),
      ca = cos(rx),
      sa = sin(rx);
    const progress = transition ? sat((elapsed - transition.time) / transition.len) : 1;
    const target = mode === 'portrait' ? 1 : 0;
    head = transition
      ? mix(transition.past, target, ease(target ? (progress - 0.21) * 1.43 : progress * 1.63))
      : target;
    g.setTransform(D, 0, 0, D, 0, 0);
    g.globalAlpha = 1;
    background();
    portrait.paint(g, { S, D, CX, CY, yrot, rx, spin, head });
    const scale = clamp(0.62, Math.min(W / 704, H / 470), 1.15),
      spread = Math.min(W * 0.42, H * 0.55),
      small = W < 505;

    const centers = coords.map(([cx, cy], k) => {
      const x = cx * W + cos(0.34 * spin + k * 2.3) * 4,
        y = cy * H + sin(spin * 0.51 + k * 1.7) * 5;
      const b = words[k];
      if (b && mode === 'cloud') {
        const p = ease((progress - 0.35 - k * 0.05) * 3.05);
        b.style.opacity = String(p);
        b.style.transform =
          'translate(' + x + 'px,' + y + 'px) translate(-50%,-50%) scale(' + (0.79 + 0.21 * p) + ')';
        b.style.pointerEvents = p > 0.72 ? 'auto' : 'none';
        const r = spread * (focused ? 1 : 0.65),
          light = g.createRadialGradient(x, y, 0, x, y, r);
        light.addColorStop(0, rgba(k, p * 0.24));
        light.addColorStop(1, rgba(k, 0));
        g.fillStyle = light;
        g.fillRect(x - r, y - r, r * 2, r * 2);
      }
      return [x, y];
    });
    g.globalCompositeOperation = 'lighter';
    const underTitle = (x: number, y: number) =>
      0.14 + 0.86 * ease((Math.hypot((x - 78) * 0.58, y - 39) - 34) / 48);
    for (let i = 0; i < total; i++) {
      const p = cards[i],
        k = p.k;
      let x, y, s, o, turn;
      const a = p.a + spin * (0.041 + p.u * 0.037) + yaw * 0.63;
      const z = sin(a + p.a) * 0.5 + 0.5;
      if (mode === 'portrait') {
        if (i < total * 0.46) {
          const j = p.j,
            l = co * V[j] + si * V[j + 2],
            b = -si * V[j] + co * V[j + 2];
          const depth = b * ca + V[j + 1] * sa,
            sc = S / (1 - depth * 0.082);
          const drift = p.r ** 3 * (0.085 + 0.38 * ease(l + 0.25));
          x = CX + sc * (l + drift * cos(a));
          y = CY - sc * (V[j + 1] * ca - b * sa + drift * sin(a));
          o = (0.14 + 0.53 * p.f) * sat((depth + 0.17) * 2.5) * (0.4 + 0.6 * gain[j / 6]);
          s = (2.5 + 7 * p.r ** 2) * scale;
          turn = (p.u - 0.5) * 0.68;
        } else {
          const rad = 0.9 + 1.69 * p.r ** 1.53;
          const phase = a + (p.r - 0.5) * 1.22;
          const depth = sin(phase);
          const u = cos(phase) * rad,
            v = sin(phase) * rad * (0.6 + 0.28 * p.w);
          x = CX + Math.max(S, W * 0.175) * (u + 0.33 * v);
          y = CY + S * (v - 0.29 * u + (p.l - 0.5) * 0.72);
          const outer = ease((Math.hypot((x - CX) / S, ((y - CY) * 0.72) / S) - 0.65) * 3.5);
          s = scale * (2.7 + p.f ** 4 * 19 + z * 5) * (1 + p.r * 0.51);
          o = (0.16 + 0.62 * p.f) * (0.045 + outer * 0.955) * (0.92 - 0.39 * p.r);
          turn = (p.v - 0.5) * 1.2 + cos(a) * 0.27;
        }
      } else if (mode === 'scatter') {
        const phase = spin * 0.066 + p.a + yaw * 0.9;
        const zz = 0.5 + 0.5 * sin(phase);
        const rot = 0.3 * p.z + 0.19 * sin(spin * 0.22);
        x = CX + W * (cos(phase) * (0.18 + 0.4 * p.r) + p.z * 0.145);
        y =
          CY +
          H * ((p.l - 0.5) * 0.96 + rot * 0.24 + cos(phase) * tilt * 0.29 + 0.035 * cos(spin * 0.2 + p.u * full));
        const forceX = x - overX,
          forceY = y - overY;
        const impulse = 0.58 * (1 - ease(Math.hypot(forceX, forceY) / 115));
        x += impulse * forceX;
        y += impulse * forceY;
        s = (3.5 + zz ** 2.7 * (10 + 27 * p.f ** 3)) * scale;
        o = 0.115 + 0.65 * zz * zz;
        turn = (p.r - 0.5) * 0.96 + cos(a + p.r) * 0.24;
      } else {
        const center = centers[k],
          focus = focused || weights.length === 1;
        const theta = a * (k % 2 === 0 ? 1 : -1) + p.r * 1.35 + k;
        const w = focus ? 0.447 : small ? 0.235 : 0.204;
        const h = focus ? 0.357 : k === 0 ? 0.22 : 0.18;
        const radius = 0.2 + 0.81 * p.r ** 0.78;
        x = center[0] + cos(theta) * radius * (W * w) + W * (p.w - 0.5) * 0.044;
        y =
          center[1] +
          sin(theta) * radius * (H * h) +
          (p.v - 0.5) * 13 +
          cos(theta) * radius * H * (k % 2 ? -0.056 : 0.04);

        s = scale * (3 + p.l ** 3 * 12 + 4 * z) * (focus ? 1.65 : 1);
        const protect = ease((Math.hypot((x - center[0]) / (small ? 49 : 67), (y - center[1]) / 25) - 0.79) * 2.9);
        o = (0.17 + 0.69 * p.l) * (0.04 + 0.96 * protect);
        turn = 0.34 * sin(2 * theta) + 0.31 * (p.v - 0.5);
      }
      if (transition) {
        const q = transition.from[i];
        const u = ease((progress - p.w * 0.19) / (0.63 + p.l * 0.18)),
          swing = sin(pi * u);
        const dx = x - q[0],
          dy = y - q[1];
        x = q[0] + u * dx + swing * ((p.r - 0.5) * H * 0.41 - dy * 0.3);
        y = q[1] + u * dy + swing * ((p.u - 0.5) * H * 0.39 + dx * 0.23);
        s = mix(q[2], s, u) * (1 + swing * (p.f * 1.67 - 0.4));
        turn = mix(q[4], turn, u) + swing * p.z * 0.88;
        o = mix(q[3], o, u) + swing * 0.27;
      }
      if (x < 205 && y < 130) o *= underTitle(x, y);
      // Pin the selected tile at its last painted position. Other tiles keep
      // moving, including in scatter mode where they move away from the mouse.
      if (i === highlighted) continue;
      p.x = x;
      p.y = y;
      p.size = s;
      p.o = o;
      p.t = turn;
      if (o < 0.025 || x < -s || x > W + s || y < -s || y > H + s) continue;
      const sh = sin(turn) * D,
        ch = cos(turn) * D;
      g.setTransform(ch, sh, -sh, ch, D * x, D * y);
      g.globalAlpha = sat(o);
      g.drawImage(deck[k], -s / 2, -s * 0.3, s, s * 0.6);
    }
    if (highlighted >= 0) {
      const p = cards[highlighted];
      const width = Math.max(34, p.size * 1.35);
      g.save();
      g.setTransform(D, 0, 0, D, D * p.x, D * p.y);
      g.globalCompositeOperation = 'source-over';
      g.globalAlpha = 1;
      g.rotate(p.t * 0.35);
      g.fillStyle = '#081528';
      g.shadowColor = rgba(p.k, 0.95);
      g.shadowBlur = 12;
      g.fillRect(-width / 2, -width * 0.3, width, width * 0.6);
      g.drawImage(deck[p.k], -width / 2, -width * 0.3, width, width * 0.6);
      g.restore();
    }

    const slots = small
      ? [
          [0.16, 0.22],
          [0.84, 0.185],
          [0.82, 0.748],
          [0.17, 0.74],
          [0.86, 0.49],
        ]
      : [
          [0.17, 0.286],
          [0.784, 0.19],
          [0.842, 0.65],
          [0.173, 0.712],
          [0.875, 0.413],
        ];
    const clouds = small
      ? [
          [0.21, 0.31],
          [0.775, 0.263],
          [0.775, 0.685],
          [0.22, 0.682],
          [0.5, 0.185],
        ]
      : [
          [0.22, 0.3],
          [0.745, 0.24],
          [0.794, 0.632],
          [0.209, 0.687],
          [0.492, 0.737],
        ];
    members.forEach((b, i) => {
      const slot = (mode === 'portrait' ? slots : clouds)[i];
      const p = ease((progress - 0.22 - i * 0.037) / 0.52);
      const dest = cards[i % total];
      const x = clamp(72, W * slot[0] + 7 * cos(0.42 * spin + i * 4) + sin(yaw) * 9, W - 72);
      const y = H * slot[1] + 5 * sin(0.57 * spin + i * 3.74);
      const r = small ? 0 : [-4, 5, -4, 3, 6][i];
      b.style.transform =
        'translate3d(' +
        mix(dest.x, x, p) +
        'px,' +
        mix(dest.y, y, p) +
        'px,0) translate(-50%,-50%) rotate(' +
        r +
        'deg) scale(' +
        (0.3 + 0.7 * p) +
        ')';
      b.style.opacity = String(p);
      b.style.pointerEvents = p > 0.9 ? 'auto' : 'none';
    });
    if (transition && progress >= 1) transition = null;
    if (playing) request();
  }
  function request() {
    if (visible && W && !raf && !document.hidden) raf = requestAnimationFrame(render);
  }

  function select(index: number) {
    if (highlighted === index) return;
    highlighted = index;
    hint.hidden = index < 0;
    canvas.style.cursor = index < 0 ? '' : 'pointer';
    if (index >= 0) {
      const p = cards[index];
      hint.style.left = clamp(48, p.x, W - 48) + 'px';
      hint.style.top = (p.y < 60 ? p.y + 31 : p.y - 34) + 'px';
    }
    request();
  }
  function resetPointer() {
    hold = null;
    overX = overY = -1000;
    select(-1);
  }
  function hit(e: PointerEvent) {
    const rect = canvas.getBoundingClientRect();
    const x = ((e.clientX - rect.left) * W) / rect.width;
    const y = ((e.clientY - rect.top) * H) / rect.height;
    const padding = e.pointerType === 'touch' ? 13 : 3;
    const pin = cards[highlighted];
    const insidePin =
      pin &&
      Math.abs(x - pin.x) <= Math.max(17, pin.size * 0.675) &&
      Math.abs(y - pin.y) <= Math.max(10.2, pin.size * 0.405);
    if (e.type === 'pointerdown' && insidePin) return highlighted;
    let best = -1;
    let score = Infinity;
    for (let i = total - 1; i >= 0; --i) {
      const p = cards[i];
      if (p.o < 0.025 || !p.size) continue;
      const dx = x - p.x,
        dy = y - p.y;
      const limit = p.size * 0.6 + padding;
      if (Math.abs(dx) > limit || Math.abs(dy) > limit) continue;
      // Invert the exact rotation used by drawImage. Prefer an actual hit
      // over any padded neighbor and the nearer center when tiles overlap.
      const c = cos(p.t),
        s = sin(p.t);
      const outside = Math.max(Math.abs(dx * c + dy * s) - p.size * 0.5, Math.abs(dy * c - dx * s) - p.size * 0.3);
      if (outside > padding) continue;
      const priority = (outside > 0 ? 10000 : 0) + dx * dx + dy * dy;
      if (priority < score) {
        best = i;
        score = priority;
      }
    }
    return best < 0 && insidePin ? highlighted : best;
  }
  function activate(index: number) {
    if (index < 0 || index >= total) return;
    const p = cards[index];
    select(-1);
    openCard?.(p.offset, p.k);
  }

  const events = new AbortController();
  const { signal } = events;
  canvas.addEventListener(
    'pointerdown',
    (e) => {
      if (!e.isPrimary || e.button !== 0 || !openCard) return;
      const index = hit(e);
      select(index);
      hold = { pointerId: e.pointerId, x: e.clientX, y: e.clientY, yaw: aim, pitch, index, dragging: false };
      canvas.setPointerCapture(e.pointerId);
    },
    { signal },
  );
  canvas.addEventListener(
    'pointermove',
    (e) => {
      if (!e.isPrimary || !openCard) return;
      if (!hold) {
        if (e.pointerType !== 'touch') select(hit(e));
        overX = e.offsetX;
        overY = e.offsetY;
        return;
      }
      if (e.pointerId !== hold.pointerId) return;
      const dx = e.clientX - hold.x,
        dy = e.clientY - hold.y;
      if (!hold.dragging && Math.hypot(dx, dy) < 6) return;
      hold.dragging = true;
      select(-1);
      aim = hold.yaw + dx * 0.009;
      pitch = clamp(-0.39, hold.pitch + dy * 0.005, 0.38);
      request();
    },
    { signal },
  );
  canvas.addEventListener(
    'pointerup',
    (e) => {
      if (!hold || hold.pointerId !== e.pointerId) return;
      const { dragging, index, x, y } = hold;
      hold = null;
      if (!dragging && Math.hypot(e.clientX - x, e.clientY - y) < 6) activate(index);
      else select(-1);
    },
    { signal },
  );
  canvas.addEventListener('lostpointercapture', resetPointer, { signal });
  canvas.addEventListener('pointercancel', resetPointer, { signal });
  canvas.addEventListener(
    'pointerleave',
    () => {
      if (!hold) resetPointer();
    },
    { signal },
  );
  canvas.addEventListener('blur', resetPointer, { signal });
  canvas.addEventListener(
    'keydown',
    (e) => {
      if (!openCard || !total) return;
      if (e.key === 'Escape') {
        select(-1);
        return;
      }
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        if (!e.repeat) activate(highlighted);
        return;
      }
      if (!['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(e.key)) return;
      e.preventDefault();
      const step = e.key === 'ArrowLeft' || e.key === 'ArrowUp' ? -1 : 1;
      for (let n = 1; n <= total; n++) {
        const i = ((highlighted < 0 && step < 0 ? 0 : highlighted) + n * step + total) % total;
        const p = cards[i];
        if (p.o >= 0.025 && p.x > 0 && p.x < W && p.y > 0 && p.y < H) {
          select(i);
          break;
        }
      }
    },
    { signal },
  );
  document.addEventListener(
    'visibilitychange',
    () => {
      prev = 0;
      request();
    },
    { signal },
  );
  const size = new ResizeObserver(resize);
  const visibility = new IntersectionObserver(([e]) => {
    visible = e.isIntersecting;
    prev = 0;
    request();
  });
  size.observe(room);
  visibility.observe(room);
  resize();
  return {
    update,
    suspend() {
      resetPointer();
      openCard = undefined;
      playing = false;
    },
    dispose() {
      events.abort();
      visibility.disconnect();
      size.disconnect();
      cancelAnimationFrame(raf);
    },
  };
}
