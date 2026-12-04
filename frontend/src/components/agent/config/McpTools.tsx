import { useId } from 'react'
import type { McpConnectorTool } from '@/api/agentMcp'
import { Checkbox } from '@/components/ui/checkbox'

export const TRUST_SENTENCE =
  'Ticking a tool trusts this server with whatever the model writes in its arguments. An unticked tool stops and shows you the exact request before anything is sent.'

function ToolDescription({ text }: { text: string }) {
  return text ? (
    <p className="line-clamp-2 text-xs break-words text-muted-foreground">{text}</p>
  ) : null
}

function Suggestions({ tool, suggestedRead }: { tool: McpConnectorTool; suggestedRead: string[] }) {
  const notes: string[] = []
  if (suggestedRead.includes(tool.name))
    notes.push("The vendor's connector.json marks it read only.")
  if (tool.read_only_hint === true) notes.push('The server says it only reads.')
  if (notes.length === 0) return null
  return <p className="text-xs text-muted-foreground">Suggestion: {notes.join(' ')}</p>
}

/**
 * Per-tool trust for a custom connector. Every tool starts unticked; a
 * suggestion from the server or a pasted manifest is shown and never applied.
 */
export function McpToolTrust({
  title,
  tools,
  trusted,
  suggestedRead = [],
  disabled = false,
  onChange,
}: {
  title: string
  tools: McpConnectorTool[]
  trusted: string[]
  suggestedRead?: string[]
  disabled?: boolean
  onChange: (trusted: string[]) => void
}) {
  const baseId = useId()
  const ticked = new Set(trusted)
  const toggle = (name: string, on: boolean) => {
    const next = new Set(ticked)
    if (on) next.add(name)
    else next.delete(name)
    onChange(tools.map((tool) => tool.name).filter((tool) => next.has(tool)))
  }

  return (
    <fieldset className="space-y-2">
      <legend className="text-sm font-medium">Tools that may run without asking you</legend>
      <p className="text-xs text-muted-foreground">{TRUST_SENTENCE}</p>
      {tools.length === 0 ? (
        <p className="text-xs text-muted-foreground">{title} listed no tools in its last test.</p>
      ) : (
        <ul className="space-y-2">
          {tools.map((tool) => {
            const id = `${baseId}-${tool.name}`
            return (
              <li key={tool.name} className="flex items-start gap-2">
                <Checkbox
                  id={id}
                  className="mt-0.5"
                  checked={ticked.has(tool.name)}
                  disabled={disabled}
                  onCheckedChange={(checked) => toggle(tool.name, checked === true)}
                />
                <div className="min-w-0 space-y-0.5">
                  <label htmlFor={id} className="font-mono text-xs break-all">
                    {tool.name}
                  </label>
                  <ToolDescription text={tool.description} />
                  <Suggestions tool={tool} suggestedRead={suggestedRead} />
                </div>
              </li>
            )
          })}
        </ul>
      )}
    </fieldset>
  )
}

function accessText(tool: McpConnectorTool): string {
  return tool.access === 'read' ? 'reads only, runs without asking' : 'asks you first'
}

/** The pinned or manifest tools of a built-in or module connector, with the access the review gave each. */
export function McpReviewedTools({ tools }: { tools: McpConnectorTool[] }) {
  if (tools.length === 0) return null
  const allRead = tools.every((tool) => tool.access === 'read')
  const summary = allRead
    ? `${tools.length} tools, all read only`
    : `${tools.length} tools, ${tools.filter((tool) => tool.access !== 'read').length} of them ask you first`
  return (
    <details className="text-sm">
      <summary className="cursor-pointer text-xs text-muted-foreground">{summary}</summary>
      <ul className="mt-2 space-y-1">
        {tools.map((tool) => (
          <li key={tool.name} className="text-xs">
            <span className="font-mono break-all">{tool.name}</span>
            {allRead ? null : <span className="text-muted-foreground">: {accessText(tool)}</span>}
          </li>
        ))}
      </ul>
    </details>
  )
}
