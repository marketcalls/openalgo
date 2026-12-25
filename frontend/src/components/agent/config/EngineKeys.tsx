/**
 * The API keys a trader saves for an engine in OpenAlgo's vault: each saved one
 * by its fingerprint with Remove, and a form to save another. A key is sent
 * once and never shown again.
 */

import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useId, useState } from 'react'
import {
  type EngineKeyState,
  type EngineSnapshot,
  engineErrorMessage,
  engineQueryKeys,
  removeEngineKey,
  saveEngineKey,
} from '@/api/agentEngines'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { SafetyCheckNote } from './SafetyCheckNote'

function savedText(key: EngineKeyState): string {
  if (key.readable === false) return `${key.provider}: saved, but it does not open on this install`
  return key.fingerprint ? `${key.provider}: ${key.fingerprint}` : `${key.provider}: saved`
}

export function EngineKeys({ engine }: { engine: EngineSnapshot }) {
  const queryClient = useQueryClient()
  const inputId = useId()
  const [chosen, setChosen] = useState(engine.keys[0]?.env ?? '')
  const [value, setValue] = useState('')
  const [notice, setNotice] = useState<string | null>(null)
  const [failure, setFailure] = useState<string | null>(null)

  const done = (sentence: string) => {
    setFailure(null)
    setNotice(sentence)
    void queryClient.invalidateQueries({ queryKey: engineQueryKeys.list() })
  }
  const save = useMutation({
    mutationFn: () => saveEngineKey(engine.kind, chosen, value),
    onMutate: () => setNotice(null),
    onSuccess: () => {
      setValue('')
      done(`Saved. OpenAlgo is checking ${engine.title} again.`)
    },
    onError: (cause) => setFailure(engineErrorMessage(cause, 'OpenAlgo could not save the key.')),
  })
  const remove = useMutation({
    mutationFn: (env: string) => removeEngineKey(engine.kind, env),
    onMutate: () => setNotice(null),
    onSuccess: () => done(`Removed. OpenAlgo is checking ${engine.title} again.`),
    onError: (cause) => setFailure(engineErrorMessage(cause, 'OpenAlgo could not remove the key.')),
  })

  if (engine.keys.length === 0) return null
  const saved = engine.keys.filter((key) => key.saved)
  const provider = engine.keys.find((key) => key.env === chosen)?.provider ?? ''
  const busy = save.isPending || remove.isPending

  return (
    <div className="space-y-2">
      <p className="text-sm text-muted-foreground">
        Or give {engine.title} an API key here. OpenAlgo keeps it sealed and hands it only to{' '}
        {engine.title} while it runs; it is never written to {engine.title}'s own files.
      </p>
      {engine.signed_in === false ? null : <SafetyCheckNote engine={engine} />}
      {saved.length > 0 ? (
        <ul className="space-y-1">
          {saved.map((key) => (
            <li key={key.env} className="flex flex-wrap items-center gap-2 text-sm">
              <span
                className={key.readable === false ? 'min-w-0 flex-1 text-loss' : 'min-w-0 flex-1'}
              >
                {savedText(key)}
              </span>
              <Button
                type="button"
                size="sm"
                variant="danger-outline"
                disabled={busy}
                onClick={() => remove.mutate(key.env)}
              >
                Remove
              </Button>
            </li>
          ))}
        </ul>
      ) : null}
      <form
        className="flex flex-wrap items-center gap-2"
        onSubmit={(event) => {
          event.preventDefault()
          if (value.trim() && chosen) save.mutate()
        }}
      >
        <Select value={chosen} onValueChange={setChosen} disabled={busy}>
          <SelectTrigger className="w-48 max-w-full" aria-label="Provider">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {engine.keys.map((key) => (
              <SelectItem key={key.env} value={key.env}>
                {key.provider}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <label htmlFor={inputId} className="sr-only">
          {provider} key
        </label>
        <Input
          id={inputId}
          type="password"
          autoComplete="new-password"
          spellCheck={false}
          className="w-64 max-w-full"
          placeholder={`${provider} key`}
          value={value}
          disabled={busy}
          onChange={(event) => setValue(event.target.value)}
        />
        <Button type="submit" size="sm" disabled={busy || !value.trim()}>
          Save key
        </Button>
      </form>
      {failure ? (
        <p role="alert" className="text-sm text-loss">
          {failure}
        </p>
      ) : null}
      {notice ? <output className="block text-sm text-muted-foreground">{notice}</output> : null}
    </div>
  )
}
