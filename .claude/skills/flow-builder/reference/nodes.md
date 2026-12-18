# Flow node reference

Generated from `services/flow_workflow_validator.py` and
`services/flow_executor_service.py` by `generate_reference.py`. Do not hand-edit:
regenerate it instead, so the table cannot drift from the contract.

**63 node types.** `Required` is what strict validation
always demands at import and activation; some nodes need more in some cases,
listed under **Conditionally required**. `Also read` is every other `data` key
the executor looks at, so it is the complete set of what a node responds to.

## Every node

| Type | Kind | Required | Also read |
|---|---|---|---|
| `andGate` | gate | none | `inputCount` |
| `barOffset` | action | `symbol`, `exchange` | `interval`, `offsetBars`, `outputVariable`, `source` |
| `basketOrder` | order | `orders` | `basketName`, `outputVariable`, `price`, `priceType`, `product`, `triggerPrice` |
| `calendar` | action | none | `date`, `outputVariable` |
| `cancelAllOrders` | action | none | `outputVariable` |
| `cancelOrder` | order | `orderId` | - |
| `closePositions` | order | none | `exchange`, `outputVariable`, `product`, `strategyTag`, `symbol` |
| `delay` | action | none | `delayMs`, `delayUnit`, `delayValue` |
| `discordAlert` | action | `message` | - |
| `expiry` | action | `symbol`, `exchange` | `instrumenttype`, `outputVariable` |
| `fundCheck` | condition | none | `minAvailable`, `operator`, `threshold` |
| `funds` | action | none | `outputVariable` |
| `getDepth` | action | `symbol`, `exchange` | `outputVariable` |
| `getOrderStatus` | action | `orderId` | `outputVariable` |
| `getQuote` | action | `symbol`, `exchange` | `outputVariable` |
| `group` | action | none | - |
| `history` | action | `symbol`, `exchange`, `interval` | `days`, `endDate`, `outputVariable`, `startDate` |
| `holdings` | action | none | `outputVariable` |
| `holidays` | action | none | `outputVariable`, `year` |
| `httpRequest` | action | `url` | `body`, `headers`, `method`, `outputVariable`, `timeout` |
| `indicator` | action | `indicatorName` | `exchange`, `interval`, `lookbackBars`, `offsetBars`, `outputVariable`, `params`, `source`, `sourceField`, `sourceSeries`, `symbol`, `tailBars` |
| `intervals` | action | none | `outputVariable` |
| `log` | action | none | `level`, `message` |
| `margin` | action | none | `action`, `exchange`, `outputVariable`, `price`, `priceType`, `pricetype`, `product`, `quantity`, `symbol`, `triggerPrice`, `trigger_price` |
| `mathExpression` | action | `expression` | `outputVariable` |
| `modifyOrder` | order | `orderId` | `action`, `exchange`, `newPrice`, `newQuantity`, `newTriggerPrice`, `outputVariable`, `price`, `priceType`, `pricetype`, `product`, `quantity`, `symbol`, `triggerPrice` |
| `multiQuotes` | action | `symbols` | `exchange`, `outputVariable` |
| `notGate` | gate | none | `inputCount` |
| `openPosition` | action | `symbol`, `exchange` | `outputVariable`, `product` |
| `optionChain` | action | `underlying` | `exchange`, `expiryDate`, `outputVariable`, `strikeCount` |
| `optionSymbol` | action | `underlying`, `optionType` | `exchange`, `expiryDate`, `offset`, `outputVariable` |
| `optionsMultiOrder` | order | `underlying`, `quantity` | `action`, `exchange`, `expiryDate`, `expiryType`, `legs`, `orderLegs`, `outputVariable`, `price`, `priceType`, `product`, `strangleWidth`, `strategy`, `strategyTag`, `strategyType`, `triggerPrice` |
| `optionsOrder` | order | `underlying`, `action`, `quantity` | `exchange`, `expiryDate`, `expiryType`, `offset`, `optionType`, `outputVariable`, `price`, `priceType`, `product`, `splitSize`, `strategyTag`, `triggerPrice` |
| `orGate` | gate | none | `inputCount` |
| `orderBook` | action | none | `outputVariable` |
| `orderUpdateTrigger` | trigger | none | - |
| `placeOrder` | order | `symbol`, `exchange`, `action`, `quantity` | `outputVariable`, `price`, `priceType`, `product`, `strategyTag`, `triggerPrice` |
| `positionBook` | action | none | `outputVariable` |
| `positionCheck` | condition | `symbol`, `exchange`, `condition` | `product`, `threshold` |
| `priceAlert` | trigger | `symbol`, `exchange`, `condition` | `outputVariable`, `price`, `priceLower`, `priceUpper` |
| `priceCondition` | condition | `symbol`, `exchange`, `operator` | `field`, `threshold`, `value` |
| `priorPeriodOhlc` | action | `symbol`, `exchange` | `outputVariable`, `period`, `source` |
| `slackAlert` | action | `message` | - |
| `smartOrder` | order | `symbol`, `exchange`, `action`, `quantity` | `outputVariable`, `positionSize`, `price`, `priceType`, `product`, `strategyTag`, `triggerPrice` |
| `splitOrder` | order | `symbol`, `exchange`, `action`, `quantity`, `splitSize` | `outputVariable`, `price`, `priceType`, `product`, `strategyTag`, `triggerPrice` |
| `start` | trigger | none | - |
| `strategyPnl` | action | none | `outputVariable`, `strategy` |
| `subscribeDepth` | action | `symbol`, `exchange` | `outputVariable` |
| `subscribeLtp` | action | `symbol`, `exchange` | `outputVariable` |
| `subscribeQuote` | action | `symbol`, `exchange` | `outputVariable` |
| `symbol` | action | `symbol`, `exchange` | `outputVariable` |
| `syntheticFuture` | action | `underlying` | `exchange`, `expiryDate`, `outputVariable` |
| `telegramAlert` | action | `message` | - |
| `timeCondition` | condition | none | `conditionType`, `operator`, `targetTime` |
| `timeWindow` | condition | none | `endTime`, `invertCondition`, `startTime` |
| `timings` | action | none | `date`, `outputVariable` |
| `tradeBook` | action | none | `outputVariable` |
| `unsubscribe` | action | none | `exchange`, `streamType`, `symbol` |
| `varCondition` | condition | `leftValue`, `operator` | `rightValue` |
| `variable` | action | `variableName` | `jsonPath`, `name`, `operation`, `sourceVariable`, `value` |
| `waitUntil` | action | `targetTime` | - |
| `webhookTrigger` | trigger | none | - |
| `whatsappAlert` | action | `message` | `to` |

