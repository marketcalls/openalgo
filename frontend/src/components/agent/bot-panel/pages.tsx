import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { FileText, History, Loader2, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { agentErrorMessage, agentQueryKeys, type Bot, type BotValues, deleteBot } from '@/api/agent'
import { getMcpConnectors, mcpQueryKeys } from '@/api/agentMcp'
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Textarea } from '@/components/ui/textarea'
import type { PanelPage } from '@/lib/agent/panelPages'
import { cn } from '@/lib/utils'
import { BotHistory } from '../BotHistory'
import { Card, NavRow, ROW } from './rows'

const INSTRUCTIONS_CHARS = 6000

interface PageProps {
  bot: Bot
  onPatch: (values: BotValues) => void
}

export function SettingsPage({
  bot,
  builtinName,
  onOpen,
  onDeleted,
}: {
  bot: Bot
  builtinName: string
  onOpen: (page: PanelPage) => void
  onDeleted: (id: number) => void
}) {
  return (
    <>
      <Card>
        <NavRow icon={FileText} title="Instructions" onClick={() => onOpen('instructions')} />
        <NavRow
          icon={History}
          title="History"
          hint="Every change to its settings"
          onClick={() => onOpen('history')}
        />
      </Card>
      <DeleteBot bot={bot} builtinName={builtinName} onDeleted={onDeleted} />
    </>
  )
}

export function InstructionsPage({
  bot,
  restored,
  onPatch,
}: PageProps & { restored: string | null }) {
  const saved = bot.instructions ?? ''
  const [draft, setDraft] = useState(restored ?? saved)
  const dirty = draft.trim() !== saved.trim()
  return (
    <div className="space-y-2">
      <Textarea
        aria-label="Instructions"
        value={draft}
        maxLength={INSTRUCTIONS_CHARS}
        onChange={(event) => setDraft(event.target.value)}
        placeholder="How it should work, what to watch, what to leave alone."
        className="min-h-[260px] resize-y rounded-xl bg-card text-[13px] leading-relaxed"
      />
      <div className="flex items-center justify-between gap-2">
        <span className="text-[12px] text-muted-foreground">
          {draft.length} / {INSTRUCTIONS_CHARS}
        </span>
        <div className="flex gap-1.5">
          {dirty ? (
            <Button type="button" variant="ghost" size="sm" onClick={() => setDraft(saved)}>
              Discard
            </Button>
          ) : null}
          <Button
            type="button"
            size="sm"
            disabled={!dirty}
            onClick={() => onPatch({ instructions: draft.trim() || null })}
          >
            Save
          </Button>
        </div>
      </div>
    </div>
  )
}

export function ToolsPage({
  bot,
  toolkits,
  onPatch,
}: PageProps & { toolkits: { key: string; description: string }[] }) {
  return (
    <ChoiceList
      allLabel="All tools"
      value={bot.toolkits}
      onChange={(toolkitKeys) => onPatch({ toolkits: toolkitKeys })}
      options={toolkits.map((item) => ({ key: item.key, label: item.description }))}
    />
  )
}

export function ConnectorsPage({ bot, onPatch }: PageProps) {
  const connectors = useQuery({ queryKey: mcpQueryKeys.list(), queryFn: getMcpConnectors })
  const options = (connectors.data?.servers ?? []).map((item) => ({
    key: item.key,
    label: item.title || item.key,
  }))
  if (connectors.isSuccess && options.length === 0) {
    return (
      <p className="mx-1 text-[13px] text-muted-foreground">
        No connectors are set up. Add one in Agent settings.
      </p>
    )
  }
  return (
    <ChoiceList
      allLabel="All connectors"
      value={bot.connectors}
      onChange={(connectorKeys) => onPatch({ connectors: connectorKeys })}
      options={options}
    />
  )
}

export function HistoryPage({ bot, onRestore }: { bot: Bot; onRestore: (text: string) => void }) {
  return <BotHistory botId={bot.id} instructions={bot.instructions ?? ''} onUse={onRestore} />
}

interface ChoiceListProps {
  allLabel: string
  /** Null for every one. */
  value: string[] | null
  onChange: (value: string[] | null) => void
  options: { key: string; label: string }[]
}

/** "All", or the ones ticked. Leaving "All" starts with every one ticked. */
function ChoiceList({ allLabel, value, onChange, options }: ChoiceListProps) {
  const chosen = new Set(value ?? [])
  return (
    <Card>
      <label className={cn(ROW, 'cursor-pointer')}>
        <Checkbox
          checked={value === null}
          onCheckedChange={(checked) =>
            onChange(checked === true ? null : options.map((item) => item.key))
          }
        />
        <span className="text-[14px] font-medium">{allLabel}</span>
      </label>
      {value === null
        ? null
        : options.map((item) => (
            <label key={item.key} className={cn(ROW, 'cursor-pointer items-start')}>
              <Checkbox
                className="mt-0.5"
                checked={chosen.has(item.key)}
                onCheckedChange={(checked) =>
                  onChange(
                    checked === true
                      ? [...chosen, item.key]
                      : [...chosen].filter((key) => key !== item.key)
                  )
                }
              />
              <span className="text-[13px] leading-relaxed">{item.label}</span>
            </label>
          ))}
    </Card>
  )
}

function DeleteBot({
  bot,
  builtinName,
  onDeleted,
}: {
  bot: Bot
  builtinName: string
  onDeleted: (id: number) => void
}) {
  const queryClient = useQueryClient()
  const [confirming, setConfirming] = useState(false)
  const remove = useMutation({
    mutationFn: () => deleteBot(bot.id),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: agentQueryKeys.bots() })
      void queryClient.invalidateQueries({ queryKey: [...agentQueryKeys.all, 'conversations'] })
      setConfirming(false)
      onDeleted(bot.id)
    },
  })
  return (
    <>
      <Card label="Remove">
        <button
          type="button"
          onClick={() => setConfirming(true)}
          className={cn(ROW, 'w-full rounded-lg text-left text-destructive hover:bg-destructive/5')}
        >
          <Trash2 className="size-4 shrink-0" aria-hidden />
          <span className="text-[14px] font-medium">Delete {bot.name}</span>
        </button>
      </Card>
      {remove.error ? (
        <p className="mx-1 mt-2 text-[12px] text-destructive">
          {agentErrorMessage(remove.error, 'Could not delete the bot')}
        </p>
      ) : null}
      <AlertDialog open={confirming} onOpenChange={setConfirming}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete {bot.name}?</AlertDialogTitle>
            <AlertDialogDescription>Its chats stay, under {builtinName}.</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={remove.isPending}>Cancel</AlertDialogCancel>
            <AlertDialogAction
              onClick={(event) => {
                event.preventDefault()
                remove.mutate()
              }}
              disabled={remove.isPending}
            >
              {remove.isPending ? <Loader2 className="size-4 animate-spin" aria-hidden /> : null}
              Delete
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  )
}
