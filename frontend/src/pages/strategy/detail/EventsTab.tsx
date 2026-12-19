import { StratPanel } from '@/components/strategy-module/StrategyParts'
import { RULE, severityBadge } from '@/components/strategy-module/strategyLook'
import { Badge } from '@/components/ui/badge'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { useMediaQuery } from '@/hooks/useMediaQuery'
import { PHONE_QUERY } from '@/lib/breakpoints'
import { cn } from '@/lib/utils'
import { formatIst, type StrategyEvent } from '@/types/strategy_module'
import { PhoneRow } from './detailParts'

/** An event as a phone row: its kind and severity, then the time, then the message. */
function EventPhoneRow({ event }: { event: StrategyEvent }) {
  return (
    <PhoneRow
      title={
        <>
          <Badge variant="outline" className="font-mono">
            {event.kind}
          </Badge>
          <Badge variant={severityBadge(event.severity)} className="font-mono">
            {event.severity}
          </Badge>
        </>
      }
    >
      <p className="text-text-2 font-mono text-xs leading-4">{formatIst(event.ts)}</p>
      <p className="text-foreground text-sm leading-5 whitespace-pre-wrap [overflow-wrap:anywhere]">
        {event.message}
      </p>
    </PhoneRow>
  )
}

export function EventsTab({ events }: { events: StrategyEvent[] }) {
  const phone = useMediaQuery(PHONE_QUERY)
  if (events.length === 0) {
    return (
      <div className={cn('border-line border-b py-12 text-center', RULE)}>
        <p className="text-text-2 text-sm">No events yet. Every state change writes one row.</p>
      </div>
    )
  }

  return (
    <StratPanel
      title="Audit trail"
      meta="Every event the strategy module publishes lands here, newest first."
      contentClassName="p-0"
    >
      {phone ? (
        <ul>
          {events.map((event) => (
            <EventPhoneRow key={event.id} event={event} />
          ))}
        </ul>
      ) : (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead className="w-[180px]">Time</TableHead>
              <TableHead className="w-[160px]">Kind</TableHead>
              <TableHead className="w-[88px]">Severity</TableHead>
              <TableHead>Message</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {events.map((event) => (
              <TableRow key={event.id} className="align-top">
                <TableCell className="text-text-2 font-mono text-xs whitespace-nowrap">
                  {formatIst(event.ts)}
                </TableCell>
                <TableCell>
                  <Badge variant="outline" className="font-mono">
                    {event.kind}
                  </Badge>
                </TableCell>
                <TableCell>
                  <Badge variant={severityBadge(event.severity)} className="font-mono">
                    {event.severity}
                  </Badge>
                </TableCell>
                <TableCell className="min-w-[240px] text-sm whitespace-pre-wrap">
                  {event.message}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
    </StratPanel>
  )
}
