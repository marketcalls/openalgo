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

interface FullAccessConfirmProps {
  /** What the trader confirms; null keeps the dialog closed. */
  sentence: string | null
  onConfirm: () => void
  onCancel: () => void
}

/** Asks before Full access where the server says what it means there, as inside Docker. */
export function FullAccessConfirm({ sentence, onConfirm, onCancel }: FullAccessConfirmProps) {
  return (
    <AlertDialog
      open={sentence !== null}
      onOpenChange={(open) => {
        if (!open) onCancel()
      }}
    >
      <AlertDialogContent role="alertdialog">
        <AlertDialogHeader>
          <AlertDialogTitle>Use Full access?</AlertDialogTitle>
          <AlertDialogDescription>{sentence}</AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>Cancel</AlertDialogCancel>
          <AlertDialogAction onClick={onConfirm}>Use Full access</AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}
