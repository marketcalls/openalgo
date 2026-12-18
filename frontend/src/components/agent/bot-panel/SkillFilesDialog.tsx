import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { agentErrorMessage } from '@/api/agent'
import { getUploadedSkill, skillQueryKeys } from '@/api/agentSkills'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Skeleton } from '@/components/ui/skeleton'
import { cn } from '@/lib/utils'

/** The files of an uploaded skill, read-only, one at a time. */
export function SkillFilesDialog({ name, onClose }: { name: string | null; onClose: () => void }) {
  return (
    <Dialog open={name !== null} onOpenChange={(open) => (open ? undefined : onClose())}>
      <DialogContent className="max-w-2xl">
        {name ? <Files key={name} name={name} /> : null}
      </DialogContent>
    </Dialog>
  )
}

function Files({ name }: { name: string }) {
  const skill = useQuery({
    queryKey: skillQueryKeys.uploaded(name),
    queryFn: () => getUploadedSkill(name),
    staleTime: 0,
  })
  const [chosen, setChosen] = useState<string | null>(null)
  const paths = skill.data?.paths ?? []
  const shown = chosen ?? paths[0] ?? null
  return (
    <>
      <DialogHeader>
        <DialogTitle>{name}</DialogTitle>
        <DialogDescription>
          {skill.data
            ? `${paths.length} file${paths.length === 1 ? '' : 's'}, ${skill.data.size.toLocaleString('en-IN')} bytes. Text only: nothing in it runs.`
            : 'The files of this skill.'}
        </DialogDescription>
      </DialogHeader>
      {skill.isPending ? <Skeleton className="h-64 w-full" /> : null}
      {skill.error ? (
        <p role="alert" className="text-sm text-destructive">
          {agentErrorMessage(skill.error, 'Could not read the skill')}
        </p>
      ) : null}
      {skill.data ? (
        <div className="flex min-h-0 flex-col gap-2 sm:flex-row">
          <ul aria-label="Files" className="flex shrink-0 flex-wrap gap-1 sm:w-48 sm:flex-col">
            {paths.map((path) => (
              <li key={path}>
                <Button
                  type="button"
                  size="sm"
                  variant="ghost"
                  aria-current={path === shown ? 'true' : undefined}
                  className={cn(
                    'h-8 max-w-full justify-start truncate font-mono text-[12px]',
                    path === shown && 'bg-accent'
                  )}
                  title={path}
                  onClick={() => setChosen(path)}
                >
                  {path}
                </Button>
              </li>
            ))}
          </ul>
          <figure aria-label={shown ?? 'File'} className="m-0 min-w-0 flex-1">
            <pre className="max-h-[60vh] overflow-auto whitespace-pre-wrap break-words rounded-md border border-border bg-muted/40 p-3 font-mono text-[12px]">
              {shown ? skill.data.files[shown] : ''}
            </pre>
          </figure>
        </div>
      ) : null}
    </>
  )
}
