/**
 * A bot's Skills settings: one switch per skill, what it is for, and what it
 * costs every message while on. Every skill starts off, for every bot. The
 * skills the trader uploaded are managed here too (view, download, replace,
 * delete), and so are the skills the bot learned, each with its own switch.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Download, Eye, MoreHorizontal, RefreshCw, Trash2, Upload } from 'lucide-react'
import { useRef, useState } from 'react'
import {
  agentErrorMessage,
  agentQueryKeys,
  getBotSkills,
  type LearnedSkill,
  type MemoryOwner,
} from '@/api/agent'
import {
  deleteUploadedSkill,
  getSkillSwitches,
  replaceSkill,
  type SkillListing,
  type SkillSwitch,
  setSkillsOn,
  skillDownloadPath,
  skillQueryKeys,
  switchLearnedSkill,
  type UploadedSkill,
  uploadSkill,
} from '@/api/agentSkills'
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
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { Skeleton } from '@/components/ui/skeleton'
import { formatRelative } from '@/lib/agent/relativeTime'
import { cn } from '@/lib/utils'
import { SkillFilesDialog } from './SkillFilesDialog'
import { BotSwitch, Card, ROW } from './rows'

const PACK_TYPES = '.zip,.md'

/** "about 230 tokens" */
export function tokenCost(tokens: number): string {
  return `about ${tokens.toLocaleString('en-IN')} token${tokens === 1 ? '' : 's'}`
}

export function SkillsPage({ owner, color }: { owner: MemoryOwner; color: string | null }) {
  const client = useQueryClient()
  const listing = useQuery({
    queryKey: skillQueryKeys.switches(owner),
    queryFn: () => getSkillSwitches(owner),
  })
  const [notice, setNotice] = useState<string | null>(null)
  const store = (next: SkillListing) => client.setQueryData(skillQueryKeys.switches(owner), next)
  const refreshEveryBot = () =>
    client.invalidateQueries({ queryKey: [...agentQueryKeys.bots(), 'skills-on'] })
  const switches = useMutation({
    mutationFn: (names: string[]) => setSkillsOn(owner, names),
    onSuccess: (next) => {
      store(next)
      void client.invalidateQueries({ queryKey: agentQueryKeys.bots() })
    },
  })
  const upload = useMutation({
    mutationFn: ({ file, replacing }: { file: File; replacing: string | null }) =>
      replacing ? replaceSkill(replacing, file) : uploadSkill(file),
    onSuccess: (stored, { replacing }) => {
      setNotice(uploadNotice(stored, replacing))
      void refreshEveryBot()
    },
  })
  const remove = useMutation({
    mutationFn: (name: string) => deleteUploadedSkill(name),
    onSuccess: (_done, name) => {
      setNotice(`Deleted ${name}. It is off for every bot.`)
      void refreshEveryBot()
    },
  })

  const toggle = (skill: SkillSwitch, on: boolean) => {
    const current = (listing.data?.skills ?? []).filter((item) => item.on).map((item) => item.name)
    switches.mutate(on ? [...current, skill.name] : current.filter((name) => name !== skill.name))
  }
  const failure = switches.error ?? upload.error ?? remove.error

  return (
    <div className="space-y-1">
      <p className="mx-1 text-[13px] text-muted-foreground">
        Each skill on adds its guidance to every message this bot gets. Skills start off; turn on
        the ones you use.
      </p>
      <UploadButton
        busy={upload.isPending}
        onFile={(file) => {
          setNotice(null)
          upload.mutate({ file, replacing: null })
        }}
      />
      {failure ? (
        <p role="alert" className="mx-1 text-[12px] text-destructive">
          {agentErrorMessage(failure, 'Could not save that change')}
        </p>
      ) : null}
      {notice ? (
        <output className="mx-1 block text-[12px] text-muted-foreground">{notice}</output>
      ) : null}
      <SkillList
        listing={listing.data}
        loading={listing.isPending}
        error={listing.error}
        color={color}
        busy={switches.isPending}
        onToggle={toggle}
        onReplace={(name, file) => {
          setNotice(null)
          upload.mutate({ file, replacing: name })
        }}
        onDelete={(name) => remove.mutateAsync(name)}
        onRetry={() => void listing.refetch()}
      />
      <LearnedSkillSwitches owner={owner} color={color} />
    </div>
  )
}

function uploadNotice(stored: UploadedSkill, replacing: string | null): string {
  if (!replacing) return `Uploaded ${stored.name}. It is off for every bot until you turn it on.`
  return stored.changed
    ? `Replaced ${stored.name}: its content changed. Each bot keeps its switch.`
    : `Replaced ${stored.name}: the content is the same as before.`
}

