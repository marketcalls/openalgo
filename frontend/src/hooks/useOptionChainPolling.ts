import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { fetchRefusalSentence } from '@/lib/serverSentence'
import type { OptionChainDataIdentity, OptionChainResponse } from '@/types/option-chain'
import { usePageVisibility } from './usePageVisibility'

interface UseOptionChainPollingOptions {
  enabled: boolean
  refreshInterval?: number
  pauseWhenHidden?: boolean
  derivativeExchange?: string
}

interface UseOptionChainPollingState {
  data: OptionChainResponse | null
  isLoading: boolean
  isConnected: boolean
  isPaused: boolean
  error: string | null
  lastUpdate: Date | null
  dataIdentity: OptionChainDataIdentity | null
}

/**
 * Hook for polling option chain data from REST API.
 * Supports page visibility to pause polling when tab is hidden.
 *
 * @param apiKey - OpenAlgo API key
 * @param underlying - Underlying symbol (NIFTY, BANKNIFTY, etc.)
 * @param exchange - Exchange code (NSE_INDEX, BSE_INDEX)
 * @param expiryDate - Expiry date in DDMMMYY format
 * @param strikeCount - Number of strikes to fetch
 * @param options - Polling options
 */
export function useOptionChainPolling(
  apiKey: string | null,
  underlying: string,
  exchange: string,
  expiryDate: string,
  strikeCount: number,
  options: UseOptionChainPollingOptions = {
    enabled: true,
    refreshInterval: 30000,
    pauseWhenHidden: true,
  }
) {
  const {
    enabled,
    refreshInterval = 30000,
    pauseWhenHidden = true,
    derivativeExchange = exchange,
  } = options
  const { isVisible } = usePageVisibility()

  const [state, setState] = useState<UseOptionChainPollingState>({
    data: null,
    isLoading: false,
    isConnected: false,
    isPaused: false,
    error: null,
    lastUpdate: null,
    dataIdentity: null,
  })

  const intervalRef = useRef<ReturnType<typeof setInterval> | null>(null)
  const abortControllerRef = useRef<AbortController | null>(null)
  const requestGenerationRef = useRef(0)

  // Drop the previous chain whenever the request identity changes. Without
  // this, useOptionChainLive briefly pairs the prior chain's option symbols
  // with the newly-switched optionExchange (e.g. NFO:SENSEX..., BFO:NIFTY...),
  // which the broker rejects as invalid subscriptions.
  //
  // Dropped while rendering, in the same render as the new identity, so no
  // render ever pairs the two; an effect would leave one that does.
  const identity = JSON.stringify([
    apiKey,
    underlying,
    exchange,
    derivativeExchange,
    expiryDate,
    strikeCount,
  ])
  const [stateIdentity, setStateIdentity] = useState(identity)
  if (identity !== stateIdentity) {
    setStateIdentity(identity)
    setState((prev) => ({
      ...prev,
      data: null,
      isLoading: false,
      error: null,
      lastUpdate: null,
      dataIdentity: null,
    }))
  }
  // A reply still out for the previous identity must not land on the new one.
  // Bumped as the new identity commits, before any reply can be applied.
  // biome-ignore lint/correctness/useExhaustiveDependencies: identity is the trigger; the body only bumps the generation
  useLayoutEffect(() => {
    requestGenerationRef.current += 1
  }, [identity])

  // Determine if polling should be active
  const shouldPoll = enabled && (!pauseWhenHidden || isVisible)

  const fetchData = useCallback(async () => {
    if (!apiKey || !underlying || !exchange || !expiryDate) {
      return
    }

    // Skip if already fetching
    if (abortControllerRef.current) {
      return
    }

    setState((prev) => ({ ...prev, isLoading: true }))

    const generation = requestGenerationRef.current
    const dataIdentity: OptionChainDataIdentity = {
      exchange: derivativeExchange,
      underlying,
      expiry: expiryDate,
    }
    const controller = new AbortController()
    try {
      abortControllerRef.current = controller

      const response = await fetch('/api/v1/optionchain', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({
          apikey: apiKey,
          underlying,
          exchange,
          expiry_date: expiryDate,
          strike_count: strikeCount,
          with_greeks: true,
        }),
        signal: controller.signal,
      })

      if (!response.ok) {
        // A busy or conflicting refusal (429, 409) carries a sentence written
        // for the trader, such as the broker pacing message; show that. Every
        // other failure keeps the text it always had.
        const sentence = await fetchRefusalSentence(response)
        throw new Error(sentence ?? `HTTP error! status: ${response.status}`)
      }

      const data: OptionChainResponse = await response.json()

      if (generation !== requestGenerationRef.current) return

      if (data.status === 'success') {
        setState((prev) => ({
          ...prev,
          data,
          isLoading: false,
          isConnected: true,
          error: null,
          lastUpdate: new Date(),
          dataIdentity,
        }))
      } else {
        setState((prev) => ({
          ...prev,
          isLoading: false,
          error: data.message || 'Failed to fetch option chain',
        }))
      }
    } catch (error) {
      if (generation !== requestGenerationRef.current) return
      if (error instanceof Error) {
        if (error.name === 'AbortError') {
          if (abortControllerRef.current === null) {
            setState((prev) => ({ ...prev, isLoading: false }))
          }
        } else {
          setState((prev) => ({
            ...prev,
            isLoading: false,
            error: error.message || 'Connection error',
            isConnected: false,
          }))
        }
      }
    } finally {
      if (abortControllerRef.current === controller) abortControllerRef.current = null
    }
  }, [apiKey, underlying, exchange, derivativeExchange, expiryDate, strikeCount])

  // Handle polling start/stop based on visibility
  useEffect(() => {
    if (!shouldPoll) {
      // Pause polling
      if (intervalRef.current) {
        clearInterval(intervalRef.current)
        intervalRef.current = null
      }
      setState((prev) => ({ ...prev, isPaused: !!enabled }))
      return
    }

    // Resume/start polling
    setState((prev) => ({ ...prev, isConnected: true, isPaused: false }))

    // Fetch immediately when becoming visible
    fetchData()

    // Set up interval
    intervalRef.current = setInterval(fetchData, refreshInterval)

    return () => {
      if (intervalRef.current) {
        clearInterval(intervalRef.current)
        intervalRef.current = null
      }
      if (abortControllerRef.current) {
        abortControllerRef.current.abort()
        abortControllerRef.current = null
      }
    }
  }, [shouldPoll, fetchData, refreshInterval, enabled])

  const refetch = useCallback(() => {
    fetchData()
  }, [fetchData])

  return {
    ...state,
    refetch,
  }
}
