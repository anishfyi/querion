// The enterprise page: the recorded hunt, and the model that moves house.
const still = matchMedia('(prefers-reduced-motion: reduce)'), chase = document.querySelector('[data-chase]'), clock = chase.querySelector('[data-clock]');
const checks = [...chase.querySelectorAll('.track li')], parts = [...chase.querySelectorAll('.sheet>*')], REAL = 31, STEP = 620;
let turn = 0;
const wait = ms => new Promise(r => setTimeout(r, ms));
async function run() {
  const mine = ++turn, all = checks.length * STEP + 1500, from = performance.now();
  chase.classList.add('running'); for (const x of [...checks, ...parts]) x.classList.remove('on', 'now');
  const tick = t => { if (mine !== turn) return; const part = Math.min(1, (t - from) / all); clock.textContent = Math.round(part * REAL) + ' s'; if (part < 1) requestAnimationFrame(tick) };
  requestAnimationFrame(tick); await wait(300);
  for (const li of checks) { if (mine !== turn) return; li.classList.add('now'); await wait(STEP); if (mine !== turn) return; li.classList.replace('now', 'on') }
  for (const p of parts) { if (mine !== turn) return; p.classList.add('on'); await wait(190) }
  if (mine === turn) chase.classList.remove('running');
}
if (!still.matches) {
  chase.querySelector('.again').addEventListener('click', run);
  new IntersectionObserver((e, o) => { if (e.some(x => x.isIntersecting)) { o.disconnect(); run() } }, {threshold: .25}).observe(chase);
} else chase.querySelector('.again').hidden = true;

const plan = document.querySelector('.plan');
document.querySelector('.house [role=tablist]').addEventListener('pick', e => { plan.dataset.at = e.target.dataset.at });
