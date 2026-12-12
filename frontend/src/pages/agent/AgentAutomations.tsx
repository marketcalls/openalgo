import { useQuery } from '@tanstack/react-query'
import { ArrowLeft } from 'lucide-react'
import { Link, Navigate, useNavigate, useParams, useSearchParams } from 'react-router'
import { agentQueryKeys, listBots } from '@/api/agent'
import { AutomationsPage, type BotChoice } from '@/components/agent/automations/AutomationsPage'
import { Navbar } from '@/components/layout/Navbar'
import { Button } from '@/components/ui/button'
import { automationsPath, botOfAddress, routineOfAddress } from '@/lib/agent/automations'
import { BUILTIN_COLOR } from '@/lib/agent/mascot/palette'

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
  const bots: BotChoice[] = [
    { ref: 'builtin', name: listing.data?.builtin.name ?? 'OpenAlgo', color: BUILTIN_COLOR },
    ...(listing.data?.bots ?? []).map((choice) => ({
      ref: choice.id,
      name: choice.name,
      color: choice.color,
      faceColor: choice.face_color,
      shape: choice.shape,
      archived: choice.archived,
    })),
  ]

  return (
    <>
      <Navbar fluid />
      <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
        <header className="flex shrink-0 items-center gap-3 border-b px-4 py-3 md:px-6">
          <Button asChild variant="ghost" size="sm">
            <Link to="/agent">
              <ArrowLeft aria-hidden />
              Back to chat
            </Link>
          </Button>
          <h1 className="text-base leading-none font-semibold">Automations</h1>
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
    </>
  )
}
