// The end of every page: the name as a halftone print. The light rests at the lower edge and follows the pointer.
const plate = document.querySelector('.plate'), svg = plate.querySelector('svg'), cv = plate.querySelector('canvas'), g = cv.getContext('2d');
const still = matchMedia('(prefers-reduced-motion: reduce)');
let dots = [], W = 0, H = 0, k = 1, light = {x: .3, y: 1.1, to: [.3, 1.1]}, busy = false, seen = false, grown = 0;
function plot() {
  const [, top, w, h] = svg.getAttribute('viewBox').split(' ').map(Number), box = svg.getBoundingClientRect(), dpr = Math.min(3, devicePixelRatio || 1);
  if (!box.width) return;
  W = box.width; H = box.height; k = W / w; cv.width = Math.round(W * dpr); cv.height = Math.round(H * dpr); cv.style.height = H + 'px'; g.setTransform(dpr, 0, 0, dpr, 0, 0);
  const s = document.createElement('canvas'), q = s.getContext('2d', {willReadFrequently: true}), n = 2 / dpr > 1 ? 1 : 1; s.width = Math.ceil(W * n); s.height = Math.ceil(H * n);
  q.setTransform(k * n, 0, 0, k * n, 0, -top * k * n); q.fill(new Path2D(svg.querySelector('path').getAttribute('d')));
  for (const c of svg.querySelectorAll('circle:not(.dot)')) { q.beginPath(); q.arc(+c.getAttribute('cx'), +c.getAttribute('cy'), +c.getAttribute('r'), 0, 7); q.fill() }
  const px = q.getImageData(0, 0, s.width, s.height).data, cell = Math.max(3, Math.min(7.2, W / 190)), d = cell * Math.SQRT1_2, m = Math.ceil((W + H) / cell) + 2;
  dots = []; for (let i = -m; i <= m; i++) for (let j = -m; j <= m; j++) {
    const x = W / 2 + (i - j) * d, y = H / 2 + (i + j) * d; if (x < 0 || y < 0 || x >= W || y >= H) continue;
    if (px[((y * n | 0) * s.width + (x * n | 0)) * 4 + 3] > 120) dots.push(x, y);
  }
  dots.cell = cell; draw();
}
function draw() {
  const c = getComputedStyle(plate), r = dots.cell, lx = light.x * W, ly = light.y * H, far = W * .34;
  g.clearRect(0, 0, W, H); g.fillStyle = c.color; g.beginPath();
  for (let i = 0; i < dots.length; i += 2) {
    const x = dots[i], y = dots[i + 1], near = Math.max(0, 1 - Math.hypot(x - lx, y - ly) / far), l = Math.min(1, .3 + .34 * y / H + .6 * near * near) * Math.min(1, Math.max(0, grown * 2 - x / W));
    const q = r * .72 * Math.sqrt(l); if (q > .3) { g.moveTo(x + q, y); g.arc(x, y, q, 0, 6.3) }
  }
  g.fill();
  const dot = svg.querySelector('.dot'), top = +svg.getAttribute('viewBox').split(' ')[1]; g.fillStyle = getComputedStyle(dot).color; g.beginPath();
  g.arc(+dot.getAttribute('cx') * k, (+dot.getAttribute('cy') - top) * k, +dot.getAttribute('r') * k * Math.min(1, grown * 1.4), 0, 7); g.fill();
}
function move() {
  if (busy) return; busy = true;
  const step = () => {
    const dx = light.to[0] - light.x, dy = light.to[1] - light.y; light.x += dx * .12; light.y += dy * .12; if (seen && grown < 1) grown = Math.min(1, grown + .022); draw();
    if (Math.abs(dx) + Math.abs(dy) > .002 || grown < 1 && seen) requestAnimationFrame(step); else busy = false;
  }; requestAnimationFrame(step);
}
plate.classList.add('set'); if (still.matches) grown = 1;
new ResizeObserver(plot).observe(plate);
new IntersectionObserver((e, o) => { if (e.some(x => x.isIntersecting)) { o.disconnect(); seen = true; if (grown < 1) move() } }, {threshold: .25}).observe(plate);
if (!still.matches) {
  plate.parentElement.addEventListener('pointermove', e => { const b = cv.getBoundingClientRect(); light.to = [(e.clientX - b.left) / W, (e.clientY - b.top) / H]; move() });
  plate.parentElement.addEventListener('pointerleave', () => { light.to = [.3, 1.1]; move() });
}
addEventListener('themechange', draw); matchMedia('(prefers-color-scheme: dark)').addEventListener('change', draw);