## Enumerated values

Matching is case-insensitive: a payload sending `buy` is accepted for `BUY`.

| Field | Accepted |
|---|---|
| `action` | `BUY`, `SELL` |
| `exchange` | `BCD`, `BFO`, `BSE`, `BSE_INDEX`, `CDS`, `CRYPTO`, `GLOBAL_INDEX`, `MCX`, `MCX_INDEX`, `NCDEX`, `NCO`, `NFO`, `NSE`, `NSE_INDEX` |
| `product` | `CNC`, `MIS`, `NRML` |
| `priceType` | `LIMIT`, `MARKET`, `SL`, `SL-M` |
| `optionType` | `CE`, `PE` |
| `expiryType` | `current_month`, `current_week`, `next_month`, `next_week`, or a `DDMMMYY` date |
| leg `strikeMode` | `OFFSET`, `STRIKE` |
| `offset` | `ATM`, `ITM1`-`ITM50`, `OTM1`-`OTM50` |

## Leg keys

Each entry of an `optionsMultiOrder` `legs` list is read for
`action`, `expiry`, `expiryType`, `offset`, `optionType`, `price`, `priceType`, `pricetype`, `product`, `quantity`, `splitSize`, `splitsize`, `strike`, `strikeMode`, `triggerPrice`, `trigger_price`. A leg's `expiry` and `expiryType`
override the node's.

## Conditionally required

- `fundCheck`: one of `minAvailable`, `threshold`.
- `priceAlert`: `price` when `condition` is `greater_than`, `less_than`, `crossing`, `crossing_up`, `crossing_down`.
- `priceAlert`: `priceLower`, `priceUpper` when `condition` is `entering_channel`, `inside_channel`, `exiting_channel`, `outside_channel`.
- `priceAlert`: `percentage` when `condition` is `moving_up_percent`, `moving_down_percent`.

These rules live in code rather than in a table, so `validate.py` is the check:

- `indicator`: `symbol` and `exchange`, unless `sourceSeries` is set.
- `optionSymbol`, `optionChain`: `expiryDate`, unless `underlying` names an
  expiry or is a `{{reference}}`.
- `syntheticFuture`: `expiryDate`.
- `variable`: `sourceVariable` for `get` and `stringify`; `value` for `add`,
  `subtract`, `multiply`, `divide` and `parse_json`.
- `orderUpdateTrigger`: `orderId` (a literal, not a reference) or `symbol`.
- `optionsMultiOrder`: a non-empty `legs` when `strategy` is `custom`. Set
  `strategy` explicitly: the importer reads a missing one as `straddle`, the
  executor as `custom`.

## Kinds

- **trigger** (`orderUpdateTrigger`, `priceAlert`, `start`, `webhookTrigger`) - a workflow needs
  exactly one, and it is the single execution root. Of these,
  `priceAlert`
  also branches like a condition.
- **condition** - fans out into TRUE and FALSE branches. An edge leaving one
  sets `sourceHandle` to `true` or `false` (`yes` and `no` also work); an edge
  without one runs whatever the result.
- **gate** - waits for every wired input, and for `inputCount` inputs, before
  firing once, then branches like a condition. Edges into `andGate` and
  `orGate` may name a slot as `targetHandle` `input-0`, `input-1` and so on.
- **order** - reaches a broker. An unresolved `{{reference}}` in an
  order-defining field (`action`, `exchange`, `expiryDate`, `legs`, `newPrice`, `newQuantity`, `newTriggerPrice`, `optionType`, `orderId`, `orders`, `positionSize`, `price`, `priceType`, `pricetype`, `product`, `quantity`, `splitSize`, `strike`, `symbol`, `triggerPrice`, `underlying`)
  fails the node instead of becoming a default. Label fields such as
  `strategyTag` and `outputVariable` are not checked.
- **action** - everything else: data, utility, streaming.

## Nodes with no executor branch

`group`

These are handled inline or by the graph walk rather than by a node method.
