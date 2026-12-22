"""
OpenAlgo WebSocket 200-Level Market Depth Example
For brokers that support 200-level depth (Dhan Data APIs Pro plan, NSE/NFO, 3 symbols at a time)
"""

import logging
import os
import time

from openalgo import api

# Configure logging to see WebSocket debug output
logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger("depth_200_example")

# Initialize feed client with explicit parameters
client = api(
    api_key=os.getenv("OPENALGO_API_KEY"),  # Set OPENALGO_API_KEY in your environment
    host="http://127.0.0.1:5000",  # Replace with your API host
    ws_url="ws://127.0.0.1:8765",  # Explicit WebSocket URL (can be different from REST API host)
)

# Instruments for 200-level depth testing
# Use :200 suffix to request 200-level depth (e.g., "TCS:200")
# NFO also supports 200-level depth
instruments_list = [
    {"exchange": "NSE", "symbol": "TCS:200"},
]


def on_data_received(data: dict) -> None:
    logger.info("Market depth update: %s", data)


# Connect and subscribe
client.connect()
client.subscribe_depth(instruments_list, on_data_received=on_data_received)

# Wait a bit for WebSocket to connect and start receiving data
logger.info("Waiting for 200-level depth WebSocket to connect and receive data...")
time.sleep(3)

# Poll Market Depth data a few times
for i in range(15):
    depth = client.get_depth()
    logger.info("Poll %d: %s", i + 1, depth or "no depth data yet")
    time.sleep(1)

# Cleanup
client.unsubscribe_depth(instruments_list)
client.disconnect()
