'use client'

// React Imports
import { useEffect, useRef, useSyncExternalStore } from 'react'
import type { ComponentProps } from 'react'

// Third-party Imports
import './ui-discovery.css'

// Fills its nearest positioned parent: put it first inside a `relative` element and give the content over it `relative`
export type PixelRippleGridProps = Omit<ComponentProps<'div'>, 'color' | 'children' | 'ref'> & {
  // The surface under the grid
  backgroundColor?: string

  // The squares at rest; its alpha sets how quiet the grid is
  dotColor?: string

  // What the squares turn under the pointer
  hoverColor?: string

  // The colour at the crest of each ripple ring
  rippleColor?: string

  // The near-white some squares flash to at a ring's crest
  sparkColor?: string

  // What resting squares turn where the bottom glow is strongest, so they still read over it
  paleColor?: string

  // The bottom glow right at the bottom edge
  glowCoreColor?: string

  // The bottom glow's middle
  glowMidColor?: string

  // The bottom glow's outer reach, fading into the background
  glowWashColor?: string

  // How strong the bottom glow is, 0–1; 0 hides it
  glowStrength?: number

  // How wide the bottom glow spreads, as % of the width
  glowWidth?: number

  // How far up the bottom glow reaches, as % of the height
  glowHeight?: number

  // Roughly how many squares fit across; higher gives smaller, denser squares
  columns?: number

  // The tightest the squares pack, in px (narrow screens)
  minCell?: number

  // The widest the squares spread, in px (very wide screens)
  maxCell?: number

  // Size of a square at rest, as % of its cell
  dotSize?: number

  // Where the grid spreads from and the rings start, as % across
  originX?: number

  // …and as % down
  originY?: number

  // Seconds the grid takes to spread out when it first shows; 0 shows it at once
  revealDuration?: number

  // Seconds between one ring and the next
  rippleInterval?: number

  // Seconds a ring takes to reach the farthest corner
  rippleTravel?: number

  // Thickness of each ring, in px
  rippleWidth?: number

  // How far toward the ripple colour the crest goes, 0.5–1
  rippleStrength?: number

  // How far a ring nudges squares outward as it passes, in px; 0 is colour only
  ripplePush?: number

  // Share of each ring's squares that flash the spark colour, in %
  sparkShare?: number

  // The squares light up and grow around the pointer (mouse and trackpad)
  pointerLight?: boolean

  // How far around the pointer squares light up, in px
  hoverRadius?: number

  // How far toward the hover colour the squares under the pointer turn, 0–1
  hoverGlow?: number

  // How many times bigger the squares under the pointer grow; 1 keeps their size
  hoverGrow?: number

  // Seconds for one soft colour pulse under the pointer
  hoverPulse?: number

  // How closely the light trails the pointer, 0–1; lower is lazier
  hoverFollow?: number
}

// The component's own props
type SettingsType = Required<Omit<PixelRippleGridProps, keyof ComponentProps<'div'>>>

type RgbaType = [number, number, number, number]

/**
 * A square's look climbs one ramp: resting colour at 0, the hover colour at the midpoint (as far as hover reaches),
 * the ripple's at 1. A share of each ring's squares ("sparks") climb a second, steeper ramp to the spark colour
 */
const MID = 0.5

// How much glow sits behind each square, quantised into this many zones; squares over the glow turn paler with it
const ZONES = 6

/**
 * Steps along each ramp. Every (zone, ramp, step) is one fill and squares are sorted into those fills each frame,
 * so a frame costs a few hundred fills at most rather than a colour change per square
 */
const STEPS = 32
const FILLS = ZONES * 2 * STEPS
const HIDDEN = 0xffff

// Thickness of the brighter band at the edge of the reveal, in px, which hides where drawing stops
const REVEAL_BAND = 70

// Seconds for the pointer's light to fade in or out
const LIGHT_EASE = 0.2

// Squares are drawn as plain rects, so this keeps them crisp without growing the canvas past need
const MAX_PIXEL_RATIO = 1.5

// The longest step one frame may take, in s, so a stall never jumps the rings
const MAX_STEP = 0.05

const REDUCED_MOTION = '(prefers-reduced-motion: reduce)'

const subscribeReducedMotion = (onChange: () => void) => {
  const list = window.matchMedia(REDUCED_MOTION)

  list.addEventListener('change', onChange)

  return () => list.removeEventListener('change', onChange)
}

const getReducedMotion = () => window.matchMedia(REDUCED_MOTION).matches

// False on the server and during hydration, so the markup always matches
const getServerReducedMotion = () => false

