"""
OpenAlgo WebSocket 20-Level Market Depth Example
For brokers that support 20-level depth (Dhan NSE/NFO)
"""

import logging
import os
import time

from openalgo import api

# Configure logging to see WebSocket debug output
logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)

# Initialize feed client with explicit parameters
client = api(
    api_key=os.getenv("OPENALGO_API_KEY"),  # Set OPENALGO_API_KEY in your environment
    host="http://127.0.0.1:5000",  # Replace with your API host
    ws_url="ws://127.0.0.1:8765",  # Explicit WebSocket URL (can be different from REST API host)
)

# Instruments for 20-level depth testing
# Use :20 suffix to request 20-level depth (e.g., "TCS:20")
# NFO also supports 20-level depth
instruments_list = [
    {"exchange": "NSE", "symbol": "TCS:20"},
]


def on_data_received(data):
    print("Market Depth Update:")
    print(data)


# Connect and subscribe
client.connect()
client.subscribe_depth(instruments_list, on_data_received=on_data_received)

# Wait a bit for WebSocket to connect and start receiving data
print("\nWaiting for 20-level depth WebSocket to connect and receive data...")
time.sleep(3)

# Poll Market Depth data a few times
for i in range(15):
    print(f"\nPoll {i + 1}:")
    depth = client.get_depth()
    if depth:
        print(depth)
    else:
        print("No depth data yet...")
    time.sleep(1)

# Cleanup
client.unsubscribe_depth(instruments_list)
client.disconnect()
