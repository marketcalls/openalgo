import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Ban, Check, Hand } from 'lucide-react'
import { useId, useState } from 'react'
import {
  MCP_PERMISSIONS,
  type McpConnector,
  type McpConnectorPatch,
  type McpConnectorTool,
  type McpPermission,
  type McpUnavailableTool,
  mcpErrorMessage,
  mcpQueryKeys,
  patchMcpConnector,
} from '@/api/agentMcp'
import { Button } from '@/components/ui/button'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { cn } from '@/lib/utils'
import { signInNeeded } from './mcpConnectors'

export const TRUST_SENTENCE =
  'Allowing a tool trusts this server with whatever the model writes in its arguments. A tool set to Ask first stops and shows you the exact request before anything is sent; a blocked tool is never offered to the agent.'

export const NOT_AVAILABLE_SENTENCE =
  "Reads as a trading or money action. Orders go only through OpenAlgo's own order tools."

const LABEL: Record<McpPermission, string> = {
  allow: 'Allow',
  ask: 'Ask first',
  block: 'Blocked',
}

const ICON = { allow: Check, ask: Hand, block: Ban } as const

type Choice = McpPermission | 'mixed'

/**
 * Three choices as one group of radio inputs drawn as icons. A choice that may
 * not be made is disabled and says why in its tooltip. `mixed` checks none.
 */
function PermissionChoice({
  label,
  value,
  disabledReasons = {},
  busy,
  onChange,
}: {
  label: string
  value: Choice
  disabledReasons?: Partial<Record<McpPermission, string>>
  busy: boolean
  onChange: (next: McpPermission) => void
}) {
  const name = useId()
  return (
    <fieldset
      disabled={busy}
      className="inline-flex shrink-0 items-center rounded-md border border-border p-0.5"
    >
      <legend className="sr-only">{label}</legend>
      {MCP_PERMISSIONS.map((item) => {
        const Icon = ICON[item]
        const reason = disabledReasons[item]
        const checked = value === item
        return (
          <Tooltip key={item}>
            <TooltipTrigger asChild>
              <label
                className={cn(
                  'inline-flex h-7 w-8 items-center justify-center rounded-sm text-muted-foreground transition-colors has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-ring motion-reduce:transition-none',
                  checked && 'bg-muted text-foreground',
                  reason ? 'cursor-not-allowed opacity-40' : 'cursor-pointer hover:text-foreground'
                )}
              >
                <input
                  type="radio"
                  name={name}
                  value={item}
                  checked={checked}
                  disabled={Boolean(reason)}
                  aria-label={LABEL[item]}
                  className="sr-only"
                  onChange={() => onChange(item)}
                />
                <Icon className="h-3.5 w-3.5" aria-hidden />
              </label>
            </TooltipTrigger>
            <TooltipContent>{reason ? `${LABEL[item]}: ${reason}` : LABEL[item]}</TooltipContent>
          </Tooltip>
        )
      })}
    </fieldset>
  )
}

function toolLabel(tool: McpConnectorTool): string {
  return tool.title || tool.name
}

function ToolRow({
  tool,
  busy,
  onChange,
}: {
  tool: McpConnectorTool
  busy: boolean
  onChange: (permission: McpPermission | null) => void
}) {
  return (
    <li className="flex items-start gap-3 px-4 py-3">
      <div className="min-w-0 flex-1 space-y-0.5">
        <p className="text-sm break-words">
          {toolLabel(tool)}
          {tool.title ? (
            <span className="ml-2 font-mono text-xs text-muted-foreground">{tool.name}</span>
          ) : null}
        </p>
        {tool.description ? (
          <p className="line-clamp-2 text-xs break-words text-muted-foreground">
            {tool.description}
          </p>
        ) : null}
        <p className="flex flex-wrap gap-x-3 text-xs text-muted-foreground">
          {tool.destructive_hint === true ? (
            <span className="text-amber-700 dark:text-amber-400">Deletes or overwrites</span>
          ) : null}
          {tool.locked ? <span>Always asks first or stays blocked</span> : null}
          {tool.own_permission === null ? (
            <span>Uses default</span>
          ) : (
            <button
              type="button"
              className="underline underline-offset-4 hover:text-foreground disabled:opacity-60"
              disabled={busy}
              onClick={() => onChange(null)}
            >
              Use default
            </button>
          )}
        </p>
      </div>
      <PermissionChoice
        label={`Permission for ${toolLabel(tool)}`}
        value={tool.permission}
        disabledReasons={tool.locked ? { allow: tool.locked } : {}}
        busy={busy}
        onChange={(next) => {
          if (tool.own_permission !== null || next !== tool.permission) onChange(next)
        }}
      />
    </li>
  )
}

function groupValue(tools: McpConnectorTool[]): Choice {
  const first = tools[0]?.permission
  return first && tools.every((tool) => tool.permission === first) ? first : 'mixed'
}

