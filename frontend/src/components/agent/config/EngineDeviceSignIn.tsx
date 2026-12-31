import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import {
  cancelEngineSignIn,
  type EngineSignInFlow,
  type EngineSnapshot,
  engineErrorMessage,
  engineQueryKeys,
  getEngineSignIn,
  isLiveSignIn,
  sendEngineSignInCode,
  signOutEngine,
  startEngineSignIn,
} from '@/api/agentEngines'
import { Alert, AlertDescription } from '@/components/ui/alert'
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
import { Button } from '@/components/ui/button'
import { DeviceCodeCard } from './DeviceCodeCard'
import { listedSigningIn } from './engineListing'
import { PastedCodeCard } from './PastedCodeCard'
import { SafetyCheckNote } from './SafetyCheckNote'

const STARTING_POLL_MS = 2_000

export function EngineDeviceSignIn({ engine }: { engine: EngineSnapshot }) {
  const queryClient = useQueryClient()
  const { kind, title } = engine
  const flowKey = engineQueryKeys.signIn(kind)
  /** The sign-in this card saw under way: how it ends is shown, an older one's end is not. */
  const [followedFlowId, setFollowedFlowId] = useState<string | null>(null)
  const [actionError, setActionError] = useState<string | null>(null)
  const [confirmingSignOut, setConfirmingSignOut] = useState(false)
  const [sending, setSending] = useState(false)
  const [sendError, setSendError] = useState<string | null>(null)
  const account = engine.sign_in_account ?? title

  const refreshListing = () => queryClient.invalidateQueries({ queryKey: engineQueryKeys.list() })

  const flow = useQuery({
    queryKey: flowKey,
    queryFn: async () => {
      const previous = queryClient.getQueryData<EngineSignInFlow>(flowKey)
      const next = await getEngineSignIn(kind)
      if (isLiveSignIn(next.state) || listedSigningIn(queryClient, kind)) {
        setFollowedFlowId(next.flow_id)
      }
      if (isLiveSignIn(previous?.state) && !isLiveSignIn(next.state)) void refreshListing()
      return next
    },
    retry: false,
    refetchInterval: (query) => {
      const state = query.state.data?.state
      const starting = state === 'starting' || (engine.signing_in && !isLiveSignIn(state))
      return starting ? STARTING_POLL_MS : false
    },
  })

  const start = useMutation({
    mutationFn: (force: boolean) => startEngineSignIn(kind, force),
    onMutate: () => setActionError(null),
    onSuccess: (next) => {
      setFollowedFlowId(next.flow_id)
      setSendError(null)
      queryClient.setQueryData(flowKey, next)
      if (!isLiveSignIn(next.state)) void refreshListing()
    },
    onError: (cause) =>
      setActionError(engineErrorMessage(cause, `${title}'s sign-in could not be started.`)),
  })

  const cancel = useMutation({
    mutationFn: () => cancelEngineSignIn(kind),
    onMutate: () => setActionError(null),
    onSuccess: (next) => {
      queryClient.setQueryData(flowKey, next)
      void refreshListing()
    },
    onError: (cause) =>
      setActionError(engineErrorMessage(cause, `${title}'s sign-in could not be cancelled.`)),
  })

  const signOut = useMutation({
    mutationFn: () => signOutEngine(kind),
    onMutate: () => setActionError(null),
    onSuccess: () => {
      void refreshListing()
    },
    onError: (cause) =>
      setActionError(engineErrorMessage(cause, `${title} could not be signed out.`)),
  })

  const current = flow.data

  const sendCode = async (code: string) => {
    const flowId = current?.flow_id
    if (!flowId) return
    setSending(true)
    setSendError(null)
    try {
      queryClient.setQueryData(flowKey, await sendEngineSignInCode(kind, flowId, code))
    } catch (cause) {
      setSendError(engineErrorMessage(cause, `${title}'s sign-in code could not be sent.`))
    } finally {
      setSending(false)
    }
  }
  const live = isLiveSignIn(current?.state)
  const showCard =
    current !== undefined &&
    (live || (current.flow_id !== null && current.flow_id === followedFlowId))
  const starting = start.isPending || (engine.signing_in && !showCard)

  return (
    <div className="space-y-3">
      {showCard && current && engine.sign_in_kind === 'pasted_code' ? (
        <PastedCodeCard
          title={title}
          account={account}
          flow={current}
          linkHosts={engine.link_hosts}
          sending={sending}
          sendError={sendError}
          onSend={(code) => void sendCode(code)}
          onCancel={() => cancel.mutate()}
          cancelling={cancel.isPending}
        />
      ) : null}

      {showCard && current && engine.sign_in_kind !== 'pasted_code' ? (
        <DeviceCodeCard
          title={title}
          flow={current}
          linkHosts={engine.link_hosts}
          onCancel={() => cancel.mutate()}
          cancelling={cancel.isPending}
        />
      ) : null}

      {live ? null : (
        <SignInActions
          engine={engine}
          busy={starting || cancel.isPending || signOut.isPending}
          starting={starting}
          signingOut={signOut.isPending}
          onStart={(force) => start.mutate(force)}
          onSignOut={() => setConfirmingSignOut(true)}
        />
      )}

      {actionError ? (
        <Alert variant="destructive">
          <AlertDescription>{actionError}</AlertDescription>
        </Alert>
      ) : null}

      <SignOutDialog
        title={title}
        ownHome={engine.signs_in_own_home}
        open={confirmingSignOut}
        onClose={() => setConfirmingSignOut(false)}
        onConfirm={() => {
          setConfirmingSignOut(false)
          signOut.mutate()
        }}
      />
    </div>
  )
}

