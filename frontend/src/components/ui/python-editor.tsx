import { python } from '@codemirror/lang-python'
import type { Extension } from '@codemirror/state'
import { EditorView } from '@codemirror/view'
import { tags as t } from '@lezer/highlight'
import { createTheme } from '@uiw/codemirror-themes'
import CodeMirror from '@uiw/react-codemirror'
import { useMemo } from 'react'
import { useThemeStore } from '@/stores/themeStore'

interface PythonEditorProps {
  value: string
  onChange?: (value: string) => void
  readOnly?: boolean
  placeholder?: string
  className?: string
  height?: string
  /** The editor's accessible name, for an editor with no visible label tied to it. */
  label?: string
}

// Every colour is a token, so one theme serves Live light, Live dark and Analyzer;
// isDark only marks the theme dark for CodeMirror's own base rules. The ground stays
// transparent because each host panel sets its own.
const createPythonTheme = (isDark: boolean): Extension => {
  return createTheme({
    theme: isDark ? 'dark' : 'light',
    settings: {
      background: 'transparent',
      foreground: 'var(--foreground)',
      caret: 'var(--brand)',
      selection: 'var(--brand-soft)',
      selectionMatch: 'var(--pressed)',
      gutterBackground: 'var(--canvas)',
      gutterForeground: 'var(--text-3)',
      gutterActiveForeground: 'var(--foreground)',
    },
    // Hue is kept for money and order sides, so code is drawn in greys: weight marks the
    // keywords, and the rest steps down from text to text-3.
    styles: [
      { tag: t.keyword, color: 'var(--foreground)', fontWeight: '500' },
      { tag: t.bool, color: 'var(--foreground)', fontWeight: '500' },
      { tag: t.null, color: 'var(--foreground)', fontWeight: '500' },
      { tag: t.function(t.definition(t.variableName)), color: 'var(--foreground)' },
      { tag: t.function(t.variableName), color: 'var(--foreground)' },
      { tag: t.function(t.propertyName), color: 'var(--foreground)' },
      { tag: t.standard(t.variableName), color: 'var(--foreground)' },
      { tag: t.className, color: 'var(--foreground)' },
      { tag: t.definition(t.className), color: 'var(--foreground)' },
      { tag: t.number, color: 'var(--foreground)' },
      { tag: t.variableName, color: 'var(--text-2)' },
      { tag: t.propertyName, color: 'var(--text-2)' },
      { tag: t.meta, color: 'var(--text-2)' },
      { tag: t.string, color: 'var(--text-3)' },
      { tag: t.comment, color: 'var(--text-3)', fontStyle: 'italic' },
      { tag: t.operator, color: 'var(--text-3)' },
      { tag: t.bracket, color: 'var(--text-3)' },
      { tag: t.punctuation, color: 'var(--text-3)' },
    ],
  })
}

const MONO = "'Geist Mono', ui-monospace, SFMono-Regular, Menlo, monospace"

const baseTheme: Extension = EditorView.theme({
  '&': {
    fontSize: '14px',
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
    fontSize: '12px',
    borderRight: '1px var(--rule-style) var(--line)',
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
  // The selection is drawn beneath the lines, so the current line is a tint that lets it show.
  '.cm-activeLine': {
    backgroundColor: 'color-mix(in oklab, var(--foreground) 5%, transparent)',
  },
  '.cm-activeLineGutter': {
    backgroundColor: 'transparent',
  },
  '.cm-cursor': {
    borderLeftWidth: '2px',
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

export function PythonEditor({
  value,
  onChange,
  readOnly = false,
  placeholder,
  className = '',
  height = '100%',
  label,
}: PythonEditorProps) {
  const { mode, appMode } = useThemeStore()
  // Dark mode when: explicit dark theme OR analyzer mode (always dark purple theme)
  const isDark = mode === 'dark' || appMode === 'analyzer'

  const extensions = useMemo(() => {
    const named = label ? [EditorView.contentAttributes.of({ 'aria-label': label })] : []
    return [python(), createPythonTheme(isDark), baseTheme, EditorView.lineWrapping, ...named]
  }, [isDark, label])

  return (
    <div className={`h-full w-full ${className}`}>
      <CodeMirror
        value={value}
        onChange={onChange}
        extensions={extensions}
        readOnly={readOnly}
        placeholder={placeholder}
        height={height}
        // The library's one-dark and light themes would outrank the token theme above.
        theme="none"
        basicSetup={{
          lineNumbers: true,
          highlightActiveLineGutter: true,
          highlightActiveLine: true,
          foldGutter: true,
          dropCursor: true,
          allowMultipleSelections: true,
          indentOnInput: true,
          bracketMatching: true,
          closeBrackets: true,
          autocompletion: false,
          rectangularSelection: true,
          crosshairCursor: false,
          highlightSelectionMatches: true,
          searchKeymap: true,
          tabSize: 4,
        }}
      />
    </div>
  )
}
