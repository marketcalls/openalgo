import { describe, expect, it } from 'vitest'
import { render, screen } from '@/test/test-utils'
import { CrisisChart } from './CrisisChart'

describe('CrisisChart', () => {
  it('writes each window day first with its full year', () => {
    render(
      <CrisisChart
        periods={[
          {
            key: 'covid',
            label: 'Covid crash',
            start: '2020-02-19',
            end: '2020-03-23',
            days: 33,
            sessions: 23,
            portfolio: -0.31,
            benchmark: -0.38,
            excess: 0.07,
          },
        ]}
      />
    )
    expect(screen.getByText(/19 Feb 2020 → 23 Mar 2020/)).toBeInTheDocument()
  })
})
