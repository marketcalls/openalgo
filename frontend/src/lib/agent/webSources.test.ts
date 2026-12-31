import { afterEach, describe, expect, it, vi } from 'vitest'
import { SourceBook } from './viewData'
import { openWebPage, webPage } from './webSources'

afterEach(() => {
  vi.restoreAllMocks()
})

describe('a cited web page', () => {
  it('is an http or https address, named by its title and its site', () => {
    expect(webPage({ url: 'https://www.nseindia.com/a?b=1', title: '  NSE   circular ' })).toEqual({
      cited: 'https://www.nseindia.com/a?b=1',
      url: 'https://www.nseindia.com/a?b=1',
      title: 'NSE circular',
      domain: 'nseindia.com',
    })
    expect(webPage({ url: 'http://example.com/' })?.title).toBe('example.com')
  })

  it('is shown and opened at the address the browser parsed', () => {
    const page = webPage({ url: 'HTTPS://Example.COM', title: 'x' })
    expect(page).toMatchObject({ cited: 'HTTPS://Example.COM', url: 'https://example.com/' })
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
    'https://example.com/\u202Egnp.exe',
    'https://exa\u200Bmple.com/',
    'https://example.com/\u2066a',
    'http://localhost:5000/api',
    'http://app.localhost/',
    'http://printer.local/',
    'http://127.0.0.1/',
    'http://2130706433/',
    'http://10.0.0.5/',
    'http://172.20.1.1/',
    'http://192.168.1.1/',
    'http://169.254.169.254/latest/meta-data',
    'http://[::1]/',
    'http://[fd00::1]/',
    'http://[fe80::1]/',
    `${window.location.origin}/agent`,
  ])('is refused when it is %s', (url) => {
    expect(webPage({ url, title: 'x' })).toBeNull()
  })

  it('opens in a new tab with no opener and no referrer', () => {
    const opened = vi.spyOn(window, 'open').mockImplementation(() => null)
    openWebPage({
      cited: 'https://example.com/a',
      url: 'https://example.com/a',
      title: 'A',
      domain: 'example.com',
    })
    expect(opened).toHaveBeenCalledWith('https://example.com/a', '_blank', 'noopener,noreferrer')
  })

  it('is opened only when the view cites it at an address the server accepted', () => {
    const book = new SourceBook()
    const page = webPage({ url: 'https://example.com/a', title: 'A' })
    const other = webPage({ url: 'https://example.com/b', title: 'B' })
    if (!page || !other) throw new Error('both pages are valid')
    book.setPages('card-1', [page, other])
    expect(book.citedPage('https://example.com/a')).toBeNull()

    book.allow(['https://example.com/a'])
    expect(book.webPages()).toEqual([page])
    expect(book.citedPage('https://example.com/a')).toEqual(page)
    expect(book.citedPage('https://example.com/b')).toBeNull()

    book.allow(['https://EXAMPLE.com/a'])
    expect(book.webPages()).toEqual([])

    book.allow(['https://example.com/a'])
    book.deletePages('card-1')
    expect(book.citedPage('https://example.com/a')).toBeNull()
  })
})
