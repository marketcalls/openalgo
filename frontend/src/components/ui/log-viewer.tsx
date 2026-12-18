import { StreamLanguage } from '@codemirror/language'
import type { Extension } from '@codemirror/state'
import { EditorView } from '@codemirror/view'
import { tags as t } from '@lezer/highlight'
import { createTheme } from '@uiw/codemirror-themes'
import CodeMirror, { type ReactCodeMirrorRef } from '@uiw/react-codemirror'
import { useCallback, useEffect, useMemo, useRef } from 'react'
import { useThemeStore } from '@/stores/themeStore'

interface LogViewerProps {
  value: string
  className?: string
  height?: string
  followTail?: boolean // Auto-scroll to bottom on new content
  reverseOrder?: boolean // Show latest logs at top (reverse chronological)
}

// Simple log highlighting mode
const logMode = StreamLanguage.define({
  token(stream) {
    if (stream.match(/ERROR|error|Error|CRITICAL|critical|FATAL|fatal/)) {
      return 'invalid'
    }
    if (stream.match(/WARNING|warning|Warning|WARN|warn/)) {
      return 'keyword'
    }
    if (stream.match(/SUCCESS|success|Success/)) {
      return 'string'
    }
    if (stream.match(/INFO|info|Info/)) {
      return 'comment'
    }
    if (stream.match(/DEBUG|debug|Debug/)) {
      return 'meta'
    }
    // Match timestamps like 2024-01-15 10:30:45
    if (stream.match(/\d{4}-\d{2}-\d{2}[\sT]\d{2}:\d{2}:\d{2}/)) {
      return 'number'
    }
    // Match time only HH:MM:SS
    if (stream.match(/\d{2}:\d{2}:\d{2}/)) {
      return 'number'
    }
    stream.next()
    return null
  },
})

// Every colour is a token, so one theme serves Live light, Live dark and Analyzer;
// isDark only marks the theme dark for CodeMirror's own base rules.
const createLogTheme = (isDark: boolean): Extension => {
  return createTheme({
    theme: isDark ? 'dark' : 'light',
    settings: {
      background: 'var(--surface)',
      foreground: 'var(--foreground)',
      caret: 'var(--brand)',
      selection: 'var(--brand-soft)',
      selectionMatch: 'var(--pressed)',
      gutterBackground: 'var(--canvas)',
      gutterForeground: 'var(--text-3)',
      gutterActiveForeground: 'var(--foreground)',
    },
    styles: [
      // logMode borrows these tags: ERROR is invalid, WARNING keyword, SUCCESS string,
      // INFO comment, DEBUG meta and a timestamp number.
      { tag: t.invalid, color: 'var(--loss)', fontWeight: '500' },
      { tag: t.keyword, color: 'var(--warning)' },
      { tag: t.string, color: 'var(--profit)' },
      { tag: t.comment, color: 'var(--info)' },
      { tag: t.meta, color: 'var(--text-3)' },
      { tag: t.number, color: 'var(--text-2)' },
    ],
  })
}

const MONO = "'Geist Mono', ui-monospace, SFMono-Regular, Menlo, monospace"

const baseTheme: Extension = EditorView.theme({
  '&': {
    fontSize: '12px',
    height: '100%',
  },
  '&.cm-editor': {
    height: '100%',
  },
  // CodeMirror sets its own monospace on the scroller, so the family goes there.
  '.cm-scroller': {
    overflow: 'auto',
    height: '100%',
    fontFamily: MONO,
  },
  '.cm-content': {
    padding: '4px 0',
    lineHeight: '20px',
  },
  '.cm-line': {
    padding: '0 12px',
  },
  '.cm-gutters': {
    borderRight: '1px var(--rule-style) var(--line)',
  },
  '.cm-lineNumbers': {
    minWidth: '40px',
  },
  '.cm-lineNumbers .cm-gutterElement': {
    padding: '0 8px 0 12px',
    lineHeight: '20px',
  },
  '&.cm-focused': {
    outline: 'none',
  },
  // The selection is drawn beneath the lines, so the current line is a tint that lets it show.
  '.cm-activeLine': {
    backgroundColor: 'color-mix(in oklab, var(--foreground) 5%, transparent)',
  },
  '.cm-activeLineGutter': {
    backgroundColor: 'transparent',
  },
  '.cm-panels': {
    backgroundColor: 'var(--canvas)',
    color: 'var(--foreground)',
  },
  '.cm-panels.cm-panels-top': {
    borderBottom: '1px var(--rule-style) var(--line)',
  },
  '.cm-panels.cm-panels-bottom': {
    borderTop: '1px var(--rule-style) var(--line)',
  },
})