function ToolGroup({
  label,
  tools,
  busy,
  onChange,
}: {
  label: string
  tools: McpConnectorTool[]
  busy: boolean
  onChange: (changes: Record<string, McpPermission | null>) => void
}) {
  const headingId = useId()
  if (tools.length === 0) return null
  const value = groupValue(tools)
  const someLocked = tools.some((tool) => tool.locked)
  const allLocked = tools.every((tool) => tool.locked)
  const setAll = (next: McpPermission) => {
    const target = next === 'allow' ? tools.filter((tool) => !tool.locked) : tools
    onChange(Object.fromEntries(target.map((tool) => [tool.name, next])))
  }
  return (
    <section aria-labelledby={headingId} className="rounded-lg border border-border">
      <div className="flex items-center gap-3 border-b border-border px-4 py-2.5">
        <h4 id={headingId} className="min-w-0 flex-1 text-sm font-medium">
          {label} <span className="font-normal text-muted-foreground">({tools.length})</span>
          {value === 'mixed' ? (
            <span className="ml-2 text-xs font-normal text-muted-foreground">Mixed</span>
          ) : null}
        </h4>
        <PermissionChoice
          label={`Permission for every tool in ${label}`}
          value={value}
          disabledReasons={
            allLocked
              ? {
                  allow: 'These tools act on the server, so they always ask first or stay blocked.',
                }
              : {}
          }
          busy={busy}
          onChange={setAll}
        />
      </div>
      {someLocked && !allLocked ? (
        <p className="border-b border-border px-4 py-2 text-xs text-muted-foreground">
          Allow skips the tools that always ask first.
        </p>
      ) : null}
      <ul className="divide-y divide-border">
        {tools.map((tool) => (
          <ToolRow
            key={tool.name}
            tool={tool}
            busy={busy}
            onChange={(permission) => onChange({ [tool.name]: permission })}
          />
        ))}
      </ul>
    </section>
  )
}

function NotAvailable({ tools }: { tools: McpUnavailableTool[] }) {
  if (tools.length === 0) return null
  return (
    <details className="rounded-lg border border-border px-4 py-3 text-sm">
      <summary className="cursor-pointer text-muted-foreground">
        Not available ({tools.length})
      </summary>
      <p className="mt-2 text-xs text-muted-foreground">{NOT_AVAILABLE_SENTENCE}</p>
      <ul className="mt-2 space-y-1">
        {tools.map((tool) => (
          <li key={tool.name} className="text-xs">
            {tool.title ? `${tool.title} ` : null}
            <span className="font-mono text-muted-foreground">{tool.name}</span>
          </li>
        ))}
      </ul>
    </details>
  )
}

function usePermissions(connector: McpConnector) {
  const queryClient = useQueryClient()
  const [error, setError] = useState<string | null>(null)
  const save = useMutation({
    mutationFn: (body: McpConnectorPatch) => patchMcpConnector(connector.key, body),
    onMutate: () => setError(null),
    onError: (cause) =>
      setError(mcpErrorMessage(cause, `OpenAlgo could not save ${connector.title}'s permissions.`)),
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: mcpQueryKeys.list() })
    },
  })
  return { save, error }
}

/** The permissions of one server: a default, then its tools by what they do. */
function ServerPermissions({
  connector,
  heading,
}: {
  connector: McpConnector
  heading: string | null
}) {
  const { save, error } = usePermissions(connector)
  const busy = save.isPending
  const reads = connector.tools.filter((tool) => tool.group === 'read')
  const writes = connector.tools.filter((tool) => tool.group === 'write')
  const setTools = (permissions: Record<string, McpPermission | null>) =>
    save.mutate({ permissions })
  return (
    <section className="space-y-3" aria-label={heading ?? undefined}>
      {heading ? <h3 className="text-sm font-medium">{heading}</h3> : null}
      <div className="flex items-center gap-3 rounded-lg border border-border px-4 py-3">
        <div className="min-w-0 flex-1">
          <p className="text-sm">Default for tools without their own setting</p>
          <p className="text-xs text-muted-foreground">
            Applies to tools without their own setting below, including tools this connector adds
            later.
          </p>
        </div>
        <PermissionChoice
          label={`Default permission for ${connector.title}`}
          value={connector.default_permission ?? 'allow'}
          busy={busy}
          onChange={(next) => save.mutate({ default_permission: next })}
        />
      </div>
      <ToolGroup label="Read-only tools" tools={reads} busy={busy} onChange={setTools} />
      <ToolGroup label="Write/delete tools" tools={writes} busy={busy} onChange={setTools} />
      {connector.tools.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          {connector.title} listed no tools yet. Test the connection to see them.
        </p>
      ) : null}
      {error ? (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      ) : null}
      <NotAvailable tools={connector.unavailable_tools} />
    </section>
  )
}

function SignInFirst({
  connector,
  onSignIn,
  signingIn,
}: {
  connector: McpConnector
  onSignIn: () => void
  signingIn: boolean
}) {
  const expired = signInNeeded(connector) === 'expired'
  return (
    <div className="space-y-3 rounded-lg border border-dashed border-border px-4 py-8 text-center">
      <p className="text-sm">
        {expired
          ? `OpenAlgo lost access to ${connector.title}. Reconnect to load its tools. Until then the agent cannot use it.`
          : "Sign in to load this connector's tools. Until then the agent cannot use it."}
      </p>
      <Button type="button" size="sm" disabled={signingIn} onClick={onSignIn}>
        {expired ? 'Reconnect' : 'Sign in'}
      </Button>
    </div>
  )
}

/**
 * The Permissions tab: for each server, a default and a choice per tool.
 * A tool that reads as a trading action has no control at all and is named
 * under Not available.
 */
export function McpPermissions({
  servers,
  onSignIn,
  signingIn,
}: {
  servers: McpConnector[]
  onSignIn: () => void
  signingIn: boolean
}) {
  const several = servers.length > 1
  const first = servers[0]
  if (first && !several && signInNeeded(first)) {
    return (
      <div className="space-y-3">
        <SignInFirst connector={first} onSignIn={onSignIn} signingIn={signingIn} />
        <NotAvailable tools={first.unavailable_tools} />
      </div>
    )
  }
  return (
    <div className="space-y-6">
      <p className="text-xs text-muted-foreground">{TRUST_SENTENCE}</p>
      {servers.map((connector) => (
        <ServerPermissions
          key={connector.key}
          connector={connector}
          heading={several ? connector.title : null}
        />
      ))}
    </div>
  )
}
