// MotionUIKit Glow Cell Grid: adapted for the existing custom CSS and reduced motion.
'use client'

// React Imports
import { useEffect, useRef, useState } from 'react'
import useAnimationActive from './useAnimationActive'
import type { ComponentProps } from 'react'

import './ui-review.css'

// Fills its nearest positioned parent: put it first inside a `relative` element and give the content over it `relative`
export type GlowCellGridProps = Omit<ComponentProps<'div'>, 'color' | 'children' | 'ref'> & {
  // The surface under the grid
  backgroundColor?: string

  // The grid lines; keep the alpha low for a quiet canvas
  lineColor?: string

  // The outline the cells near the pointer light up in
  glowColor?: string

  // Distance between grid lines, in px
  cellSize?: number

  // Thickness of the grid lines, in px
  lineWidth?: number

  // Turns the hover effect on; off leaves a still grid
  interactive?: boolean

  // What lights up on hover: the cell outlines around the pointer, or a soft circle of lines that glides after it
  hoverStyle?: 'cells' | 'spotlight'

  // How many cells around the pointer light up; as a spotlight, its radius in cells
  reach?: number

  // Brightest a lit cell's outline gets, 0–1
  glow?: number

  // Thickness of a lit outline, in px
  glowWidth?: number

  // Soft halo around a lit outline, in px
  glowBlur?: number

  // How long a lit cell takes to light up, in ms; 0 is instant
  rise?: number

  // How long a lit cell takes to fade, in ms; higher leaves a longer trail. A spotlight follows more lazily
  fade?: number

  // How soft the spotlight's edge is, 0–1; 0 is a hard circle
  spotSoftness?: number

  // The grid fades in from one side (or toward the edges), and the glow softens with it
  edgeFade?: boolean

  // The side the grid fades from; `center` fades it toward every edge
  fadeFrom?: 'left' | 'right' | 'top' | 'bottom' | 'center'

  // Where the grid starts to show, as % of the way in from the faded side
  fadeStart?: number

  // Where the grid reaches full strength, as % of the way in from the faded side
  fadeEnd?: number

  // How strong the grid and glow stay at the faded side, 0–1
  edgeStrength?: number
}

// The component's own props
type SettingsType = Required<Omit<GlowCellGridProps, keyof ComponentProps<'div'>>>

type CellType = { value: number; target: number }

// Lit outlines are drawn on a canvas; this keeps it sharp without growing it past need
const MAX_PIXEL_RATIO = 1.5

// Cells are keyed by column × this + row, so rows must stay below it
const ROW_KEY = 10000

const clamp = (value: number, min: number, max: number) => Math.min(Math.max(value, min), max)

// Ms for the spotlight to brighten or dim as the pointer enters or leaves
const SPOT_FADE = 260

// The CSS gradient each fade side masks the lines with, running from the faded side inward
const FADE_DIRECTION = { left: 'to right', right: 'to left', top: 'to bottom', bottom: 'to top' } as const

// How far in from the faded side a point sits, as %; for `center`, 0 at the edges and 100 in the middle
const fadeDepth = (from: SettingsType['fadeFrom'], x: number, y: number, width: number, height: number) => {
  const u = x / Math.max(1, width)
  const v = y / Math.max(1, height)

  if (from === 'right') return (1 - u) * 100
  if (from === 'top') return v * 100
  if (from === 'bottom') return (1 - v) * 100
  if (from === 'center') return (1 - Math.min(1, Math.hypot((u - 0.5) * 2, (v - 0.5) * 2))) * 100

  return u * 100
}

// How strong the glow is at a point, so it fades with the lines
const edgeIntensity = (settings: SettingsType, x: number, y: number, width: number, height: number) => {
  if (!settings.edgeFade) return 1

  const floor = clamp(settings.edgeStrength, 0, 1)
  const span = Math.max(1, settings.fadeEnd - settings.fadeStart)
  const depth = fadeDepth(settings.fadeFrom, x, y, width, height)
  const t = clamp((depth - settings.fadeStart) / span, 0, 1)

  return floor + (1 - floor) * t ** 1.5
}

/**
 * A quiet design-canvas grid of thin lines. Cell outlines near the pointer light up in the glow colour and fade out
 * behind it in a trail, or, as a spotlight, a soft circle of glowing lines glides after the pointer; only the lines
 * ever light, never the inside of a cell. The lines are a CSS background. Lit cells are drawn on a canvas; the
 * spotlight is a second, glow-coloured grid shown through a circular mask that follows the pointer. The loop runs
 * only while something is moving or fading, then stops itself. Every effect is driven by the pointer, so there is no
 * motion until the user moves it
 */
