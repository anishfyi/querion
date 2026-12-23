// The quiet picture behind an empty page: bars printed in halftone dots, as on Querion's site.
// It is decoration and stands for no data, so it is hidden from screen readers.
import { calm } from './dom.js'

const HEIGHTS = [0.42, 0.66, 0.36, 0.58, 0.36, 0.78, 0.6, 0.92, 0.74]

export function dots(canvas, { bars = HEIGHTS } = {}) {
  const pen = canvas.getContext('2d')
  let frame = 0, began = 0
  const paint = (progress) => {
    const ratio = Math.min(2, devicePixelRatio || 1), width = canvas.clientWidth, height = canvas.clientHeight
    if (!width || !height) return
    if (canvas.width !== Math.round(width * ratio)) { canvas.width = Math.round(width * ratio); canvas.height = Math.round(height * ratio) }
    pen.setTransform(ratio, 0, 0, ratio, 0, 0)
    pen.clearRect(0, 0, width, height)
    pen.fillStyle = getComputedStyle(canvas).color
    const step = 7, count = width < 700 ? 6 : bars.length, slot = width / count
    pen.beginPath()
    for (let row = 0, y = height - step / 2; y > 0; y -= step * 0.87, row++) {
      for (let x = row % 2 ? step : step / 2; x < width; x += step) {
        const i = Math.min(count - 1, Math.floor(x / slot)), into = (x - i * slot) / slot
        if (into > 0.985) continue
        const late = Math.max(0, Math.min(1, progress * 1.5 - i * 0.06)), top = height * (1 - bars[i] * (1 - (1 - late) ** 3))
        if (y < top) continue
        // Dots grow towards the foot of each bar and lean to its right side, like light falling on a column.
        const down = (y - top) / (height - top || 1), light = 0.18 + 0.5 * down * down + 0.32 * into * (0.3 + down * 0.7)
        const size = step * 0.56 * Math.min(1, light)
        if (size < 0.35) continue
        pen.moveTo(x + size, y)
        pen.arc(x, y, size, 0, 7)
      }
    }
    pen.fill()
  }
  const run = (time) => {
    began ||= time
    const progress = Math.min(1, (time - began) / 1100)
    paint(progress)
    if (progress < 1) frame = requestAnimationFrame(run)
  }
  const seen = new ResizeObserver(() => { if (began || calm()) paint(1) })
  seen.observe(canvas)
  const dark = matchMedia('(prefers-color-scheme: dark)'), again = () => paint(1)
  dark.addEventListener('change', again)
  addEventListener('querion-theme', again)
  if (calm()) paint(1)
  else frame = requestAnimationFrame(run)
  return () => { cancelAnimationFrame(frame); seen.disconnect(); dark.removeEventListener('change', again); removeEventListener('querion-theme', again) }
}
