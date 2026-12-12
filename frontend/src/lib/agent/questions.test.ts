import { describe, expect, it } from 'vitest'
import { answerText, readQuestionSet } from './questions'

describe('readQuestionSet', () => {
  it('keeps what can be shown and drops what cannot', () => {
    expect(
      readQuestionSet({
        id: 'q_1',
        questions: [
          {
            question: ' Which expiry? ',
            header: 'Expiry',
            multiSelect: true,
            options: [{ label: 'Weekly', description: 'This Thursday' }, { label: '' }, 'Monthly'],
          },
          { question: '' },
          'Size?',
        ],
      })
    ).toEqual({
      id: 'q_1',
      questions: [
        {
          question: 'Which expiry?',
          header: 'Expiry',
          multiSelect: true,
          options: [{ label: 'Weekly', description: 'This Thursday' }],
        },
      ],
    })
  })

  it('reads nothing from a frame without a question', () => {
    expect(readQuestionSet({ id: 'q_1', questions: [] })).toBeNull()
    expect(readQuestionSet({ id: 'q_1' })).toBeNull()
    expect(readQuestionSet(null)).toBeNull()
  })

  it('names a set without an id by its first question', () => {
    expect(readQuestionSet({ questions: [{ question: 'Which?', options: [] }] })?.id).toBe('Which?')
  })
})

describe('answerText', () => {
  const questions = [
    { question: 'Which expiry?', options: [] },
    { question: 'Which legs?', multiSelect: true, options: [] },
    { question: 'Anything else?', options: [] },
  ]

  it('pairs each answered question with its answer, picks joined', () => {
    expect(answerText(questions, [['Weekly'], ['CE', 'PE', ' '], []])).toBe(
      'Q: Which expiry?\nA: Weekly\n\nQ: Which legs?\nA: CE, PE'
    )
  })

  it('is empty when nothing was answered', () => {
    expect(answerText(questions, [[], [' ']])).toBe('')
  })
})
