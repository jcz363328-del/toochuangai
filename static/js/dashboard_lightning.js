// The stroke paths are authored at 1200 x 606. Reproject them from the edges
// to the actual SVG pins so tall, wide and resized viewports share one effect.
const clamp = (x) => Math.min(1, Math.max(0, x));
const unit = (t, a, b) => clamp((t - a) / (b - a));
const smooth = (t, a, b) => {
    const x = unit(t, a, b);
    return x * x * (3 - 2 * x);
};
const out = (t, a, b) => 1 - Math.pow(1 - unit(t, a, b), 3);
function surface(node, ratio, W, H) {
    node.width = Math.round(W * ratio);
    node.height = Math.round(H * ratio);
    const ctx = node.getContext('2d');
    if (!ctx) return;
    ctx.scale(node.width / W, node.height / H);
    ctx.lineCap = ctx.lineJoin = 'round';
    return ctx;
}
// Onset and contact times (ms), SVG pin x/y, glow colors, bends from the viewport edge.
// prettier-ignore
const seeds = [
    [-34, 414, -77.5, -20.6, '#467dff', '#b78bff',
        [[183, -4], [243, 65], [294, 72], [318, 131], [403, 172], [430, 228], [474, 237]]],
    [-19, 436, 77.5, -20.6, '#825bff', '#ff9bd9',
        [[934, -4], [903, 48], [859, 54], [816, 143], [793, 156], [778, 207], [728, 232]]],
    [-26, 466, -77.5, 20.6, '#7358ff', '#9980ff',
        [[320, 610], [338, 539], [385, 497], [384, 458], [445, 415], [450, 385], [491, 361]]],
    [-41, 488, 77.5, 20.6, '#c955f5', '#ff9c72',
        [[1020, 609], [931, 534], [862, 522], [824, 453], [773, 438], [758, 381], [713, 364]]],
    [-30, 524, -75.2, 0.0, '#359fff', '#9ab3ff',
        [[-4, 229], [100, 258], [169, 238], [222, 283], [303, 268], [373, 312], [451, 291]]],
    [-22, 549, 75.2, 0.0, '#5586ff', '#ff96c6',
        [[1204, 210], [1135, 246], [1062, 222], [994, 276], [910, 261], [856, 309], [754, 286]]],
];

