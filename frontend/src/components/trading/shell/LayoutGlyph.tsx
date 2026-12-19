/**
 * A layout preset drawn as an outline glyph for the terminal's layout picker:
 * the chart area as a rounded frame and the gaps between its charts as lines,
 * at the one stroke weight every terminal glyph uses, with no fills.
 *
 * It reads the same preset the grid itself is built from (its column and row
 * tracks and its named areas), so a preset that spans, such as one large
 * chart beside two small ones, is drawn as it will sit.
 */
import type { LayoutPreset } from '@/lib/chart/layouts'
import { LINE_PX } from '@/lib/trading/glyphs'

/** The frame inside the 20 by 16 glyph box. */
const X0 = 1.5
const Y0 = 1.5
const W = 17
const H = 13

/** Where each track starts, as a share of the whole: `1.4fr 1fr` gives [0, 0.583, 1]. */
function edges(tracks: string): number[] {
  const sizes = tracks
    .trim()
    .split(/\s+/)
    .map((track) => Number.parseFloat(track) || 1)
  const total = sizes.reduce((sum, size) => sum + size, 0)
  const out = [0]
  for (const size of sizes) out.push(out[out.length - 1] + size / total)
  return out
}

/** Snapped to the half pixel, so a line sits on the pixel grid like the frame does. */
const snap = (value: number) => Math.round(value * 2) / 2

/** The lines between a preset's charts, one per edge a chart shares with another. */
function dividers(preset: LayoutPreset): string {
  const cols = edges(preset.cols)
  const rows = edges(preset.rows)
  const grid = [...preset.areas.matchAll(/"([^"]*)"/g)].map((match) => match[1].trim().split(/\s+/))
  const x = (col: number) => snap(X0 + W * cols[col])
  const y = (row: number) => snap(Y0 + H * rows[row])
  const paths: string[] = []
  for (const cell of preset.cells) {
    let top = Infinity,
      left = Infinity,
      bottom = -1,
      right = -1
    grid.forEach((names, row) =>
      names.forEach((name, col) => {
        if (name !== cell) return
        top = Math.min(top, row)
        left = Math.min(left, col)
        bottom = Math.max(bottom, row + 1)
        right = Math.max(right, col + 1)
      })
    )
    if (bottom < 0) continue
    // Each shared edge is drawn once, by the chart to its right or below it.
    if (left > 0) paths.push(`M${x(left)} ${y(top)}V${y(bottom)}`)
    if (top > 0) paths.push(`M${x(left)} ${y(top)}H${x(right)}`)
  }
  return paths.join('')
}

/** The glyph's box, set inline because a menu item sizes every svg in it to 16 square. */
const BOX = { width: 20, height: 16 }

export function LayoutGlyph({ preset }: { preset: LayoutPreset }) {
  const lines = dividers(preset)
  return (
    // text-current, so the menu item's quiet colour for its own glyphs does not
    // replace the tile's: the current preset is drawn in the accent.
    <svg
      viewBox="0 0 20 16"
      width={20}
      height={16}
      fill="none"
      stroke="currentColor"
      // One viewBox unit to the pixel, so the engine's line is the stroke as it is.
      strokeWidth={LINE_PX}
      aria-hidden="true"
      className="shrink-0 text-current"
      style={BOX}
    >
      <rect x={X0} y={Y0} width={W} height={H} rx={2} />
      {lines && <path d={lines} />}
    </svg>
  )
}
