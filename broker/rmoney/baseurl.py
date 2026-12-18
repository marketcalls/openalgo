"""RMoney broker base URLs configuration.

RMoney publishes these hosts without a port (xts.rmoneyindia.co.in). The
HostLookup on :4000 no longer answers.
"""

# HostLookup URL for RMoney XTS
HOSTLOOKUP_URL = "https://xts.rmoneyindia.co.in/hostlookup"

# Base URL for RMoney XTS Interactive API endpoints
BASE_URL = "https://xts.rmoneyindia.co.in"

# Base URL for RMoney XTS Market Data API (binary market data)
# Uses the same host but the market data API path is /apibinarymarketdata
MARKET_DATA_BASE_URL = BASE_URL

# Derived URLs for specific API endpoints
MARKET_DATA_URL = f"{MARKET_DATA_BASE_URL}/apibinarymarketdata"
INTERACTIVE_URL = f"{BASE_URL}/interactive"
