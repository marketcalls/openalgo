/**
 * The /agent/config surface: agent settings as a short list of rows, each a
 * name, a one-line status and one button that opens its details in place.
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
 * Each group owns its own queries and its own failure: the boundary around it
 * catches a render error so one broken group cannot take the others down.
 */

import { useQuery } from '@tanstack/react-query'
import { ArrowLeft } from 'lucide-react'
import type { ReactNode } from 'react'
import { useState } from 'react'
import { Link } from 'react-router'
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
import { chatGptPanelState } from '@/components/agent/config/chatGptSignIn'
import { EngineRows } from '@/components/agent/config/EnginesPanel'
import { McpPanel } from '@/components/agent/config/McpPanel'
import { MemoryNoticeRow } from '@/components/agent/config/MemoryNoticeRow'
import { ProviderCatalogPanel } from '@/components/agent/config/ProviderCatalogPanel'
import { QuickModelRow } from '@/components/agent/config/QuickModelRow'
import { RegisteredModelsTable } from '@/components/agent/config/RegisteredModelsTable'
import { SettingsGroup, SettingsItem } from '@/components/agent/config/SettingsList'
import { ShowUsageRow } from '@/components/agent/config/ShowUsageRow'
import { SpendLimitRow } from '@/components/agent/config/SpendLimitRow'
import {
  chatGptStatus,
  modelsStatus,
  voiceStatus,
  webSearchStatus,
} from '@/components/agent/config/settingsStatus'
import { TradingRow } from '@/components/agent/config/TradingRow'
import { VoicePanel } from '@/components/agent/config/VoicePanel'
import { WebSearchPanel } from '@/components/agent/config/WebSearchPanel'
import { ErrorBoundary } from '@/components/ErrorBoundary'
import { Navbar } from '@/components/layout/Navbar'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'

function Section({ name, children }: { name: string; children: ReactNode }) {
  return (
    <ErrorBoundary
      fallback={
        <Alert variant="destructive">
          <AlertDescription>
            {name} could not be shown. The error has been logged; reload the page to try again. The
            rest of this page still works.
          </AlertDescription>
        </Alert>
      }
    >
      {children}
    </ErrorBoundary>
  )
}

/** Which row of the page is open: one at a time, as in a settings list. */
function useOpenRow() {
  const [open, setOpen] = useState<string | null>(null)
  return (id: string) => ({
    open: open === id,
    onToggle: () => setOpen(open === id ? null : id),
  })
}

function AiGroup() {
  const row = useOpenRow()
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
    <SettingsGroup label="AI">
      <SettingsItem
        title="Your models"
        status={yours.status}
        action={yours.action}
        {...row('models')}
      >
        <RegisteredModelsTable />
        <ProviderCatalogPanel />
      </SettingsItem>
      <SettingsItem
        title="ChatGPT plan"
        status={plan.status}
        action={plan.action}
        {...row('chatgpt')}
      >
        <ChatGptSubscriptionPanel />
      </SettingsItem>
      <EngineRows />
      <QuickModelRow />
      <MemoryNoticeRow />
      <BackupModelRow />
      <SpendLimitRow />
      <ShowUsageRow />
    </SettingsGroup>
  )
}

function WebSearchGroup() {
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

function VoiceGroup() {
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

export default function AgentConfig() {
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

        <div className="min-h-0 flex-1 overflow-y-auto">
          <div className="mx-auto w-full max-w-3xl space-y-8 px-4 py-6 sm:px-6">
            <Section name="AI">
              <AiGroup />
            </Section>
            <Section name="Trading">
              <SettingsGroup label="Trading">
                <TradingRow />
              </SettingsGroup>
            </Section>
            <Section name="Chat apps">
              <ChatAppsGroup />
            </Section>
            <Section name="Connectors">
              <McpPanel />
            </Section>
            <Section name="Web search">
              <WebSearchGroup />
            </Section>
            <Section name="Voice">
              <VoiceGroup />
            </Section>
          </div>
        </div>
      </div>
    </>
  )
}
