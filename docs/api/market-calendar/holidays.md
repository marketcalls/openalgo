# Holidays

Get market holidays for a specific year including special trading sessions.

## Endpoint URL

```http
Local Host   :  POST http://127.0.0.1:5000/api/v1/market/holidays
Ngrok Domain :  POST https://<your-ngrok-domain>.ngrok-free.app/api/v1/market/holidays
Custom Domain:  POST https://<your-custom-domain>/api/v1/market/holidays
```

## Sample API Request

```json
{
  "apikey": "<your_app_apikey>",
  "year": 2027
}
```

## Sample cURL Request

```bash
curl -X POST http://127.0.0.1:5000/api/v1/market/holidays \
  -H 'Content-Type: application/json' \
  -d '{
  "apikey": "<your_app_apikey>",
  "year": 2027
}'
```

## Sample API Response

Three of the holidays of 2027. On 1 January MCX closes at 17:00 and nothing else
closes, on 19 February only currency closes, and on 22 March MCX opens at 17:00.

```json
{
  "status": "success",
  "year": 2027,
  "timezone": "Asia/Kolkata",
  "data": [
    {
      "date": "2027-01-01",
      "description": "New Year Day",
      "holiday_type": "TRADING_HOLIDAY",
      "closed_exchanges": [],
      "open_exchanges": [
        {"exchange": "MCX", "start_time": 1798774200000, "end_time": 1798803000000},
        {"exchange": "NCO", "start_time": 1798774200000, "end_time": 1798803000000}
      ]
    },
    {
      "date": "2027-02-19",
      "description": "Chhatrapati Shivaji Maharaj Jayanti",
      "holiday_type": "TRADING_HOLIDAY",
      "closed_exchanges": ["CDS", "BCD"],
      "open_exchanges": []
    },
    {
      "date": "2027-03-22",
      "description": "Holi",
      "holiday_type": "TRADING_HOLIDAY",
      "closed_exchanges": ["NSE", "BSE", "NFO", "BFO", "CDS", "BCD"],
      "open_exchanges": [
        {"exchange": "MCX", "start_time": 1805715000000, "end_time": 1805739900000},
        {"exchange": "NCO", "start_time": 1805715000000, "end_time": 1805739900000}
      ]
    }
  ]
}
```

## Request Body

| Parameter | Description | Mandatory/Optional | Default Value |
|-----------|-------------|-------------------|---------------|
| apikey | Your OpenAlgo API key | Mandatory | - |
| year | Year to get holidays for (2020-2050) | Optional | Current year |

## Response Fields

| Field | Type | Description |
|-------|------|-------------|
| status | string | "success" or "error" |
| year | number | Year for which holidays are returned |
| timezone | string | Timezone (Asia/Kolkata) |
| data | array | Array of holiday objects |

### Holiday Object Fields

| Field | Type | Description |
|-------|------|-------------|
| date | string | Holiday date (YYYY-MM-DD) |
| description | string | Holiday name/reason |
| holiday_type | string | Type of holiday |
| closed_exchanges | array | Exchanges fully closed |
| open_exchanges | array | Exchanges with special sessions |

### Open Exchanges Object Fields

| Field | Type | Description |
|-------|------|-------------|
| exchange | string | Exchange code |
| start_time | number | Session start (epoch milliseconds) |
| end_time | number | Session end (epoch milliseconds) |

## Holiday Types

| Type | Description |
|------|-------------|
| TRADING_HOLIDAY | The exchanges in `closed_exchanges` are closed. An exchange named in neither list keeps its usual hours |
| SETTLEMENT_HOLIDAY | Settlement closed, trading may be open |
| SPECIAL_SESSION | Modified trading hours (e.g., Muhurat) |

## Notes

- Year must be between **2020 and 2050**
- **closed_exchanges** lists exchanges that are completely closed
- **open_exchanges** lists exchanges with special/partial sessions
- Times are in **epoch milliseconds**
- MCX often has evening sessions on NSE/BSE holidays

## Use Cases

- **Calendar planning**: Know trading days in advance
- **Strategy scheduling**: Adjust strategies for holidays
- **Risk management**: Plan for reduced liquidity days

---

**Back to**: [API Documentation](../README.md)
