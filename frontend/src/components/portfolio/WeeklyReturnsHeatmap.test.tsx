import { describe, expect, it } from 'vitest'
import { render, screen } from '@/test/test-utils'
import { WeeklyReturnsHeatmap } from './WeeklyReturnsHeatmap'

describe('WeeklyReturnsHeatmap', () => {
  it('labels each week by its ending day before its month', () => {
    render(
      <WeeklyReturnsHeatmap
        series={[
          { date: '2021-12-03', value: 0.012 },
          { date: '2021-12-10', value: -0.004 },
        ]}
      />
    )
    expect(screen.getByText('10 Dec')).toBeInTheDocument()
    expect(screen.getByTitle('Week ending 3 Dec 2021: 1.20%')).toBeInTheDocument()
  })
})
