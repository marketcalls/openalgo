import { json } from '@codemirror/lang-json'
import type { Extension } from '@codemirror/state'
import { EditorView } from '@codemirror/view'
import { tags as t } from '@lezer/highlight'
import { createTheme } from '@uiw/codemirror-themes'
import CodeMirror from '@uiw/react-codemirror'
import { useMemo } from 'react'
import { useThemeStore } from '@/stores/themeStore'

interface JsonEditorProps {
  value: string
  onChange?: (value: string) => void
  readOnly?: boolean
  placeholder?: string
  className?: string
  lineWrapping?: boolean
}

// Every colour is a token, so one theme serves Live light, Live dark and Analyzer;
// isDark only marks the theme dark for CodeMirror's own base rules. The ground stays
// transparent because each host panel sets its own.
const createJsonTheme = (isDark: boolean): Extension => {
  return createTheme({
    theme: isDark ? 'dark' : 'light',
    settings: {
      background: 'transparent',
      foreground: 'var(--foreground)',
      caret: 'var(--brand)',
      selection: 'var(--brand-soft)',
      selectionMatch: 'var(--pressed)',
      gutterBackground: 'var(--raised)',
      gutterForeground: 'var(--text-3)',
    },
    styles: [
      // The values a reader looks for stand brightest; keys and syntax step back.
      { tag: t.propertyName, color: 'var(--text-2)' },
      { tag: t.string, color: 'var(--foreground)' },
      { tag: t.number, color: 'var(--text-2)' },
      { tag: t.bool, color: 'var(--text-2)' },
      { tag: t.null, color: 'var(--text-2)' },
      { tag: t.bracket, color: 'var(--text-3)' },
      { tag: t.punctuation, color: 'var(--text-3)' },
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
    padding: '12px 0',
    lineHeight: '20px',
  },
  '.cm-line': {
    padding: '0 12px',
  },
  '.cm-gutters': {
    borderRight: '1px solid var(--line)',
  },
  '.cm-lineNumbers': {
    minWidth: '40px',
  },
  '.cm-lineNumbers .cm-gutterElement': {
    padding: '0 8px 0 12px',
    lineHeight: '20px',
  },
  '.cm-placeholder': {
    color: 'var(--text-3)',
  },
  '&.cm-focused': {
    outline: 'none',
  },
  '.cm-activeLine': {
    backgroundColor: 'transparent',
  },
  '.cm-activeLineGutter': {
    backgroundColor: 'transparent',
  },
})

export function JsonEditor({
  value,
  onChange,
  readOnly = false,
  placeholder,
  className = '',
  lineWrapping = true,
}: JsonEditorProps) {
  const { mode, appMode } = useThemeStore()
  // Dark mode when: explicit dark theme OR analyzer mode (always dark purple theme)
  const isDark = mode === 'dark' || appMode === 'analyzer'

  const extensions = useMemo(() => {
    const exts = [json(), createJsonTheme(isDark), baseTheme]
    if (lineWrapping) {
      exts.push(EditorView.lineWrapping)
    }
    return exts
  }, [isDark, lineWrapping])

  return (
    <div className={`h-full w-full ${className}`}>
      <CodeMirror
        value={value}
        onChange={onChange}
        extensions={extensions}
        readOnly={readOnly}
        placeholder={placeholder}
        height="100%"
        // The library's one-dark and light themes would outrank the token theme above.
        theme="none"
        basicSetup={{
          lineNumbers: true,
          highlightActiveLineGutter: false,
          highlightActiveLine: false,
          foldGutter: false,
          dropCursor: true,
          allowMultipleSelections: false,
          indentOnInput: true,
          bracketMatching: true,
          closeBrackets: true,
          autocompletion: false,
          rectangularSelection: false,
          crosshairCursor: false,
          highlightSelectionMatches: false,
          searchKeymap: false,
          tabSize: 2,
        }}
      />
    </div>
  )
}
