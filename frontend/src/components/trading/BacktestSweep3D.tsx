/**
 * Lazy-loaded 3D Parameter Heatmap (`3D Cube` scatter3d & `3D Surface`) powered by Plotly gl3d.
 */

import { useEffect, useMemo, useRef } from 'react'
import Plot from '@/lib/Plot3D'
import {
  buildMetricColorscale,
  type Cube3DModel,
  type CubeAxisMapping,
  type Surface3DModel,
  type SweepMetric,
} from '@/lib/trading/backtestSweep'
import { useThemeStore } from '@/stores/themeStore'

export type Plotly3DCamera = Record<string, unknown>

interface Props {
  mode: 'cube' | 'surface'
  metric: SweepMetric
  metricLabel: string
  cube?: Cube3DModel | null
  surface?: Surface3DModel | null
  pointOpacity?: number
  height?: number | '100%'
  initialCamera?: Plotly3DCamera | null
  onCameraChange?: (camera: Plotly3DCamera) => void
  onSelectRun?: (runId: string) => void
}

const DEFAULT_CAMERA: Plotly3DCamera = { eye: { x: 1.55, y: -1.55, z: 0.9 } }

const PLOT_CONFIG = {
  displayModeBar: true,
  displaylogo: false,
  responsive: true,
}

function cloneCamera(cam: Plotly3DCamera): Plotly3DCamera {
  return JSON.parse(JSON.stringify(cam)) as Plotly3DCamera
}

function readLiveSceneCamera(graphDiv: unknown): Plotly3DCamera | null {
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const gd = graphDiv as any
  if (!gd) return null
  const fromGl = gd._fullLayout?.scene?._scene?.getCamera?.()
  if (fromGl && typeof fromGl === 'object' && fromGl.eye) {
    return cloneCamera(fromGl as Plotly3DCamera)
  }
  const fromFull = gd._fullLayout?.scene?.camera
  if (fromFull && typeof fromFull === 'object' && fromFull.eye) {
    return cloneCamera(fromFull as Plotly3DCamera)
  }
  return null
}

