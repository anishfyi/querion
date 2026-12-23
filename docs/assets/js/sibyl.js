// Halftone prints of the Sibyls. Each dot is as large as the light at that point of the painting.
// data-clear is the height of the menu: the painting starts below it, so no dot sits behind a link. data-whole shows all of the picture.
const still = matchMedia('(prefers-reduced-motion: reduce)');
for (const cv of document.querySelectorAll('canvas[data-src]')) {
  const g = cv.getContext('2d'), im = new Image(), [fx, fy] = cv.dataset.focus.split(' ').map(Number), clear = +cv.dataset.clear || 0, fit = 'whole' in cv.dataset ? Math.min : Math.max;
  let dots = [], W = 0, H = 0, grown = still.matches ? 1 : 0, seen = false;
  function plot() {
    const b = cv.parentElement.getBoundingClientRect(), dpr = Math.min(3, devicePixelRatio || 1); if (!b.width || !im.naturalWidth) return;
    W = b.width; H = b.height; cv.width = Math.round(W * dpr); cv.height = Math.round(H * dpr); g.setTransform(dpr, 0, 0, dpr, 0, 0);
    const cell = Math.max(3.6, Math.min(5, W / 190)), k = fit(W / im.naturalWidth, (H - clear) / im.naturalHeight), w = im.naturalWidth * k, h = im.naturalHeight * k;
    const s = document.createElement('canvas'), q = s.getContext('2d', { willReadFrequently: true }), sw = s.width = Math.ceil(W / 2), sh = s.height = Math.ceil(H / 2);
    q.drawImage(im, (W - w) * fx / 2, (clear + (H - clear - h) * fy) / 2, w / 2, h / 2); const px = q.getImageData(0, 0, sw, sh).data;
    // A screen at 45 degrees, the way a one-colour plate is printed.
    dots = []; const d = cell * Math.SQRT1_2, n = Math.ceil((W + H) / cell / 2 * Math.SQRT2) + 2;
    for (let i = -n; i <= n; i++) for (let j = -n; j <= n; j++) {
      const x = W / 2 + (i - j) * d, y = H / 2 + (i + j) * d; if (x < 0 || y < 0 || x >= W || y >= H) continue;
      let l = px[((y >> 1) * sw + (x >> 1)) * 4] / 255; if (clear) l *= Math.min(1, Math.max(0, (y - clear) / 26));
      const r = cell * .68 * Math.sqrt(l); if (r > .3) dots.push([x, y, r]);
    }
  }
  function draw() {
    g.clearRect(0, 0, W, H); g.fillStyle = getComputedStyle(cv).color; g.beginPath();
    for (const [x, y, r] of dots) { const t = grown === 1 ? 1 : Math.max(0, Math.min(1, grown * 1.9 - y / H * .9)), q = r * t * (2 - t); if (q > .2) { g.moveTo(x + q, y); g.arc(x, y, q, 0, 7) } }
    g.fill();
  }
  const show = () => { plot(); draw() };
  // The print develops once, from the top, the first time it is on screen.
  function develop() {
    if (seen) return; seen = true; if (grown === 1) return; const t0 = performance.now();
    const step = t => { grown = Math.min(1, (t - t0) / 1300); draw(); if (grown < 1) requestAnimationFrame(step) }; requestAnimationFrame(step);
  }
  im.onload = () => { show(); new ResizeObserver(show).observe(cv.parentElement); new IntersectionObserver((e, o) => { if (e.some(x => x.isIntersecting)) { o.disconnect(); develop() } }, { threshold: .15 }).observe(cv) };
  im.src = cv.dataset.src;
}