function GlowCellGridBase({
  backgroundColor = '#080909',
  lineColor = '#ffffff14',
  glowColor = '#c6f432',
  cellSize = 80,
  lineWidth = 1,
  interactive = true,
  hoverStyle = 'cells',
  reach = 2.35,
  glow = 0.75,
  glowWidth = 1,
  glowBlur = 12,
  rise = 70,
  fade = 520,
  spotSoftness = 1,
  edgeFade = false,
  fadeFrom = 'left',
  fadeStart = 20,
  fadeEnd = 65,
  edgeStrength = 0.4,
  className,
  style,
  ...props
}: GlowCellGridProps) {
  // Refs
  const rootRef = useRef<HTMLDivElement>(null)
  const active = useAnimationActive(rootRef)
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const spotRef = useRef<HTMLDivElement>(null)
  const settingsRef = useRef<SettingsType | null>(null)

  // Vars
  const cell = Math.max(8, cellSize)
  const line = clamp(lineWidth, 0.5, cell / 2)
  const litLine = clamp(glowWidth, 0.5, cell / 2)
  const fadeMid = fadeStart + (fadeEnd - fadeStart) * 0.56
  const floor = clamp(edgeStrength, 0, 1)
  const softness = clamp(spotSoftness, 0, 1)

  // The fade stops, from the faded side inward; a centre fade runs from the middle out, so its stops are mirrored
  const fadeStops = [
    [`rgb(0 0 0 / ${floor})`, fadeStart],
    [`rgb(0 0 0 / ${floor + (1 - floor) * 0.3})`, fadeMid],
    ['#000', fadeEnd]
  ] as const

  const mask = !edgeFade
    ? undefined
    : fadeFrom === 'center'
      ? `radial-gradient(farthest-side, ${[...fadeStops]
          .reverse()
          .map(([color, at]) => `${color} ${100 - at}%`)
          .join(', ')})`
      : `linear-gradient(${FADE_DIRECTION[fadeFrom]}, ${fadeStops.map(([color, at]) => `${color} ${at}%`).join(', ')})`

  const gridImage = (color: string, width: number) =>
    `linear-gradient(to right, ${color} ${width}px, transparent ${width}px), linear-gradient(to bottom, ${color} ${width}px, transparent ${width}px)`

  useEffect(() => {
    settingsRef.current = {
      backgroundColor,
      lineColor,
      glowColor,
      cellSize,
      lineWidth,
      interactive,
      hoverStyle,
      reach,
      glow,
      glowWidth,
      glowBlur,
      rise,
      fade,
      spotSoftness,
      edgeFade,
      fadeFrom,
      fadeStart,
      fadeEnd,
      edgeStrength
    }
  }, [
    backgroundColor,
    lineColor,
    glowColor,
    cellSize,
    lineWidth,
    interactive,
    hoverStyle,
    reach,
    glow,
    glowWidth,
    glowBlur,
    rise,
    fade,
    spotSoftness,
    edgeFade,
    fadeFrom,
    fadeStart,
    fadeEnd,
    edgeStrength
  ])

  useEffect(() => {
    const root = rootRef.current
    const canvas = canvasRef.current
    const host = root?.parentElement
    const ctx = canvas?.getContext('2d')

    if (!interactive || !active || !root || !canvas || !host || !ctx) return

    const cells = new Map<number, CellType>()

    // One cell's halo, blurred once and reused: blurring every lit cell on every frame drops frames
    const halo = document.createElement('canvas')
    const haloFor = { size: 0, ratio: 0, line: 0, blur: 0, color: '' }

    // The spotlight's drawn position and brightness, easing toward where the pointer is
    const spot = { x: 0, y: 0, alpha: 0, toX: 0, toY: 0, toAlpha: 0 }

    let width = 0
    let height = 0
    let ratio = 1
    let raf = 0
    let last = 0
    let litCell = 0

    const resize = () => {
      ratio = Math.min(window.devicePixelRatio || 1, MAX_PIXEL_RATIO)
      width = root.clientWidth
      height = root.clientHeight
      canvas.width = Math.max(1, Math.round(width * ratio))
      canvas.height = Math.max(1, Math.round(height * ratio))
    }

    const start = () => {
      if (raf || document.hidden) return

      last = performance.now()
      raf = requestAnimationFrame(frame)
    }

    // Redraws the halo when something it depends on changes; returns its margin around the cell, in canvas pixels
    const paintHalo = (size: number, line: number, blur: number, color: string) => {
      const margin = Math.ceil(blur * 2 + line * ratio)

      if (
        haloFor.size === size &&
        haloFor.ratio === ratio &&
        haloFor.line === line &&
        haloFor.blur === blur &&
        haloFor.color === color
      ) {
        return margin
      }

      haloFor.size = size
      haloFor.ratio = ratio
      haloFor.line = line
      haloFor.blur = blur
      haloFor.color = color
      halo.width = halo.height = Math.ceil(size * ratio) + margin * 2

      const haloCtx = halo.getContext('2d')

      if (!haloCtx) return margin

      // The outline itself is drawn out of view, so only its shadow lands here
      const away = halo.width * 2

      haloCtx.setTransform(ratio, 0, 0, ratio, margin - away, margin)
      haloCtx.lineWidth = line
      haloCtx.strokeStyle = color
      haloCtx.shadowColor = color
      haloCtx.shadowBlur = blur
      haloCtx.shadowOffsetX = away
      haloCtx.strokeRect(0, 0, size, size)

      return margin
    }

    // Glides the spotlight toward the pointer; true while it still has somewhere to go
    const stepSpot = (settings: SettingsType, dt: number) => {
      const element = spotRef.current

      if (!element) return false

      const follow = 1 - Math.exp(-dt / Math.max(16, settings.fade * 0.25))
      const brighten = 1 - Math.exp(-dt / SPOT_FADE)

      spot.x += (spot.toX - spot.x) * follow
      spot.y += (spot.toY - spot.y) * follow
      spot.alpha += (spot.toAlpha - spot.alpha) * brighten

      element.style.setProperty('--spot-x', `${spot.x}px`)
      element.style.setProperty('--spot-y', `${spot.y}px`)
      element.style.opacity = String(
        spot.alpha * settings.glow * edgeIntensity(settings, spot.x, spot.y, width, height)
      )

      return (
        Math.abs(spot.toX - spot.x) > 0.3 ||
        Math.abs(spot.toY - spot.y) > 0.3 ||
        Math.abs(spot.toAlpha - spot.alpha) > 0.005
      )
    }

    const frame = (now: number) => {
      const settings = settingsRef.current!
      const size = Math.max(8, settings.cellSize)

      // A frame's timestamp can fall just before the time the loop started from, so never step backwards
      const dt = clamp(now - last, 0, 64)

      last = Math.max(last, now)

      // A change of cell size leaves old cells in the wrong place; start clean
      if (size !== litCell) {
        cells.clear()
        litCell = size
      }

      const rise = settings.rise > 0 ? 1 - Math.exp(-dt / settings.rise) : 1
      const decay = Math.exp(-dt / Math.max(16, settings.fade))
      const litLine = clamp(settings.glowWidth, 0.5, size / 2)

      // Centre the lit outline on the grid line it covers; the grid line sits at the start of each cell
      const offset = clamp(settings.lineWidth, 0.5, size / 2) / 2

      ctx.setTransform(ratio, 0, 0, ratio, 0, 0)
      ctx.clearRect(0, 0, width, height)
      ctx.lineWidth = litLine
      ctx.strokeStyle = settings.glowColor

      const haloMargin =
        settings.glowBlur > 0 ? paintHalo(size, litLine, settings.glowBlur, settings.glowColor) / ratio : 0

      const haloSize = halo.width / ratio

      for (const [key, cell] of cells) {
        cell.value += (cell.target - cell.value) * rise
        cell.target *= decay

        if (cell.value < 0.01 && cell.target < 0.01) {
          cells.delete(key)
          continue
        }

        const col = Math.floor(key / ROW_KEY)
        const row = key % ROW_KEY

        const x = col * size + offset
        const y = row * size + offset

        ctx.globalAlpha = cell.value * settings.glow

        if (haloMargin > 0) ctx.drawImage(halo, x - haloMargin, y - haloMargin, haloSize, haloSize)

        ctx.strokeRect(x, y, size, size)
      }

      ctx.globalAlpha = 1

      const spotMoving = stepSpot(settings, dt)

      // The loop stops itself once the last cell has faded and the spotlight has settled
      raf = (cells.size || spotMoving) && !document.hidden ? requestAnimationFrame(frame) : 0
    }

    const light = (clientX: number, clientY: number) => {
      const settings = settingsRef.current!
      const size = Math.max(8, settings.cellSize)
      const rect = root.getBoundingClientRect()
      const x = clientX - rect.left
      const y = clientY - rect.top

      if (!settings.interactive || x < 0 || y < 0 || x > width || y > height) {
        spot.toAlpha = 0
        start()

        return
      }

      if (settings.hoverStyle === 'spotlight') {
        // Coming in from outside, start where the pointer is rather than gliding in from the last exit
        if (spot.alpha < 0.02) {
          spot.x = x
          spot.y = y
        }

        spot.toX = x
        spot.toY = y
        spot.toAlpha = 1
        start()

        return
      }

      // With the edge fade, cells glow softer toward the faded side, matching the lines
      const intensity = edgeIntensity(settings, x, y, width, height)
      const cx = x / size
      const cy = y / size
      const spread = Math.max(0.5, settings.reach)

      for (let col = Math.floor(cx - spread); col <= Math.floor(cx + spread); col++) {
        for (let row = Math.floor(cy - spread); row <= Math.floor(cy + spread); row++) {
          if (col < 0 || row < 0 || row >= ROW_KEY) continue

          const distance = Math.hypot(col + 0.5 - cx, row + 0.5 - cy)
          const strength = Math.max(0, 1 - distance / (spread + 0.5)) ** 2 * intensity

          if (strength <= 0) continue

          const key = col * ROW_KEY + row
          const cell = cells.get(key)

          if (cell) cell.target = Math.max(cell.target, strength)
          else cells.set(key, { value: 0, target: strength })
        }
      }

      start()
    }

    const handlePointerMove = (event: PointerEvent) => light(event.clientX, event.clientY)

    const handlePointerLeave = () => {
      spot.toAlpha = 0
      start()
    }

    const observer = new ResizeObserver(resize)

    observer.observe(root)
    resize()
    host.addEventListener('pointermove', handlePointerMove, { passive: true })
    host.addEventListener('pointerleave', handlePointerLeave)

    return () => {
      observer.disconnect()
      host.removeEventListener('pointermove', handlePointerMove)
      host.removeEventListener('pointerleave', handlePointerLeave)
      cancelAnimationFrame(raf)
      ctx.clearRect(0, 0, width, height)
      if (spotRef.current) spotRef.current.style.opacity = "0"
    }
  }, [interactive, active])

  return (
    <div
      {...props}
      ref={rootRef}
      aria-hidden
      className={['smhui-glow-grid', className].filter(Boolean).join(' ')}
      style={{ backgroundColor, ...style }}
    >
      <div
        className='smhui-glow-layer'
        style={{
          backgroundImage: gridImage(lineColor, line),
          backgroundSize: `${cell}px ${cell}px`,
          maskImage: mask
        }}
      />
      {interactive && hoverStyle === 'spotlight' && (
        <div
          ref={spotRef}
          className='smhui-glow-layer smhui-glow-spot'
          style={{
            backgroundImage: gridImage(glowColor, litLine),
            backgroundSize: `${cell}px ${cell}px`,
            backgroundPosition: `${(line - litLine) / 2}px ${(line - litLine) / 2}px`,
            maskImage: `radial-gradient(circle ${Math.max(0.5, reach) * cell}px at var(--spot-x, -9999px) var(--spot-y, -9999px), #000 ${(1 - softness) * 85}%, rgb(0 0 0 / 0.4) ${(1 - softness) * 85 + softness * 45}%, transparent)`,
            filter: glowBlur > 0 ? `drop-shadow(0 0 ${glowBlur / 2}px ${glowColor})` : undefined
          }}
        />
      )}
      <canvas ref={canvasRef} className='smhui-glow-layer smhui-glow-canvas' />
    </div>
  )
}

// A variant's values, passed before your own props; `motionuikit add <id> --variant=<name>` writes them here
// @motionuikit-preset-start
const presetProps: Partial<GlowCellGridProps> = {}

// @motionuikit-preset-end

export default function GlowCellGrid(props: GlowCellGridProps) {
  const [reduced, setReduced] = useState(() => typeof window !== 'undefined' && window.matchMedia('(prefers-reduced-motion: reduce)').matches)
  useEffect(() => {
    const query = window.matchMedia('(prefers-reduced-motion: reduce)')
    const update = () => setReduced(query.matches)
    query.addEventListener('change', update)
    update()
    return () => query.removeEventListener('change', update)
  }, [])
  return <GlowCellGridBase {...presetProps} {...props} interactive={!reduced && (props.interactive ?? presetProps.interactive ?? true)} />
}
