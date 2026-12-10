import { useQuery } from '@tanstack/react-query'
import { ArrowLeft } from 'lucide-react'
import { Link, Navigate, useNavigate, useParams } from 'react-router'
import { agentQueryKeys, listBots } from '@/api/agent'
import { AutomationsPage, type BotChoice } from '@/components/agent/automations/AutomationsPage'
import { Navbar } from '@/components/layout/Navbar'
import { Button } from '@/components/ui/button'
import { automationsPath, botOfAddress } from '@/lib/agent/automations'

export default function AgentAutomations() {
  const { bot: raw } = useParams()
  const navigate = useNavigate()
  const listing = useQuery({
    queryKey: agentQueryKeys.bots(),
    queryFn: listBots,
    staleTime: 30_000,
  })
  const bot = botOfAddress(raw)
  if (bot === null) return <Navigate to={automationsPath('builtin')} replace />
  const bots: BotChoice[] = [
    { ref: 'builtin', name: listing.data?.builtin.name ?? 'OpenAlgo' },
    ...(listing.data?.bots ?? [])
      .filter((choice) => !choice.archived || choice.id === bot)
      .map((choice) => ({ ref: choice.id, name: choice.name })),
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
          key={String(bot)}
          bot={bot}
          bots={bots}
          onChangeBot={(next) => navigate(automationsPath(next))}
          onOpenChat={(conversationId) => navigate(`/agent/c/${conversationId}`)}
        />
      </div>
    </>
  )
}