const mix = (a, b, u) => a + (b - a) * u;
const between = (a, b, u) => [mix(a[0], b[0], u), mix(a[1], b[1], u)];
const along = (a, angle, len) => [a[0] + Math.cos(angle) * len, a[1] + Math.sin(angle) * len];
// Seeded midpoint displacement keeps the forks stable across frames and resizes.
function makeBolt([on, hit, x, y, base, end, anchors], index, field, W, H, markSize) {
    let seed = 3941 + index * 1297;
    const random = () => (seed = (Math.imul(1664525, seed) + 1013904223) >>> 0) / 4294967296;
    function crack(a, b, level, out, rough) {
        if (!level) {
            out.push(b);
            return;
        }
        const mid = between(a, b, 0.36 + 0.28 * random());
        const off = (random() - 0.5) * rough;
        mid[0] -= (b[1] - a[1]) * off;
        mid[1] += (b[0] - a[0]) * off;
        crack(a, mid, level - 1, out, rough);
        crack(mid, b, level - 1, out, rough);
    }
    const tip = [W / 2 + (x * markSize) / 220, H / 2 + (y * markSize) / 220];
    // Each side is scaled independently up to its contact. Keep the horizontal
    // leaders close to the midline on portrait screens.
    const edge = x < 0 ? 0 : W;
    const sourceEdge = x < 0 ? 0 : 1200;
    const xScale = (tip[0] - edge) / (600 + (x * 252) / 220 - sourceEdge);
    const nodes = anchors.map(([px, py], i) => [
        edge + (px - sourceEdge) * xScale,
        y
            ? (py * H) / 606 + ((tip[1] - (H * (303 + (y * 252) / 220)) / 606) * i) / anchors.length
            : H / 2 + (py - 303) * Math.min(H / 606, W / 760),
    ]);
    const path = [nodes[0]];
    for (let i = 1; i <= nodes.length; i++) crack(nodes[i - 1], nodes[i] || tip, 4, path, 0.44);
    const n = path.length - 1;
    const forks = [];
    for (let k = 0; k < 13; k++) {
        const anchor = Math.floor((0.026 + k * 0.069 + random() * 0.038) * n);
        const a = path[anchor],
            b = path[anchor + 5],
            c = path[anchor - 2];
        const axis = Math.atan2(b[1] - c[1], b[0] - c[0]);
        const side = (k + index) % 2 === 0 ? 1 : -1;
        const dir = axis + side * (0.39 + 0.78 * random());
        const len = (k % 4 === 1 ? 88 + random() * 58 : 23 + random() * 52) * (1 - (0.49 * anchor) / n);
        const elbow = along(a, dir, 0.48 * len);
        const endPt = along(elbow, dir + side * (random() - 0.5) * 1.75, 0.56 * len);
        const line = [a];
        crack(a, elbow, 3, line, 0.54);
        crack(elbow, endPt, 3, line, 0.64);
        const sub = [line[7]];
        crack(
            sub[0],
            along(sub[0], dir - side * (0.58 + random() * 0.64), len * (0.31 + random() * 0.36)),
            3,
            sub,
            0.59,
        );
        forks.push({ anchor, line, sub, len, weight: 0.3 + random() * 0.47 });
    }
    const phase = path.map(() => random() * 6.283);
    const gradient = field.createLinearGradient(...nodes[0], ...tip);
    gradient.addColorStop(0, base);
    gradient.addColorStop(0.56, base);
    gradient.addColorStop(1, end);
    const stars = Array.from({ length: 7 }, () => ({
        angle: (x < 0 ? Math.PI : 0) + (random() - 0.5) * 2.8,
        speed: 14 + random() * 43,
        lag: random() * 52,
    }));
    return { on, hit, path, n, tip, gradient, phase, forks, stars, base, end, index };
}
function shine(ctx, p, r, color, strength) {
    if (strength < 0.006) return;
    const g = ctx.createRadialGradient(p[0], p[1], 0, p[0], p[1], r);
    g.addColorStop(0, color);
    g.addColorStop(0.22, color + '9c');
    g.addColorStop(0.5, color + '3d');
    g.addColorStop(1, color + '00');
    ctx.globalAlpha = clamp(strength);
    ctx.fillStyle = g;
    ctx.fillRect(p[0] - r, p[1] - r, 2 * r, 2 * r);
}
function stroke(ctx, points, lo, hi, color, width, strength, dx = 0, dy = 0) {
    const n = points.length - 1;
    lo = Math.max(0, lo);
    hi = Math.min(n, hi);
    if (hi <= lo || strength <= 0.004) return;
    const p = between(points[Math.floor(lo)], points[Math.floor(lo) + 1], lo % 1);
    ctx.beginPath();
    ctx.moveTo(p[0] + dx, p[1] + dy);
    for (let i = Math.floor(lo) + 1; i <= hi; i++) ctx.lineTo(points[i][0] + dx, points[i][1] + dy);
    if (hi % 1) {
        const q = between(points[Math.floor(hi)], points[Math.ceil(hi)], hi % 1);
        ctx.lineTo(q[0] + dx, q[1] + dy);
    }
    ctx.strokeStyle = color;
    ctx.globalAlpha = clamp(strength);
    ctx.lineWidth = width;
    ctx.stroke();
}
function leader(b, t, ink, field, W, H) {
    const { on, hit, path, n, tip, gradient, phase, forks, stars, base, end, index } = b;
    if (t < on) return;
    const elapsed = t - hit;
    const u = unit(t, on, hit);
    const head = n * (0.63 * u + 0.37 * u * u + 0.011 * Math.sin(8 * Math.PI * u));
    const decay = 1 - smooth(t, 911 + index * 6, 1100 + index * 9);
    if (decay <= 0) return;
    const impact = Math.exp(-Math.pow((elapsed - 19) / 63, 2));
    const amp = (0.77 + 0.065 * Math.sin(t * 0.054 + index * 2) + 0.16 * impact) * decay;
    const drift = t * 0.047 + index * 2.3;
    const shift = -0.032 * (1 - out(t, 400, 840));
    const line = path.map(([x, y], i) => {
        const w = smooth(i / n, 0.69, 1) * shift;
        const tremble = (0.75 + impact * 0.52) * Math.min(1, (n - i) * 0.22);
        return [
            x + (tip[0] - W / 2) * w + Math.cos(phase[i] + drift) * tremble,
            y + (tip[1] - H / 2) * w + Math.sin(phase[i] - drift) * tremble,
        ];
    });
    const front = head >= n ? line[n] : between(line[Math.floor(head)], line[Math.ceil(head)], head % 1);
    const fadeFromEdge = smooth(t, 910 + index * 6, 1090 + index * 10) * n;
    for (const f of forks) {
        const { anchor, line: branch, sub, len, weight } = f;
        if (anchor >= head || anchor < fadeFromEdge) continue;
        const local = (head - anchor) / (0.19 * len + 3);
        const dx = line[anchor][0] - path[anchor][0];
        const dy = line[anchor][1] - path[anchor][1];
        const strength = amp * weight * (1.08 - 0.32 * smooth(local, 1, 4)) * (1 - 0.39 * smooth(t, 805, 1060));
        const extent = 16 * clamp(local);
        stroke(field, branch, 0, extent, gradient, 2.7, strength, dx, dy);
        stroke(ink, branch, 0, extent, '#abbfff', 1.0, strength, dx, dy);
        stroke(ink, branch, 0, Math.min(extent, 7), '#e7f5ff', 1.12, strength * 0.67, dx, dy);
        if (extent > 7 && len > 46) {
            stroke(field, sub, 0, extent - 7, gradient, 1.9, strength * 0.63, dx, dy);
            stroke(ink, sub, 0, extent - 7, '#b4ccff', 0.78, strength * 0.79, dx, dy);
        }
    }
    const tail = fadeFromEdge;
    stroke(field, line, tail, head, gradient, 8.3, amp * 0.58);
    stroke(field, line, tail, head, gradient, 3.0, amp);
    stroke(ink, line, tail, head, gradient, 3.4, amp * 0.64);
    stroke(ink, line, tail, head, '#e3edff', 1.46 + impact * 0.4, amp * 1.06);
    if (u < 1) {
        stroke(ink, line, head - 19, head, '#fcfeff', 2.04, 0.98);
        stroke(field, line, head - 16, head, gradient, 8.8, 0.93);
    }
    // A luminous return pulse follows the same jagged channel after contact.
    const back = n * (1 - unit(elapsed, 0, 205));
    if (elapsed >= 0 && elapsed < 205) {
        stroke(field, line, back - 5, back + 19, gradient, 7.2, 0.65);
        stroke(ink, line, back - 4, back + 16, '#ffffff', 2.15, 0.86);
    }
    const surge = n * unit(t, 637 + index * 10, 859 + index * 9);
    if (surge > 0 && surge < n) {
        stroke(field, line, surge - 26, surge, gradient, 8, 0.53);
        stroke(ink, line, surge - 21, surge, '#ffffff', 1.95, 0.83);
    }
    const hot = u < 1 ? 1 : (0.25 + 0.72 * impact + 0.37 * Math.exp(-Math.pow((t - 870 - index * 9) / 80, 2))) * decay;
    const hue = u < 0.7 ? base : end;
    shine(ink, front, 55 + impact * 21, hue, 0.4 * hot);
    shine(ink, front, 15 + impact * 6, hue, hot);
    shine(ink, front, 5 + impact * 3, '#ffffff', hot * 1.43);
    shine(ink, line[0], 64, base, 0.43 * (1 - smooth(t, 130, 800)));
    if (elapsed > 0 && elapsed < 230)
        for (const star of stars) {
            const fly = unit(elapsed - star.lag, 0, 177);
            if (!fly || fly === 1) continue;
            const a = along(line[n], star.angle, 4 + star.speed * out(fly, 0, 1));
            const b = along(a, star.angle, 4.8 * (1 - fly));
            stroke(ink, [a, b], 0, 1, '#fff5ff', 1.2, (1 - fly) * 0.96);
        }
}

