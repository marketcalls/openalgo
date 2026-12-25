import { describe, expect, it } from 'vitest'
import {
  defaultClient,
  ownClientOf,
  type SignInDraft,
  signInDraftProblem,
  usesClientDocument,
} from './mcpSignInDraft'

function draft(patch: Partial<SignInDraft>): SignInDraft {
  return {
    method: 'oauth',
    client: 'register',
    clientId: '',
    clientSecret: '',
    headers: [],
    ...patch,
  }
}

describe('the default OAuth client', () => {
  it("is OpenAlgo's published client when the server takes it and OpenAlgo is public", () => {
    expect(
      defaultClient({ registration: true, clientDocument: true, clientDocumentReady: true })
    ).toBe('cimd')
  })

  it('is registration when OpenAlgo is not public, else your own client', () => {
    expect(
      defaultClient({ registration: true, clientDocument: true, clientDocumentReady: false })
    ).toBe('register')
    expect(
      defaultClient({ registration: false, clientDocument: true, clientDocumentReady: false })
    ).toBe('own')
    expect(
      defaultClient({ registration: false, clientDocument: false, clientDocumentReady: true })
    ).toBe('own')
  })
})

describe('Auto-connect', () => {
  it('needs both the client ID and its secret', () => {
    expect(signInDraftProblem(draft({ method: 'auto', clientId: 'desk' }))).toBe(
      'Enter the client ID and secret you created at the service.'
    )
    expect(
      signInDraftProblem(draft({ method: 'auto', clientId: 'desk', clientSecret: 's' }))
    ).toBeNull()
  })

  it('sends the client it gets its access with', () => {
    expect(ownClientOf(draft({ method: 'auto', clientId: ' desk ', clientSecret: ' s ' }))).toEqual(
      { id: 'desk', secret: 's' }
    )
  })
})

describe("OpenAlgo's client", () => {
  it('sends no client of the trader, only the choice', () => {
    const cimd = draft({ client: 'cimd', clientId: 'left-over' })
    expect(usesClientDocument(cimd)).toBe(true)
    expect(ownClientOf(cimd)).toBeUndefined()
    expect(usesClientDocument(draft({ method: 'header', client: 'cimd' }))).toBe(false)
  })
})
