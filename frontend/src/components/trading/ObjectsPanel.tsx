import type { ChartObjectSnapshot, ChartObjects } from 'openalgo-charts'
import { useCallback, useMemo, useState, useSyncExternalStore } from 'react'
import { badgeVariants } from '@/components/ui/badge'
import { buttonVariants } from '@/components/ui/button'
import { ChromeIcon } from '@/lib/trading/glyphs'
import { cn } from '@/lib/utils'
import { PANEL_HEADER, PanelShell } from './panelShell'

interface Props {
  model: ChartObjects | null
  paneLabel: string
}

const KIND_LABEL: Record<ChartObjectSnapshot['kind'], string> = {
  source: 'Source',
  indicator: 'Indicator',
  drawing: 'Drawing',
  profile: 'Profile',
  group: 'Group',
}
const NO_OBJECTS: readonly ChartObjectSnapshot[] = Object.freeze([])

function statusLabel(object: ChartObjectSnapshot): string | null {
  const state = object.dataStatus?.state
  if (!state) return null
  return state[0].toUpperCase() + state.slice(1)
}

function Action({
  label,
  name,
  ariaLabel,
  onClick,
  danger = false,
}: {
  label: string
  name: string
  ariaLabel?: string
  onClick(): void
  danger?: boolean
}) {
  return (
    // The app's 24 button. Remove takes the action's danger outline at rest,
    // as every destructive action on the terminal does.
    <button
      type="button"
      className={cn(
        buttonVariants({ variant: danger ? 'danger-outline' : 'secondary', size: 'xs' })
      )}
      aria-label={ariaLabel ?? `${label} ${name}`}
      onClick={onClick}
    >
      {label}
    </button>
  )
}

