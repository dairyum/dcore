import { useEffect, useRef } from 'react'

// Coordinates are in the 2172 × 724 rover photograph. Rows 1–3 of the
// generated atlas are dust frames, the last row contains optical effects.
function drawScene(ctx, atlas, time, satellite) {
  const cell = atlas.width / 4
  function sprite(frame, x, y, width, height, opacity) {
    ctx.globalAlpha = opacity
    ctx.drawImage(atlas, (frame % 4) * cell + 2, Math.floor(frame / 4) * cell + 2,
      cell - 4, cell - 4, x - width / 2, y - height / 2, width, height)
  }

  if (satellite) {
    // Optical frames from the existing atlas, aligned to satellite.png.
    const pulse = (speed, phase) => (1 + Math.sin(time * speed + phase)) / 2
    const beacon = Math.max(0, Math.cos(time * 2.7)) ** 10
    sprite(12, 1682, 407, 84, 84, 0.12 + beacon * 0.88)
    sprite(15, 1798, 139, 64, 64, 0.12 + pulse(2.4, 1) ** 5 * 0.86)
    sprite(15, 2080, 215, 156, 156, 0.18 + pulse(1.4, 0) ** 3 * 0.76)
    // A moving reflection follows the tilt of the right solar panel.
    const sweep = (time / 7) % 1
    sprite(15, 1856 + sweep * 219, 282 - sweep * 49, 92, 76, Math.sin(sweep * Math.PI) ** 4 * 0.85)
    sprite(12, 2162, 437, 590, 232, 0.16 + pulse(0.85, 2) * 0.38)
    for (const [x, y, phase] of [[1130, 142, 0], [1324, 84, 2], [1110, 294, 4],
      [1462, 238, 5], [1588, 122, 1], [1972, 103, 3], [2022, 372, 6]]) {
      sprite(15, x, y, 55, 55, 0.08 + pulse(1.35 + phase * 0.12, phase) ** 5 * 0.76)
    }
    return
  }

  function dust(x, y, size, phase, strength) {
    const progress = phase * 12
    const frame = Math.floor(progress)
    const weight = progress - frame
    const fade = strength * Math.sin(Math.PI * phase)
    const cx = x + size * (0.28 + phase * 0.75)
    const cy = y - size * (0.08 + phase * 0.075)
    sprite(frame, cx, cy, size, size * 0.53, fade * (1 - weight))
    if (frame < 11) sprite(frame + 1, cx, cy, size, size * 0.53, fade * weight)
  }
  dust(1630, 554, 510, (time / 5 + 0.42) % 1, 0.54)
  dust(1180, 556, 630, (time / 7 + 0.1) % 1, 0.32)
  dust(725, 492, 580, (time / 9 + 0.65) % 1, 0.2)

  const beam = 0.5 + 0.22 * Math.sin(time * 1.7) + 0.12 * Math.sin(time * 3)
  sprite(14, 1096, 387, 438, 228, beam)
  sprite(13, 1286, 387, 232, 158, beam)
  sprite(12, 1334, 378, 144, 144, beam)
  const beacon = Math.max(0, Math.cos(time * 2.25)) ** 12
  sprite(12, 1634, 71, 105, 105, beacon * 0.95)
  for (const [x, y, offset] of [[1038, 139, 0], [1435, 84, 2], [1860, 160, 4], [898, 237, 6]]) {
    sprite(15, x, y, 82, 82, 0.12 + 0.65 * Math.max(0, Math.sin(time * 1.2 + offset)) ** 4)
  }
}

export default function LunarEffects({ satellite = false }) {
  const canvas = useRef(null)

  useEffect(() => {
    const node = canvas.current
    const ctx = node.getContext('2d')
    if (!ctx) return
    const atlas = new Image()
    let visible = false, loaded = false, request = 0, previous = 0

    // Both photographs are 2172 × 724. Read the photograph's layer
    // only on resize so the canvas follows each responsive crop.
    let scale, dx, dy
    function align() {
      const style = getComputedStyle(node.parentElement)
      const layers = style.backgroundSize.split(',').map(value => value.trim())
      const index = layers.findLastIndex(size => size === 'cover' || size.startsWith('auto '))
      const size = layers[index] || 'cover'
      const position = value => {
        const offsets = value.split(',')
        return parseFloat(offsets[index % offsets.length] ?? '50%') / 100
      }
      scale = size === 'cover' ? Math.max(node.width / 2172, node.height / 724)
        : node.height * parseFloat(size.split(' ')[1]) / 100 / 724
      dx = (node.width - 2172 * scale) * position(style.backgroundPositionX)
      dy = (node.height - 724 * scale) * position(style.backgroundPositionY)
    }

    function paint(now) {
      ctx.setTransform(1, 0, 0, 1, 0, 0)
      ctx.clearRect(0, 0, node.width, node.height)
      ctx.setTransform(scale, 0, 0, scale, dx, dy)
      ctx.globalCompositeOperation = 'lighter'
      drawScene(ctx, atlas, now / 1000, satellite)
    }

    function tick(now) {
      if (now - previous >= 1000 / 30 - 1) {
        previous = now
        paint(now)
      }
      request = requestAnimationFrame(tick)
    }

    function sync() {
      cancelAnimationFrame(request)
      if (!visible || document.hidden || !loaded || !scale) return
      previous = performance.now()
      paint(previous)
      request = requestAnimationFrame(tick)
    }

    atlas.onload = () => { loaded = true; sync() }
    atlas.src = '/orbit/lunar-fx.png'
    function resizeCanvas() {
      const ratio = Math.min(window.devicePixelRatio, 1.5)
      node.width = Math.round(node.clientWidth * ratio)
      node.height = Math.round(node.clientHeight * ratio)
      align()
      sync()
    }
    const resize = new ResizeObserver(resizeCanvas)
    const viewport = new IntersectionObserver(([entry]) => { visible = entry.isIntersecting; sync() })
    resize.observe(node)
    window.addEventListener('resize', resizeCanvas)
    viewport.observe(node)
    document.addEventListener('visibilitychange', sync)
    return () => {
      atlas.onload = null
      cancelAnimationFrame(request)
      resize.disconnect()
      window.removeEventListener('resize', resizeCanvas)
      viewport.disconnect()
      document.removeEventListener('visibilitychange', sync)
    }
  }, [satellite])

  return <canvas className="lunar-effects" ref={canvas} aria-hidden="true" />
}

export function SatelliteHero({ children, ...props }) {
  return (
    <section className="orbit-hero orbit-gate" {...props}>
      <LunarEffects satellite />
      {children}
    </section>
  )
}