export default function BacktestSweep3D({
  mode,
  metric,
  metricLabel,
  cube,
  surface,
  pointOpacity,
  height = '100%',
  initialCamera = null,
  onCameraChange,
  onSelectRun,
}: Props) {
  const { mode: themeMode, appMode } = useThemeStore()
  const isWarm = (themeMode === 'emerald' || themeMode === 'cobalt') && appMode === 'live'
  const isDark = themeMode === 'dark' || isWarm || appMode === 'analyzer'

  const liveCameraRef = useRef<Plotly3DCamera>(cloneCamera(initialCamera ?? DEFAULT_CAMERA))
  const hasInitializedRef = useRef(false)
  const containerRef = useRef<HTMLDivElement | null>(null)
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const graphDivRef = useRef<any>(null)
  const plotStyle = useMemo(
    () => ({ width: '100%', height: height === '100%' ? '100%' : `${height}px` }),
    [height]
  )

  useEffect(() => {
    const el = containerRef.current
    if (!el || typeof ResizeObserver === 'undefined') return
    let lastW = el.clientWidth
    let lastH = el.clientHeight
    let raf = 0
    const observer = new ResizeObserver(() => {
      const nextW = el.clientWidth
      const nextH = el.clientHeight
      if (nextW === lastW && nextH === lastH) return
      lastW = nextW
      lastH = nextH
      cancelAnimationFrame(raf)
      raf = requestAnimationFrame(() => {
        const camNow = readLiveSceneCamera(graphDivRef.current)
        if (camNow) {
          liveCameraRef.current = camNow
          onCameraChange?.(camNow)
        }
        window.dispatchEvent(new Event('resize'))
      })
    })
    observer.observe(el)
    return () => {
      cancelAnimationFrame(raf)
      observer.disconnect()
    }
  }, [onCameraChange])

  const themeColors = useMemo(
    () =>
      isWarm
        ? {
            text: '#ece5da',
            axisLine: 'rgba(204, 190, 172, 0.72)',
            grid: 'rgba(184, 170, 152, 0.22)',
            wallBg: 'rgba(42, 37, 32, 0.56)',
            colorbarBg: 'rgba(42, 37, 32, 0.65)',
            spike: 'rgba(217, 160, 84, 0.72)',
            contourGrid: 'rgba(236, 229, 218, 0.14)',
            hoverBg: '#2b2520',
            hoverFont: '#f3ede2',
            hoverBorder: '#6e6255',
          }
        : {
            text: isDark ? '#f3f4f6' : '#111827',
            axisLine: isDark ? 'rgba(148, 163, 184, 0.72)' : 'rgba(51, 65, 85, 0.72)',
            grid: isDark ? 'rgba(148, 163, 184, 0.22)' : 'rgba(51, 65, 85, 0.16)',
            wallBg: isDark ? 'rgba(15, 23, 42, 0.46)' : 'rgba(241, 245, 249, 0.78)',
            colorbarBg: isDark ? 'rgba(15, 23, 42, 0.55)' : 'rgba(255, 255, 255, 0.75)',
            spike: isDark ? 'rgba(56, 189, 248, 0.65)' : 'rgba(2, 132, 199, 0.65)',
            contourGrid: isDark ? 'rgba(255, 255, 255, 0.14)' : 'rgba(15, 23, 42, 0.14)',
            hoverBg: isDark ? '#0f172a' : '#ffffff',
            hoverFont: isDark ? '#f8fafc' : '#0f172a',
            hoverBorder: isDark ? '#475569' : '#94a3b8',
          },
    [isDark, isWarm]
  )

  const plotData = useMemo(() => {
    const sharedColorbar = {
      title: { text: metricLabel, font: { color: themeColors.text, size: 13 } },
      tickfont: { color: themeColors.text, size: 11 },
      nticks: 10,
      thickness: 14,
      len: 0.78,
      outlinewidth: 0,
      bgcolor: themeColors.colorbarBg,
      ticks: 'outside' as const,
      ticklen: 4,
      tickcolor: themeColors.axisLine,
    }

    if (mode === 'cube' && cube) {
      const colorSpec = buildMetricColorscale(metric, cube.colors)
      const scalarOpacity =
        typeof pointOpacity === 'number' && Number.isFinite(pointOpacity)
          ? pointOpacity
          : (cube.opacities[0] ?? 0.85)
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      const traces: any[] = [
        {
          type: 'scatter3d' as const,
          mode: 'markers' as const,
          x: cube.x,
          y: cube.y,
          z: cube.z,
          text: cube.hoverTexts,
          customdata: cube.customData,
          hovertemplate: '%{text}<extra></extra>',
          marker: {
            size: cube.sizes,
            color: cube.colors,
            opacity: scalarOpacity,
            cauto: false,
            cmin: colorSpec.cmin,
            cmax: colorSpec.cmax,
            autocolorscale: false,
            colorscale: colorSpec.colorscale,
            reversescale: false,
            showscale: true,
            colorbar: sharedColorbar,
            line: {
              width: 0,
            },
          },
        },
      ]

      // Optional glowing diamond beacons for Best Plateau & Top Peak
      const highlightIndices: number[] = []
      const highlightColors: string[] = []
      if (cube.bestPlateauIndex >= 0 && cube.bestPlateauIndex < cube.x.length) {
        highlightIndices.push(cube.bestPlateauIndex)
        highlightColors.push('#38bdf8')
      }
      if (
        cube.bestIndex >= 0 &&
        cube.bestIndex < cube.x.length &&
        cube.bestIndex !== cube.bestPlateauIndex
      ) {
        highlightIndices.push(cube.bestIndex)
        highlightColors.push('#fbbf24')
      }
      if (highlightIndices.length > 0) {
        traces.push({
          type: 'scatter3d' as const,
          mode: 'markers' as const,
          x: highlightIndices.map((idx) => cube.x[idx]),
          y: highlightIndices.map((idx) => cube.y[idx]),
          z: highlightIndices.map((idx) => cube.z[idx]),
          hoverinfo: 'skip' as const,
          showlegend: false,
          marker: {
            symbol: 'diamond-open' as const,
            size: 13,
            color: highlightColors,
            opacity: 0.95,
            line: {
              width: 2.5,
              color: highlightColors,
            },
          },
        })
      }

      return traces
    }

    if (mode === 'surface' && surface) {
      const flatZ = surface.z.flat()
      const colorSpec = buildMetricColorscale(metric, flatZ)
      const ptsX: number[] = []
      const ptsY: number[] = []
      const ptsZ: number[] = []
      let validQuads = 0
      const rows = surface.z.length
      const cols = rows > 0 ? surface.z[0].length : 0

      for (let r = 0; r < rows; r++) {
        for (let c = 0; c < cols; c++) {
          const val = surface.z[r][c]
          if (val !== null && Number.isFinite(val)) {
            ptsX.push(surface.x[c])
            ptsY.push(surface.y[r])
            ptsZ.push(val)
          }
          if (
            r + 1 < rows &&
            c + 1 < cols &&
            surface.z[r][c] !== null &&
            surface.z[r + 1][c] !== null &&
            surface.z[r][c + 1] !== null &&
            surface.z[r + 1][c + 1] !== null
          ) {
            validQuads++
          }
        }
      }

      const totalCells = Math.max(1, rows * cols)
      const denseEnough = validQuads >= 2 && ptsZ.length >= totalCells * 0.65

      if (denseEnough) {
        return [
          {
            type: 'surface' as const,
            x: surface.x,
            y: surface.y,
            z: surface.z,
            cauto: false,
            cmin: colorSpec.cmin,
            cmax: colorSpec.cmax,
            autocolorscale: false,
            colorscale: colorSpec.colorscale,
            reversescale: false,
            showscale: true,
            colorbar: sharedColorbar,
            opacity: 0.96,
            lighting: {
              ambient: 0.62,
              diffuse: 0.76,
              specular: 0.42,
              roughness: 0.35,
              fresnel: 0.2,
            },
            lightposition: { x: 100, y: 200, z: 160 },
            contours: {
              x: { show: true, color: themeColors.contourGrid, width: 1 },
              y: { show: true, color: themeColors.contourGrid, width: 1 },
              z: {
                show: true,
                usecolormap: true,
                highlightcolor: '#ffffff',
                project: { z: true },
              },
            },
            hovertemplate: `<b>${surface.xAxis.label}:</b> %{x}<br><b>${surface.yAxis.label}:</b> %{y}<br><b>${metricLabel}:</b> %{z:.2f}<extra></extra>`,
          },
        ]
      }

      // Sparse / sampled grid fallback: Delaunay triangulated mesh3d + actual tested dots
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      const traces: any[] = []
      if (ptsZ.length >= 3) {
        traces.push({
          type: 'mesh3d' as const,
          x: ptsX,
          y: ptsY,
          z: ptsZ,
          intensity: ptsZ,
          delaunayaxis: 'z' as const,
          cauto: false,
          cmin: colorSpec.cmin,
          cmax: colorSpec.cmax,
          autocolorscale: false,
          colorscale: colorSpec.colorscale,
          reversescale: false,
          showscale: true,
          colorbar: sharedColorbar,
          opacity: 0.85,
          lighting: {
            ambient: 0.65,
            diffuse: 0.75,
            specular: 0.35,
            roughness: 0.4,
            fresnel: 0.15,
          },
          hoverinfo: 'skip' as const,
        })
      }
      if (ptsZ.length > 0) {
        traces.push({
          type: 'scatter3d' as const,
          mode: 'markers' as const,
          x: ptsX,
          y: ptsY,
          z: ptsZ,
          hovertemplate: `<b>${surface.xAxis.label}:</b> %{x}<br><b>${surface.yAxis.label}:</b> %{y}<br><b>${metricLabel}:</b> %{z:.2f}<extra></extra>`,
          marker: {
            size: 5,
            color: ptsZ,
            cauto: false,
            cmin: colorSpec.cmin,
            cmax: colorSpec.cmax,
            autocolorscale: false,
            colorscale: colorSpec.colorscale,
            reversescale: false,
            showscale: ptsZ.length < 3,
            ...(ptsZ.length < 3 ? { colorbar: sharedColorbar } : {}),
            opacity: 0.95,
          },
        })
      }
      return traces
    }

    return []
  }, [mode, cube, surface, metric, metricLabel, pointOpacity, themeColors])

  const xAxis = mode === 'cube' ? cube?.xAxis : surface?.xAxis
  const yAxis = mode === 'cube' ? cube?.yAxis : surface?.yAxis
  const zAxis = mode === 'cube' ? cube?.zAxis : undefined
  const zTitle = mode === 'cube' ? (zAxis?.label ?? 'Z') : metricLabel

  const xAxisSig = `${xAxis?.label ?? ''}|${xAxis?.range?.join(',') ?? ''}|${xAxis?.tickvals?.join(',') ?? ''}|${xAxis?.ticktext?.join(',') ?? ''}`
  const yAxisSig = `${yAxis?.label ?? ''}|${yAxis?.range?.join(',') ?? ''}|${yAxis?.tickvals?.join(',') ?? ''}|${yAxis?.ticktext?.join(',') ?? ''}`
  const zAxisSig = `${zTitle}|${zAxis?.range?.join(',') ?? ''}|${zAxis?.tickvals?.join(',') ?? ''}|${zAxis?.ticktext?.join(',') ?? ''}`

  const baseLayout = useMemo(() => {
    const buildAxis = (
      axis: CubeAxisMapping | undefined,
      fallbackLabel: string,
      uirevisionKey: string,
      lockRange: boolean
    ) => ({
      title: {
        text: axis?.label ?? fallbackLabel,
        font: { color: themeColors.text, size: 14 },
      },
      tickfont: { color: themeColors.text, size: 12 },
      uirevision: uirevisionKey,
      ...(lockRange && axis?.range ? { autorange: false, range: axis.range } : {}),
      ...(axis?.tickvals && axis.tickvals.length > 0
        ? axis.isNumeric
          ? { tickmode: 'array' as const, tickvals: axis.tickvals }
          : {
              tickmode: 'array' as const,
              tickvals: axis.tickvals,
              ticktext: axis.ticktext,
            }
        : { nticks: 10 }),
      showline: true,
      linecolor: themeColors.axisLine,
      linewidth: 2,
      showgrid: true,
      gridcolor: themeColors.grid,
      gridwidth: 1,
      ticklen: 4,
      tickwidth: 1.5,
      tickcolor: themeColors.axisLine,
      showspikes: true,
      spikecolor: themeColors.spike,
      spikethickness: 1.5,
      spikesides: false,
      zeroline: false,
      showbackground: true,
      backgroundcolor: themeColors.wallBg,
    })

    return {
      autosize: true,
      uirevision: 'sweep-3d-locked',
      paper_bgcolor: 'rgba(0,0,0,0)',
      plot_bgcolor: 'rgba(0,0,0,0)',
      font: { color: themeColors.text, family: 'system-ui, sans-serif', size: 13 },
      margin: { l: 0, r: 0, t: 10, b: 0 },
      scene: {
        uirevision: 'sweep-3d-locked',
        xaxis: buildAxis(xAxis, 'X', xAxisSig, true),
        yaxis: buildAxis(yAxis, 'Y', yAxisSig, true),
        zaxis: buildAxis(
          mode === 'cube' ? zAxis : undefined,
          zTitle,
          mode === 'cube' ? zAxisSig : `surface-metric:${metric}`,
          mode === 'cube'
        ),
        dragmode: 'turntable' as const,
        ...(mode === 'cube'
          ? { aspectmode: 'manual' as const, aspectratio: { x: 1, y: 1, z: 1 } }
          : { aspectmode: 'auto' as const }),
        bgcolor: 'rgba(0,0,0,0)',
      },
      dragmode: 'turntable' as const,
      hoverlabel: {
        bgcolor: themeColors.hoverBg,
        font: { color: themeColors.hoverFont, size: 13 },
        bordercolor: themeColors.hoverBorder,
      },
      showlegend: false,
    }
    // Axis objects are tracked cleanly via stable xAxisSig/yAxisSig/zAxisSig strings
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mode, metric, metricLabel, xAxisSig, yAxisSig, zAxisSig, themeColors])

  const syncLiveCamera = (graphDiv: unknown) => {
    const camNow = readLiveSceneCamera(graphDiv)
    if (camNow) {
      liveCameraRef.current = camNow
      onCameraChange?.(camNow)
    }
  }

  // Always snapshot live WebGL camera right before React reconciles `<Plot>`,
  // so no slider drag, axis bound change, or metric change can revert camera to base.
  if (hasInitializedRef.current && graphDivRef.current) {
    const liveNow = readLiveSceneCamera(graphDivRef.current)
    if (liveNow) {
      liveCameraRef.current = liveNow
      onCameraChange?.(liveNow)
    }
  }

  const layout = {
    ...baseLayout,
    scene: {
      ...baseLayout.scene,
      camera: cloneCamera(liveCameraRef.current),
    },
  }

  return (
    <div
      ref={containerRef}
      onPointerUpCapture={() => syncLiveCamera(graphDivRef.current)}
      onWheelCapture={() => {
        requestAnimationFrame(() => syncLiveCamera(graphDivRef.current))
      }}
      className="relative h-full min-h-[540px] w-full flex-1 overflow-hidden rounded-md border border-border/80 bg-gradient-to-b from-card/60 to-background/80 shadow-inner"
    >
      <Plot
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
        data={plotData as any}
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
        layout={layout as any}
        config={PLOT_CONFIG}
        useResizeHandler
        className="h-full w-full"
        style={plotStyle}
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
        onInitialized={(_fig: unknown, graphDiv: any) => {
          hasInitializedRef.current = true
          graphDivRef.current = graphDiv
          syncLiveCamera(graphDiv)
        }}
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
        onUpdate={(_fig: unknown, graphDiv: any) => {
          graphDivRef.current = graphDiv
          syncLiveCamera(graphDiv)
        }}
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
        onRelayouting={(ev: any) => {
          const directCam = ev?.['scene.camera'] ?? ev?.scene?.camera
          if (directCam && typeof directCam === 'object') {
            const cloned = cloneCamera(directCam as Plotly3DCamera)
            liveCameraRef.current = cloned
            onCameraChange?.(cloned)
            return
          }
          syncLiveCamera(graphDivRef.current)
        }}
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
        onRelayout={(ev: any) => {
          if (!ev || typeof ev !== 'object') return
          const directCam = ev['scene.camera'] ?? ev.scene?.camera
          if (directCam && typeof directCam === 'object') {
            const cloned = cloneCamera(directCam as Plotly3DCamera)
            liveCameraRef.current = cloned
            onCameraChange?.(cloned)
            return
          }
          syncLiveCamera(graphDivRef.current)
        }}
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
        onClick={(ev: any) => {
          const runId = ev?.points?.[0]?.customdata
          if (typeof runId === 'string' && onSelectRun) {
            onSelectRun(runId)
          }
        }}
      />
      <div className="pointer-events-none absolute bottom-2 left-2.5 flex items-center gap-2.5 rounded border border-border/60 bg-background/75 px-2 py-0.5 text-[10px] text-muted-foreground backdrop-blur-sm">
        {mode === 'cube' && (
          <>
            <span className="inline-flex items-center gap-1">
              <span className="font-bold text-sky-400">◇</span> Plateau
            </span>
            <span className="inline-flex items-center gap-1">
              <span className="font-bold text-amber-400">◇</span> Peak
            </span>
            <span>·</span>
          </>
        )}
        <span>Drag to orbit · Scroll to zoom</span>
      </div>
    </div>
  )
}
