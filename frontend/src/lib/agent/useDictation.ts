/**
 * Dictation into the composer box with the browser's own speech recognition.
 *
 * What is heard is written after what the box held when dictation began; it
 * never sends. A key pressed in the box, or a send, stops it at once
 * (`halt`), and nothing heard after that reaches the box.
 */

import { type RefObject, useCallback, useEffect, useRef, useState } from 'react'

/** The part of the Web Speech API's `SpeechRecognition` dictation uses. */
export interface SpeechRecognitionLike {
  continuous: boolean
  interimResults: boolean
  lang: string
  start: () => void
  stop: () => void
  abort: () => void
  onresult: ((event: SpeechResultsLike) => void) | null
  onerror: ((event: { error: string }) => void) | null
  onend: (() => void) | null
}

export interface SpeechResultsLike {
  resultIndex: number
  results: ArrayLike<{ isFinal: boolean; 0: { transcript: string } }>
}

type Recognizer = new () => SpeechRecognitionLike

/** The browser's speech recognition, prefixed in Chrome and Safari; null where there is none. */
export function speechRecognition(): Recognizer | null {
  const scope = globalThis as {
    SpeechRecognition?: Recognizer
    webkitSpeechRecognition?: Recognizer
  }
  return scope.SpeechRecognition ?? scope.webkitSpeechRecognition ?? null
}

export const NO_DICTATION = 'This browser cannot take dictation. Chrome, Edge and Safari can.'
export const MIC_REFUSED =
  'The browser was not allowed to use the microphone. Allow it in the site settings, then try again.'
export const NOTHING_HEARD = 'Nothing was heard. Try again closer to the microphone.'

function refusalOf(error: string): string | null {
  if (error === 'aborted') return null
  if (error === 'not-allowed' || error === 'service-not-allowed') return MIC_REFUSED
  if (error === 'no-speech') return NOTHING_HEARD
  return `Dictation stopped (${error}).`
}

/** ``base`` and what was heard, one space between. */
export function withHeard(base: string, heard: string): string {
  const said = heard.trim()
  if (!said) return base
  return base ? `${base.replace(/\s+$/, '')} ${said}` : said
}

export interface Dictation {
  supported: boolean
  listening: boolean
  error: string | null
  toggle: () => void
  /** Stops listening now; what was heard stays in the box and nothing later is written. */
  halt: () => void
}

export function useDictation({
  box,
  onWrite,
}: {
  box: RefObject<HTMLTextAreaElement | null>
  /** Called after the box's text changed, as typing would. */
  onWrite: () => void
}): Dictation {
  const [supported] = useState(() => speechRecognition() !== null)
  const [listening, setListening] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const recognizer = useRef<SpeechRecognitionLike | null>(null)
  const written = useRef('')

  const stop = useCallback(() => {
    recognizer.current?.stop()
  }, [])

  const halt = useCallback(() => {
    const recognition = recognizer.current
    if (!recognition) return
    recognizer.current = null
    recognition.abort()
    setListening(false)
  }, [])

  const start = useCallback(() => {
    const Recognition = speechRecognition()
    const element = box.current
    if (!Recognition || !element) return
    const base = element.value
    written.current = base
    const heard: string[] = []
    const recognition = new Recognition()
    recognition.continuous = true
    recognition.interimResults = true
    recognition.lang = document.documentElement.lang || navigator.language || 'en-IN'
    recognition.onresult = (event) => {
      const current = box.current
      if (!current || recognizer.current !== recognition) return
      if (current.value !== written.current) {
        recognition.abort()
        return
      }
      let interim = ''
      for (let index = event.resultIndex; index < event.results.length; index += 1) {
        const result = event.results[index]
        if (result.isFinal) heard[index] = result[0].transcript
        else interim += result[0].transcript
      }
      const text = withHeard(base, `${heard.join(' ')} ${interim}`)
      current.value = text
      written.current = text
      onWrite()
    }
    recognition.onerror = (event) => setError(refusalOf(event.error))
    recognition.onend = () => {
      if (recognizer.current !== recognition) return
      recognizer.current = null
      setListening(false)
    }
    recognizer.current = recognition
    setError(null)
    setListening(true)
    try {
      recognition.start()
    } catch {
      recognizer.current = null
      setListening(false)
      setError(NO_DICTATION)
    }
  }, [box, onWrite])

  const toggle = useCallback(() => {
    if (recognizer.current) stop()
    else start()
  }, [start, stop])

  useEffect(() => () => recognizer.current?.abort(), [])

  return { supported, listening, error, toggle, halt }
}
