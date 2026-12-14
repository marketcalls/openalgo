"""
OpenAlgo WebSocket Feed Example
"""

import os
import time

from openalgo import api

# Initialize feed client with explicit parameters
client = api(
    api_key=os.getenv("OPENALGO_API_KEY"),  # Set OPENALGO_API_KEY in your environment
    host="http://127.0.0.1:5000",  # Replace with your API host
    ws_url="ws://127.0.0.1:8765",  # Explicit WebSocket URL (can be different from REST API host)
)

# MCX instruments for testing
instruments_list = [{"exchange": "NSE", "symbol": "TCS", "exchange": "NSE", "symbol": "INFY"}]


def on_data_received(data):
    print("LTP Update:")
    print(data)


# Connect and subscribe
client.connect()
client.subscribe_ltp(instruments_list, on_data_received=on_data_received)

# Poll LTP data a few times
for i in range(100):
    print(f"\nPoll {i + 1}:")
    print(client.get_ltp())
    time.sleep(0.5)

# Cleanup
client.unsubscribe_ltp(instruments_list)
client.disconnect()
