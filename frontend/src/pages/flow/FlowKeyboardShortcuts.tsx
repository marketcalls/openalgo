// pages/flow/FlowKeyboardShortcuts.tsx
// Keyboard shortcuts reference page for Flow Editor

import { ArrowLeft } from 'lucide-react'
import { Link } from 'react-router'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'

interface ShortcutItem {
  keys: string[]
  description: string
}

interface ShortcutSection {
  title: string
  shortcuts: ShortcutItem[]
}

const shortcutSections: ShortcutSection[] = [
  {
    title: 'General',
    shortcuts: [
      { keys: ['Ctrl', 'S'], description: 'Save workflow' },
      { keys: ['Escape'], description: 'Deselect node/edge' },
      { keys: ['?'], description: 'Open keyboard shortcuts' },
    ],
  },
  {
    title: 'Canvas Navigation',
    shortcuts: [
      { keys: ['Scroll'], description: 'Zoom in/out' },
      { keys: ['Drag'], description: 'Pan canvas' },
      { keys: ['Ctrl', 'Scroll'], description: 'Zoom in/out (precise)' },
    ],
  },
  {
    title: 'Node Operations',
    shortcuts: [
      { keys: ['Click'], description: 'Select node' },
      { keys: ['Delete'], description: 'Delete selected node' },
      { keys: ['Backspace'], description: 'Delete selected node' },
      { keys: ['Drag from palette'], description: 'Add new node' },
    ],
  },
  {
    title: 'Edge Operations',
    shortcuts: [
      { keys: ['Click edge'], description: 'Select edge' },
      { keys: ['Delete'], description: 'Delete selected edge' },
      { keys: ['Backspace'], description: 'Delete selected edge' },
      { keys: ['Drag from handle'], description: 'Create connection' },
    ],
  },
  {
    title: 'Selection',
    shortcuts: [
      { keys: ['Click node'], description: 'Select single node' },
      { keys: ['Click edge'], description: 'Select single edge' },
      { keys: ['Click canvas'], description: 'Clear selection' },
    ],
  },
  {
    title: 'Workflow Controls',
    shortcuts: [
      { keys: ['Ctrl', 'S'], description: 'Save changes' },
      { keys: ['Run Now'], description: 'Execute workflow immediately' },
    ],
  },
]

// Hairlines that turn dashed in Analyzer.
const RULE = '[--tw-border-style:var(--rule-style)]'

/**
 * Only real keys are drawn as caps. Gestures ("Scroll", "Drag from palette")
 * and the "Run Now" button keep their words without a cap, so nobody looks
 * for a key called Drag.
 */
const KEYBOARD_KEYS = new Set(['Ctrl', 'S', 'Escape', '?', 'Delete', 'Backspace'])

function KeyBadge({ children }: { children: string }) {
  if (!KEYBOARD_KEYS.has(children)) {
    return <span className="text-text-2 text-xs leading-4 font-medium">{children}</span>
  }
  return (
    <kbd className="border-line bg-raised text-text-2 inline-flex h-6 min-w-6 items-center justify-center rounded-sm border px-1.5 font-mono text-xs leading-4">
      {children}
    </kbd>
  )
}

export default function FlowKeyboardShortcuts() {
  return (
    <div data-page-flush className="flex min-w-0 flex-col">
      <div
        className={cn(
          'border-line bg-surface flex min-h-12 items-center gap-2 border-b px-1 py-1 md:px-2 xl:px-3',
          RULE
        )}
      >
        <Button
          variant="ghost"
          size="icon"
          className="max-md:size-11"
          asChild
          aria-label="Back to flows list"
        >
          <Link to="/flow">
            <ArrowLeft className="size-4" />
          </Link>
        </Button>
        <div className="min-w-0">
          <h1 className="sr-only">Keyboard Shortcuts</h1>
          <p className="text-text-2 text-sm leading-5">
            Quick reference for all available keyboard shortcuts
          </p>
        </div>
      </div>

      {/* Each tile draws its right and bottom hairlines; the last column's right one is clipped. */}
      <div className="overflow-hidden">
        <div className="-mr-px grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3">
          {shortcutSections.map((section) => (
            <section
              key={section.title}
              className={cn('border-line flex flex-col border-r border-b', RULE)}
            >
              <h2
                className={cn(
                  'border-line text-foreground flex h-10 items-center border-b px-3 text-sm leading-5 font-semibold max-md:h-11 xl:px-4',
                  RULE
                )}
              >
                {section.title}
              </h2>
              <div>
                {section.shortcuts.map((shortcut, index) => (
                  <div
                    key={`${shortcut.keys.join('+')} ${shortcut.description}`}
                    className={cn(
                      'flex h-9 items-center justify-between gap-3 px-3 max-md:h-11 xl:px-4',
                      index !== section.shortcuts.length - 1 && 'border-line border-b',
                      RULE
                    )}
                  >
                    <span className="text-foreground min-w-0 text-sm leading-5">
                      {shortcut.description}
                    </span>
                    <div className="flex shrink-0 items-center gap-1">
                      {shortcut.keys.map((key, keyIndex) => (
                        <span key={key} className="flex items-center gap-1">
                          <KeyBadge>{key}</KeyBadge>
                          {keyIndex < shortcut.keys.length - 1 && (
                            <span className="text-text-3 text-xs">+</span>
                          )}
                        </span>
                      ))}
                    </div>
                  </div>
                ))}
              </div>
            </section>
          ))}
        </div>
      </div>

      <section className={cn('border-line border-b', RULE)}>
        <h3
          className={cn(
            'border-line text-foreground flex h-10 items-center border-b px-3 text-sm leading-5 font-semibold max-md:h-11 xl:px-4',
            RULE
          )}
        >
          Tips
        </h3>
        <ul className="text-text-2 marker:text-text-3 list-disc space-y-2 py-3 pr-3 pl-8 text-sm leading-5 xl:py-4 xl:pr-4 xl:pl-9">
          <li>On Mac, use Cmd instead of Ctrl for keyboard shortcuts</li>
          <li>Click the + button on edges to insert a new node between existing nodes</li>
          <li>Drag nodes to reposition them on the canvas</li>
          <li>Use the minimap in the bottom-right corner for quick navigation</li>
          <li>Right-click nodes for context menu options</li>
        </ul>
      </section>
    </div>
  )
}
