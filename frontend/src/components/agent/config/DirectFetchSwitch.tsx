/**
 * Whether web_fetch may read a page from this server when no keyed provider
 * does. On by default, so an install with no key can still open a page; a page
 * is only ever one the trader wrote or a search returned, and this server
 * connects only to public addresses.
 */

import { useMutation } from '@tanstack/react-query'
import { useId, useState } from 'react'
import { agentErrorMessage, updateWebSearchConfig, type WebSearchConfig } from '@/api/agent'
import { Label } from '@/components/ui/label'
import { Switch } from '@/components/ui/switch'

export const DIRECT_FETCH_LABEL = 'Read pages from this server'

export function DirectFetchSwitch({
  enabled,
  onSaved,
}: {
  enabled: boolean
  onSaved: (config: WebSearchConfig) => void
}) {
  const id = useId()
  const [error, setError] = useState<string | null>(null)
  const save = useMutation({
    mutationFn: (next: boolean) => updateWebSearchConfig({ fetch_direct: next }),
    onMutate: () => setError(null),
    onSuccess: (next) => onSaved(next),
    onError: (cause) =>
      setError(agentErrorMessage(cause, 'Could not change reading pages from this server.')),
  })

  return (
    <div className="space-y-1">
      <div className="flex items-center gap-3">
        <Switch
          id={id}
          checked={enabled}
          disabled={save.isPending}
          onCheckedChange={(next) => save.mutate(next)}
        />
        <Label htmlFor={id}>{DIRECT_FETCH_LABEL}</Label>
      </div>
      <p className="text-xs text-muted-foreground">
        When no Firecrawl or TinyFish key reads a page, the agent reads it from this machine: only a
        page you wrote or a search returned, and never a private or local address. The site sees
        this machine's address, as it would for your browser.
      </p>
      {error ? (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      ) : null}
    </div>
  )
}