interface SignInActionsProps {
  engine: EngineSnapshot
  busy: boolean
  starting: boolean
  signingOut: boolean
  onStart: (force: boolean) => void
  onSignOut: () => void
}

function SignInActions({
  engine,
  busy,
  starting,
  signingOut,
  onStart,
  onSignOut,
}: SignInActionsProps) {
  const { title } = engine
  const account = engine.sign_in_account ?? title
  const pastedCode = engine.sign_in_kind === 'pasted_code'
  if (engine.signed_in !== true) {
    return (
      <div className="space-y-2">
        <p className="text-sm text-muted-foreground">
          {engine.sign_in_kind === 'pasted_code'
            ? `This starts ${title}'s own sign-in on the machine running OpenAlgo. You sign in on ${account}'s page in this browser and paste back the code it shows; OpenAlgo never reads what ${title} stores once it is signed in.`
            : `This starts ${title}'s own sign-in on the machine running OpenAlgo. OpenAlgo shows only the link and code ${title} prints, and never reads what ${title} stores once it is signed in.`}
        </p>
        <SafetyCheckNote engine={engine} />
        <Button type="button" size="sm" disabled={busy} onClick={() => onStart(false)}>
          {starting ? 'Starting' : pastedCode ? `Sign in with ${account}` : `Sign in to ${title}`}
        </Button>
      </div>
    )
  }
  return (
    <div className="space-y-2">
      <SafetyCheckNote engine={engine} />
      <div className="flex flex-wrap gap-2">
        <Button
          type="button"
          size="sm"
          variant="outline"
          disabled={busy}
          onClick={() => onStart(true)}
        >
          {starting ? 'Starting' : 'Sign in again'}
        </Button>
        {engine.can_sign_out ? (
          <Button type="button" size="sm" variant="ghost" disabled={busy} onClick={onSignOut}>
            {signingOut ? 'Signing out' : 'Sign out'}
          </Button>
        ) : null}
      </div>
    </div>
  )
}

interface SignOutDialogProps {
  title: string
  ownHome: boolean
  open: boolean
  onClose: () => void
  onConfirm: () => void
}

function SignOutDialog({ title, ownHome, open, onClose, onConfirm }: SignOutDialogProps) {
  return (
    <AlertDialog
      open={open}
      onOpenChange={(next) => {
        if (!next) onClose()
      }}
    >
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>Sign {title} out</AlertDialogTitle>
          <AlertDialogDescription>
            {ownHome
              ? `This runs ${title}'s own sign-out in OpenAlgo's home for ${title}, on the machine running OpenAlgo. That sign-in is OpenAlgo's own: your own ${title}, a terminal included, stays signed in.`
              : `This runs ${title}'s own sign-out on the machine running OpenAlgo. ${title} is then signed out for that machine's user everywhere it runs, a terminal included.`}
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel>Keep signed in</AlertDialogCancel>
          <AlertDialogAction onClick={onConfirm}>Sign out</AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}
