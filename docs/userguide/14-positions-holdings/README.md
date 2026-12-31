# 14 - Positions & Holdings

## Positions and Holdings

**Positions** describe the broker/sandbox position book: intraday equity, derivatives, delivery trades where returned, and crypto derivatives on a compatible broker. Brokers can also return squared-off rows with quantity zero and realized P&L.

**Holdings** describe delivery assets returned by the broker. Availability, average cost and fields vary by adapter. Holdings is hidden for crypto brokers.

Quantity is units, with positive net quantity long, negative short and zero flat. For derivatives, use the contract's current lot size when translating lots into an order quantity; do not assume the position quantity is already a number of lots.

## Positions Page

Open **Positions** in the side rail (or the top bar; on a phone, the bottom bar) or `/positions`. Read symbol, exchange, product, strategy, net quantity, average price, LTP and P&L. Use the page's filters, sorting, Refresh and export controls to inspect the book. Price updates depend on feed availability; use broker books when reconciling a discrepancy.

- **Chart** opens the instrument in `/charts`.
- **Close** on a nonzero row requests a market exit for that symbol, exchange and product. It always closes the whole position at the broker. When more than one strategy holds it, or a strategy and you, Close first asks and names the mode (Live or Sandbox), the whole quantity and each holder. In every other case it closes at once, also when you placed it from several pages or the page cannot tell who holds the position. A squared-off row has no Close button.
- **Close All** asks for confirmation and requests exits for the account's open positions, whatever the filters show. The question names the mode and each position, and says how many your filters hide. Review all exposure before confirming. Close All is off only when the positions were read and none is open.

While Close or Close All is asking, the quantities, the holders and the list follow each refresh, and the answer closes whatever is open by then. If the last refresh failed, the question says since when, and you can still close. The question goes away only when the mode changes, or when the one position it is about is already closed; nothing is sent then, and a message says why. If another tab has switched the mode since the page last refreshed, Close and Close All close nothing, say so, and change the page to the mode OpenAlgo is in.

### Positions by strategy

The broker keeps one position per contract. OpenAlgo splits it between your strategies, and its own pages you place orders from, by the orders each one sent. The **Strategy** column shows:

| Tag | Meaning |
|---|---|
| A strategy's name | That strategy holds the whole position |
| Charts, Scalping, Option Chain, Holdings, GTT, Calendar Arbitrage or Positions | You placed it from that page of OpenAlgo |
| OpenAlgo | The order came through OpenAlgo without a strategy's name, for example from an API call that left it blank |
| Manual | No order of OpenAlgo explains it: you traded in the broker's own app, or a GTT triggered at the broker |
| EMA Cross + Charts | Two holders share it |
| 3 holders | More than two share it |
| Not confirmed | OpenAlgo cannot say whose this part is: an order it sent has not been seen to fill, or the trade is from before Live and Sandbox were kept apart |
| "Charts" (strategy) | A strategy that is itself called Charts, or like another page, or Manual |
| `--` | The strategies could not be read. The positions themselves are correct; press Refresh to try again |

Point at a tag with a dotted line, move to it with the keyboard or tap it to see each share or the reason. Shares can point in opposite directions: 100 bought by one strategy and 150 sold by another is a position of -50. If you sell part of a strategy's quantity in the broker's own app, Manual shows a negative quantity. Two strategies can also cancel each other out: the broker then shows 0 and has nothing to close, while each strategy still shows its own share.

The pages of OpenAlgo and Manual count as one holder: you. When you buy 100 from Charts and sell 40 from Scalping, you hold 60, shown under Charts. When you sell all 100 from Scalping, the position is closed and reads Charts + Scalping, with the profit you made. Later orders count first: buy 100 from Scalping the next day, and the position reads Scalping. When you group by strategy and a strategy has or had a part too, your part shows the average price and P&L of your own orders. If you traded it from more than one page and held it overnight, it shows them only when the recorded orders add up to the broker's P&L, and `--` otherwise.

In **Settings**, choose **Strategy** under Grouping to see the shares under each strategy, or pick names under Strategy to see only theirs. Each row is then one share.

