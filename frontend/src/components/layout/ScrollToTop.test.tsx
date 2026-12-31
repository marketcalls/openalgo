import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes, useNavigate } from 'react-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ScrollToTop } from './ScrollToTop'

function Page({ name }: { name: string }) {
  const navigate = useNavigate()
  return (
    <div>
      <h1>{name}</h1>
      <button type="button" onClick={() => navigate('/faq')}>
        FAQ
      </button>
      <button type="button" onClick={() => navigate('/faq#brokers')}>
        Brokers answer
      </button>
      <button type="button" onClick={() => navigate('/?tab=two')}>
        Same page, new query
      </button>
      <button type="button" onClick={() => navigate(-1)}>
        Back
      </button>
    </div>
  )
}

function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <ScrollToTop />
      <Routes>
        <Route path="/" element={<Page name="Home" />} />
        <Route path="/faq" element={<Page name="FAQ" />} />
      </Routes>
    </MemoryRouter>
  )
}

describe('ScrollToTop', () => {
  beforeEach(() => {
    vi.mocked(window.scrollTo).mockClear()
  })

  it('opens a page reached by a link at its top', async () => {
    renderAt('/')
    vi.mocked(window.scrollTo).mockClear()

    await userEvent.click(screen.getByRole('button', { name: 'FAQ' }))

    expect(screen.getByRole('heading', { name: 'FAQ' })).toBeInTheDocument()
    expect(window.scrollTo).toHaveBeenCalledWith({ top: 0, left: 0, behavior: 'instant' })
  })

  it('leaves back and forward to the browser', async () => {
    renderAt('/')
    await userEvent.click(screen.getByRole('button', { name: 'FAQ' }))
    vi.mocked(window.scrollTo).mockClear()

    await act(async () => {
      await userEvent.click(screen.getByRole('button', { name: 'Back' }))
    })

    expect(screen.getByRole('heading', { name: 'Home' })).toBeInTheDocument()
    expect(window.scrollTo).not.toHaveBeenCalled()
  })

  it('does not scroll to the top for a link to an anchor', async () => {
    renderAt('/')
    vi.mocked(window.scrollTo).mockClear()

    await userEvent.click(screen.getByRole('button', { name: 'Brokers answer' }))

    expect(screen.getByRole('heading', { name: 'FAQ' })).toBeInTheDocument()
    expect(window.scrollTo).not.toHaveBeenCalled()
  })

  it('keeps the place when only the query changes', async () => {
    renderAt('/')
    vi.mocked(window.scrollTo).mockClear()

    await userEvent.click(screen.getByRole('button', { name: 'Same page, new query' }))

    expect(window.scrollTo).not.toHaveBeenCalled()
  })
})
