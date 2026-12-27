import { useQuery } from '@tanstack/react-query'
import { ArrowLeft } from 'lucide-react'
import { Link, Navigate, useNavigate, useParams, useSearchParams } from 'react-router'
import { agentQueryKeys, botRef, listBots } from '@/api/agent'
import { AutomationsPage, type BotChoice } from '@/components/agent/automations/AutomationsPage'
import { AppChrome } from '@/components/layout/AppChrome'
import { Button } from '@/components/ui/button'
import { automationsPath, botOfAddress, routineOfAddress } from '@/lib/agent/automations'
import { builtinOf } from '@/lib/agent/builtinBot'

export default function AgentAutomations() {
  const { bot: raw } = useParams()
  const [params] = useSearchParams()
  const routine = routineOfAddress(params)
  const navigate = useNavigate()
  const listing = useQuery({
    queryKey: agentQueryKeys.bots(),
    queryFn: listBots,
    staleTime: 30_000,
  })
  const bot = botOfAddress(raw)
  if (bot === null) return <Navigate to={automationsPath('all')} replace />
  const bots: BotChoice[] = [builtinOf(listing.data), ...(listing.data?.bots ?? [])].map(
    (choice) => ({
      ref: botRef(choice),
      name: choice.name,
      color: choice.color,
      faceColor: choice.face_color,
      shape: choice.shape,
      archived: choice.archived,
    })
  )

  return (
    <AppChrome fill>
      <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
        <header className="flex h-11 shrink-0 items-center gap-3 border-b border-line px-1.5 [--tw-border-style:var(--rule-style)] xl:px-2.5">
          <Button asChild variant="ghost" size="sm" className="max-md:h-11">
            <Link to="/agent">
              <ArrowLeft aria-hidden />
              Back to chat
            </Link>
          </Button>
          <h1 className="text-base leading-none font-semibold text-foreground">Automations</h1>
        </header>
        <AutomationsPage
          key={`${bot}:${routine ?? ''}`}
          bot={bot}
          bots={bots}
          openRoutine={routine}
          onChangeBot={(next) => navigate(automationsPath(next))}
          onOpenChat={(conversationId) => navigate(`/agent/c/${conversationId}`)}
        />
      </div>
    </AppChrome>
  )
}
