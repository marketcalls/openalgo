/**
 * What an import would bring, as the server planned it: for each bot of the
 * file, where it goes and what it adds, merges and skips; the uploaded skills,
 * connectors and settings; and what could not come. Then, after the import,
 * what came.
 */

import { useId } from 'react'
import type {
  TransferBotReview,
  TransferChoices,
  TransferResult,
  TransferReview,
  TransferTarget,
} from '@/api/agentTransfer'
import { Checkbox } from '@/components/ui/checkbox'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import {
  COUNT_LABELS,
  COUNT_ORDER,
  counted,
  countLine,
  switchesLeftOff,
  TAKE_NAMES,
  takeNames,
  targetFrom,
  targetValue,
} from '@/lib/agent/transfer'
import { BotAvatar } from '../BotAvatar'

const SOURCE_KINDS: Record<TransferReview['kind'], string> = {
  openalgo: 'An OpenAlgo agent file',
  bot_file: 'A bot file from an earlier OpenAlgo',
  assistant: 'An export from another assistant',
  skills: 'Agent Skills',
}

export interface TransferReviewProps {
  review: TransferReview
  choices: TransferChoices
  onChoices: (choices: TransferChoices) => void
}

export function TransferReviewView({ review, choices, onChoices }: TransferReviewProps) {
  const choose = (key: string, target: TransferTarget) =>
    onChoices({ ...choices, bots: { ...(choices.bots ?? {}), [key]: target } })
  const take = (key: string, taken: boolean) =>
    onChoices({ ...choices, take: { ...(choices.take ?? {}), [key]: taken } })
  const takeNote = (key: string, line: string, taken: boolean) => {
    const ticked = (choices.notes?.[key] ?? []).filter((item) => item !== line)
    onChoices({
      ...choices,
      notes: { ...(choices.notes ?? {}), [key]: taken ? [...ticked, line] : ticked },
    })
  }
  const useConnector = (key: string, taken: boolean) =>
    onChoices({ ...choices, connectors: { ...(choices.connectors ?? {}), [key]: taken } })

  return (
    <div className="space-y-4 text-sm">
      <div className="space-y-1">
        <p>
          {SOURCE_KINDS[review.kind]}: <span className="font-medium">{review.label}</span>
        </p>
        {review.imported_before ? (
          <p className="text-xs text-muted-foreground">
            You imported this file before. Each bot still comes in as a new bot unless you choose
            the bot it went into, where only what is new is added.
          </p>
        ) : null}
        {review.nothing_new ? (
          <output className="block text-xs text-muted-foreground">
            Everything in this file is already here, so importing it adds nothing.
          </output>
        ) : null}
      </div>

      {review.bots.map((bot) => (
        <BotReview
          key={bot.key}
          bot={bot}
          onTarget={(target) => choose(bot.key, target)}
          taken={choices.take?.[bot.key] === true}
          onTake={(taken) => take(bot.key, taken)}
          onTakeNote={(line, taken) => takeNote(bot.key, line, taken)}
        />
      ))}

      <PackReview review={review} />
      <ConnectorReview review={review} onUse={useConnector} />
      <SettingsReview review={review} choices={choices} onChoices={onChoices} />

      {review.notes.length > 0 ? (
        <section aria-label="Left out" className="space-y-1">
          <h3 className="text-xs font-medium text-muted-foreground">Left out or changed</h3>
          <ul className="list-disc space-y-0.5 pl-5 text-xs text-muted-foreground">
            {review.notes.map((note) => (
              <li key={note}>{note}</li>
            ))}
          </ul>
        </section>
      ) : null}

      <p className="text-xs text-muted-foreground">
        Everything arrives switched off: bots may not trade, skills are off, routines and watches
        are paused, and connectors need their keys again. Every text is kept as notes and rules,
        never as orders to act on.
      </p>
    </div>
  )
}

