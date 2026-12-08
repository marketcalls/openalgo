/** One call awaiting a decision: the tool name and its arguments, already redacted by the server. */
export function RequestedCall({ tool, args }: { tool: string; args: Record<string, unknown> }) {
  return (
    <li className="rounded-md border border-amber-500/40 bg-background/60 p-2 dark:border-amber-600/40">
      <p className="text-xs font-medium text-foreground">{tool}</p>
      <pre className="mt-1 max-h-40 overflow-auto font-mono text-[11px] leading-relaxed whitespace-pre-wrap break-words text-muted-foreground">
        {JSON.stringify(args, null, 2)}
      </pre>
    </li>
  )
}

/**
 * A call missing a required argument would be approved as an order with no
 * symbol or quantity, and refused by the tool only after the approval. The
 * server names what is missing from the tool's own signature, so a tool that
 * takes no arguments at all (cancel every order, close every position) is not
 * mistaken for one whose details were lost.
 */
export function MissingDetails({ missing }: { missing: readonly string[] }) {
  if (missing.length === 0) return null
  return (
    <p className="text-xs text-amber-900 dark:text-amber-200">
      Some details did not arrive ({missing.join(', ')}), so this cannot be approved. Reject it and
      ask again.
    </p>
  )
}
