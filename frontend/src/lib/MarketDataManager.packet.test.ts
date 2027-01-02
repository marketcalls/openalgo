import { expect, it } from 'vitest'
import MarketDataManager, { type MarketData } from './MarketDataManager'

it('keeps partial packets separate from the merged quote', () => {
  const manager = MarketDataManager.getInstance()
  const symbol = 'PACKET_TEST'
  const exchange = 'NSE'
  function receive(data: MarketData) {
    const message = JSON.stringify({ type: 'market_data', symbol, exchange, data })
    manager['handleMessage'](new MessageEvent('message', { data: message }))
    return manager.getCachedData(symbol, exchange)
  }

  expect(receive({ volume: 100, ltq: 5 })?.packet).toEqual({ volume: 100, ltq: 5 })
  const tick = receive({ ltp: 42 })
  expect(tick?.data).toMatchObject({ ltp: 42, volume: 100 })
  expect(tick?.packet).toEqual({ ltp: 42 })
})