function BotReview({
  bot,
  onTarget,
  taken,
  onTake,
  onTakeNote,
}: {
  bot: TransferBotReview
  onTarget: (target: TransferTarget) => void
  taken: boolean
  onTake: (taken: boolean) => void
  onTakeNote: (line: string, taken: boolean) => void
}) {
  const earlier = bot.targets.find((option) => bot.earlier !== null && option.value === bot.earlier)
  const selectId = useId()
  const lines = COUNT_ORDER.map((kind) => countLine(kind, bot.counts[kind])).filter(
    (line): line is string => line !== null
  )
  const leftOff = switchesLeftOff(bot)
  return (
    <section
      aria-label={`Bot ${bot.name}`}
      className="space-y-3 rounded-lg border border-border px-3 py-3"
    >
      <div className="flex items-center gap-3">
        <BotAvatar
          color={bot.profile.color}
          faceColor={bot.profile.face_color}
          shape={bot.profile.shape}
          size={36}
          labelled={false}
        />
        <div className="min-w-0 flex-1">
          <p className="truncate font-medium">{bot.name}</p>
          {bot.profile.description ? (
            <p className="truncate text-xs text-muted-foreground">{bot.profile.description}</p>
          ) : null}
        </div>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <label htmlFor={selectId} className="text-xs text-muted-foreground">
          Goes into
        </label>
        <Select
          value={targetValue(bot.target)}
          onValueChange={(value) => onTarget(targetFrom(value))}
        >
          <SelectTrigger id={selectId} size="sm" className="min-w-44">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {bot.targets.map((option) => (
              <SelectItem key={targetValue(option.value)} value={targetValue(option.value)}>
                {option.value === 'new' ? option.label : `${option.label} (merge)`}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
      {earlier && bot.target !== bot.earlier ? (
        <p className="text-xs text-muted-foreground">Last time it went into {earlier.label}.</p>
      ) : null}
      {lines.length > 0 ? (
        <ul className="space-y-0.5 text-xs">
          {lines.map((line) => (
            <li key={line}>{line}</li>
          ))}
          {bot.archive_lines > 0 ? (
            <li>{counted(bot.archive_lines, ['line', 'lines'])} for its memory archive</li>
          ) : null}
        </ul>
      ) : (
        <p className="text-xs text-muted-foreground">Nothing new for this bot.</p>
      )}
      {bot.target !== 'new' && bot.offers.length > 0 ? (
        <TakeOffer bot={bot} taken={taken} onTake={onTake} />
      ) : null}
      {bot.note_offers.length > 0 ? <NoteOffers bot={bot} onTakeNote={onTakeNote} /> : null}
      {bot.renamed.map((rename) => (
        <p key={`${rename.what}-${rename.from}`} className="text-xs">
          The {rename.what} {rename.from} is already taken here, so it comes in as {rename.to}.
        </p>
      ))}
      {leftOff.length > 0 ? (
        <p className="text-xs text-muted-foreground">
          In the file {leftOff.join(' and ')}. Here that stays off: turn it on yourself once you
          have read it.
        </p>
      ) : null}
      {bot.notes.map((note) => (
        <p key={note} className="text-xs text-muted-foreground">
          {note}
        </p>
      ))}
      {bot.target === 'new' && bot.profile.instructions ? (
        <details className="text-xs">
          <summary className="cursor-pointer text-muted-foreground">Read its instructions</summary>
          <p className="mt-1.5 max-h-40 overflow-y-auto whitespace-pre-wrap rounded-md bg-muted/60 px-2 py-1.5">
            {bot.profile.instructions}
          </p>
        </details>
      ) : null}
    </section>
  )
}

function TakeOffer({
  bot,
  taken,
  onTake,
}: {
  bot: TransferBotReview
  taken: boolean
  onTake: (taken: boolean) => void
}) {
  const checkboxId = useId()
  const named = takeNames(bot.offers)
  return (
    <div className="space-y-2 text-xs">
      {bot.offers.map((field) => (
        <div key={field} className="space-y-1">
          <p className="text-muted-foreground">The file's {TAKE_NAMES[field]}</p>
          <p className="max-h-40 overflow-y-auto whitespace-pre-wrap rounded-md bg-muted/60 px-2 py-1.5">
            {bot.profile[field]}
          </p>
        </div>
      ))}
      <div className="flex items-start gap-2.5">
        <Checkbox
          id={checkboxId}
          checked={taken}
          onCheckedChange={(checked) => onTake(checked === true)}
          className="mt-0.5"
        />
        <label htmlFor={checkboxId} className="leading-5">
          Use the file's {named} in {bot.target_name}
          <span className="block text-muted-foreground">
            Its own stay in its History, where you can bring them back.
          </span>
        </label>
      </div>
    </div>
  )
}

function NoteOffers({
  bot,
  onTakeNote,
}: {
  bot: TransferBotReview
  onTakeNote: (line: string, taken: boolean) => void
}) {
  const groupId = useId()
  const takes = new Set(bot.note_takes)
  return (
    <fieldset className="space-y-1.5 text-xs">
      <legend className="text-muted-foreground">
        The file's notes go to {bot.target_name}'s memory archive. Tick one to add it to its notes,
        which it reads in every chat.
      </legend>
      {bot.note_offers.map((line, index) => (
        <div key={line} className="flex items-start gap-2.5">
          <Checkbox
            id={`${groupId}-${index}`}
            checked={takes.has(line)}
            onCheckedChange={(checked) => onTakeNote(line, checked === true)}
            className="mt-0.5"
          />
          <label htmlFor={`${groupId}-${index}`} className="whitespace-pre-wrap break-words">
            {line}
          </label>
        </div>
      ))}
    </fieldset>
  )
}

function PackReview({ review }: { review: TransferReview }) {
  const { added, skipped, renamed } = review.packs
  if (added.length + skipped.length === 0) return null
  return (
    <section aria-label="Uploaded skills" className="space-y-1 text-xs">
      <h3 className="font-medium">Uploaded skills</h3>
      {added.length > 0 ? (
        <p>
          {added.join(', ')} {added.length === 1 ? 'comes' : 'come'} in, off for every bot.
        </p>
      ) : null}
      {renamed.map((rename) => (
        <p key={rename.from}>
          {rename.from} is already taken here, so it comes in as {rename.to}.
        </p>
      ))}
      {skipped.length > 0 ? (
        <p className="text-muted-foreground">Already here: {skipped.join(', ')}.</p>
      ) : null}
    </section>
  )
}

function ConnectorReview({
  review,
  onUse,
}: {
  review: TransferReview
  onUse: (key: string, taken: boolean) => void
}) {
  const groupId = useId()
  const { added, offered } = review.connectors
  if (added.length + offered.length === 0) return null
  return (
    <section aria-label="Connectors" className="space-y-1 text-xs">
      <h3 className="font-medium">Connectors</h3>
      {added.length > 0 ? (
        <p>
          {added.join(', ')}: set {added.length === 1 ? 'it' : 'them'} up again. A connector comes
          without its key, switched off, and needs a test before the agent uses it.
        </p>
      ) : null}
      {offered.map((offer, index) => (
        <div key={offer.key} className="flex items-start gap-2.5">
          <Checkbox
            id={`${groupId}-${index}`}
            checked={offer.taken}
            onCheckedChange={(checked) => onUse(offer.key, checked === true)}
            className="mt-0.5"
          />
          <label htmlFor={`${groupId}-${index}`} className="leading-5">
            Use your connector {offer.title}
            {offer.host ? ` (${offer.host})` : ''}
            <span className="block text-muted-foreground">
              The new bots of this file get it, with its address and key, only if you tick it.
            </span>
          </label>
        </div>
      ))}
    </section>
  )
}

function shownValue(value: unknown): string {
  if (Array.isArray(value)) return value.length === 0 ? 'none' : value.join(', ')
  if (typeof value === 'boolean') return value ? 'on' : 'off'
  if (value === null || value === undefined || value === '') return 'empty'
  return String(value)
}

function SettingsReview({ review, choices, onChoices }: TransferReviewProps) {
  const checkboxId = useId()
  if (review.settings.length === 0) return null
  const offered = review.settings.filter((row) => row.offered)
  const shown = review.settings.filter((row) => !row.offered)
  return (
    <section aria-label="Settings" className="space-y-2 text-xs">
      <h3 className="font-medium">Settings</h3>
      {offered.length > 0 ? (
        <div className="flex items-start gap-2.5">
          <Checkbox
            id={checkboxId}
            checked={choices.settings === true}
            onCheckedChange={(checked) => onChoices({ ...choices, settings: checked === true })}
            className="mt-0.5"
          />
          <label htmlFor={checkboxId} className="leading-5">
            Apply the settings that keep the agent as safe or safer
            <span className="block text-muted-foreground">
              {offered.map((row) => `${row.key}: ${shownValue(row.value)}`).join('; ')}
            </span>
          </label>
        </div>
      ) : null}
      {shown.length > 0 ? (
        <ul className="space-y-0.5 text-muted-foreground">
          {shown.map((row) => (
            <li key={row.key}>
              {row.key} is {shownValue(row.value)} in the file and stays {shownValue(row.here)}{' '}
              here. {row.reason}
            </li>
          ))}
        </ul>
      ) : null}
    </section>
  )
}

export function TransferResultView({ result }: { result: TransferResult }) {
  return (
    <output className="block space-y-3 text-sm">
      <p>Imported from {result.label}.</p>
      <ul className="space-y-2">
        {result.bots.map((bot) => {
          const parts = COUNT_ORDER.filter((kind) => bot.counts[kind] > 0).map((kind) =>
            counted(bot.counts[kind], COUNT_LABELS[kind])
          )
          return (
            <li key={bot.key} className="text-xs">
              <span className="font-medium">{bot.name}</span>
              {bot.new ? ' (new bot)' : ''}: {parts.length > 0 ? parts.join(', ') : 'nothing new'}
            </li>
          )
        })}
      </ul>
      {result.packs.length > 0 ? (
        <p className="text-xs">Uploaded skills, off for every bot: {result.packs.join(', ')}.</p>
      ) : null}
      {result.connectors.length > 0 ? (
        <p className="text-xs">
          Connectors to set up again in Connectors: {result.connectors.join(', ')}.
        </p>
      ) : null}
      {result.settings.length > 0 ? (
        <p className="text-xs">Settings applied: {result.settings.join(', ')}.</p>
      ) : null}
      <p className="text-xs text-muted-foreground">
        Turn on what you want in each bot's settings: trading, skills, routines and watches.
      </p>
    </output>
  )
}
