/**
 * Stands in for the world and US atlases of `@openuidev/dashboard-library`.
 *
 * The library imports them only when its map components draw, and a data view
 * never draws a map, so the Vite and Vitest configs alias both atlases here and
 * the build ships no topology.
 */

const EMPTY_ATLAS = { type: 'Topology', objects: {}, arcs: [] }

export default EMPTY_ATLAS
