import { useMutation, useQueryClient } from '@tanstack/react-query'
import { type ReactNode, useState } from 'react'
import { useNavigate } from 'react-router'
import {
  type McpConnector,
  type McpConnectorCheck,
  type McpModule,
  mcpErrorMessage,
  mcpQueryKeys,
  patchMcpConnector,
  testMcpConnector,
} from '@/api/agentMcp'
import { Button } from '@/components/ui/button'
import { Switch } from '@/components/ui/switch'
import { prefillComposerWhenOpen } from '@/lib/agent/composer'
import { cn } from '@/lib/utils'
import { CopyButton } from './CopyButton'
import { McpSignInSection, type useMcpSignIn } from './McpSignIn'
import {
  authorizationText,
  type ConnectorEntry,
  connectionSentence,
  notReadyReason,
  signInNeeded,
} from './mcpConnectors'
import { PASSED_DOT } from './SettingsList'

type SignIn = ReturnType<typeof useMcpSignIn>

const CATEGORY: Record<string, string> = {
  'market-data': 'Market data',
  fundamentals: 'Fundamentals',
  news: 'News',
  research: 'Research',
  analytics: 'Analytics',
  alerts: 'Alerts',
  other: 'Other',
}

/** Test one server and switch it, with the outcome kept for this page. */
export function useServerActions(connector: McpConnector) {
  const queryClient = useQueryClient()
  const [error, setError] = useState<string | null>(null)
  const [check, setCheck] = useState<McpConnectorCheck | null>(null)
  const refresh = () => queryClient.invalidateQueries({ queryKey: mcpQueryKeys.list() })
  const test = useMutation({
    mutationFn: () => testMcpConnector(connector.key),
    onMutate: () => {
      setError(null)
      setCheck(null)
    },
    onSuccess: (results) => {
      setCheck(results.find((result) => result.key === connector.key) ?? null)
      void refresh()
    },
    onError: (cause) =>
      setError(mcpErrorMessage(cause, `OpenAlgo could not test ${connector.title}. Try again.`)),
  })
  const toggle = useMutation({
    mutationFn: (enabled: boolean) => patchMcpConnector(connector.key, { enabled }),
    onMutate: () => setError(null),
    onError: (cause) =>
      setError(mcpErrorMessage(cause, `OpenAlgo could not switch ${connector.title}. Try again.`)),
    onSettled: () => {
      void refresh()
    },
  })
  return { test, toggle, error, check }
}

export type ServerActions = ReturnType<typeof useServerActions>

export function ServerSwitch({
  connector,
  actions,
}: {
  connector: McpConnector
  actions: ServerActions
}) {
  const pending = actions.toggle.isPending ? actions.toggle.variables : undefined
  const blocked =
    !connector.enabled &&
    ((connector.source === 'custom' && !connector.test_current) || signInNeeded(connector) !== null)
  return (
    <Switch
      checked={pending ?? connector.enabled}
      disabled={actions.toggle.isPending || blocked}
      onCheckedChange={(next) => actions.toggle.mutate(next)}
      aria-label={`Use ${connector.title}`}
    />
  )
}

export function ServerOutcome({ actions }: { actions: ServerActions }) {
  return (
    <>
      {actions.test.isPending ? (
        <p className="text-xs text-muted-foreground">
          A slow server can take up to half a minute to answer.
        </p>
      ) : null}
      {actions.check ? (
        <p
          className={cn(
            'rounded-md border px-3 py-2 text-xs',
            // A pass is a state, not money: a quiet box with the done dot.
            actions.check.ok
              ? cn('border-line bg-raised text-foreground', PASSED_DOT)
              : 'border-loss bg-loss-soft text-loss'
          )}
        >
          {actions.check.message || (actions.check.ok ? 'The test passed.' : 'The test failed.')}
        </p>
      ) : null}
      {actions.error ? (
        <p role="alert" className="text-sm text-loss">
          {actions.error}
        </p>
      ) : null}
    </>
  )
}

function testedWhen(connector: McpConnector): string | null {
  if (!connector.last_tested_at) return null
  const when = new Date(connector.last_tested_at)
  if (Number.isNaN(when.getTime())) return null
  const outcome = connector.last_test_ok ? 'passed' : 'failed'
  return `Last test ${outcome} ${when.toLocaleString()}.`
}

