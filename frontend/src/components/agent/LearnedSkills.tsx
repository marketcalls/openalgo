/**
 * The skills a bot learned, in its memory sheet: the trader's rules for each
 * kind of task, with Delete on each and Undo on the latest change, so a skill
 * the bot wrote or changed can be taken back.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Undo2 } from 'lucide-react'
import { useState } from 'react'
import {
  agentErrorMessage,
  agentQueryKeys,
  type BotSkillChange,
  deleteBotSkill,
  getBotSkillChanges,
  getBotSkills,
  type LearnedSkill,
  type MemoryOwner,
  undoBotSkillChange,
} from '@/api/agent'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { changeActor } from '@/lib/agent/memory'
import { formatRelative } from '@/lib/agent/relativeTime'

export function LearnedSkills({ owner }: { owner: MemoryOwner }) {
  const client = useQueryClient()
  const skills = useQuery({
    queryKey: agentQueryKeys.botSkills(owner),
    queryFn: () => getBotSkills(owner),
    staleTime: 0,
  })
  const changes = useQuery({
    queryKey: agentQueryKeys.botSkillChanges(owner),
    queryFn: () => getBotSkillChanges(owner),
    staleTime: 0,
  })
  const remove = useMutation({
    mutationFn: (skill: LearnedSkill) => deleteBotSkill(owner, skill.name, skill.revision),
    onSuccess: () => client.invalidateQueries({ queryKey: agentQueryKeys.botSkills(owner) }),
  })
  const undo = useMutation({
    mutationFn: (change: BotSkillChange) => undoBotSkillChange(owner, change.id),
    onSuccess: () => client.invalidateQueries({ queryKey: agentQueryKeys.botSkills(owner) }),
  })
  const busy = remove.isPending || undo.isPending
  const failure = failureOf(skills.error ?? changes.error, remove.error, undo.error)

  return (
    <section aria-label="Skills" className="space-y-2">
      <h3 className="text-sm font-medium">Skills</h3>
      <p className="text-[11px] text-muted-foreground">
        How you want each kind of task done, kept by the bot in your words when you tell it. It
        reads a skill before the task it covers.
      </p>
      <SkillList skills={skills.data} busy={busy} onDelete={(skill) => remove.mutate(skill)} />
      {(changes.data?.length ?? 0) > 0 && (
        <SkillChanges
          changes={changes.data ?? []}
          busy={busy}
          onUndo={(change) => undo.mutate(change)}
        />
      )}
      {failure && (
        <p role="alert" className="text-xs text-destructive">
          {failure}
        </p>
      )}
    </section>
  )
}

function failureOf(read: unknown, removed: unknown, undone: unknown): string | null {
  if (read) return agentErrorMessage(read, 'Could not read the skills')
  if (removed) return agentErrorMessage(removed, 'Could not delete the skill')
  if (undone) return agentErrorMessage(undone, 'Could not undo the change')
  return null
}

interface SkillListProps {
  skills: LearnedSkill[] | undefined
  busy: boolean
  onDelete: (skill: LearnedSkill) => void
}

function SkillList({ skills, busy, onDelete }: SkillListProps) {
  if (skills === undefined) return <Skeleton className="h-10 w-full" />
  if (skills.length === 0) {
    return <p className="text-[11px] text-muted-foreground">No skills yet.</p>
  }
  return (
    <ul className="space-y-1.5">
      {skills.map((skill) => (
        <SkillRow key={skill.name} skill={skill} busy={busy} onDelete={onDelete} />
      ))}
    </ul>
  )
}

interface SkillRowProps {
  skill: LearnedSkill
  busy: boolean
  onDelete: (skill: LearnedSkill) => void
}

function SkillRow({ skill, busy, onDelete }: SkillRowProps) {
  const [open, setOpen] = useState(false)
  return (
    <li className="text-xs">
      <div className="flex items-start gap-2">
        <div className="min-w-0 flex-1">
          <p className="break-words font-medium">
            {skill.name}
            {skill.enabled ? null : (
              <span className="ml-1.5 font-normal text-muted-foreground">Off</span>
            )}
          </p>
          <p className="break-words text-[11px] text-muted-foreground">{skill.description}</p>
        </div>
        <Button
          type="button"
          size="sm"
          variant="ghost"
          aria-expanded={open}
          aria-label={`${open ? 'Hide' : 'Show'} ${skill.name}`}
          onClick={() => setOpen((shown) => !shown)}
        >
          {open ? 'Hide' : 'Show'}
        </Button>
        <Button
          type="button"
          size="sm"
          variant="ghost"
          className="text-destructive hover:text-destructive"
          aria-label={`Delete ${skill.name}`}
          disabled={busy}
          onClick={() => onDelete(skill)}
        >
          Delete
        </Button>
      </div>
      {open && (
        <p className="mt-1.5 max-h-48 overflow-y-auto whitespace-pre-wrap break-words rounded-md border border-border bg-muted/40 p-2 font-mono text-[11px]">
          {skill.body}
        </p>
      )}
    </li>
  )
}

interface SkillChangesProps {
  changes: BotSkillChange[]
  busy: boolean
  onUndo: (change: BotSkillChange) => void
}

function SkillChanges({ changes, busy, onUndo }: SkillChangesProps) {
  const [latest] = changes
  return (
    <ul aria-label="Skill changes" className="space-y-1.5 border-t border-border pt-2">
      {changes.map((change) => (
        <li key={change.id} className="flex items-start gap-2 text-xs">
          <div className="min-w-0 flex-1">
            <p className="break-words">{change.summary}</p>
            <p className="text-[11px] text-muted-foreground">
              {changeActor(change)}, {formatRelative(change.at)}
            </p>
          </div>
          {change.id === latest.id && (
            <Button
              type="button"
              size="sm"
              variant="ghost"
              disabled={busy}
              onClick={() => onUndo(change)}
            >
              <Undo2 className="h-3.5 w-3.5" aria-hidden />
              Undo
            </Button>
          )}
        </li>
      ))}
    </ul>
  )
}
