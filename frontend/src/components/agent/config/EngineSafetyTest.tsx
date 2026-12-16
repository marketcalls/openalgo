import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useId, useState } from 'react'
import { agentQueryKeys } from '@/api/agent'
import {
  type EngineSnapshot,
  type EngineTestResult,
  engineErrorMessage,
  engineQueryKeys,
  testEngine,
} from '@/api/agentEngines'
import { Button } from '@/components/ui/button'
import { Label } from '@/components/ui/label'
import { ChosenSignInNote, EngineModelSelect } from './EngineModelSelect'
import { chosenModel, modelName, modelValue } from './engineModelChoice'
import { type Outcome, OutcomeLine, type OutcomeTone } from './EngineOutcome'
import { storeSnapshot } from './engineListing'

const RESULT_TONE: Record<EngineTestResult, OutcomeTone> = {
  pass: 'ok',
  inconclusive: 'warning',
  fail: 'error',
}

function resultSentence(result: EngineTestResult, title: string): string {
  switch (result) {
    case 'pass':
      return `${title} passed the safety test. You can turn it on for chats.`
    case 'inconclusive':
      return `The test could not show that ${title} keeps its own tools off. Try again.`
    case 'fail':
      return `${title} did not pass the safety test, so it cannot be turned on for chats.`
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
  /** The engine has been tested before, so the button reads "Test again". */
  again: boolean
}

/** The safety test: what it costs, a running state while it runs, and its result. */
export function EngineSafetyTest({ engine, again }: EngineSafetyTestProps) {
  const queryClient = useQueryClient()
  const selectId = useId()
  const [outcome, setOutcome] = useState<Outcome | null>(null)
  const [pick, setPick] = useState<Pick | null>(null)
  const { kind, title } = engine
  const listsModels = (engine.models?.options.length ?? 0) > 0
  const kept = modelValue(engine.test_model)
  const choice = pick?.over === kept ? pick.value : kept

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

  return (
    <div className="space-y-2">
      <p className="text-xs text-muted-foreground">
        The test sends {title} one short request, which counts against the account it is signed in
        to, and can take up to about three minutes.
      </p>
      <OutcomeLine
        outcome={engine.test_note ? { tone: 'warning', text: engine.test_note } : null}
      />
      {listsModels ? (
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
        disabled={run.isPending}
        aria-busy={run.isPending}
        onClick={() => run.mutate()}
      >
        {run.isPending ? 'Testing' : again ? 'Test again' : 'Test'}
      </Button>
      {run.isPending ? (
        <output className="block text-xs text-muted-foreground">
          Testing {title}. This takes up to about three minutes, and the rest of this page stays
          usable.
        </output>
      ) : null}
      <OutcomeLine outcome={outcome} />
    </div>
  )
}