/** One server's connection: its state, its last test, a Test button and its switch. */
function ServerCard({
  connector,
  titled,
  children,
}: {
  connector: McpConnector
  titled: boolean
  children?: ReactNode
}) {
  const actions = useServerActions(connector)
  const tested = testedWhen(connector)
  return (
    <div className="space-y-3 rounded-md border border-line px-4 py-3">
      <div className="flex items-start gap-3">
        <div className="min-w-0 flex-1 space-y-1">
          {titled ? <p className="text-sm font-medium">{connector.title}</p> : null}
          <p className="text-sm">{connectionSentence(connector)}</p>
          {tested ? <p className="text-xs text-muted-foreground">{tested}</p> : null}
          {titled ? (
            <p className="font-mono text-xs break-all text-muted-foreground">{connector.host}</p>
          ) : null}
        </div>
        <ServerSwitch connector={connector} actions={actions} />
      </div>
      {children}
      <Button
        type="button"
        size="sm"
        variant="outline"
        disabled={actions.test.isPending}
        onClick={() => actions.test.mutate()}
      >
        {actions.test.isPending ? 'Testing' : 'Test connection'}
      </Button>
      <ServerOutcome actions={actions} />
    </div>
  )
}

function SideRow({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="space-y-0.5">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="text-sm break-words">{children}</dd>
    </div>
  )
}

function ExternalLink({ href, children }: { href: string; children: ReactNode }) {
  return (
    <a
      href={href}
      target="_blank"
      rel="noopener noreferrer"
      className="underline underline-offset-4"
    >
      {children}
    </a>
  )
}

function hostsOf(entry: ConnectorEntry): string[] {
  const hosts = entry.module?.hosts.length
    ? entry.module.hosts
    : entry.servers.map((server) => server.host)
  return [...new Set(hosts.filter(Boolean))]
}

function ModuleFacts({ module, reviewed }: { module: McpModule; reviewed: boolean }) {
  return (
    <>
      <SideRow label="Developer">{module.vendor || module.name}</SideRow>
      <SideRow label="From">
        {reviewed ? 'Bundled with OpenAlgo, reviewed by OpenAlgo' : 'Bundled with OpenAlgo'}
      </SideRow>
      {module.category ? (
        <SideRow label="Category">{CATEGORY[module.category] ?? module.category}</SideRow>
      ) : null}
      {module.version ? <SideRow label="Version">{module.version}</SideRow> : null}
      {module.homepage ? (
        <SideRow label="Website">
          <ExternalLink href={module.homepage}>{new URL(module.homepage).hostname}</ExternalLink>
        </SideRow>
      ) : null}
      {module.terms_url ? (
        <SideRow label="Terms">
          <ExternalLink href={module.terms_url}>Terms of use</ExternalLink>
        </SideRow>
      ) : null}
      {module.privacy_url ? (
        <SideRow label="Privacy">
          <ExternalLink href={module.privacy_url}>Privacy policy</ExternalLink>
        </SideRow>
      ) : null}
      {module.data_disclaimer ? (
        <SideRow label="About the data">{module.data_disclaimer}</SideRow>
      ) : null}
      {module.has_logo && module.logo_notice ? (
        <SideRow label="Logo">{module.logo_notice}</SideRow>
      ) : null}
    </>
  )
}

function CustomFacts({ connector }: { connector: McpConnector }) {
  const info = connector.server_info
  return (
    <>
      <SideRow label="From">Added by you, Custom</SideRow>
      {info?.name || info?.title ? (
        <SideRow label="The server calls itself">{info.title || info.name}</SideRow>
      ) : null}
      {info?.version ? <SideRow label="Version">{info.version}</SideRow> : null}
      {info?.website_url ? (
        <SideRow label="Website">
          <ExternalLink href={info.website_url}>
            {info.website_host ?? info.website_url}
          </ExternalLink>
        </SideRow>
      ) : null}
    </>
  )
}

