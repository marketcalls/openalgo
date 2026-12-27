/**
 * The side panels the terminal can open, in the right rail's order, with the
 * name and glyph each is shown by. A module of its own, so the rail and the
 * phone's More sheet read the one list without either loading the other.
 */
import { Bot, FileCode2, FlaskConical, Shapes, Table2 } from 'lucide-react'

/** Every side panel, in the rail's order, with its name, glyph and hover line. */
export const RAIL_PANELS = [
  // Nothing here is a metaphor: the watchlist is a list of instruments, the
  // option chain is a table of strikes, and the objects panel is the shapes
  // drawn on the chart. The assistant is the one thing on the rail that is
  // not a view of the market, so it is last rather than wedged between two
  // that are.
  //
  // Every panel carries a glyph, so every button on the rail is the same
  // height and the rail reads as one row of icons.
  //
  // A string names the engine's chrome glyph, so the right rail is drawn from
  // the same set as the toolbar and the drawing rail. The four with no fitting
  // glyph there keep the app's icon, at the same line weight.
  {
    id: 'watchlist',
    label: 'Watchlist',
    icon: 'watchlist',
    hint: 'Your instruments with live prices; click one to chart it',
  },
  {
    id: 'options',
    label: 'Option chain',
    icon: Table2,
    hint: 'Strikes for the charted underlying; click one to chart it',
  },
  {
    id: 'objects',
    label: 'Objects',
    icon: Shapes,
    hint: 'Every drawing, study and line on this chart',
  },
  // Beside the objects panel, because both answer "what is on this chart" and
  // an alert line is one of the things drawn on it.
  {
    id: 'alerts',
    label: 'Alerts',
    icon: 'bell',
    hint: 'Alerts on this chart, and every one that fired',
  },
  // The values under the crosshair: the bar and every study on it. With the
  // two above because it too reads the chart rather than the market.
  {
    id: 'data',
    label: 'Data window',
    icon: 'crosshair',
    hint: 'The values under the crosshair, for the bar and every study',
  },
  {
    id: 'scripts',
    label: 'Scripts',
    icon: FileCode2,
    hint: 'Write and edit OpenScript studies and strategies',
  },
  // Beside the editor, because writing a strategy and asking what it would
  // have done are one activity seen twice, and a trader moves between the two
  // constantly while a strategy is taking shape.
  {
    id: 'backtest',
    label: 'Backtest',
    icon: FlaskConical,
    hint: "Test a strategy on this chart's history",
  },
  // After the backtest, because that is the order the work happens in: a
  // strategy is written, tested over history, and only then run. This is the
  // one panel whose rows are processes on the server rather than things in
  // this tab, and they outlive it.
  {
    id: 'strategies',
    label: 'Strategies',
    icon: 'trading',
    hint: 'Strategies running on the server, Live or Sandbox',
  },
  {
    id: 'agent',
    label: 'Agent',
    icon: Bot,
    hint: 'Ask about this chart, or have it changed for you',
  },
] as const

/**
 * Which panel the rail is showing, or null when the workspace is all chart.
 *
 * Derived from the list rather than written beside it, so adding a panel is
 * one entry above and nothing else: the page that restores a remembered panel
 * and the page that renders one both narrow through this union.
 */
export type PanelId = (typeof RAIL_PANELS)[number]['id']

/**
 * Whether a remembered value still names a panel.
 *
 * Storage outlives a release, so a panel that is renamed or removed leaves a
 * string behind that no longer resolves. Exported so the page reopening a
 * panel checks the same list the rail renders.
 */
export function isPanelId(value: string | null): value is PanelId {
  return RAIL_PANELS.some((panel) => panel.id === value)
}
