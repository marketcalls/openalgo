# 15 - React UI And Analytics Surfaces

## Application Shell

`frontend/src/App.tsx` defines public, authenticated, standard-layout, and full-width routes. `frontend/src/components/layout/Layout.tsx` wraps every standard page in `AppChrome.tsx`, the one frame: the side rail or the top bar, the page title, the status strip, and on phones the bottom bar and the menu sheet. `FullWidthLayout.tsx` is used for dense workspaces; the agent's pages and the Historify chart page under it draw `AppChrome` themselves. `frontend/src/config/navigation.ts` determines the navigation entries and the side rail's groups.

## Operational Pages

| Area | Routes/pages |
|---|---|
| Account | Dashboard, OrderBook, TradeBook, Positions, Holdings |
| Automation | Strategy, Chartink, Python Strategy Host, Flow |
| Execution | Action Center, Analyzer, Sandbox, Scalping |
| Monitoring | PnL Tracker, Latency, Traffic, Health, Security, Logs |
| Configuration | API key, broker credentials, admin (including Device sign-in), Telegram, WhatsApp |
| Devices | `/device` (approve a phone or TV sign-in, outside the sidebar layout), `/devices` (Connected devices, in the profile menu after Action Center) |
| Data | Search, Historify, Download, Master Contract |

Account pages combine TanStack Query with Socket.IO-triggered refreshes. The active broker capability store controls exchange/feature options; app mode comes from the backend analyzer setting.

## Analytics And Trading Tools

The `/tools` page and home page derive the current 20-tool list from `frontend/src/lib/tools.ts`. Routed analytics surfaces include:

| Route | Purpose | Backend source |
|---|---|---|
| `/strategybuilder` | Multi-leg payoff, Greeks, P&L, strategy chart, OI | Multiple strategy services |
| `/optionchain` | Live option chain and quick execution | `option_chain_service.py` |
| `/ivchart` | Historical IV/Greeks charts | `iv_chart_service.py` |
| `/ivsmile` | Call/put IV smile and skew | `iv_smile_service.py` |
| `/volsurface` | 3D volatility surface | `vol_surface_service.py` |
| `/strikeprofile` | GEX/DEX grid across strikes and expiries | `strike_profile_service.py` |
| `/sector-rotation` | Relative rotation map against a benchmark | `sector_rotation_service.py` |
| `/portfolio-backtester` | Weighted portfolio backtest and tearsheet | `portfolio/`, REST portfolio API |
| `/sip-backtester` | Periodic-investment simulation | REST SIP API |
| `/portfolio-analyzer` | Holdings concentration, co-movement and resilience | REST portfolio API |
| `/gex` | Gamma exposure by strike | `gex_service.py` |
| `/gammadensity` | Gamma-times-OI and convexity zones | `gamma_density_service.py` |
| `/oitracker` | OI bars and PCR | `oi_tracker_service.py` |
| `/oirange` | Client-side strike-range OI view | Option-chain API |
| `/oiprofile` | Candles plus OI profile | `oi_profile_service.py` |
| `/maxpain` | Max-pain distribution | OI tracker max-pain route |
| `/straddle` | ATM straddle chart | `straddle_chart_service.py` |
| `/customstraddle` | Custom multi-leg straddle chart | `custom_straddle_service.py` |
| `/arbitrage` | Futures calendar-spread scanner | `arbitrage_service.py` |
| `/scalping` | Keyboard execution and server-side stop risk | `scalping.py`, risk monitor |

The registry controls tool discovery; `frontend/src/App.tsx` and backend route decorators control supported routes. The Strategy Module at `/strategy` and the tools Strategy Builder at `/strategybuilder` are separate surfaces.

## Live Data

Tools use the shared `MarketDataManager` through hooks rather than opening ad hoc browser feeds. Continuous option-chain or price views merge initial REST snapshots with WebSocket ticks. Pages use visibility controls and stale-data fallbacks to avoid unnecessary broker traffic.

## Shared Components

- `components/trading/`: order dialog, market depth, quote header, GTT and basket execution.
- `components/strategy-builder/`: leg editor, payoff, Greeks, P&L, strategy charts, portfolio save.
- `components/option-chain/`: column configuration and bar settings.
- `components/scalping/`: chart and stop-loss dialog.
- `components/ui/`: local Radix/shadcn-style primitives.

## Error And Loading Behavior

TanStack Query owns request states. Route modules are lazy-loaded, `ErrorBoundary.tsx` handles render failures, `PageLoader` covers route loading, and Sonner-based helpers in `frontend/src/utils/toast.ts` expose categorized user feedback.

## Key Files

| File | Purpose |
|---|---|
| `frontend/src/App.tsx` | Route inventory |
| `frontend/src/config/navigation.ts` | Navigation inventory |
| `frontend/src/api/trading.ts` | Account/trading client |
| `frontend/src/hooks/useOrderEventRefresh.ts` | Event-driven account refresh |
| `frontend/src/lib/MarketDataManager.ts` | Shared market-data subscriptions |
| `blueprints/react_app.py` | Production SPA route serving |