export function LogViewer({
  value,
  className = '',
  height = '500px',
  followTail = false,
  reverseOrder = false,
}: LogViewerProps) {
  const { mode, appMode } = useThemeStore()
  // Dark mode when: explicit dark theme OR analyzer mode (always dark purple theme)
  const isDark = mode === 'dark' || appMode === 'analyzer'

  const editorRef = useRef<ReactCodeMirrorRef>(null)
  const scrollPositionRef = useRef<number>(0)
  const isUserScrolledRef = useRef<boolean>(false)
  const prevValueRef = useRef<string>(value)

  // Reverse log content if reverseOrder is true (latest logs at top)
  const displayValue = useMemo(() => {
    if (!reverseOrder || !value) return value
    const lines = value.split('\n')
    return lines.reverse().join('\n')
  }, [value, reverseOrder])

  const extensions = useMemo(() => {
    return [
      logMode,
      createLogTheme(isDark),
      baseTheme,
      EditorView.lineWrapping,
      EditorView.editable.of(false),
    ]
  }, [isDark])

  // Track user scroll position
  const handleScroll = useCallback(() => {
    const view = editorRef.current?.view
    if (view) {
      const scrollDOM = view.scrollDOM
      scrollPositionRef.current = scrollDOM.scrollTop

      // Check if user is near bottom (within 50px)
      const isAtBottom = scrollDOM.scrollHeight - scrollDOM.scrollTop - scrollDOM.clientHeight < 50
      isUserScrolledRef.current = !isAtBottom
    }
  }, [])

  // Restore scroll position or scroll to bottom after content update
  useEffect(() => {
    const view = editorRef.current?.view
    if (!view) return

    const scrollDOM = view.scrollDOM

    // Add scroll listener
    scrollDOM.addEventListener('scroll', handleScroll)

    return () => {
      scrollDOM.removeEventListener('scroll', handleScroll)
    }
  }, [handleScroll])

  // Handle content changes - restore scroll or follow tail
  useEffect(() => {
    if (displayValue === prevValueRef.current) return
    prevValueRef.current = displayValue

    // Use requestAnimationFrame to ensure DOM is updated
    requestAnimationFrame(() => {
      const view = editorRef.current?.view
      if (!view) return

      const scrollDOM = view.scrollDOM

      if (reverseOrder) {
        // In reverse mode, keep at top (latest logs are already at top)
        if (!isUserScrolledRef.current) {
          scrollDOM.scrollTop = 0
        }
      } else if (followTail && !isUserScrolledRef.current) {
        // Auto-scroll to bottom for live logs if user hasn't scrolled up
        scrollDOM.scrollTop = scrollDOM.scrollHeight
      } else if (isUserScrolledRef.current) {
        // Preserve scroll position if user has scrolled
        scrollDOM.scrollTop = scrollPositionRef.current
      }
    })
  }, [displayValue, followTail, reverseOrder])

  return (
    <div className={`overflow-hidden rounded-md border border-line ${className}`}>
      <CodeMirror
        ref={editorRef}
        value={displayValue}
        extensions={extensions}
        readOnly={true}
        height={height}
        // The library's one-dark and light themes would outrank the token theme above.
        theme="none"
        basicSetup={{
          lineNumbers: true,
          highlightActiveLineGutter: true,
          highlightActiveLine: true,
          foldGutter: false,
          dropCursor: false,
          allowMultipleSelections: false,
          indentOnInput: false,
          bracketMatching: false,
          closeBrackets: false,
          autocompletion: false,
          rectangularSelection: false,
          crosshairCursor: false,
          highlightSelectionMatches: true,
          searchKeymap: true,
          tabSize: 2,
        }}
      />
    </div>
  )
}
