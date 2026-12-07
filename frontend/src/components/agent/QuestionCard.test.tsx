import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import type { AgentQuestionSet } from '@/lib/agent/questions'
import { QuestionCard } from './QuestionCard'

const EXPIRY = {
  question: 'Which expiry?',
  header: 'Expiry',
  options: [{ label: 'Weekly', description: 'This Thursday' }, { label: 'Monthly' }],
}
const LEGS = {
  question: 'Which legs?',
  header: 'Legs',
  multiSelect: true,
  options: [{ label: 'CE' }, { label: 'PE' }],
}

function set(...questions: AgentQuestionSet['questions']): AgentQuestionSet {
  return { id: 'q_1', questions }
}

describe('QuestionCard', () => {
  it('sends a single question on one tap', () => {
    const onAnswer = vi.fn()
    render(<QuestionCard set={set(EXPIRY)} onAnswer={onAnswer} />)

    fireEvent.click(screen.getByRole('button', { name: /Weekly/ }))

    expect(onAnswer).toHaveBeenCalledWith('Q: Which expiry?\nA: Weekly')
    expect(screen.getByText('Answer sent.')).toBeInTheDocument()
  })

  it('takes an answer in the trader own words', () => {
    const onAnswer = vi.fn()
    render(<QuestionCard set={set(EXPIRY)} onAnswer={onAnswer} />)

    fireEvent.change(screen.getByRole('textbox', { name: 'Something else' }), {
      target: { value: 'The one after next' },
    })
    fireEvent.submit(screen.getByRole('textbox', { name: 'Something else' }))

    expect(onAnswer).toHaveBeenCalledWith('Q: Which expiry?\nA: The one after next')
  })

  it('collects several picks before sending them', () => {
    const onAnswer = vi.fn()
    render(<QuestionCard set={set(LEGS)} onAnswer={onAnswer} />)
    const send = screen.getByRole('button', { name: 'Send' })

    expect(send).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: 'CE' }))
    fireEvent.click(screen.getByRole('button', { name: 'PE' }))
    expect(onAnswer).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: 'PE' })).toHaveAttribute('aria-pressed', 'true')
    fireEvent.click(send)

    expect(onAnswer).toHaveBeenCalledWith('Q: Which legs?\nA: CE, PE')
  })

  it('moves to the next question as each is answered and sends them together', () => {
    const onAnswer = vi.fn()
    render(<QuestionCard set={set(EXPIRY, LEGS)} onAnswer={onAnswer} />)

    expect(screen.getByRole('tab', { name: 'Expiry' })).toHaveAttribute('aria-selected', 'true')
    fireEvent.click(screen.getByRole('button', { name: /Monthly/ }))
    expect(screen.getByRole('tab', { name: 'Legs' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByRole('button', { name: 'Send answers' })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: 'CE' }))
    fireEvent.click(screen.getByRole('button', { name: 'Send answers' }))

    expect(onAnswer).toHaveBeenCalledWith('Q: Which expiry?\nA: Monthly\n\nQ: Which legs?\nA: CE')
  })

  it('shows what was asked, without buttons, once it can no longer be answered', () => {
    render(<QuestionCard set={set(EXPIRY)} />)

    expect(screen.getByRole('region', { name: 'Questions asked' })).toHaveTextContent(
      'Which expiry?Weekly, Monthly'
    )
    expect(screen.queryByRole('button')).toBeNull()
  })
})
