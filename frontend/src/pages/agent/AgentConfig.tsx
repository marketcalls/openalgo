/**
 * The /agent/config surface: a list of sections beside the open one, each
 * section a short list of rows, each row a name, a one-line status and one
 * button that opens its details in place. Below the lg breakpoint the list
 * becomes a strip of tabs above the section.
 *
 * The route sits under `FullWidthLayout`, which renders no navigation of its
 * own, so this page renders `Navbar` itself exactly as /agent and /trading do.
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
import { ColorUserBubblesRow } from '@/components/agent/config/ColorUserBubblesRow'
import { ChatAppsGroup } from '@/components/agent/config/ChatAppsGroup'
import { ChatGptSubscriptionPanel } from '@/components/agent/config/ChatGptSubscriptionPanel'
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
import { VoicePanel } from '@/components/agent/config/VoicePanel'
import { WebSearchPanel } from '@/components/agent/config/WebSearchPanel'
import { MoveAgentSection } from '@/components/agent/transfer/MoveAgentSection'
import { ErrorBoundary } from '@/components/ErrorBoundary'
import { Navbar } from '@/components/layout/Navbar'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'

function Section({ name, children }: { name: string; children: ReactNode }) {
  return (
    <ErrorBoundary
      fallback={
        <Alert variant="destructive">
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
      <section aria-labelledby={headingId} className="space-y-2">
        <div className="flex min-h-8 flex-col justify-center gap-0.5 px-1">
          <h2 id={headingId} className="text-sm font-medium">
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
      <ProviderCatalogPanel />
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
        <McpConnectorPage kind={connector.kind} name={connector.name} />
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
      className="no-scrollbar flex shrink-0 gap-1 overflow-x-auto border-b px-3 py-2 lg:w-64 lg:flex-col lg:overflow-x-visible lg:overflow-y-auto lg:border-r lg:border-b-0 lg:p-3"
    >
      {CONFIG_SECTIONS.map((section) => {
        const current = section.slug === open.slug
        return (
          <Link
            key={section.slug}
            to={sectionPath(section.slug)}
            aria-current={current ? 'page' : undefined}
            className={cn(
              'flex shrink-0 flex-col gap-0.5 rounded-lg px-3 py-2 text-sm whitespace-nowrap transition-colors focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring motion-reduce:transition-none lg:whitespace-normal',
              current
                ? 'bg-muted font-medium text-foreground'
                : 'text-muted-foreground hover:bg-muted/50 hover:text-foreground'
            )}
          >
            {section.title}
            <span className="hidden text-xs font-normal text-muted-foreground lg:block">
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
    <>
      {/* Full-bleed page: the nav spans the viewport rather than Layout's
          centred container. See NavbarProps.fluid. */}
      <Navbar fluid />
      <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
        <header className="flex shrink-0 items-center gap-3 border-b px-4 py-3 sm:px-6">
          <Button asChild variant="ghost" size="sm">
            <Link to="/agent">
              <ArrowLeft className="h-4 w-4" aria-hidden />
              Back to chat
            </Link>
          </Button>
          <h1 className="text-base leading-none font-semibold">Agent settings</h1>
        </header>

        <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
          <SectionList open={open} />
          <div key={open.slug} className="min-h-0 flex-1 overflow-y-auto">
            <div className={cn('w-full space-y-8 px-4 py-6 sm:px-8', !open.wide && 'max-w-5xl')}>
              <Section name={open.title}>
                <SectionBody slug={open.slug} connector={connector} />
              </Section>
            </div>
          </div>
        </div>
      </div>
    </>
  )
}
