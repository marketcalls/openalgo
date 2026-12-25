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

/** A call a view made of a tool set to Ask first, waiting for the trader. */
export interface PendingAsk {
  tool: string
  connector: string
  arguments: Record<string, unknown>
  answer(allowed: boolean): void
}

/** A link a view asked to open, waiting for the trader. */
export interface PendingLink {
  url: string
  answer(open: boolean): void
}

const MAX_ARGUMENT_CHARS = 2_000

function argumentsText(value: Record<string, unknown>): string {
  let text: string
  try {
    text = JSON.stringify(value, null, 2) ?? '{}'
  } catch {
    text = '{}'
  }
  return text.length > MAX_ARGUMENT_CHARS ? `${text.slice(0, MAX_ARGUMENT_CHARS)}...` : text
}

/** Ask first: the trader allows or declines one call a view made, with its arguments in view. */
export function AskToolDialog({
  pending,
  onDone,
}: {
  pending: PendingAsk | null
  onDone: () => void
}) {
  const close = (allowed: boolean) => {
    pending?.answer(allowed)
    onDone()
  }
  return (
    <AlertDialog open={pending !== null} onOpenChange={(open) => !open && close(false)}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>
            Allow {pending?.connector}'s view to run {pending?.tool}?
          </AlertDialogTitle>
          <AlertDialogDescription>
            This tool is set to Ask first. The view sends it to {pending?.connector} only, with
            these arguments.
          </AlertDialogDescription>
        </AlertDialogHeader>
        <pre
          dir="ltr"
          className="max-h-48 overflow-auto rounded-md bg-muted p-2 font-mono text-xs whitespace-pre-wrap break-words"
        >
          {pending ? argumentsText(pending.arguments) : ''}
        </pre>
        <AlertDialogFooter>
          <AlertDialogCancel onClick={() => close(false)}>Decline</AlertDialogCancel>
          <AlertDialogAction onClick={() => close(true)}>Allow once</AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}

/** A view's link opens in a new tab only once the trader has read where it goes. */
export function OpenLinkDialog({
  pending,
  onDone,
}: {
  pending: PendingLink | null
  onDone: () => void
}) {
  const close = (open: boolean) => {
    pending?.answer(open)
    onDone()
  }
  return (
    <AlertDialog open={pending !== null} onOpenChange={(open) => !open && close(false)}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>Open this link?</AlertDialogTitle>
          <AlertDialogDescription>
            A connector's view wants to open a page outside OpenAlgo in a new tab.
          </AlertDialogDescription>
        </AlertDialogHeader>
        <p dir="ltr" className="rounded-md bg-muted p-2 font-mono text-xs break-all">
          {pending?.url}
        </p>
        <AlertDialogFooter>
          <AlertDialogCancel onClick={() => close(false)}>Cancel</AlertDialogCancel>
          <AlertDialogAction onClick={() => close(true)}>Open link</AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}