function UploadButton({ busy, onFile }: { busy: boolean; onFile: (file: File) => void }) {
  const input = useRef<HTMLInputElement>(null)
  return (
    <div className="flex items-center justify-between gap-2 px-1 pt-2">
      <span className="text-[12px] text-muted-foreground">
        A .zip of a skill folder, or a SKILL.md
      </span>
      <Button
        type="button"
        size="sm"
        variant="outline"
        disabled={busy}
        onClick={() => input.current?.click()}
      >
        <Upload className="size-4" aria-hidden />
        {busy ? 'Uploading' : 'Upload skill'}
      </Button>
      <input
        ref={input}
        type="file"
        accept={PACK_TYPES}
        aria-label="Skill file"
        className="hidden"
        onChange={(event) => {
          const file = event.target.files?.[0]
          event.target.value = ''
          if (file) onFile(file)
        }}
      />
    </div>
  )
}

interface SkillListProps {
  listing: SkillListing | undefined
  loading: boolean
  error: unknown
  color: string | null
  busy: boolean
  onToggle: (skill: SkillSwitch, on: boolean) => void
  onReplace: (name: string, file: File) => void
  onDelete: (name: string) => Promise<void>
  onRetry: () => void
}

function SkillList({
  listing,
  loading,
  error,
  color,
  busy,
  onToggle,
  onReplace,
  onDelete,
  onRetry,
}: SkillListProps) {
  if (loading) {
    return (
      <Card>
        <Skeleton className="m-3.5 h-14" />
        <Skeleton className="m-3.5 h-14" />
      </Card>
    )
  }
  if (error || !listing) {
    return (
      <Card>
        <div className={cn(ROW, 'flex-col items-start gap-2')}>
          <p role="alert" className="text-[13px] text-destructive">
            {agentErrorMessage(error, 'Could not read the skills')}. Try again.
          </p>
          <Button type="button" size="sm" variant="outline" onClick={onRetry}>
            Retry
          </Button>
        </div>
      </Card>
    )
  }
  const anyOn = listing.skills.some((skill) => skill.on)
  return (
    <Card
      label={
        <span>
          Skills{' '}
          <span className="font-normal">
            {anyOn
              ? `, ${tokenCost(listing.tokens_on)} a message`
              : `, none on, ${tokenCost(0)} a message`}
          </span>
        </span>
      }
    >
      {listing.skills.map((skill) => (
        <SkillRow
          key={skill.name}
          skill={skill}
          color={color}
          busy={busy}
          onToggle={onToggle}
          onReplace={onReplace}
          onDelete={onDelete}
        />
      ))}
      <p className="px-3.5 py-2.5 text-[12px] text-muted-foreground">
        The first skill on also adds {tokenCost(listing.base_tokens)} for the tools that read
        skills. A skill that is off costs only its name.
      </p>
    </Card>
  )
}

interface SkillRowProps {
  skill: SkillSwitch
  color: string | null
  busy: boolean
  onToggle: (skill: SkillSwitch, on: boolean) => void
  onReplace: (name: string, file: File) => void
  onDelete: (name: string) => Promise<void>
}

function SkillRow({ skill, color, busy, onToggle, onReplace, onDelete }: SkillRowProps) {
  const uploaded = skill.source === 'uploaded'
  return (
    <div className={cn(ROW, 'items-start')} data-skill={skill.name}>
      <span className="min-w-0 flex-1">
        <span className="flex flex-wrap items-center gap-1.5">
          <span className="text-[14px] font-medium">{skill.title}</span>
          {uploaded ? <Badge variant="secondary">Uploaded</Badge> : null}
        </span>
        <span
          className="mt-px block line-clamp-2 text-[13px] leading-[1.35] text-muted-foreground"
          title={skill.description}
        >
          {skill.description}
        </span>
        <span className="mt-0.5 block text-[12px] text-muted-foreground tabular-nums">
          {skill.readable ? `${tokenCost(skill.tokens)} a message while on` : 'Cannot be read'}
          {uploaded && skill.uploaded_at ? `, uploaded ${formatRelative(skill.uploaded_at)}` : ''}
          {uploaded && (skill.revision ?? 1) > 1 ? `, version ${skill.revision}` : ''}
        </span>
      </span>
      {uploaded ? (
        <UploadedActions skill={skill} onReplace={onReplace} onDelete={onDelete} />
      ) : null}
      <BotSwitch
        tint={color}
        checked={skill.on}
        disabled={busy || (!skill.readable && !skill.on)}
        aria-label={`${skill.title} skill`}
        onCheckedChange={(on) => onToggle(skill, on)}
        className="mt-0.5 shrink-0 disabled:cursor-not-allowed"
      />
    </div>
  )
}