function createFrame(canvas, logo) {
    const width = canvas.clientWidth;
    const height = canvas.clientHeight;
    if (!width || !height) return;
    // Keep the total raster work bounded, including on high-DPI displays.
    const W = Math.sqrt((1200 * 606 * width) / height);
    const H = (W * height) / width;
    const markSize = (logo.offsetWidth * W) / width;
    const ratio = Math.min(1.25, (width * window.devicePixelRatio) / W);
    const ink = surface(canvas, ratio, W, H);
    const field = surface(document.createElement('canvas'), 0.5, W, H);
    const haze = surface(document.createElement('canvas'), 0.5, W, H);
    if (!ink || !field || !haze) return;
    const bolts = seeds.map((seed, i) => makeBolt(seed, i, field, W, H, markSize));
    return function draw(t) {
        ink.clearRect(0, 0, W, H);
        field.clearRect(0, 0, W, H);
        ink.globalCompositeOperation = 'lighter';
        field.globalCompositeOperation = 'lighter';
        for (const bolt of bolts) leader(bolt, t, ink, field, W, H);

        haze.clearRect(0, 0, W, H);
        haze.globalCompositeOperation = 'lighter';
        haze.globalAlpha = 1;
        haze.filter = 'blur(6px)';
        haze.drawImage(field.canvas, 0, 0, W, H);
        haze.filter = 'blur(1.5px)';
        haze.drawImage(field.canvas, 0, 0, W, H);
        ink.globalAlpha = 0.78;
        ink.drawImage(haze.canvas, 0, 0, W, H);
        const pulse = smooth(t, 722, 875) * (1 - smooth(t, 892, 1125));
        shine(ink, [W / 2, H / 2], markSize * 0.46, '#9ea5ff', 0.25 * pulse);
    };
}

export function playLightning(canvas, logo) {
    const start = performance.now();
    let frame;
    let draw;
    function resize() {
        draw = createFrame(canvas, logo);
    }
    function stop() {
        cancelAnimationFrame(frame);
        window.removeEventListener('resize', resize);
        canvas.remove();
    }
    function tick(now) {
        if (!draw || now - start >= 1150) return stop();
        draw(Math.max(0, now - start));
        frame = requestAnimationFrame(tick);
    }
    resize();
    window.addEventListener('resize', resize);
    tick(start);
    return stop;
}
