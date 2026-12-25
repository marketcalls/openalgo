/**
 * An import from the chosen upload: the server's review, read again whenever
 * the trader changes where a bot goes, then the import and what it brought.
 */

import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertCircle, Loader2 } from 'lucide-react'
import { useState } from 'react'
import { agentErrorMessage, agentQueryKeys } from '@/api/agent'
import {
  checkImport,
  runImport,
  type TransferChoices,
  type TransferResult,
  type TransferUpload,
  transferQueryKeys,
} from '@/api/agentTransfer'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { TransferResultView, TransferReviewView } from './TransferReview'

export interface TransferImportProps {
  upload: TransferUpload
  /** Names the upload, so a new one starts a new review. */
  uploadKey: string
  onCancel: () => void
  onImported?: (result: TransferResult) => void
  onClose: () => void
}

export function TransferImport({
  upload,
  uploadKey,
  onCancel,
  onImported,
  onClose,
}: TransferImportProps) {
  const [choices, setChoices] = useState<TransferChoices>({})
  const queryClient = useQueryClient()
  const review = useQuery({
    queryKey: [...transferQueryKeys.all, 'review', uploadKey, choices],
    queryFn: () => checkImport(upload, choices),
    retry: false,
    staleTime: Number.POSITIVE_INFINITY,
    gcTime: 0,
    placeholderData: keepPreviousData,
  })
  const save = useMutation({
    mutationFn: () => runImport(upload, choices),
    onSuccess: (result) => {
      void queryClient.invalidateQueries({ queryKey: agentQueryKeys.all })
      onImported?.(result)
    },
  })

  if (save.data) {
    return (
      <div className="space-y-4">
        <TransferResultView result={save.data} />
        <div className="flex flex-col sm:flex-row sm:justify-end">
          <Button type="button" onClick={onClose}>
            Done
          </Button>
        </div>
      </div>
    )
  }

  const error = review.error ?? save.error
  const blocked = review.data?.blocked ?? null
  return (
    <div className="space-y-4">
      {review.data ? (
        <TransferReviewView review={review.data} choices={choices} onChoices={setChoices} />
      ) : null}
      {review.isPending ? <Skeleton className="h-48 w-full" /> : null}
      {blocked ? <AlertLine message={blocked} /> : null}
      {error ? (
        <AlertLine
          message={agentErrorMessage(
            error,
            review.error ? 'Could not read the file' : 'Could not import the file'
          )}
        />
      ) : null}
      {/* Stacked below 640 as every phone dialog footer is, in DOM order so
          the focus order follows what is drawn. */}
      <div className="flex flex-col gap-2 sm:flex-row sm:justify-end">
        <Button type="button" variant="ghost" onClick={onCancel} disabled={save.isPending}>
          Cancel
        </Button>
        <Button
          type="button"
          onClick={() => save.mutate()}
          disabled={
            !review.data ||
            review.isFetching ||
            save.isPending ||
            review.isError ||
            blocked !== null
          }
        >
          {save.isPending ? <Loader2 className="size-4 animate-spin" aria-hidden /> : null}
          Import
        </Button>
      </div>
    </div>
  )
}

function AlertLine({ message }: { message: string }) {
  return (
    <p role="alert" className="flex items-start gap-1.5 text-sm leading-relaxed text-loss">
      <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
      <span>{message}</span>
    </p>
  )
}
