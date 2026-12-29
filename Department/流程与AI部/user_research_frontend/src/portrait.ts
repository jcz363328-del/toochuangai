// Anonymous MakeHuman CC0 head mesh. See README for source and binary format.
// The renderer never receives user records, photographs, or account identifiers.
const { abs, cos, sin } = Math;
export const clamp = (min: number, x: number, max: number) => Math.max(min, Math.min(max, x));
export const sat = (x: number) => clamp(0, x, 1);
export const ease = (x: number) => {
  const u = sat(x);
  return u * u * (3 - 2 * u);
};
const shades = [
  [85, 230, 255],
  [127, 151, 255],
  [183, 138, 255],
  [85, 245, 207],
  [255, 151, 205],
];
export const rgba = (k: number, v: number) => 'rgba(' + shades[k].join(',') + ',' + v + ')';
export function createPortrait(mesh: ArrayBuffer) {
  if (mesh.byteLength !== 60107 * 9) throw new Error('用户沉淀人像资源不完整');
  const dv = new DataView(mesh),
    N = mesh.byteLength / 9;
  const floats = (n: number) => new Float32Array(n);
  let seed = 201;
  const rand = () => (seed = (Math.imul(1664525, seed) + 1013904223) >>> 0) / 4294967296;
  const V = floats(6 * N),
    sx = floats(N),
    sy = floats(N),
    sz = floats(N),
    lit = floats(N),
    gain = floats(N);
  for (let i = 0; i < N; i++) {
    const a = i * 9,
      k = i * 6;
    const x = (V[k] = dv.getInt16(a, true) / 16500),
      y = (V[k + 1] = dv.getInt16(a + 2, true) / 16500);
    V[k + 2] = dv.getInt16(a + 4, true) / 16500;
    V[k + 3] = dv.getInt8(a + 6) / 126;
    V[k + 4] = dv.getInt8(a + 7) / 126;
    V[k + 5] = dv.getInt8(a + 8) / 126;
    gain[i] = (0.49 + 0.86 * rand()) * ease((y + 1.48) * 2.52) * (1 - 0.72 * ease((abs(x) - 0.72) * 1.14));
  }
  const surface = document.createElement('canvas'),
    sg = surface.getContext('2d', { alpha: false })!,
    shine = document.createElement('canvas'),
    gl = shine.getContext('2d')!;
  function portrait(angle: number, tone: number) {
    const can = document.createElement('canvas');
    can.width = 82;
    can.height = 88;
    const c = can.getContext('2d')!,
      co = cos(angle),
      si = sin(angle);
    c.fillStyle = rgba(tone, 0.09);
    c.fillRect(0, 0, 82, 88);
    for (let i = 0; i < N; i += 2) {
      const j = i * 6,
        n = V[j + 5] * co - V[j + 3] * si;
      if (n <= 0) continue;
      const px = 41 + (V[j] * co + V[j + 2] * si) * 30,
        py = 42 - V[j + 1] * 30;
      const e =
        0.09 + 0.62 * sat(-0.6 * (V[j + 3] * co + V[j + 5] * si) + V[j + 4] * 0.7 + 0.24 * n) + 0.5 * (1 - n) ** 3;
      c.fillStyle = rgba(tone, e * 0.68);
      c.fillRect(px, py, 1, 1);
      if (e > 0.46) {
        c.fillStyle = 'rgba(235,251,255,.35)';
        c.fillRect(px, py, 0.85, 0.85);
      }
    }
    return can;
  }
  const faces = shades.map((_, i) => portrait([-0.83, 0.68, -1.28, 0.18, 1.08][i], i));
  const deck = shades.map((_, k) => {
    const tile = document.createElement('canvas');
    tile.width = 80;
    tile.height = 48;
    const c = tile.getContext('2d')!;
    c.fillStyle = rgba(k, 0.25);
    c.strokeStyle = rgba(k, 0.88);
    c.lineWidth = 2;
    c.beginPath();
    c.roundRect(2, 2, 76, 44, 5);
    c.fill();
    c.stroke();
    c.fillStyle = rgba(k, 0.33);
    c.fillRect(7, 8, 28, 32);
    c.drawImage(faces[k], 7, 8, 28, 32);
    c.fillStyle = rgba(k, 0.96);
    c.fillRect(40, 11, 25, 5);
    c.fillRect(40, 23, 32, 3);
    c.fillRect(40, 31, 20, 3);
    return tile;
  });

  let pw: number,
    ph: number,
    gw: number,
    buffer: ImageData,
    data: Uint8ClampedArray,
    ints: Uint32Array,
    grid: Float32Array;
  function resize(S: number, D: number) {
    pw = surface.width = Math.ceil(S * 3.42 * D);
    ph = surface.height = Math.ceil(S * 3.2 * D);
    buffer = sg.createImageData(pw, ph);
    data = buffer.data;
    ints = new Uint32Array(data.buffer);
    gw = Math.ceil(pw / 8) + 4;
    grid = floats(gw * (Math.ceil(ph / 8) + 4));
    shine.width = Math.round(pw * 0.125);
    shine.height = Math.round(ph * 0.125);
  }
  // One approximate depth cell per 8 x 8 pixels. Splat into four neighbors for
  // anti-aliasing, then composite a small downsampled copy for the glow.
  function splat(idx: number, energy: number, red: number, green: number, blue: number) {
    data[idx] += red * energy;
    data[idx + 1] += green * energy;
    data[idx + 2] += blue * energy;
  }
  function paint(
    g: CanvasRenderingContext2D,
    pose: { S: number; D: number; CX: number; CY: number; yrot: number; rx: number; spin: number; head: number },
  ) {
    const { S, D, CX, CY, yrot, rx, spin, head } = pose;
    if (head < 0.012) return;
    const co = cos(yrot),
      si = sin(yrot),
      ca = cos(rx),
      sa = sin(rx),
      sc = S * D,
      hw = pw / 2,
      hh = ph / 2;
    const breakage = 1 - head;
    ints.fill(0xff000000);
    grid.fill(-5);
    for (let i = 0; i < N; i++) {
      const j = 6 * i,
        nx = V[j + 3] * co + V[j + 5] * si,
        nq = V[j + 5] * co - V[j + 3] * si,
        ny = V[j + 4] * ca - nq * sa,
        nz = V[j + 4] * sa + nq * ca;
      if (nz < -0.05) {
        lit[i] = 0;
        continue;
      }
      const x = V[j] * co + V[j + 2] * si,
        y0 = V[j + 1],
        z0 = V[j + 2] * co - V[j] * si,
        y = y0 * ca - z0 * sa,
        z = y0 * sa + z0 * ca,
        p = sc / (1 - z * 0.082);
      const dx = hw + x * p,
        dy = hh - y * p;
      if (dx < 2 || dy < 2 || dx >= pw - 3 || dy >= ph - 3) {
        lit[i] = 0;
        continue;
      }
      const bin = (dy >> 3) * gw + (dx >> 3);
      if (z > grid[bin]) grid[bin] = z;
      const lam = sat(-0.58 * nx + 0.55 * ny + 0.5 * nz),
        rim = (1 - sat(nz)) ** 3;
      const side = sat(nx * 0.95 + ny * 0.25 - 0.24 * nz);
      const beam = 0.9 + 0.105 * cos(14 * y - 2 * spin + z * 1.7);
      lit[i] = (0.16 + lam * Math.sqrt(lam) * 0.99 + rim * 0.94 + side * side * 1.04) * gain[i] * beam;
      sx[i] = dx;
      sy[i] = dy;
      sz[i] = z;
    }
    const luminosity = 1.75 * (0.7 + S / 490) * head;
    for (let i = 0; i < N; i++) {
      if (lit[i] < 0.008) continue;
      let x = sx[i],
        y = sy[i],
        z = sz[i],
        bin = (y >> 3) * gw + (x >> 3);
      if (z < grid[bin] - 0.125) continue;
      const fade = sat((x - hw) / sc + 0.53),
        woosh = (breakage * (i % 89)) / 90;
      let v = lit[i] * luminosity,
        bright = sat((v - 0.42) * 1.26);
      if (woosh > 0) {
        x += woosh * sc * (cos(i * 37.3) * 1.8 + 0.54);
        y += woosh * sc * (sin(i * 5.13) * 1.7 - 0.1);
        v *= sat(1 - woosh * 1.6);
        if (x < 1 || x > pw - 2 || y < 1 || y > ph - 2) continue;
      }
      const r = 23 + fade * 95 + bright * 59,
        b = 255,
        gn = 202 - 126 * fade + bright * (36 + 48 * fade);
      let a = (Math.floor(y) * pw + Math.floor(x)) * 4,
        ux = x % 1,
        uy = y % 1;
      splat(a, (1 - ux) * (1 - uy) * v, r, gn, b);
      splat(a + 4, ux * (1 - uy) * v, r, gn, b);
      a += pw * 4;
      splat(a, (1 - ux) * uy * v, r, gn, b);
      splat(a + 4, ux * uy * v, r, gn, b);
    }
    sg.putImageData(buffer, 0, 0);
    const l = CX - pw / (2 * D),
      t = CY - ph / (2 * D);
    g.save();
    g.globalCompositeOperation = 'lighter';
    g.drawImage(surface, l, t, pw / D, ph / D);
    gl.drawImage(surface, 0, 0, shine.width, shine.height);
    g.globalAlpha = 0.93;
    g.drawImage(shine, l, t, pw / D, ph / D);
    g.globalAlpha = 0.84;
    g.filter = 'blur(13px)';
    g.drawImage(shine, l, t, pw / D, ph / D);
    g.filter = 'none';
    g.restore();
  }
  return { points: V, gain, faces, deck, resize, paint };
}