- A share's average price and P&L come from its own orders. When they do not explain the whole share, the figure is `--`, and so is any total that needs it. This is usual for Manual when you traded in the broker's own app.
- Without a strategy filter, Total P&L is the broker's. With one, it is the total of the rows shown, and a line above the table says how many positions the filter hides because they are not confirmed.
- The shares are OpenAlgo's own count. The broker's average can differ, so the P&L of the shares need not add up to the broker's P&L for the position.
- Export writes the rows shown, with a Strategy column.

A notice such as "EMA Cross held SBIN before OpenAlgo kept Live and Sandbox apart. Which was it?" is about a trade OpenAlgo could not sort by itself. Choose **Live** or **Sandbox** once and it goes away.

### Orders and trades by strategy

**Order Book** and **Trade Book** have the same **Strategy** column, in Live and in Sandbox. It names whoever sent the order, in the words of the table above. Two strategies of one name carry their ids, such as **Breakout (OpenAlgo Routine 7)**, so that you can filter by either. A script you run on several symbols is one strategy. Three more things can stand there:

- **Positions** is an order of the Close button, and **Square-off** one of Close All, or of the sandbox's own square-off at the end of the day.
- **Manual** is an order OpenAlgo has no record of sending: from the broker's own app, or from a GTT the broker triggered. At Fyers, CoinDCX, Paytm and Pocketful, Close All in Live also reads Manual, because OpenAlgo gets no order numbers for it there. In Sandbox nothing reads Manual. An order reads Manual only after OpenAlgo has looked for its strategy twice, two seconds apart.
- `--` in the Trade Book at 5paisa in Live: 5paisa numbers a trade otherwise than its order, so OpenAlgo cannot tell which order it is of. The Order Book shows the strategy.

Open **Filters** and pick names under **Strategy** to see only their orders or trades. The filter is off until you choose one, and off again when you come back to the page. It works together with the other filters, and the counts above the table are then those of the strategies chosen. An order whose strategy is not known yet, or could not be read, stays in view. Export writes the rows shown, with Strategy as the last column.

**Cancel All** in the Order Book always cancels every open order, whatever the filters show. The question says how many of them your filters hide.

An accepted exit is not proof of a fill. Check the resulting orders, trades and remaining position, including any partial or rejected exit. Read the returned message if Semi-Auto or another service restriction refuses the operation.

The web row-level close is an authenticated session action. It is distinct from public `POST /api/v1/closeposition`, which closes all open positions; adding a symbol to that public request does not make it a single-position close. See [ClosePosition](../../api/order-management/closeposition.md).

## Holdings Page

Open **Holdings** from the side rail or `/holdings` on a supported broker. It shows the holdings and values returned by the account service and offers export and order actions. Review the instrument, product and quantity in an order dialog before submitting an Add or Exit order.

An unavailable average price does not establish a zero cost basis. Historical analysis of today's holdings is available in [Portfolio Analyzer](../31-tools/README.md#17-portfolio-analyzer-portfolio-analyzer); it is different from a record of your own purchases and realized returns.

## API References

| Task | Reference |
|---|---|
| Read positions | [PositionBook](../../api/account-services/positionbook.md) |
| Read holdings | [Holdings](../../api/account-services/holdings.md) |
| Read a symbol/product's open quantity | [OpenPosition](../../api/order-information/openposition.md) |
| Submit a specific offsetting order | [PlaceOrder](../../api/order-management/placeorder.md) |
| Move toward a target position | [Smart Orders](../12-smart-orders/README.md) |
| Close all open positions | [ClosePosition](../../api/order-management/closeposition.md) |

The `strategy` field labels order provenance, and the Strategy column is built from it; it does not isolate independent positions at the broker. Coordinate scripts that trade the same symbol, exchange and product.

## Mode and Process Changes

Live and Analyze books are separate. Changing mode does not move or close positions. Stopping a strategy process or logging out is also not a position-close instruction. Reconcile positions at the destination where their entries actually went before changing mode, switching brokers or restarting automation.

If an order request loses its response, check the broker's order book, trades and positions before resubmitting. A zero row or stale local view is not a substitute for checking the broker's current state.

---

**Previous**: [13 - Basket Orders](../13-basket-orders/README.md)

**Next**: [15 - Analyzer Mode](../15-analyzer-mode/README.md)
