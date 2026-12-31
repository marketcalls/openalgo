import { type ReactNode, useState } from 'react'
import {
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogFooter,
} from '@/components/ui/alert-dialog'
import { buttonVariants } from '@/components/ui/button'
import { cn } from '@/lib/utils'

/**
 * Keeps the centred dialog's lower edge where it opened. A question whose words change while it is
 * open then grows upwards, and its buttons do not move under the pointer.
 * Radix (react-dialog 1.1) calls a ref again on each render, and only the first height counts.
 */
function holdButtons(content: HTMLElement | null) {
  if (!content || content.style.top) return
  content.style.top = `calc(50% + ${content.offsetHeight / 2}px)`
  content.style.setProperty('--tw-translate-y', '-100%')
}

/** A question before Close, and its two buttons. */
export function CloseQuestionContent({
  open,
  action,
  onConfirm,
  onCloseAutoFocus,
  children,
}: {
  open: boolean
  /** What the button that closes says. */
  action: string
  onConfirm: () => void
  onCloseAutoFocus?: (event: Event) => void
  children: ReactNode
}) {
  // The words it had while open stay while it fades out.
  const [words, setWords] = useState(children)
  if (open && words !== children) setWords(children)

  return (
    <AlertDialogContent ref={holdButtons} onCloseAutoFocus={onCloseAutoFocus}>
      {open ? children : words}
      <AlertDialogFooter>
        <AlertDialogCancel className="max-md:h-11">Cancel</AlertDialogCancel>
        <AlertDialogAction
          className={cn(buttonVariants({ variant: 'destructive' }), 'max-md:h-11')}
          onClick={onConfirm}
        >
          {action}
        </AlertDialogAction>
      </AlertDialogFooter>
    </AlertDialogContent>
  )
}
