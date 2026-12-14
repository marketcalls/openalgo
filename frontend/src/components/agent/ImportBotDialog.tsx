import type { TransferResult } from '@/api/agentTransfer'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { TransferImport } from './transfer/TransferImport'

export interface ImportBotDialogProps {
  /** The chosen file; null keeps the dialog closed. */
  file: File | null
  onClose: () => void
  /** The first bot the import made, when it made one. */
  onImported: (botId: number | null) => void
}

/** Shows what a bot or agent file brings, as the server read it, before anything is added. */
export function ImportBotDialog({ file, onClose, onImported }: ImportBotDialogProps) {
  const done = (result: TransferResult) =>
    onImported(result.bots.find((bot) => bot.new)?.bot_id ?? null)
  return (
    <Dialog
      open={file !== null}
      onOpenChange={(open) => {
        if (!open) onClose()
      }}
    >
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>Import a bot</DialogTitle>
          <DialogDescription>{file?.name}</DialogDescription>
        </DialogHeader>
        {file ? (
          <TransferImport
            key={`${file.name}:${file.size}:${file.lastModified}`}
            upload={{ kind: 'file', file }}
            uploadKey={`${file.name}:${file.size}:${file.lastModified}`}
            onCancel={onClose}
            onImported={done}
            onClose={onClose}
          />
        ) : null}
      </DialogContent>
    </Dialog>
  )
}