function SideColumn({ entry }: { entry: ConnectorEntry }) {
  const custom = entry.kind === 'custom' ? entry.servers[0] : undefined
  return (
    <dl className="space-y-3 rounded-md border border-line px-4 py-3">
      {entry.module ? <ModuleFacts module={entry.module} reviewed={entry.reviewed} /> : null}
      {custom ? <CustomFacts connector={custom} /> : null}
      <SideRow label="Safety and access">
        {hostsOf(entry).map((host) => (
          <span key={host} className="block">
            Can send data to <span className="font-mono text-xs">{host}</span>
          </span>
        ))}
      </SideRow>
      <SideRow label="Authorization">{authorizationText(entry.servers)}</SideRow>
    </dl>
  )
}

function ConnectorAddress({ entry }: { entry: ConnectorEntry }) {
  const custom = entry.kind === 'custom' ? entry.servers[0] : undefined
  if (custom?.url) {
    return (
      <section className="space-y-2">
        <h3 className="text-sm font-medium">Connector URL</h3>
        <div className="flex flex-wrap items-center gap-2">
          <code className="min-w-0 flex-1 rounded-md bg-muted px-2 py-1.5 font-mono text-xs break-all">
            {custom.url}
          </code>
          <CopyButton text={custom.url} label="Copy" />
        </div>
      </section>
    )
  }
  const hosts = hostsOf(entry)
  if (hosts.length === 0) return null
  return (
    <section className="space-y-2">
      <h3 className="text-sm font-medium">Connects to</h3>
      <ul className="space-y-1">
        {hosts.map((host) => (
          <li key={host} className="font-mono text-xs">
            {host}
          </li>
        ))}
      </ul>
    </section>
  )
}

/** For a custom server: how it signs in, with Sign in, Reconnect or Sign out. */
function ConnectionAuth({ connector, signIn }: { connector: McpConnector; signIn: SignIn }) {
  if (connector.oauth && connector.oauth.state !== 'none')
    return <McpSignInSection connector={connector} signIn={signIn} />
  return <p className="text-xs text-muted-foreground">{authorizationText([connector])}.</p>
}

/** The Overview tab: what the connector is, how it is connected, and a way to try it. */
export function McpOverview({ entry, signIn }: { entry: ConnectorEntry; signIn: SignIn }) {
  const navigate = useNavigate()
  const module = entry.module
  const custom = entry.kind === 'custom' ? entry.servers[0] : undefined
  const description =
    module?.description ||
    custom?.description ||
    custom?.server_info?.description ||
    entry.servers[0]?.description ||
    ''
  const notReady = notReadyReason(entry)
  const tryInChat = () => {
    prefillComposerWhenOpen(`What can you do with ${entry.title}?`)
    navigate('/agent')
  }

  return (
    <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_16rem]">
      <div className="min-w-0 space-y-6">
        {description ? <p className="text-sm whitespace-pre-line">{description}</p> : null}
        {module && module.highlights.length > 0 ? (
          <ul className="grid gap-3 sm:grid-cols-2">
            {module.highlights.map((item) => (
              <li key={item.title} className="rounded-md border border-line px-4 py-3">
                <p className="text-sm font-medium">{item.title}</p>
                {item.text ? (
                  <p className="mt-1 text-xs text-muted-foreground">{item.text}</p>
                ) : null}
              </li>
            ))}
          </ul>
        ) : null}
        <section className="space-y-2">
          <h3 className="text-sm font-medium">
            {entry.servers.length > 1 ? 'Built-in servers' : 'Connection'}
          </h3>
          {entry.servers.map((server) => (
            <ServerCard key={server.key} connector={server} titled={entry.servers.length > 1}>
              {entry.kind === 'custom' ? (
                <ConnectionAuth connector={server} signIn={signIn} />
              ) : null}
            </ServerCard>
          ))}
        </section>
        <ConnectorAddress entry={entry} />
        <section className="space-y-1">
          <h3 className="text-sm font-medium">Try it</h3>
          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={notReady !== null}
            onClick={tryInChat}
          >
            Try in chat
          </Button>
          <p className="text-xs text-muted-foreground">
            {notReady ?? 'Opens a new chat with a question about it, not sent.'}
          </p>
        </section>
      </div>
      <SideColumn entry={entry} />
    </div>
  )
}