const clamp = (value: number, min: number, max: number) => Math.min(Math.max(value, min), max)

const smoothstep = (edge0: number, edge1: number, x: number) => {
  const t = clamp((x - edge0) / (edge1 - edge0), 0, 1)

  return t * t * (3 - 2 * t)
}

const easeOutCubic = (t: number) => 1 - (1 - t) ** 3

const mix = (from: RgbaType, to: RgbaType, t: number): RgbaType => [
  from[0] + (to[0] - from[0]) * t,
  from[1] + (to[1] - from[1]) * t,
  from[2] + (to[2] - from[2]) * t,
  from[3] + (to[3] - from[3]) * t
]

const css = ([r, g, b, a]: RgbaType) => `rgba(${Math.round(r)}, ${Math.round(g)}, ${Math.round(b)}, ${a.toFixed(3)})`

/**
 * Cheap, stable noise: the same cell and ring always give the same answer, so a spark doesn't flicker from frame to
 * frame, but each new ring picks new ones
 */
const noise = (cell: number, ring: number) => {
  const s = Math.sin(cell * 12.9898 + ring * 78.233) * 43758.5453

  return s - Math.floor(s)
}

// Reads any CSS colour as [r, g, b, alpha] through a 1px canvas
const createColorReader = () => {
  const canvas = document.createElement('canvas')

  canvas.width = 1
  canvas.height = 1

  const context = canvas.getContext('2d', { willReadFrequently: true })

  return (value: string): RgbaType => {
    if (!context) return [0, 0, 0, 1]

    context.clearRect(0, 0, 1, 1)
    context.fillStyle = '#000000'
    context.fillStyle = value
    context.fillRect(0, 0, 1, 1)

    const [r, g, b, a] = context.getImageData(0, 0, 1, 1).data

    return [r, g, b, a / 255]
  }
}

// How much of the bottom glow sits behind a point: the same ellipse the glow layer is drawn with
const glowAt = (x: number, y: number, width: number, height: number, settings: SettingsType) => {
  const dx = (x - width / 2) / Math.max(1, (width * settings.glowWidth) / 100)
  const dy = (height - y) / Math.max(1, (height * settings.glowHeight) / 100)

  return (1 - smoothstep(0, 0.8, Math.hypot(dx, dy))) * settings.glowStrength
}

/**
 * A grid of small squares on a navy surface with light rising from the bottom edge. It spreads out from a point when
 * first seen, rings of light loop out from that point, and the squares light up and swell around the pointer
 */
