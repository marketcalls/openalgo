/**
 * The JSON body of a reply from OpenAlgo's own server, read with its HTTP
 * status taken into account.
 *
 * The server explains a refused or failed request in the body
 * (`{ status: 'error', message }`), and pages show that message, so the body
 * is read whatever the status. What this adds is that a failed status can never
 * pass for a success: the body of such a reply comes back marked
 * `status: 'error'`, whatever it said, so a page that waits for
 * `status === 'success'` takes its failure path. A body that is not JSON (a
 * proxy's error page, a sign-in redirect) throws, exactly as `response.json()`
 * does, so a caller's `catch` still handles it.
 *
 * @param response - A `fetch` response from one of OpenAlgo's endpoints.
 * @returns The parsed body; for a failed status, an object marked as an error.
 */
export async function readJsonReply<T = any>(response: Response): Promise<T> {
  const body: unknown = await response.json()
  if (response.ok) return body as T
  if (body && typeof body === 'object' && !Array.isArray(body)) {
    return { ...(body as Record<string, unknown>), status: 'error' } as T
  }
  return { status: 'error' } as T
}
