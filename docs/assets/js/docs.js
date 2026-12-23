// The documentation: the search list floats beside its box, and the list of headings says where you are.
const side = document.querySelector('.side'), box = side?.querySelector('.seek input'), found = side?.querySelector('.found');
if (box) new MutationObserver(() => { const b = box.getBoundingClientRect(); found.style.left = b.left + 'px'; found.style.top = b.bottom + 6 + 'px' }).observe(found, {attributeFilter: ['hidden']});
const list = side?.querySelector('nav'), here = list?.querySelector('[aria-current]');
const down = e => e.getBoundingClientRect().top - list.getBoundingClientRect().top;
if (here && down(here) + 40 > list.clientHeight) { const group = here.closest('ul').previousElementSibling; list.scrollTop = down(here) - down(group) < list.clientHeight - 60 ? down(group) - 4 : down(here) - 60 }
const links = [...document.querySelectorAll('.toc a')], heads = links.map(a => document.getElementById(a.hash.slice(1)));
if (heads.length) {
  let waiting = false;
  const mark = () => { waiting = false; let k = 0; heads.forEach((h, i) => { if (h.getBoundingClientRect().top < innerHeight * .3) k = i }); links.forEach((a, i) => { a.classList.toggle('here', i === k); i === k ? a.setAttribute('aria-current', 'true') : a.removeAttribute('aria-current') }) };
  addEventListener('scroll', () => { if (!waiting) { waiting = true; requestAnimationFrame(mark) } }, {passive: true}); mark();
}
