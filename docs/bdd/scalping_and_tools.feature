Feature: Scalping terminal and current analytics tools
  The scalping terminal combines session-authenticated discovery, execution, streaming, and server-side risk controls.

  # Source: blueprints/scalping.py:269, blueprints/scalping.py:301, blueprints/scalping.py:434
  Scenario: Scalping instrument discovery resolves underlyings expiries and strikes
    Given a session user has an OpenAlgo API key
    When the terminal selects an F&O exchange and underlying
    Then available expiries and an ATM-centered chain can be returned
    And MCX or CDS can use the current-month future as the underlying reference

  # Source: blueprints/scalping.py:621, blueprints/scalping.py:71
  Scenario: Scalping order entry enforces server-side quantity rails
    Given a scalping order request is session authenticated
    When the action, exchange, product, quantity, or lot multiple is invalid
    Then the server rejects the order before execution
    And manual clicks are capped at 20 lots and 100000 units

  # Source: blueprints/scalping.py:724, blueprints/scalping.py:826, blueprints/scalping.py:873
  Scenario: Scalping exits can only reduce existing exposure
    Given one or more tracked positions are open
    When a leg or all legs are closed
    Then the exit action is derived from the current position side
    And the requested exit cannot increase exposure

  # Source: database/scalping_db.py:46, database/scalping_db.py:291, blueprints/scalping.py:1043
  Scenario: Stop and trailing-stop state persists by mode and leg
    Given a live or analyzer position has a stop configuration
    When the stop state is saved
    Then it is keyed by symbol, exchange, product, and mode
    And malformed or non-reducible stop state is rejected

  # Source: services/scalping_risk_monitor_service.py:225, services/scalping_risk_monitor_service.py:541
  Scenario: Server risk monitor remains active after the browser leaves
    Given an active stop or target is stored
    When market-data ticks arrive after the scalping page closes
    Then the singleton monitor evaluates stop target and trailing behavior
    And a breach submits a freeze-safe risk-reducing exit

  # Source: services/scalping_exit.py:413, services/scalping_exit.py:122, utils/order_outcome.py:204
  Scenario: No order of a stop exit is sent twice
    Given a stop has fired and its exit goes out as several orders
    When the broker refuses some orders and gives no clear answer to others
    Then only a refused order is tried again, never for more than is open
    And an order without a clear answer keeps the stop on the row, marked "Needs you"
    And a stop the trader saves after that fires for the whole open position
    And a stop saved while the exit is still on its way arms nothing again
    And a new level for the same position keeps what a refused part's exit has sold

  # Source: services/scalping_risk_monitor_service.py:541, events/scalping_events.py:12, blueprints/scalping.py:1133
  Scenario: A stop that needs the trader is heard and can be armed again
    Given an order of a stop's exit got no clear answer from the broker
    When the answer fails to come
    Then the trader is told after 10 seconds, once for each exit, that there is none yet
    And how it ended is told, also when the trader closed the position or removed the stop meanwhile
    And a notice stays on every page until the trader closes it
    And every alert channel that hears of orders is told, again after 5 and 15 minutes while the position is open
    And Arm again lets the same stop fire once more

  # Source: services/scalping_risk_monitor_service.py:2118, services/scalping_risk_monitor_service.py:2311, blueprints/scalping.py:826, blueprints/scalping.py:873
  Scenario: The trader closes a position while its stop is selling it
    Given a stop has fired and its exit goes out as several orders
    When the trader presses Close or Close all, or removes the stop
    Then the exit sends no further order meanwhile
    And the Close leaves out what the exit has closed, what is on its way and what has no clear answer
    And an accepted Close takes the stop with it at once
    And whatever is open without a stop after that is told, with its quantity
    And the exit goes on when the Close was refused, also with a part of it that was
    And a second Close of the same position sends nothing until the first has its answer
    And nothing more is sent after a switch between Live and Analyze mode

  # Source: frontend/src/pages/Scalping.tsx:49, frontend/src/pages/Scalping.tsx:121
  Scenario: Scalping charts are opt-in and browser-persisted
    Given no chart preference has been stored
    When the scalping terminal opens
    Then live charts are off by default
    And the chart toggle and 1m 5m or 15m timeframe persist in local storage

  # Source: blueprints/arbitrage.py:24, services/arbitrage_service.py:19
  Scenario: Arbitrage tool builds a futures calendar-spread universe
    Given a session user selects one or more supported derivative exchanges
    When the arbitrage universe is requested
    Then near and later futures contracts are paired by underlying
    And the response includes a de-duplicated WebSocket subscription list

  # Source: blueprints/gamma_density.py:28, services/gamma_density_service.py:17, frontend/src/pages/OIRange.tsx:1
  Scenario: Gamma Density and OI Range derive views from option-chain data
    Given an underlying exchange and DDMMMYY expiry are valid
    When gamma density or OI range is opened
    Then Gamma Density returns gamma-times-OI and convexity-zone data
    And OI Range applies its strike-range view to option-chain data

  # Source: blueprints/strike_profile.py:profile_data, services/strike_profile_service.py
  Scenario: Strike Profile compares exposure across selected expiries
    Given the user selects valid underlying exchange and expiry dates
    When a strike profile is requested
    Then each selected expiry contributes option-chain GEX and DEX per strike
    And exposure values use the same rupees-crore units across expiries
    And a gamma flip is absent when no sign change exists in the loaded range

  # Source: restx_api/sector_rotation.py, services/sector_rotation_service.py:compute_sector_rotation
  Scenario: Sector Rotation retains usable members when one history is missing
    Given a valid benchmark and several cash or index instruments
    When daily or weekly rotation is computed from Historify or broker history
    Then each member is aligned with the benchmark independently
    And members with missing or short history return a reason without removing usable members
    And weekly alignment occurs before resampling
