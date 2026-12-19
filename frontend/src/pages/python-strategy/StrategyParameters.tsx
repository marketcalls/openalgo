import { useMutation, useQuery } from '@tanstack/react-query'
import { Plus, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { pythonStrategyApi } from '@/api/python-strategy'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { type ParameterRow, type PythonStrategy, toParameters } from '@/types/python-strategy'
import { showToast } from '@/utils/toast'

export function ParameterFields({
  rows,
  onChange,
}: {
  rows: ParameterRow[]
  onChange: (rows: ParameterRow[]) => void
}) {
  const update = (row: ParameterRow) =>
    onChange(rows.map((entry) => (entry.id === row.id ? row : entry)))

  return (
    <div className="space-y-3">
      <p className="text-sm text-muted-foreground">
        Read values with <code>os.getenv("LOT_SIZE")</code>. Values are saved as plain text. Keep
        passwords and API keys out of this form.
      </p>
      {rows.length > 0 && (
        <div className="grid grid-cols-[minmax(0,1fr)_minmax(0,1fr)_2rem] items-center gap-2">
          <span className="text-xs font-medium text-muted-foreground">Name</span>
          <span className="col-span-2 text-xs font-medium text-muted-foreground">Value</span>
          {rows.map((row, index) => (
            <div key={row.id} className="contents">
              <Input
                aria-label={`Parameter name ${index + 1}`}
                autoComplete="off"
                spellCheck={false}
                className="font-mono"
                placeholder="LOT_SIZE"
                value={row.name}
                required
                maxLength={64}
                pattern="[A-Za-z_][A-Za-z0-9_]*"
                title="Start with a letter or underscore. Use only letters, digits and underscores."
                onChange={(e) => update({ ...row, name: e.target.value })}
              />
              <Input
                aria-label={`Parameter value ${index + 1}`}
                autoComplete="off"
                spellCheck={false}
                placeholder="25"
                value={row.value}
                onChange={(e) => update({ ...row, value: e.target.value })}
              />
              <Button
                type="button"
                variant="ghost"
                size="icon"
                className="size-8 text-muted-foreground hover:text-destructive"
                aria-label={`Remove parameter ${index + 1}`}
                onClick={() => onChange(rows.filter((entry) => entry.id !== row.id))}
              >
                <Trash2 />
              </Button>
            </div>
          ))}
        </div>
      )}
      <Button
        type="button"
        size="sm"
        variant="outline"
        disabled={rows.length >= 64}
        onClick={() => onChange([...rows, { id: (rows.at(-1)?.id ?? 0) + 1, name: '', value: '' }])}
      >
        <Plus />
        Add parameter
      </Button>
    </div>
  )
}

export function ParametersDialog({
  strategy,
  onClose,
  onSaved,
}: {
  strategy: PythonStrategy
  onClose: () => void
  onSaved: () => void
}) {
  const [draft, setDraft] = useState<ParameterRow[] | null>(null)
  const query = useQuery({
    queryKey: ['python-strategy', strategy.id, 'parameters'],
    queryFn: () => pythonStrategyApi.getEnvVariables(strategy.id),
    gcTime: 0,
    retry: false,
    refetchOnWindowFocus: false,
  })
  const rows =
    draft ?? Object.entries(query.data ?? {}).map(([name, value], id) => ({ id, name, value }))
  const save = useMutation({
    mutationFn: async () => {
      const result = await pythonStrategyApi.saveEnvVariables(strategy.id, toParameters(rows))
      if (result.status !== 'success')
        throw new Error(result.message || 'Could not save parameters.')
    },
    onSuccess: () => {
      showToast.success('Parameters saved for the next start.', 'pythonStrategy')
      onClose()
      onSaved()
    },
  })

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !save.isPending) onClose()
      }}
    >
      <DialogContent
        className="max-h-[90dvh] overflow-y-auto sm:max-w-xl"
        showCloseButton={!save.isPending}
      >
        <DialogHeader>
          <DialogTitle>Environment / Parameters</DialogTitle>
          <DialogDescription className="break-words">
            Changes apply to <strong>{strategy.name}</strong> on its next start. A running strategy
            keeps its current values.
          </DialogDescription>
        </DialogHeader>
        {query.isPending ? (
          <output>Loading parameters…</output>
        ) : query.isError ? (
          <div className="space-y-3">
            <p role="alert" className="text-sm text-destructive">
              {query.error.message}
            </p>
            <Button variant="outline" onClick={() => query.refetch()}>
              Retry
            </Button>
          </div>
        ) : (
          <form
            className="space-y-4"
            onSubmit={(event) => {
              event.preventDefault()
              if (!save.isPending) save.mutate()
            }}
          >
            <fieldset disabled={save.isPending} className="min-w-0">
              <ParameterFields
                rows={rows}
                onChange={(next) => {
                  save.reset()
                  setDraft(next)
                }}
              />
            </fieldset>
            {save.isError && (
              <p role="alert" className="text-sm text-destructive">
                {save.error.message}
              </p>
            )}
            <DialogFooter>
              <Button type="button" variant="outline" disabled={save.isPending} onClick={onClose}>
                Cancel
              </Button>
              <Button type="submit" disabled={save.isPending || draft === null}>
                {save.isPending ? 'Saving…' : 'Save parameters'}
              </Button>
            </DialogFooter>
          </form>
        )}
      </DialogContent>
    </Dialog>
  )
}
