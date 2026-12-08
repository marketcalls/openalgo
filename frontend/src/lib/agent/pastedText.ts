/** Text as a textarea holds it, every line break a single line feed. */
export function asTyped(raw: string): string {
  return raw.replace(/\r\n?/g, '\n')
}

/**
 * Pasted words without the blank lines around them. A browser copying a block
 * of a page puts line breaks after it (Chrome on Windows copies a paragraph as
 * the text and two CRLFs), which land in a message as empty lines. Lines inside
 * the text, blank or indented, are kept.
 */
export function pastedText(raw: string): string {
  return asTyped(raw)
    .replace(/^(?:[ \t]*\n)+/, '')
    .replace(/(?:\n[ \t]*)+$/, '')
}

/** Types `text` over the selection in `box`, as the browser's own paste would. */
export function insertIntoBox(box: HTMLTextAreaElement, text: string): void {
  // insertText keeps the paste on the browser's undo stack; setRangeText does not.
  if (
    typeof document.execCommand === 'function' &&
    document.execCommand('insertText', false, text)
  ) {
    return
  }
  box.setRangeText(text, box.selectionStart, box.selectionEnd, 'end')
}