export function ObjectsPanel({ model, paneLabel }: Props) {
  const [query, setQuery] = useState('')
  const [actionError, setActionError] = useState<{ model: ChartObjects; message: string } | null>(
    null
  )
  const subscribe = useCallback(
    (notify: () => void) => model?.subscribe(() => notify()) ?? (() => {}),
    [model]
  )
  const getSnapshot = useCallback(() => model?.list() ?? NO_OBJECTS, [model])
  const objects = useSyncExternalStore(subscribe, getSnapshot, getSnapshot)

  const shown = useMemo(() => {
    const needle = query.trim().toLocaleLowerCase()
    if (!needle) return objects
    return objects.filter((object) =>
      `${object.name} ${KIND_LABEL[object.kind]} ${object.sourceId} pane ${object.paneIndex + 1}`
        .toLocaleLowerCase()
        .includes(needle)
    )
  }, [objects, query])

  const act = (verb: string, name: string, action: () => boolean) => {
    let accepted = false
    try {
      accepted = action()
    } catch {
      // Optional providers are host code. Keep their failure inside this panel.
    }
    setActionError(
      accepted || !model
        ? null
        : { model, message: `Could not ${verb.toLocaleLowerCase()} ${name}` }
    )
  }

  return (
    <PanelShell
      id="oa-panel-objects"
      label="Objects"
      storageKey="oa-trading-objects-width"
      defaultWidth={360}
    >
      <div className={PANEL_HEADER}>
        <div className="flex min-w-0 flex-1 items-baseline gap-2 px-1">
          <div className="shrink-0 text-sm font-medium text-foreground">Objects</div>
          <div className="min-w-0 truncate text-xs text-text-3">{paneLabel}</div>
        </div>
      </div>

      {/* The search band, ruled off from the list: dashed in analyzer mode. */}
      <div className="flex min-h-11 shrink-0 flex-col justify-center gap-2 border-b border-line px-2 py-2 [--tw-border-style:var(--rule-style)]">
        <div className="relative">
          <ChromeIcon
            id="search"
            className="pointer-events-none absolute left-2 top-1/2 -translate-y-1/2 text-text-3"
          />
          <input
            type="search"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="Search objects"
            aria-label="Search objects"
            className="h-7 w-full min-w-0 rounded-md border border-edge bg-raised pl-7 pr-2 text-xs text-foreground outline-none transition-colors placeholder:text-text-3 focus-visible:border-brand focus-visible:outline-solid focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
          />
        </div>
        {actionError?.model === model && (
          <p role="alert" className="text-xs text-loss">
            {actionError.message}
          </p>
        )}
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto">
        {!model ? (
          <p className="px-3 py-8 text-center text-xs text-text-2">No chart objects available</p>
        ) : shown.length === 0 ? (
          <p className="px-3 py-8 text-center text-xs text-text-2">No matching objects</p>
        ) : (
          <div>
            {shown.map((object) => {
              const status = statusLabel(object)
              const detailId = `oa-object-details-${encodeURIComponent(object.id)}`
              const details = [
                KIND_LABEL[object.kind],
                `Chart pane ${object.paneIndex + 1}`,
                status,
                object.visible ? 'Visible' : 'Hidden',
                object.capabilities.lock ? (object.locked ? 'Locked' : 'Unlocked') : null,
              ].filter(Boolean)
              const content = (
                <>
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-xs font-medium text-foreground">
                      {object.name}
                    </span>
                    <span id={detailId} className="block truncate text-xs text-text-3">
                      {details.join(' · ')}
                    </span>
                  </span>
                  {!object.visible && (
                    <span className={cn(badgeVariants({ variant: 'secondary' }))}>Hidden</span>
                  )}
                  {object.locked && (
                    <span className={cn(badgeVariants({ variant: 'secondary' }))}>Locked</span>
                  )}
                </>
              )
              return (
                <div
                  key={object.id}
                  // Flush rows on the grid line, as a list in a panel is drawn; the
                  // selected object sits on the pressed ground with the accent
                  // rule at its left edge.
                  className={cn(
                    'relative flex flex-col gap-1 border-b border-grid px-3 py-2',
                    object.selected &&
                      'bg-pressed before:absolute before:inset-y-0 before:left-0 before:w-0.5 before:bg-brand'
                  )}
                >
                  {object.capabilities.select ? (
                    <button
                      type="button"
                      className="flex w-full items-center gap-2 rounded-sm text-left focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
                      aria-label={`Select ${object.name}`}
                      aria-describedby={detailId}
                      aria-pressed={object.selected}
                      onClick={(event) =>
                        act('select', object.name, () =>
                          model.select(object.id, event.shiftKey || event.ctrlKey || event.metaKey)
                        )
                      }
                    >
                      {content}
                    </button>
                  ) : (
                    <div className="flex items-center gap-2">{content}</div>
                  )}

                  {Object.values(object.capabilities).some(Boolean) && (
                    <div className="flex flex-wrap gap-1">
                      {object.capabilities.visibility && (
                        <Action
                          label={object.visible ? 'Hide' : 'Show'}
                          name={object.name}
                          onClick={() =>
                            act(object.visible ? 'hide' : 'show', object.name, () =>
                              model.setVisible(object.id, !object.visible)
                            )
                          }
                        />
                      )}
                      {object.capabilities.lock && (
                        <Action
                          label={object.locked ? 'Unlock' : 'Lock'}
                          name={object.name}
                          onClick={() =>
                            act(object.locked ? 'unlock' : 'lock', object.name, () =>
                              model.setLocked(object.id, !object.locked)
                            )
                          }
                        />
                      )}
                      {object.capabilities.settings && (
                        <Action
                          label="Settings"
                          name={object.name}
                          ariaLabel={`Settings for ${object.name}`}
                          onClick={() =>
                            act('open settings for', object.name, () =>
                              model.openSettings(object.id)
                            )
                          }
                        />
                      )}
                      {object.capabilities.focus && (
                        <Action
                          label="Focus"
                          name={object.name}
                          onClick={() => act('focus', object.name, () => model.focus(object.id))}
                        />
                      )}
                      {object.capabilities.remove && (
                        <Action
                          label="Remove"
                          name={object.name}
                          onClick={() => act('remove', object.name, () => model.remove(object.id))}
                          danger
                        />
                      )}
                    </div>
                  )}
                </div>
              )
            })}
          </div>
        )}
      </div>
    </PanelShell>
  )
}
