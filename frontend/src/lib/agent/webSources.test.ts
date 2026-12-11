import { afterEach, describe, expect, it, vi } from 'vitest'
import { SourceBook } from './viewData'
import { openWebPage, webPage } from './webSources'

afterEach(() => {
  vi.restoreAllMocks()
})

describe('a cited web page', () => {
  it('is an http or https address, named by its title and its site', () => {
    expect(webPage({ url: 'https://www.nseindia.com/a?b=1', title: '  NSE   circular ' })).toEqual({
      url: 'https://www.nseindia.com/a?b=1',
      title: 'NSE circular',
      domain: 'nseindia.com',
    })
    expect(webPage({ url: 'http://example.com/' })?.title).toBe('example.com')
  })

  it.each([
    'javascript:alert(1)',
    'JavaScript:alert(1)',
    'data:text/html,<b>x</b>',
    'vbscript:x',
    'ftp://example.com/a',
    'https://trader:secret@example.com/',
    'https://trader@example.com/',
    'https://example.com/a b',
    'https://example.com/"onmouseover',
    '//example.com/a',
    '/relative',
    `https://example.com/${'a'.repeat(2100)}`,
  ])('is refused when it is %s', (url) => {
    expect(webPage({ url, title: 'x' })).toBeNull()
  })

  it('opens in a new tab with no opener and no referrer', () => {
    const opened = vi.spyOn(window, 'open').mockImplementation(() => null)
    openWebPage({ url: 'https://example.com/a', title: 'A', domain: 'example.com' })
    expect(opened).toHaveBeenCalledWith('https://example.com/a', '_blank', 'noopener,noreferrer')
  })

  it('is opened only when the view cites it', () => {
    const book = new SourceBook()
    const page = { url: 'https://example.com/a', title: 'A', domain: 'example.com' }
    book.setPages('card-1', [page])
    expect(book.citedPage('https://example.com/a')).toEqual(page)
    expect(book.citedPage('https://example.com/b')).toBeNull()
    book.deletePages('card-1')
    expect(book.citedPage('https://example.com/a')).toBeNull()
  })
})
