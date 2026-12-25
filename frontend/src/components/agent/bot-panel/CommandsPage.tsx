import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Check, FolderOpen, ShieldAlert, SquareTerminal } from 'lucide-react'
import { useId, useState } from 'react'
import { agentErrorMessage } from '@/api/agent'
import {
  type CommandBotRef,
  type CommandRun,
  type CommandSettings,
  type CommandSettingsChange,
  commandQueryKeys,
  forgetSavedCommand,
  getCommandRuns,
  getCommandSettings,
  getSavedCommands,
  putCommandSettings,
  type SavedCommand,
} from '@/api/agentCommands'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { approverLabel, durationLabel, engineLabel, levelLabel } from '@/lib/agent/commands'
import { formatRelative } from '@/lib/agent/relativeTime'
import { cn } from '@/lib/utils'
import { FullAccessConfirm } from '../FullAccessConfirm'
import { Card, ROW, RowText, SectionLabel, SwitchRow } from './rows'

const OUTCOMES: Record<string, string> = {
  ran: 'Ran',
  failed: 'Failed',
  denied: 'Denied',
  refused: 'Refused',
  stopped: 'Stopped',
  timed_out: 'Out of time',
}

interface CommandsPageProps {
  bot: CommandBotRef
  color: string | null
}

/** A bot's commands: the switch and its warning, the level, the folder, saved commands and the record. */
export function CommandsPage({ bot, color }: CommandsPageProps) {
  const client = useQueryClient()
  const settings = useQuery({
    queryKey: commandQueryKeys.settings(bot),
    queryFn: () => getCommandSettings(bot),
  })
  const save = useMutation({
    mutationFn: (change: CommandSettingsChange) => putCommandSettings(bot, change),
    onSuccess: (next) => {
      client.setQueryData(commandQueryKeys.settings(bot), next)
      void client.invalidateQueries({ queryKey: commandQueryKeys.chats() })
    },
  })
  if (settings.isError) {
    return (
      <p role="alert" className="mx-1 text-[13px] text-destructive">
        {agentErrorMessage(settings.error, 'Could not read the command settings')}
      </p>
    )
  }
  if (!settings.data) return null
  const shown = settings.data
  return (
    <div data-commands-page>
      {save.error ? (
        <p role="alert" className="mx-1 mb-2 text-[12px] text-destructive">
          {agentErrorMessage(save.error, 'Could not save that change')}
        </p>
      ) : null}
      <Card>
        <SwitchRow
          icon={SquareTerminal}
          title="Run commands"
          hint="On this computer, in its work folder"
          checked={shown.on}
          color={color}
          disabled={save.isPending}
          onChange={(on) => save.mutate({ on })}
        />
      </Card>
      <Alert variant="warning" role="note" className="mt-3" data-commands-warning>
        <ShieldAlert aria-hidden />
        <AlertDescription className="text-[13px] leading-[1.45]">{shown.warning}</AlertDescription>
      </Alert>
      {shown.on ? (
        <>
          <LevelPicker
            settings={shown}
            title="Approval level"
            note="The bot's approval level for every tool. Here is what each one means for a command."
            disabled={save.isPending}
            onPick={(change) => save.mutate(change)}
          />
          <WorkFolder
            settings={shown}
            saving={save.isPending}
            onSave={(folder) => save.mutate({ folder })}
          />
        </>
      ) : null}
      <SectionLabel>On this computer</SectionLabel>
      <ul className="mx-3.5 list-disc space-y-1.5 pl-4 text-[13px] leading-[1.45] text-muted-foreground">
        {shown.notes.map((note) => (
          <li key={note}>{note}</li>
        ))}
      </ul>
      <SavedCommands bot={bot} />
      <CommandRecord bot={bot} />
    </div>
  )
}

interface LevelPickerProps {
  settings: CommandSettings
  title: string
  note?: string
  /** Show what each level means for every tool, instead of for a command. */
  everyTool?: boolean
  disabled: boolean
  onPick: (change: Pick<CommandSettingsChange, 'level' | 'full_access_confirmed'>) => void
}

