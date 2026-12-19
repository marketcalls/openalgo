import {
  AlertTriangle,
  ArrowLeft,
  Download,
  FileCode,
  Maximize2,
  Minimize2,
  Play,
  Save,
  ScrollText,
  Square,
  Undo2,
} from 'lucide-react'
import { useCallback, useEffect, useEffectEvent, useRef, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router'
import { pythonStrategyApi } from '@/api/python-strategy'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { PythonEditor } from '@/components/ui/python-editor'
import { Skeleton } from '@/components/ui/skeleton'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { useMediaQuery } from '@/hooks/useMediaQuery'
import { TABLET_UP_QUERY } from '@/lib/breakpoints'
import { cn } from '@/lib/utils'
import { type NavStyle, useThemeStore } from '@/stores/themeStore'
import type { PythonStrategy, PythonStrategyContent } from '@/types/python-strategy'
import { showToast } from '@/utils/toast'
import { PyBand } from './parts/PyBand'
import { StrategyStatusPill } from './parts/StrategyStatusPill'
import { BAND_BUTTON, INSET, MICRO, RULE } from './parts/styles'

/**
 * From 768 the page fills to the status strip. The frame above it is 76 high
 * with the side rail and 117 with the top bar, which adds the page heading row.
 */
function fillHeight(nav: NavStyle) {
  return nav === 'top' ? 'md:h-[calc(100dvh-117px)]' : 'md:h-[calc(100dvh-76px)]'
}

export default function EditPythonStrategy() {
  const { strategyId } = useParams<{ strategyId: string }>()
  const navigate = useNavigate()
  const [strategy, setStrategy] = useState<PythonStrategy | null>(null)
  const [content, setContent] = useState<PythonStrategyContent | null>(null)
  const [code, setCode] = useState('')
  const [originalCode, setOriginalCode] = useState('')
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [actionLoading, setActionLoading] = useState(false)
  const [isFullscreen, setIsFullscreen] = useState(false)
  // From 768 the actions follow the desktop order; a phone puts Save beside the run control.
  const tabletUp = useMediaQuery(TABLET_UP_QUERY)
  const nav = useThemeStore((s) => s.nav)

  const hasChanges = code !== originalCode
  const isRunning = strategy?.status === 'running'
  const isScheduled = strategy?.status === 'scheduled'

  // Ref to always have access to the latest code value in event handlers
  const codeRef = useRef(code)
  useEffect(() => {
    codeRef.current = code
  }, [code])

  const loadFailed = useEffectEvent(() => {
    showToast.error('Failed to load strategy', 'pythonStrategy')
    navigate('/python')
  })

  // Load the strategy this page is for, again if the address moves to another
  // one. A reply for a strategy no longer shown is dropped: it would otherwise
  // put one strategy's code in the editor whose Save writes to another.
  useEffect(() => {
    if (!strategyId) return
    let cancelled = false
    setLoading(true)
    Promise.all([
      pythonStrategyApi.getStrategy(strategyId),
      pythonStrategyApi.getStrategyContent(strategyId),
    ])
      .then(([strategyData, contentData]) => {
        if (cancelled) return
        setStrategy(strategyData)
        setContent(contentData)
        setCode(contentData.content || '')
        setOriginalCode(contentData.content || '')
      })
      .catch(() => {
        if (!cancelled) loadFailed()
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [strategyId])

  const handleSave = useCallback(async () => {
    // Use ref to get the latest code value (important for keyboard shortcuts)
    const currentCode = codeRef.current
    const currentHasChanges = currentCode !== originalCode

    if (!strategyId || !currentHasChanges || isRunning) return

    try {
      setSaving(true)
      const response = await pythonStrategyApi.saveStrategy(strategyId, currentCode)

      if (response.status === 'success') {
        setOriginalCode(currentCode)
        showToast.success('Strategy saved', 'pythonStrategy')
      } else {
        showToast.error(response.message || 'Failed to save strategy', 'pythonStrategy')
      }
    } catch (_error) {
      showToast.error('Failed to save strategy', 'pythonStrategy')
    } finally {
      setSaving(false)
    }
  }, [strategyId, originalCode, isRunning])

  // Keyboard shortcuts. Read the latest save and fullscreen state when a key
  // is pressed, so the listener is attached once rather than on every change.
  const handleKeyDown = useEffectEvent((e: KeyboardEvent) => {
    if ((e.ctrlKey || e.metaKey) && e.key === 's') {
      e.preventDefault()
      // handleSave uses codeRef internally to get the latest code
      handleSave()
    }
    if (e.key === 'F11') {
      e.preventDefault()
      setIsFullscreen((prev) => !prev)
    }
    if (e.key === 'Escape' && isFullscreen) {
      setIsFullscreen(false)
    }
  })
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => handleKeyDown(e)
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [])

  const handleReset = () => {
    setCode(originalCode)
    showToast.info('Changes discarded', 'pythonStrategy')
  }

  const handleStartStrategy = async () => {
    if (!strategyId || !strategy || actionLoading) return
    // The process runs the saved file, so unsaved edits would not be what runs.
    if (hasChanges) {
      showToast.error('Save or discard changes before starting', 'pythonStrategy')
      return
    }
    try {
      setActionLoading(true)
      const response = await pythonStrategyApi.startStrategy(strategyId)
      if (response.status === 'success') {
        showToast.success(response.message || 'Strategy started', 'pythonStrategy')
      } else {
        showToast.error(response.message || 'Failed to start strategy', 'pythonStrategy')
      }
    } catch (error: unknown) {
      const axiosError = error as { response?: { data?: { message?: string } }; message?: string }
      showToast.error(
        axiosError.response?.data?.message || axiosError.message || 'Failed to start strategy',
        'pythonStrategy'
      )
    } finally {
      setActionLoading(false)
      // Refreshed whatever the answer: a refusal usually means the schedule
      // changed the status since this page loaded, and the button should say so.
      void refreshStrategyStatus()
    }
  }

  const handleStopStrategy = async () => {
    if (!strategyId || !strategy || actionLoading) return
    try {
      setActionLoading(true)
      const response = await pythonStrategyApi.stopStrategy(strategyId)
      if (response.status === 'success') {
        showToast.success(response.message || 'Strategy stopped', 'pythonStrategy')
      } else {
        showToast.error(response.message || 'Failed to stop strategy', 'pythonStrategy')
      }
    } catch (error: unknown) {
      const axiosError = error as { response?: { data?: { message?: string } } }
      showToast.error(
        axiosError.response?.data?.message || 'Failed to stop strategy',
        'pythonStrategy'
      )
    } finally {
      setActionLoading(false)
      void refreshStrategyStatus()
    }
  }

  async function refreshStrategyStatus() {
    if (!strategyId) return
    try {
      setStrategy(await pythonStrategyApi.getStrategy(strategyId))
    } catch {
      // Keep the current view; the dashboard also treats refresh as best effort.
    }
  }

  const handleExport = async (version: 'saved' | 'current') => {
    if (!strategyId || !strategy) return

    try {
      const blob = await pythonStrategyApi.exportStrategy(strategyId, version)
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = strategy.file_name || `${strategy.name}.py`
      document.body.appendChild(a)
      a.click()
      document.body.removeChild(a)
      URL.revokeObjectURL(url)
      showToast.success('Strategy exported', 'pythonStrategy')
    } catch (_error) {
      showToast.error('Failed to export strategy', 'pythonStrategy')
    }
  }

  if (loading) {
    return (
      <div data-page-flush className={cn('flex min-w-0 flex-col', fillHeight(nav))}>
        <PyBand title="Edit Strategy" back context={<Skeleton className="h-4 w-56" />} />
        <div aria-hidden="true" className="flex min-h-0 flex-1 flex-col gap-3 p-3 xl:p-4">
          <Skeleton className="h-4 w-80 max-w-full" />
          <Skeleton className="h-[440px] md:h-auto md:flex-1" />
        </div>
      </div>
    )
  }

  if (!strategy || !content) {
    return null
  }

  // Start, Stop or Cancel, the same control as on the strategy list. Shown in
  // the header and in fullscreen, so it is built once. The actions are placed
  // in the order they are drawn at each width, so Tab and a screen reader
  // follow the screen: on a phone Save sits beside the run control.
  const runControl = (
    <Button
      variant={isRunning ? 'danger-outline' : isScheduled ? 'outline' : 'secondary'}
      className={cn(BAND_BUTTON, 'max-md:grow max-md:basis-[calc(50%-0.25rem)]')}
      onClick={isRunning || isScheduled ? handleStopStrategy : handleStartStrategy}
      disabled={actionLoading}
      title={
        isRunning
          ? 'Stop running strategy'
          : isScheduled
            ? 'Cancel scheduled auto-start'
            : 'Start strategy'
      }
    >
      {isRunning || isScheduled ? <Square className="h-4 w-4" /> : <Play className="h-4 w-4" />}
      {isRunning ? 'Stop' : isScheduled ? 'Cancel' : 'Start'}
    </Button>
  )

  // Leaving for the logs would throw away unsaved edits without a word.
  const logsLink = (
    <Button variant="outline" asChild className={cn(BAND_BUTTON, 'max-md:grow')}>
      <Link
        to={`/python/${strategy.id}/logs`}
        onClick={(e) => {
          if (!hasChanges) return
          e.preventDefault()
          showToast.error('Save or discard changes before opening the logs', 'pythonStrategy')
        }}
      >
        <ScrollText className="h-4 w-4" />
        View Logs
      </Link>
    </Button>
  )

  const saveButton = (
    <Button
      onClick={handleSave}
      disabled={!hasChanges || saving || isRunning}
      className={cn(BAND_BUTTON, 'max-md:grow max-md:basis-[calc(50%-0.25rem)]')}
    >
      <Save className="h-4 w-4" />
      {saving ? 'Saving...' : 'Save'}
    </Button>
  )

  const editorContent = (
    <div
      className={cn(
        'bg-surface flex flex-col',
        // Fullscreen keeps its footer clear of the phone's bottom bar.
        isFullscreen
          ? 'fixed inset-0 z-50 max-md:pb-[calc(3.5rem+env(safe-area-inset-bottom))]'
          : 'min-h-0 md:flex-1'
      )}
    >
      {isFullscreen && (
        <div
          className={cn(
            'flex min-h-14 flex-wrap items-center justify-between gap-2 border-b border-line py-2',
            INSET,
            RULE
          )}
        >
          <h2 className="text-foreground min-w-0 text-lg leading-7 font-semibold [overflow-wrap:anywhere]">
            {strategy.name}
          </h2>
          <div className="flex flex-wrap items-center gap-2">
            {runControl}
            {tabletUp ? null : saveButton}
            {logsLink}
            <Tooltip>
              <TooltipTrigger asChild>
                <Button
                  variant="ghost"
                  size="icon"
                  className="size-11 md:size-9 xl:size-8"
                  aria-label="Exit fullscreen"
                  onClick={() => setIsFullscreen(false)}
                >
                  <Minimize2 className="h-4 w-4" />
                </Button>
              </TooltipTrigger>
              <TooltipContent>Exit fullscreen</TooltipContent>
            </Tooltip>
            {tabletUp ? saveButton : null}
          </div>
        </div>
      )}

      {/* The editor fills what the band and the footer leave. It is placed
          absolutely, and the library's own wrapper is stretched, so the 100%
          height has a definite box to fill inside a flex column. */}
      <div
        className={cn(
          'relative min-h-0',
          isFullscreen ? 'flex-1' : 'h-[440px] md:h-auto md:flex-1'
        )}
      >
        <PythonEditor
          className="absolute inset-0 [&>div]:h-full"
          value={code}
          onChange={isRunning ? undefined : setCode}
          readOnly={isRunning}
          height="100%"
          placeholder="# Your Python strategy code here..."
        />
      </div>

      {/* Line count footer */}
      <div
        className={cn(
          'flex min-h-7 items-center justify-between gap-3 border-t border-line py-1',
          INSET,
          RULE
        )}
      >
        <span className="text-text-2 font-mono text-xs leading-4">
          Lines: {code.split('\n').length} • Size: {(new Blob([code]).size / 1024).toFixed(2)} KB
        </span>
        {hasChanges ? (
          <Badge variant="status-warning">Unsaved Changes</Badge>
        ) : (
          <Badge variant="status-off">Saved</Badge>
        )}
      </div>
    </div>
  )

  const fullscreenButton = (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button
          variant="ghost"
          size="icon"
          className="size-11 md:size-9 xl:size-8"
          aria-label="Fullscreen"
          onClick={() => setIsFullscreen(true)}
        >
          <Maximize2 className="h-4 w-4" />
        </Button>
      </TooltipTrigger>
      <TooltipContent>Fullscreen</TooltipContent>
    </Tooltip>
  )

  return (
    <div data-page-flush className={cn('flex min-w-0 flex-col md:min-h-[32rem]', fillHeight(nav))}>
      <h1 className="sr-only">{isRunning ? 'View' : 'Edit'} Strategy</h1>
      {/* Band: the way back, the script, and its actions */}
      <div
        className={cn(
          'bg-surface flex flex-wrap items-center gap-x-3 gap-y-2 border-b border-line py-3 md:min-h-14 md:py-2 lg:flex-nowrap',
          INSET,
          RULE
        )}
      >
        <Button
          variant="ghost"
          asChild
          className="-ml-2 h-11 shrink-0 px-2 max-md:w-full max-md:justify-start md:h-9 xl:h-8"
        >
          <Link to="/python">
            <ArrowLeft className="h-4 w-4" />
            <span className="lg:max-xl:sr-only">Back to Python Strategies</span>
          </Link>
        </Button>
        <span aria-hidden="true" className="bg-line hidden h-5 w-px shrink-0 md:block" />
        <div className="flex min-w-0 flex-1 items-start gap-2 max-md:basis-full">
          <FileCode aria-hidden="true" className="text-text-2 mt-0.5 h-4 w-4 shrink-0" />
          {/* Name, then the file name under it, at every width: neither is cut
              off, and the file name cannot squeeze the name into broken words.
              The name keeps whole words; the file name, one long word, wraps
              where it must (the File row below prints it in full). */}
          <div className="min-w-0 flex-1">
            <p className="flex items-start justify-between gap-2 md:justify-start">
              <span className="text-foreground min-w-0 text-base leading-6 font-medium wrap-break-word md:text-sm md:leading-5">
                {strategy.name}
              </span>
              {isRunning && <StrategyStatusPill status="running" className="shrink-0" />}
            </p>
            <p className="text-text-2 font-mono text-xs leading-5 wrap-anywhere md:leading-4">
              {content.file_name}
            </p>
          </div>
        </div>
        <div className="flex w-full flex-wrap items-center gap-2 md:w-auto md:shrink-0 md:max-lg:basis-full md:max-lg:justify-end">
          {runControl}
          {tabletUp ? null : saveButton}
          {logsLink}
          {tabletUp ? fullscreenButton : null}
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button variant="outline" className={cn(BAND_BUTTON, 'max-md:grow')}>
                <Download className="h-4 w-4" />
                Export
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              <DropdownMenuItem className="max-md:min-h-11" onClick={() => handleExport('saved')}>
                Saved Version
              </DropdownMenuItem>
              <DropdownMenuItem className="max-md:min-h-11" onClick={() => handleExport('current')}>
                Current Content
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
          <Button
            variant="outline"
            className={cn(BAND_BUTTON, 'max-md:grow')}
            onClick={handleReset}
            disabled={!hasChanges}
          >
            <Undo2 className="h-4 w-4" />
            Reset
          </Button>
          {tabletUp ? null : fullscreenButton}
          {tabletUp ? saveButton : null}
        </div>
      </div>

      {/* Running Warning */}
      {isRunning && (
        <div className={cn('border-b border-line p-3 xl:px-4', RULE)}>
          <Alert variant="warning">
            <AlertTriangle className="h-4 w-4" />
            <AlertDescription>
              This strategy is currently running. The editor is in read-only mode. Stop the strategy
              to make changes.
            </AlertDescription>
          </Alert>
        </div>
      )}

      {/* File Info */}
      <div
        className={cn(
          'text-text-2 flex min-h-8 flex-wrap items-center gap-x-1.5 border-b border-line py-1.5 text-xs leading-4',
          INSET,
          RULE
        )}
      >
        <span className="min-w-0">
          File: <span className="text-foreground font-mono wrap-anywhere">{content.file_name}</span>
        </span>
        {content.line_count && (
          <>
            <span aria-hidden="true">•</span>
            <span>{content.line_count} lines</span>
          </>
        )}
        {content.size_kb != null && (
          <>
            <span aria-hidden="true">•</span>
            <span className="font-mono">{content.size_kb.toFixed(2)} KB</span>
          </>
        )}
        {content.last_modified && (
          <>
            <span aria-hidden="true">•</span>
            <span>
              Last modified:{' '}
              <span className="font-mono">{new Date(content.last_modified).toLocaleString()}</span>
            </span>
          </>
        )}
      </div>

      {/* Editor */}
      <section className="flex min-h-0 flex-col md:flex-1">
        <div
          className={cn(
            'flex h-11 shrink-0 items-center justify-between gap-3 border-b border-line md:h-9',
            INSET,
            RULE
          )}
        >
          <h2 className="text-foreground text-sm leading-5 font-semibold">Code Editor</h2>
          <span className="text-text-3 text-xs leading-4 max-md:hidden">
            Ctrl+S to save • F11 for fullscreen • Tab to indent
          </span>
        </div>
        {editorContent}
      </section>

      {/* Keyboard Shortcuts */}
      <div
        className={cn(
          'flex shrink-0 flex-col gap-3 border-t border-line py-3 md:min-h-9 md:flex-row md:items-center md:gap-6 md:py-1.5',
          INSET,
          RULE
        )}
      >
        <h2 className={MICRO}>Keyboard Shortcuts</h2>
        <div className="grid grid-cols-2 gap-x-4 gap-y-3 text-sm leading-5 md:flex md:gap-6">
          <div className="flex items-center gap-2">
            <Kbd>Ctrl+S</Kbd> Save
          </div>
          <div className="flex items-center gap-2">
            <Kbd>Tab</Kbd> Indent
          </div>
          <div className="flex items-center gap-2">
            <Kbd>Shift+Tab</Kbd> Unindent
          </div>
          <div className="flex items-center gap-2">
            <Kbd>F11</Kbd> Fullscreen
          </div>
        </div>
      </div>
    </div>
  )
}

/** A key as the keyboard prints it: mono on the raised ground. */
function Kbd({ children }: { children: string }) {
  return (
    <kbd className="bg-raised border-line text-text-2 rounded-sm border px-1.5 font-mono text-xs leading-5">
      {children}
    </kbd>
  )
}