function PixelRippleGridBase({
  backgroundColor = '#040c27',
  dotColor = '#1f4a8e99',
  hoverColor = '#65b5ff',
  rippleColor = '#4f9cf0',
  sparkColor = '#f0f8fff2',
  paleColor = '#d4ecff99',
  glowCoreColor = '#e4f4ff',
  glowMidColor = '#79bdff',
  glowWashColor = '#2a6cd6',
  glowStrength = 0.8,
  glowWidth = 105,
  glowHeight = 60,
  columns = 74,
  minCell = 14,
  maxCell = 24,
  dotSize = 26,
  originX = 50,
  originY = 48,
  revealDuration = 1.5,
  rippleInterval = 3,
  rippleTravel = 6.2,
  rippleWidth = 48,
  rippleStrength = 0.85,
  ripplePush = 3,
  sparkShare = 24,
  pointerLight = true,
  hoverRadius = 170,
  hoverGlow = 1,
  hoverGrow = 2.4,
  hoverPulse = 3.2,
  hoverFollow = 0.16,
  className,
  style,
  ...props
}: PixelRippleGridProps) {
  // Refs
  const rootRef = useRef<HTMLDivElement>(null)
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const settingsRef = useRef<SettingsType | null>(null)
  const updateRef = useRef<(() => void) | null>(null)

  // Hooks
  const reduce = useSyncExternalStore(subscribeReducedMotion, getReducedMotion, getServerReducedMotion)

  useEffect(() => {
    settingsRef.current = {
      backgroundColor,
      dotColor,
      hoverColor,
      rippleColor,
      sparkColor,
      paleColor,
      glowCoreColor,
      glowMidColor,
      glowWashColor,
      glowStrength,
      glowWidth,
      glowHeight,
      columns,
      minCell,
      maxCell,
      dotSize,
      originX,
      originY,
      revealDuration,
      rippleInterval,
      rippleTravel,
      rippleWidth,
      rippleStrength,
      ripplePush,
      sparkShare,
      pointerLight,
      hoverRadius,
      hoverGlow,
      hoverGrow,
      hoverPulse,
      hoverFollow
    }
    updateRef.current?.()
  }, [
    backgroundColor,
    dotColor,
    hoverColor,
    rippleColor,
    sparkColor,
    paleColor,
    glowCoreColor,
    glowMidColor,
    glowWashColor,
    glowStrength,
    glowWidth,
    glowHeight,
    columns,
    minCell,
    maxCell,
    dotSize,
    originX,
    originY,
    revealDuration,
    rippleInterval,
    rippleTravel,
    rippleWidth,
    rippleStrength,
    ripplePush,
    sparkShare,
    pointerLight,
    hoverRadius,
    hoverGlow,
    hoverGrow,
    hoverPulse,
    hoverFollow
  ])

  useEffect(() => {
    const root = rootRef.current
    const canvas = canvasRef.current
    const host = root?.parentElement
    const ctx = canvas?.getContext('2d')

    if (!root || !canvas || !host || !ctx || !settingsRef.current || typeof ResizeObserver === "undefined" || typeof IntersectionObserver === "undefined") return

    const readColor = createColorReader()
    const fills: string[] = new Array(FILLS).fill('')
    const counts = new Uint32Array(FILLS)
    const starts = new Uint32Array(FILLS)
    const rings: { born: number; id: number }[] = []
    const pointer = { x: 0, y: 0, targetX: 0, targetY: 0, strength: 0, target: 0 }
    const fine = window.matchMedia('(hover: hover) and (pointer: fine)')

    let width = 0
    let height = 0
    let count = 0
    let reach = 1
    let size = 0
    let cellX = new Float32Array(0)
    let cellY = new Float32Array(0)
    let fromOrigin = new Float32Array(0)
    let dirX = new Float32Array(0)
    let dirY = new Float32Array(0)
    let zone = new Uint8Array(0)
    let pulsePhase = new Float32Array(0)
    let drawX = new Float32Array(0)
    let drawY = new Float32Array(0)
    let scale = new Float32Array(0)
    let fill = new Uint16Array(0)
    let order = new Uint32Array(0)
    let clock = 0
    let lastRing = -Infinity
    let ringCount = 0
    let raf = 0
    let last = 0
    let visible = true
    let disposed = false

    // Every fill the frame can pick from, rebuilt whenever a colour changes: (zone · 2 + ramp) · STEPS + step
    const buildFills = () => {
      const settings = settingsRef.current!
      const rest = readColor(settings.dotColor)
      const lit = readColor(settings.hoverColor)
      const pale = readColor(settings.paleColor)
      const crest = readColor(settings.rippleColor)
      const white = readColor(settings.sparkColor)

      for (let z = 0; z < ZONES; z++) {
        const glow = z / (ZONES - 1)
        const zoneRest = mix(rest, pale, glow)
        const zoneLit = mix(lit, white, glow * 0.8)
        const zoneCrest = mix(crest, white, glow * 0.7)

        for (let step = 0; step < STEPS; step++) {
          const level = step / (STEPS - 1)

          fills[z * 2 * STEPS + step] = css(
            level <= MID ? mix(zoneRest, zoneLit, level / MID) : mix(zoneLit, zoneCrest, (level - MID) / (1 - MID))
          )

          // Through the ripple colour on the way to the spark, reaching it early: a straight blend reads dull
          fills[(z * 2 + 1) * STEPS + step] = css(
            level <= 0.3
              ? mix(zoneRest, zoneCrest, level / 0.3)
              : mix(zoneCrest, white, Math.min(1, (level - 0.3) / 0.4))
          )
        }
      }
    }

    const layout = () => {
      const settings = settingsRef.current!

      width = root.clientWidth
      height = root.clientHeight

      const ratio = Math.min(window.devicePixelRatio || 1, MAX_PIXEL_RATIO)

      const cell = clamp(
        width / Math.max(1, settings.columns),
        settings.minCell,
        Math.max(settings.minCell, settings.maxCell)
      )

      const cols = Math.ceil(width / cell) + 1
      const rows = Math.ceil(height / cell) + 1

      // Centred, so a column always runs straight down the middle
      const offsetX = (width - (cols - 1) * cell) / 2
      const offsetY = (height - (rows - 1) * cell) / 2
      const originPxX = (width * settings.originX) / 100
      const originPxY = (height * settings.originY) / 100

      canvas.width = Math.max(1, Math.round(width * ratio))
      canvas.height = Math.max(1, Math.round(height * ratio))
      ctx.setTransform(ratio, 0, 0, ratio, 0, 0)

      reach = Math.max(1, Math.hypot(Math.max(originPxX, width - originPxX), Math.max(originPxY, height - originPxY)))
      size = (cell * settings.dotSize) / 100
      count = cols * rows

      if (cellX.length !== count) {
        cellX = new Float32Array(count)
        cellY = new Float32Array(count)
        fromOrigin = new Float32Array(count)
        dirX = new Float32Array(count)
        dirY = new Float32Array(count)
        zone = new Uint8Array(count)
        pulsePhase = new Float32Array(count)
        drawX = new Float32Array(count)
        drawY = new Float32Array(count)
        scale = new Float32Array(count)
        fill = new Uint16Array(count)
        order = new Uint32Array(count)
      }

      for (let row = 0; row < rows; row++) {
        for (let col = 0; col < cols; col++) {
          const i = row * cols + col
          const x = offsetX + col * cell
          const y = offsetY + row * cell
          const distance = Math.hypot(x - originPxX, y - originPxY)

          cellX[i] = x
          cellY[i] = y
          fromOrigin[i] = distance
          dirX[i] = distance > 0 ? (x - originPxX) / distance : 0
          dirY[i] = distance > 0 ? (y - originPxY) / distance : 0
          zone[i] = Math.round(clamp(glowAt(x, y, width, height, settings), 0, 1) * (ZONES - 1))
          pulsePhase[i] = noise(i, 0) * Math.PI * 2
        }
      }
    }

    const draw = (dt: number) => {
      const settings = settingsRef.current!
      const animate = !reduce

      if (animate) clock += dt

      const progress = animate && settings.revealDuration > 0 ? clamp(clock / settings.revealDuration, 0, 1) : 1
      const revealing = progress < 1
      const front = revealing ? easeOutCubic(progress) * (reach + REVEAL_BAND * 3) : Infinity
      const speed = reach / Math.max(0.1, settings.rippleTravel)

      // Rings start from the same point the grid spreads from, the first with the reveal itself
      if (animate && clock - lastRing >= Math.max(0.2, settings.rippleInterval)) {
        rings.push({ born: clock, id: ringCount++ })
        lastRing = clock
      }

      while (rings.length && (clock - rings[0].born) * speed > reach + settings.rippleWidth * 3) rings.shift()

      // The light trails the pointer at the same pace at any frame rate
      const follow = 1 - (1 - clamp(settings.hoverFollow, 0.01, 1)) ** (dt * 60)

      pointer.x += (pointer.targetX - pointer.x) * follow
      pointer.y += (pointer.targetY - pointer.y) * follow
      pointer.strength += (pointer.target - pointer.strength) * (1 - Math.exp(-dt / LIGHT_EASE))

      const lit = settings.pointerLight && pointer.strength > 0.01
      const pulseTime = (clock / Math.max(0.1, settings.hoverPulse)) * Math.PI * 2
      const ringWidth = Math.max(1, settings.rippleWidth)
      const sparkShareValue = settings.sparkShare / 100

      counts.fill(0)

      for (let i = 0; i < count; i++) {
        const distance = fromOrigin[i]

        if (distance > front) {
          fill[i] = HIDDEN
          continue
        }

        const x = cellX[i]
        const y = cellY[i]
        let level = 0
        let shift = 0
        let strongest = 0
        let strongestId = -1
        let grow = 1

        if (revealing) {
          const offset = (distance - front) / REVEAL_BAND

          level += Math.exp(-offset * offset) * MID * (1 - progress)
        }

        for (let r = 0; r < rings.length; r++) {
          const ring = rings[r]
          const radius = (clock - ring.born) * speed
          const offset = (distance - radius) / ringWidth

          if (offset > 3 || offset < -3) continue

          // A ring holds most of its strength across the middle and fades out toward the farthest corner
          const band = Math.exp(-offset * offset) * Math.max(0, 1 - (radius / reach) ** 2)

          level += settings.rippleStrength * band
          shift += settings.ripplePush * band

          if (band > strongest) {
            strongest = band
            strongestId = ring.id
          }
        }

        if (lit) {
          const dx = x - pointer.x
          const dy = y - pointer.y
          const near = Math.hypot(dx, dy)

          if (near < settings.hoverRadius) {
            const falloff = (1 - near / settings.hoverRadius) ** 2 * pointer.strength

            // A continuous wave keeps the colour change soft even while the pointer rests
            const pulse = 0.2 + 0.8 * (0.5 + 0.5 * Math.sin(pulseTime + pulsePhase[i]))

            level += settings.hoverGlow * MID * falloff * pulse

            // Size follows the pointer alone, without the pulse, so squares swell and settle smoothly
            grow += (settings.hoverGrow - 1) * falloff
          }
        }

        // Whether this square sparks is decided by the ring lighting it most
        const spark = strongestId >= 0 && noise(i, strongestId) < sparkShareValue
        const index = (zone[i] * 2 + (spark ? 1 : 0)) * STEPS + Math.round(clamp(level, 0, 1) * (STEPS - 1))

        fill[i] = index
        counts[index]++
        drawX[i] = x + dirX[i] * shift
        drawY[i] = y + dirY[i] * shift
        scale[i] = grow
      }

      // Sort the drawn squares by fill in one pass, so each fill is one path
      let total = 0

      for (let f = 0; f < FILLS; f++) {
        starts[f] = total
        total += counts[f]
      }

      for (let i = 0; i < count; i++) {
        if (fill[i] !== HIDDEN) order[starts[fill[i]]++] = i
      }

      ctx.clearRect(0, 0, width, height)

      let k = 0

      for (let f = 0; f < FILLS; f++) {
        const n = counts[f]

        if (!n) continue

        ctx.beginPath()

        for (const end = k + n; k < end; k++) {
          const i = order[k]
          const side = size * scale[i]

          ctx.rect(drawX[i] - side / 2, drawY[i] - side / 2, side, side)
        }

        ctx.fillStyle = fills[f]
        ctx.fill()
      }
    }

    const loop = (now: number) => {
      draw(Math.min(MAX_STEP, (now - last) / 1000))
      last = now
      raf = visible && !document.hidden ? requestAnimationFrame(loop) : 0
    }

    const resume = () => {
      if (disposed || reduce || raf || !visible || document.hidden) return

      last = performance.now()
      raf = requestAnimationFrame(loop)
    }

    // With the loop stopped (reduced motion, off screen) a change still needs one fresh frame
    const redraw = () => {
      if (!disposed && !raf) draw(0)
    }

    const handlePointerMove = (event: PointerEvent) => {
      if (event.pointerType !== 'mouse' || !fine.matches) return

      const rect = canvas.getBoundingClientRect()

      pointer.targetX = event.clientX - rect.left
      pointer.targetY = event.clientY - rect.top

      // Arriving from outside: start the light under the pointer rather than gliding in from its last spot
      if (pointer.strength < 0.01) {
        pointer.x = pointer.targetX
        pointer.y = pointer.targetY
      }

      pointer.target = 1
    }

    const handlePointerLeave = () => {
      pointer.target = 0
    }

    const resizeObserver = new ResizeObserver(() => {
      layout()
      redraw()
    })

    // Off screen, nothing runs
    const viewObserver = new IntersectionObserver(([entry]) => {
      visible = entry.isIntersecting
      resume()
    })

    buildFills()
    layout()
    redraw()

    updateRef.current = () => {
      buildFills()
      layout()
      redraw()
    }

    resizeObserver.observe(root)
    viewObserver.observe(root)
    document.addEventListener('visibilitychange', resume)

    if (!reduce) {
      host.addEventListener('pointermove', handlePointerMove, { passive: true })
      host.addEventListener('pointerleave', handlePointerLeave)
      window.addEventListener('blur', handlePointerLeave)
      resume()
    }

    return () => {
      disposed = true
      cancelAnimationFrame(raf)
      raf = 0
      updateRef.current = null
      resizeObserver.disconnect()
      viewObserver.disconnect()
      document.removeEventListener('visibilitychange', resume)
      host.removeEventListener('pointermove', handlePointerMove)
      host.removeEventListener('pointerleave', handlePointerLeave)
      window.removeEventListener('blur', handlePointerLeave)
    }
  }, [reduce])

  return (
    <div
      {...props}
      ref={rootRef}
      aria-hidden
      className={['smhui5-ripple-root', className].filter(Boolean).join(' ')}
      style={{ backgroundColor, ...style }}
    >
      <span
        className='smhui5-ripple-glow'
        style={{
          backgroundImage: `radial-gradient(${glowWidth}% ${glowHeight}% at 50% 100%, ${glowCoreColor} 0%, ${glowMidColor} 32%, color-mix(in srgb, ${glowWashColor} 55%, transparent) 62%, transparent 100%)`,
          opacity: glowStrength
        }}
      />
      <canvas ref={canvasRef} className='smhui5-ripple-canvas' />
    </div>
  )
}

// A variant's values, passed before your own props; `motionuikit add <id> --variant=<name>` writes them here
// @motionuikit-preset-start
const presetProps: Partial<PixelRippleGridProps> = {}

// @motionuikit-preset-end

export default function PixelRippleGrid(props: PixelRippleGridProps) {
  return <PixelRippleGridBase {...presetProps} {...props} />
}
