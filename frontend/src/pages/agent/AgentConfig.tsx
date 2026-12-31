/**
 * The /agent/config surface: a list of sections beside the open one, each
 * section a short list of rows, each row a name, a one-line status and one
 * button that opens its details in place. Below the lg breakpoint the list
 * becomes a strip of tabs above the section.
 *
 * The route sits under `FullWidthLayout`, which renders no navigation of its
 * own, so this page renders the app frame (`AppChrome`) itself, as /agent does.
 * The layout gives it an `h-screen` flex column with `overflow-hidden`, so the
 * header bar is a `shrink-0` row and everything below it is one
 * `flex-1 min-h-0` scroll region. `min-h-0` is load-bearing: a flex item's
 * default `min-height: auto` refuses to shrink below its content, so without it
 * an open section grows the region past the viewport and the page scrolls in
 * two places at once.
 *
 * Each section owns its own queries and its own failure: the boundary around it
 * catches a render error so one broken section cannot take the page down.
 */

import { useQuery } from '@tanstack/react-query'
import { ArrowLeft } from 'lucide-react'
import type { ReactNode } from 'react'
import { useId, useState } from 'react'
import { Link, Navigate, useParams } from 'react-router'
import {
  agentQueryKeys,
  getChatGptStatus,
  getVoiceConfig,
  getWebSearchConfig,
  listModels,
} from '@/api/agent'
import { BackupModelRow } from '@/components/agent/config/BackupModelRow'
import { ChatAppsGroup } from '@/components/agent/config/ChatAppsGroup'
import { ChatGptSubscriptionPanel } from '@/components/agent/config/ChatGptSubscriptionPanel'
import { ColorUserBubblesRow } from '@/components/agent/config/ColorUserBubblesRow'
import { chatGptPanelState } from '@/components/agent/config/chatGptSignIn'
import { EngineRetestRow } from '@/components/agent/config/EngineRetestRow'
import { EngineRows } from '@/components/agent/config/EnginesPanel'
import { FollowUpDefaultRow } from '@/components/agent/config/FollowUpDefaultRow'
import { McpConnectorPage } from '@/components/agent/config/McpConnectorPage'
import { McpPanel } from '@/components/agent/config/McpPanel'
import { MemoryNoticeRow } from '@/components/agent/config/MemoryNoticeRow'
import { ProviderCatalogPanel } from '@/components/agent/config/ProviderCatalogPanel'
import { QuickModelRow } from '@/components/agent/config/QuickModelRow'
import { RegisteredModelsTable } from '@/components/agent/config/RegisteredModelsTable'
import { SettingsGroup, SettingsItem, StatusLine } from '@/components/agent/config/SettingsList'
import { ShowToolCallsRow } from '@/components/agent/config/ShowToolCallsRow'
import { ShowUsageRow } from '@/components/agent/config/ShowUsageRow'
import { SpendLimitRow } from '@/components/agent/config/SpendLimitRow'
import {
  CONFIG_SECTIONS,
  type ConfigSection,
  type ConfigSectionSlug,
  sectionAt,
  sectionPath,
} from '@/components/agent/config/sections'
import {
  chatGptStatus,
  modelsStatus,
  voiceStatus,
  webSearchStatus,
} from '@/components/agent/config/settingsStatus'
import { TradingRow } from '@/components/agent/config/TradingRow'
import { UsagePanel } from '@/components/agent/config/UsagePanel'
import { VoicePanel } from '@/components/agent/config/VoicePanel'
import { WebSearchPanel } from '@/components/agent/config/WebSearchPanel'
import { MoveAgentSection } from '@/components/agent/transfer/MoveAgentSection'
import { ErrorBoundary } from '@/components/ErrorBoundary'
import { AppChrome } from '@/components/layout/AppChrome'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'

function Section({ name, children }: { name: string; children: ReactNode }) {
  return (
    <ErrorBoundary
      fallback={
        <Alert variant="destructive" className="m-3 w-auto md:m-4">
          <AlertDescription>
            {name} could not be shown. The error has been logged; reload the page to try again. The
            other sections still work.
          </AlertDescription>
        </Alert>
      }
    >
      {children}
    </ErrorBoundary>
  )
}

/** Which row of a section is open: one at a time, as in a settings list. */
function useOpenRow() {
  const [open, setOpen] = useState<string | null>(null)
  return (id: string) => ({
    open: open === id,
    onToggle: () => setOpen(open === id ? null : id),
  })
}

function ModelsSection() {
  const row = useOpenRow()
  const headingId = useId()
  const models = useQuery({ queryKey: agentQueryKeys.models(), queryFn: listModels })
  const chatgpt = useQuery({
    queryKey: agentQueryKeys.chatgpt(),
    queryFn: getChatGptStatus,
    retry: false,
    staleTime: 15_000,
  })
  const plan = chatGptStatus(
    chatGptPanelState({ status: chatgpt.data, isError: chatgpt.isError, directRefused: false }),
    chatgpt.data
  )
  const yours = modelsStatus(models.data)

  return (
    <>
      <section
        aria-labelledby={headingId}
        className="border-b border-line [--tw-border-style:var(--rule-style)]"
      >
        <div className="flex min-h-12 flex-col justify-center gap-0.5 border-b border-line px-3 py-1.5 [--tw-border-style:var(--rule-style)] md:px-4">
          <h2 id={headingId} className="text-sm font-semibold text-foreground">
            Your models
          </h2>
          <StatusLine status={yours.status} />
        </div>
        <RegisteredModelsTable />
      </section>
      <SettingsGroup label="Plans">
        <SettingsItem
          title="ChatGPT plan"
          status={plan.status}
          action={plan.action}
          {...row('chatgpt')}
        >
          <ChatGptSubscriptionPanel />
        </SettingsItem>
      </SettingsGroup>
      <div className="p-3 md:p-4">
        <ProviderCatalogPanel />
      </div>
    </>
  )
}