export function LevelPicker({
  settings,
  title,
  note,
  everyTool = false,
  disabled,
  onPick,
}: LevelPickerProps) {
  const id = useId()
  const [confirming, setConfirming] = useState(false)
  const pick = (level: CommandSettings['level']) =>
    level === 'full' && settings.full_access_confirmation ? setConfirming(true) : onPick({ level })
  return (
    <section>
      <FullAccessConfirm
        sentence={confirming ? settings.full_access_confirmation : null}
        onConfirm={() => onPick({ level: 'full', full_access_confirmed: true })}
        onCancel={() => setConfirming(false)}
      />
      <SectionLabel>
        <span id={id}>{title}</span>
      </SectionLabel>
      {note ? (
        <p className="mx-1 mb-2 text-[13px] leading-[1.45] text-muted-foreground">{note}</p>
      ) : null}
      <div
        role="radiogroup"
        aria-labelledby={id}
        className="divide-y divide-foreground/[0.05] overflow-hidden rounded-xl bg-card ring-1 ring-inset ring-foreground/[0.06]"
      >
        {settings.levels.map((choice) => {
          const picked =
            choice.level === (everyTool ? settings.approval_level : settings.level) &&
            !(everyTool && settings.set_before_levels)
          return (
            <label
              key={choice.level}
              className={cn(
                ROW,
                'cursor-pointer items-start hover:bg-foreground/[0.03] has-[:disabled]:cursor-default has-[:disabled]:opacity-60 has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-ring'
              )}
            >
              <input
                type="radio"
                name={`${id}-level`}
                value={choice.level}
                checked={picked}
                disabled={disabled}
                aria-labelledby={`${id}-${choice.level}`}
                aria-describedby={`${id}-${choice.level}-hint`}
                onChange={() => pick(choice.level)}
                className="sr-only"
              />
              <span className="mt-0.5 flex size-4 shrink-0 items-center justify-center text-foreground">
                {picked ? <Check size={15} aria-hidden /> : null}
              </span>
              <span className="min-w-0 flex-1">
                <span id={`${id}-${choice.level}`} className="block text-[14px] font-medium">
                  {choice.label}
                </span>
                <span
                  id={`${id}-${choice.level}-hint`}
                  className={cn(
                    'mt-px block text-[13px] leading-[1.35]',
                    choice.level === 'full'
                      ? 'text-amber-800 dark:text-amber-200'
                      : 'text-muted-foreground'
                  )}
                >
                  {everyTool ? choice.approval_hint : choice.hint}
                </span>
              </span>
            </label>
          )
        })}
      </div>
    </section>
  )
}

interface WorkFolderProps {
  settings: CommandSettings
  saving: boolean
  onSave: (folder: string | null) => void
}

function WorkFolder({ settings, saving, onSave }: WorkFolderProps) {
  const [draft, setDraft] = useState<string | null>(null)
  return (
    <Card label="Work folder">
      <div className={cn(ROW, 'items-start')}>
        <span className="mt-0.5 flex size-4 shrink-0 text-muted-foreground" aria-hidden>
          <FolderOpen size={16} />
        </span>
        <RowText
          title={<span className="font-mono text-[12px] break-all">{settings.folder}</span>}
          hint={settings.own_folder ? 'Its own folder' : 'A folder you chose'}
        />
      </div>
      {draft !== null ? (
        <form
          className="flex flex-col gap-2 px-3.5 py-3"
          onSubmit={(event) => {
            event.preventDefault()
            onSave(draft.trim())
            setDraft(null)
          }}
        >
          <Input
            aria-label="Work folder"
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            placeholder={settings.default_folder}
            className="font-mono text-[12px]"
          />
          <div className="flex justify-end gap-1.5">
            <Button type="button" variant="ghost" size="sm" onClick={() => setDraft(null)}>
              Cancel
            </Button>
            <Button type="submit" size="sm" disabled={saving || draft.trim() === ''}>
              Save
            </Button>
          </div>
        </form>
      ) : (
        <div className="flex justify-end gap-1.5 px-3.5 py-2">
          {settings.own_folder ? null : (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              disabled={saving}
              onClick={() => onSave(null)}
            >
              Use its own folder
            </Button>
          )}
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => setDraft(settings.folder)}
          >
            Change
          </Button>
        </div>
      )}
    </Card>
  )
}