function UploadedActions({
  skill,
  onReplace,
  onDelete,
}: {
  skill: SkillSwitch
  onReplace: (name: string, file: File) => void
  onDelete: (name: string) => Promise<void>
}) {
  const input = useRef<HTMLInputElement>(null)
  const [viewing, setViewing] = useState(false)
  const [deleting, setDeleting] = useState(false)
  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button
            type="button"
            size="icon-sm"
            variant="ghost"
            aria-label={`More for ${skill.title}`}
            className="-my-1 shrink-0"
          >
            <MoreHorizontal className="size-4" aria-hidden />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end">
          <DropdownMenuItem onSelect={() => setViewing(true)}>
            <Eye className="size-4" aria-hidden />
            View files
          </DropdownMenuItem>
          <DropdownMenuItem asChild>
            <a href={skillDownloadPath(skill.name)} download={`${skill.name}.zip`}>
              <Download className="size-4" aria-hidden />
              Download
            </a>
          </DropdownMenuItem>
          <DropdownMenuItem onSelect={() => input.current?.click()}>
            <RefreshCw className="size-4" aria-hidden />
            Replace
          </DropdownMenuItem>
          <DropdownMenuItem
            onSelect={() => setDeleting(true)}
            className="text-destructive focus:text-destructive"
          >
            <Trash2 className="size-4" aria-hidden />
            Delete
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
      <input
        ref={input}
        type="file"
        accept={PACK_TYPES}
        aria-label={`New file for ${skill.title}`}
        className="hidden"
        onChange={(event) => {
          const file = event.target.files?.[0]
          event.target.value = ''
          if (file) onReplace(skill.name, file)
        }}
      />
      <SkillFilesDialog name={viewing ? skill.name : null} onClose={() => setViewing(false)} />
      <DeleteSkillDialog
        name={deleting ? skill.name : null}
        onClose={() => setDeleting(false)}
        onDelete={onDelete}
      />
    </>
  )
}

function DeleteSkillDialog({
  name,
  onClose,
  onDelete,
}: {
  name: string | null
  onClose: () => void
  onDelete: (name: string) => Promise<void>
}) {
  const [busy, setBusy] = useState(false)
  return (
    <AlertDialog
      open={name !== null}
      onOpenChange={(open) => {
        if (!open && !busy) onClose()
      }}
    >
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>Delete {name}?</AlertDialogTitle>
          <AlertDialogDescription>
            It goes off for every bot that has it on, and its files are removed from OpenAlgo.
            Download it first to keep a copy.
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel disabled={busy}>Cancel</AlertDialogCancel>
          <AlertDialogAction
            disabled={busy}
            className="bg-destructive text-white hover:bg-destructive/90"
            onClick={(event) => {
              event.preventDefault()
              if (!name) return
              setBusy(true)
              onDelete(name)
                .then(onClose)
                .catch(() => onClose())
                .finally(() => setBusy(false))
            }}
          >
            Delete skill
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}

function LearnedSkillSwitches({ owner, color }: { owner: MemoryOwner; color: string | null }) {
  const client = useQueryClient()
  const learned = useQuery({
    queryKey: agentQueryKeys.botSkills(owner),
    queryFn: () => getBotSkills(owner),
  })
  const toggle = useMutation({
    mutationFn: ({ skill, enabled }: { skill: LearnedSkill; enabled: boolean }) =>
      switchLearnedSkill(owner, skill.name, enabled),
    onSuccess: (next) => client.setQueryData(agentQueryKeys.botSkills(owner), next),
  })
  if (learned.isPending) {
    return (
      <Card label="Learned from you">
        <Skeleton className="m-3.5 h-10" />
      </Card>
    )
  }
  const skills = learned.data ?? []
  return (
    <Card label="Learned from you">
      {learned.error ? (
        <p role="alert" className={cn(ROW, 'text-[13px] text-destructive')}>
          {agentErrorMessage(learned.error, 'Could not read the learned skills')}
        </p>
      ) : skills.length === 0 ? (
        <p className={cn(ROW, 'text-[13px] text-muted-foreground')}>
          None yet. Tell the bot how you want a kind of task done and it keeps a skill here.
        </p>
      ) : (
        skills.map((skill) => (
          <div key={skill.name} className={cn(ROW, 'items-start')}>
            <span className="min-w-0 flex-1">
              <span className="block text-[14px] font-medium break-words">{skill.name}</span>
              <span className="mt-px block line-clamp-2 text-[13px] leading-[1.35] text-muted-foreground">
                {skill.description}
              </span>
            </span>
            <BotSwitch
              tint={color}
              checked={skill.enabled}
              disabled={toggle.isPending}
              aria-label={`${skill.name} learned skill`}
              onCheckedChange={(enabled) => toggle.mutate({ skill, enabled })}
              className="mt-0.5 shrink-0 disabled:cursor-not-allowed"
            />
          </div>
        ))
      )}
      {toggle.error ? (
        <p role="alert" className="px-3.5 py-2 text-[12px] text-destructive">
          {agentErrorMessage(toggle.error, 'Could not switch the skill')}
        </p>
      ) : null}
      {skills.length > 0 ? (
        <p className="px-3.5 py-2.5 text-[12px] text-muted-foreground">
          An off skill is kept but not read. Change or delete it in Memory.
        </p>
      ) : null}
    </Card>
  )
}