function WebSearchSection() {
  const row = useOpenRow()
  const config = useQuery({ queryKey: agentQueryKeys.websearch(), queryFn: getWebSearchConfig })
  return (
    <SettingsGroup label="Web search">
      <SettingsItem
        title="Search and page reading"
        status={webSearchStatus(config.data?.data)}
        action="Manage"
        {...row('websearch')}
      >
        <WebSearchPanel />
      </SettingsItem>
    </SettingsGroup>
  )
}

function VoiceSection() {
  const row = useOpenRow()
  const config = useQuery({ queryKey: agentQueryKeys.voice(), queryFn: getVoiceConfig })
  const voice = voiceStatus(config.data?.data)
  return (
    <SettingsGroup label="Voice">
      <SettingsItem
        title="Talk to the agent"
        status={voice.status}
        action={voice.action}
        {...row('voice')}
      >
        <VoicePanel />
      </SettingsItem>
    </SettingsGroup>
  )
}

/** A connector's own page, when the address names one: `/agent/config/connectors/<kind>/<name>`. */
interface ConnectorAddress {
  kind: string
  name: string
}

function SectionBody({
  slug,
  connector,
}: {
  slug: ConfigSectionSlug
  connector: ConnectorAddress | null
}) {
  switch (slug) {
    case 'models':
      return <ModelsSection />
    case 'engines':
      return (
        <SettingsGroup label="Engines">
          <EngineRows />
          <EngineRetestRow />
          <BackupModelRow />
        </SettingsGroup>
      )
    case 'behaviour':
      return (
        <SettingsGroup label="Behaviour and limits">
          <QuickModelRow />
          <MemoryNoticeRow />
          <ShowUsageRow />
          <ShowToolCallsRow />
          <ColorUserBubblesRow />
          <FollowUpDefaultRow />
          <SpendLimitRow />
        </SettingsGroup>
      )
    case 'usage':
      return <UsagePanel />
    case 'trading':
      return (
        <SettingsGroup label="Trading">
          <TradingRow />
        </SettingsGroup>
      )
    case 'chat-apps':
      return <ChatAppsGroup />
    case 'connectors':
      return connector ? (
        <div className="p-3 md:p-4">
          <McpConnectorPage kind={connector.kind} name={connector.name} />
        </div>
      ) : (
        <McpPanel />
      )
    case 'web-search':
      return <WebSearchSection />
    case 'voice':
      return <VoiceSection />
    case 'move':
      return <MoveAgentSection />
  }
}

function SectionList({ open }: { open: ConfigSection }) {
  return (
    <nav
      aria-label="Settings sections"
      // Below 1024 a scrolling strip of tabs; from 1024 a 240 column with hints.
      className="no-scrollbar flex shrink-0 overflow-x-auto border-b border-line px-1 [--tw-border-style:var(--rule-style)] lg:w-60 lg:flex-col lg:gap-0.5 lg:overflow-x-visible lg:overflow-y-auto lg:border-r lg:border-b-0 lg:p-2"
    >
      {CONFIG_SECTIONS.map((section) => {
        const current = section.slug === open.slug
        return (
          <Link
            key={section.slug}
            to={sectionPath(section.slug)}
            aria-current={current ? 'page' : undefined}
            className={cn(
              'relative flex min-h-11 shrink-0 flex-col justify-center gap-0.5 border-b-2 border-transparent px-3 py-2 text-sm whitespace-nowrap transition-colors duration-120 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring motion-reduce:transition-none lg:rounded-md lg:border-b-0 lg:whitespace-normal',
              // The current section reads as the rail's current item: pressed
              // ground and a 2 px accent rule; as a tab below 1024, the rule underlines it.
              current
                ? 'border-brand font-medium text-foreground lg:bg-pressed lg:before:absolute lg:before:inset-y-0 lg:before:left-0 lg:before:w-0.5 lg:before:bg-brand'
                : 'text-text-2 hover:text-foreground lg:hover:bg-raised'
            )}
          >
            {section.title}
            {/* text-3 on the current item's pressed ground is under 4.5:1 at 12 px. */}
            <span
              className={cn(
                'hidden text-xs font-normal lg:block',
                current ? 'text-text-2' : 'text-text-3'
              )}
            >
              {section.hint}
            </span>
          </Link>
        )
      })}
    </nav>
  )
}

export default function AgentConfig() {
  const { section: asked, kind, name } = useParams()
  const connector = kind && name ? { kind, name } : null
  const open = sectionAt(connector ? 'connectors' : asked)
  if (open === null) return <Navigate to="/agent/config" replace />

  return (
    <AppChrome fill>
      <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
        <header className="flex h-11 shrink-0 items-center gap-3 border-b border-line px-1.5 [--tw-border-style:var(--rule-style)] xl:px-2.5">
          <Button asChild variant="ghost" size="sm" className="max-md:h-11">
            <Link to="/agent">
              <ArrowLeft className="h-4 w-4" aria-hidden />
              Back to chat
            </Link>
          </Button>
          <h1 className="text-base leading-none font-semibold text-foreground">Agent settings</h1>
        </header>

        <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
          <SectionList open={open} />
          <div key={open.slug} className="min-h-0 flex-1 overflow-y-auto">
            {/* Full width: groups are panels on hairlines, edge to edge. */}
            <div className={cn('w-full pb-8', !open.wide && 'space-y-6')}>
              <Section name={open.title}>
                <SectionBody slug={open.slug} connector={connector} />
              </Section>
            </div>
          </div>
        </div>
      </div>
    </AppChrome>
  )
}
