import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useId, useState } from 'react'
import { agentQueryKeys } from '@/api/agent'
import {
  type EngineSnapshot,
  type EngineTestPayer,
  type EngineTestResult,
  engineErrorMessage,
  engineQueryKeys,
  testEngine,
} from '@/api/agentEngines'
import { Button } from '@/components/ui/button'
import { Label } from '@/components/ui/label'
import { EngineLastTest } from './EngineLastTest'
import { ChosenSignInNote, EngineModelSelect } from './EngineModelSelect'
import { type Outcome, OutcomeLine, type OutcomeTone } from './EngineOutcome'
import { storeSnapshot } from './engineListing'
import { chosenModel, modelName, modelValue } from './engineModelChoice'

const RESULT_TONE: Record<EngineTestResult, OutcomeTone> = {
  pass: 'ok',
  inconclusive: 'warning',
  fail: 'error',
}

const PAID: Record<EngineTestPayer, string> = {
  free: 'which runs on its free models',
  account: 'which counts against the account it is signed in to',
  api_key: 'which is billed to its API key',
  either: 'which counts against the account or API key its model uses',
}

function resultSentence(result: EngineTestResult, title: string): string {
  switch (result) {
    case 'pass':
      return `${title} passed the safety test and is ready. Choose it in any chat.`
    case 'inconclusive':
      return `The test could not show that ${title} keeps its own tools off.`
    case 'fail':
      return `${title} did not pass the safety test, so it answers no chat until it does.`
  }
}

function ranOnSentence(engine: EngineSnapshot, model: string | null, listsModels: boolean): string {
  if (model) return `It ran on ${modelName(engine, model)}.`
  return listsModels ? `It ran on ${engine.title}'s own default model.` : ''
}

/** A model the trader picked in the picker, over the model the server kept then. */
interface Pick {
  over: string
  value: string
}

export interface EngineSafetyTestProps {
  engine: EngineSnapshot
}

/**
 * The safety test every engine's card offers: what it costs or why it cannot
 * run now, its button, a running state whoever started it, and how the last
 * one ended. The model to test on is offered only where one may be needed: the
 * last test did not pass, a sign-in is failing, or the trader chose one before.
 */
export function EngineSafetyTest({ engine }: EngineSafetyTestProps) {
  const queryClient = useQueryClient()
  const selectId = useId()
  const noteId = useId()
  const [outcome, setOutcome] = useState<Outcome | null>(null)
  const [pick, setPick] = useState<Pick | null>(null)
  const { kind, title } = engine
  const listsModels = (engine.models?.options.length ?? 0) > 0
  const kept = modelValue(engine.test_model)
  const choice = pick?.over === kept ? pick.value : kept
  const onlyFree = engine.sign_in_method === 'free' && !engine.keys.some((key) => key.saved)
  const paid =
    engine.sign_in_per_provider && choice !== kept && !onlyFree ? 'either' : engine.test_paid_with
  const refusal = engine.test_refusal
  const again =
    engine.last_test !== null || engine.confinement !== 'untested' || engine.changed_since_test

  const choosesModel =
    listsModels &&
    !refusal &&
    (engine.test_note !== null ||
      engine.test_model !== null ||
      engine.sign_ins.some((signIn) => signIn.failure !== null) ||
      (engine.last_test !== null &&
        !engine.last_test.refused &&
        engine.last_test.result !== 'pass'))

  const run = useMutation({
    mutationFn: () =>
      listsModels && choice !== kept ? testEngine(kind, chosenModel(choice)) : testEngine(kind),
    onMutate: () => setOutcome(null),
    onSuccess: (answer) => {
      if (answer.snapshot) storeSnapshot(queryClient, answer.snapshot)
      void queryClient.invalidateQueries({ queryKey: agentQueryKeys.models() })
      void queryClient.invalidateQueries({ queryKey: agentQueryKeys.status() })
      setOutcome({
        tone: RESULT_TONE[answer.result],
        text: [
          answer.message.trim() || resultSentence(answer.result, title),
          answer.reached ? ranOnSentence(engine, answer.model, listsModels) : '',
        ]
          .filter(Boolean)
          .join(' '),
      })
    },
    onError: (cause) =>
      setOutcome({
        tone: 'error',
        text: engineErrorMessage(
          cause,
          `OpenAlgo could not run the safety test for ${title}. Try again.`
        ),
      }),
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: engineQueryKeys.list() })
    },
  })

  const running = run.isPending || engine.testing

  return (
    <div className="space-y-2">
      <p id={noteId} className="text-xs text-muted-foreground">
        {refusal
          ? `The safety test cannot run yet. ${refusal}`
          : `The test sends ${title} one short request, ${PAID[paid]}, and can take up to about three minutes.`}
      </p>
      <OutcomeLine
        outcome={engine.test_note ? { tone: 'warning', text: engine.test_note } : null}
      />
      {choosesModel ? (
        <div className="space-y-1">
          <Label htmlFor={selectId} className="text-xs">
            Model to test on
          </Label>
          <EngineModelSelect
            engine={engine}
            id={selectId}
            value={choice}
            onValueChange={(value) => setPick({ over: kept, value })}
          />
          <ChosenSignInNote engine={engine} value={choice} />
        </div>
      ) : null}
      <Button
        type="button"
        size="sm"
        variant={again ? 'outline' : 'default'}
        disabled={running || refusal !== null}
        aria-busy={running}
        aria-describedby={noteId}
        onClick={() => run.mutate()}
      >
        {running ? 'Testing' : again ? 'Test again' : 'Test'}
      </Button>
      {run.isPending ? (
        <output className="block text-xs text-muted-foreground">
          Testing {title}. This takes up to about three minutes, and the rest of this page stays
          usable.
        </output>
      ) : null}
      <OutcomeLine outcome={outcome} />
      {running ? null : <EngineLastTest engine={engine} told={outcome !== null} />}
    </div>
  )
}