function SavedCommands({ bot }: { bot: CommandBotRef }) {
  const client = useQueryClient()
  const saved = useQuery({
    queryKey: commandQueryKeys.saved(bot),
    queryFn: () => getSavedCommands(bot),
  })
  const forget = useMutation({
    mutationFn: (id: number) => forgetSavedCommand(bot, id),
    onSuccess: () => client.invalidateQueries({ queryKey: commandQueryKeys.saved(bot) }),
  })
  const rows = saved.data ?? []
  return (
    <section>
      <SectionLabel>Always allowed</SectionLabel>
      {rows.length === 0 ? (
        <p className="mx-3.5 text-[13px] text-muted-foreground">
          None. Always allow this command, on a command card, saves that exact command here.
        </p>
      ) : (
        <ul
          aria-label="Always allowed commands"
          className="divide-y divide-foreground/[0.05] overflow-hidden rounded-xl bg-card ring-1 ring-inset ring-foreground/[0.06]"
        >
          {rows.map((row) => (
            <SavedRow
              key={row.id}
              row={row}
              busy={forget.isPending}
              onForget={() => forget.mutate(row.id)}
            />
          ))}
        </ul>
      )}
    </section>
  )
}

function SavedRow({
  row,
  busy,
  onForget,
}: {
  row: SavedCommand
  busy: boolean
  onForget: () => void
}) {
  return (
    <li className={cn(ROW, 'items-start')}>
      <span className="min-w-0 flex-1">
        <code dir="ltr" className="block font-mono text-[12px] break-all text-foreground">
          {row.command}
        </code>
        <span className="mt-0.5 block text-[12px] text-muted-foreground">
          {[engineLabel(row.engine), row.folder].filter(Boolean).join(' · ')}
        </span>
      </span>
      <Button type="button" variant="ghost" size="sm" disabled={busy} onClick={onForget}>
        Forget
      </Button>
    </li>
  )
}

function CommandRecord({ bot }: { bot: CommandBotRef }) {
  const runs = useQuery({
    queryKey: commandQueryKeys.runs(bot),
    queryFn: () => getCommandRuns(bot),
  })
  const rows = runs.data ?? []
  return (
    <section>
      <SectionLabel>Record</SectionLabel>
      {rows.length === 0 ? (
        <p className="mx-3.5 text-[13px] text-muted-foreground">No commands yet.</p>
      ) : (
        <ul
          aria-label="Command record"
          className="divide-y divide-foreground/[0.05] overflow-hidden rounded-xl bg-card ring-1 ring-inset ring-foreground/[0.06]"
        >
          {rows.map((row) => (
            <RunRow key={row.id} row={row} />
          ))}
        </ul>
      )}
    </section>
  )
}

function RunRow({ row }: { row: CommandRun }) {
  const outcome = OUTCOMES[row.outcome] ?? row.outcome
  const facts = [
    row.exit_code === null ? '' : `exit ${row.exit_code}`,
    durationLabel(row.duration_ms),
    levelLabel(row.level),
    `approved by: ${approverLabel(row.approved_by)}`,
    engineLabel(row.engine),
    row.conversation_id === null ? '' : `chat ${row.conversation_id}`,
  ].filter(Boolean)
  return (
    <li className="px-3.5 py-2.5">
      <div className="flex items-baseline justify-between gap-2">
        <code dir="ltr" className="min-w-0 font-mono text-[12px] break-all text-foreground">
          {row.command}
        </code>
        <span
          className={cn(
            'shrink-0 text-[12px] font-medium',
            row.outcome === 'ran' ? 'text-muted-foreground' : 'text-destructive'
          )}
        >
          {outcome}
        </span>
      </div>
      <p className="mt-0.5 text-[12px] text-muted-foreground">{facts.join(' · ')}</p>
      <p className="text-[12px] text-muted-foreground">
        <span dir="ltr" className="font-mono break-all">
          {row.folder}
        </span>
        {row.started_at ? ` · ${formatRelative(row.started_at)}` : null}
      </p>
    </li>
  )
}
