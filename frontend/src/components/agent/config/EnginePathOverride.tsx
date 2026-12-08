import { useMutation, useQueryClient } from '@tanstack/react-query'
import { type FormEvent, useId, useState } from 'react'
import {
  type EngineSnapshot,
  engineErrorMessage,
  engineQueryKeys,
  updateEngine,
} from '@/api/agentEngines'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'

export function EnginePathOverride({ engine }: { engine: EngineSnapshot }) {
  const queryClient = useQueryClient()
  const inputId = useId()
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState('')
  const [error, setError] = useState<string | null>(null)

  const save = useMutation({
    mutationFn: (cliPath: string | null) => updateEngine(engine.kind, { cli_path: cliPath }),
    onMutate: () => setError(null),
    onSuccess: () => {
      setEditing(false)
      void queryClient.invalidateQueries({ queryKey: engineQueryKeys.list() })
    },
    onError: (cause) =>
      setError(
        engineErrorMessage(cause, `OpenAlgo could not use that program for ${engine.title}.`)
      ),
  })

  const otherCopies = engine.candidates.filter((candidate) => candidate !== engine.path)

  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const value = draft.trim()
    save.mutate(value === '' ? null : value)
  }

  return (
    <div className="space-y-2">
      {otherCopies.length > 0 ? (
        <div className="space-y-1">
          <p className="text-xs text-muted-foreground">
            {engine.cli_path
              ? 'The automatic search also found:'
              : `${engine.candidates.length} copies found. OpenAlgo uses the first one unless you choose another.`}
          </p>
          <ul className="space-y-1">
            {otherCopies.map((candidate) => (
              <li key={candidate} className="flex flex-wrap items-center gap-2">
                <span className="min-w-0 font-mono text-xs break-all">{candidate}</span>
                <Button
                  type="button"
                  size="sm"
                  variant="ghost"
                  disabled={save.isPending}
                  onClick={() => save.mutate(candidate)}
                >
                  Use this copy
                </Button>
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {editing ? (
        <form className="space-y-2" onSubmit={submit}>
          <Label htmlFor={inputId} className="text-xs">
            Full path to the {engine.title} program on the machine running OpenAlgo
          </Label>
          <Input
            id={inputId}
            value={draft}
            autoComplete="off"
            spellCheck={false}
            className="font-mono text-xs"
            onChange={(event) => setDraft(event.target.value)}
          />
          <p className="text-xs text-muted-foreground">
            OpenAlgo asks the program for its version before saving, and refuses one that is not{' '}
            {engine.title}. Leave it empty to go back to the automatic search.
          </p>
          <div className="flex flex-wrap gap-2">
            <Button type="submit" size="sm" disabled={save.isPending}>
              {save.isPending ? 'Checking the program' : 'Save path'}
            </Button>
            <Button
              type="button"
              size="sm"
              variant="ghost"
              disabled={save.isPending}
              onClick={() => {
                setEditing(false)
                setError(null)
              }}
            >
              Cancel
            </Button>
          </div>
        </form>
      ) : (
        <div className="flex flex-wrap gap-2">
          <Button
            type="button"
            size="sm"
            variant="ghost"
            onClick={() => {
              setDraft(engine.cli_path ?? engine.path ?? '')
              setError(null)
              setEditing(true)
            }}
          >
            {engine.cli_path || engine.installed ? 'Change program path' : 'Set program path'}
          </Button>
          {engine.cli_path ? (
            <Button
              type="button"
              size="sm"
              variant="ghost"
              disabled={save.isPending}
              onClick={() => save.mutate(null)}
            >
              Use the automatic search
            </Button>
          ) : null}
        </div>
      )}

      {error ? (
        <Alert variant="destructive">
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      ) : null}
    </div>
  )
}
