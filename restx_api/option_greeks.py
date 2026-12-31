import hashlib
import os

from flask import jsonify, make_response, request
from flask_restx import Namespace, Resource
from marshmallow import ValidationError

from database.auth_db import verify_api_key
from limiter import limiter
from services.option_greeks_service import get_option_greeks
from utils.logging import get_logger

from .data_schemas import OptionGreeksSchema

logger = get_logger(__name__)

# Rate limit for option greeks API
GREEKS_RATE_LIMIT = os.getenv("GREEKS_RATE_LIMIT", "30 per minute")

api = Namespace("optiongreeks", description="Option Greeks API")

# Initialize schema
option_greeks_schema = OptionGreeksSchema()


@api.route("", strict_slashes=False)
class OptionGreeks(Resource):
    @limiter.limit(GREEKS_RATE_LIMIT)
    def post(self):
        """
        Calculate Option Greeks (Delta, Gamma, Theta, Vega, Rho) and Implied Volatility

        This endpoint calculates option Greeks using Black-76 model for options
        across all supported exchanges (NFO, BFO, CDS, MCX).

        Required fields:
        - apikey: API key for authentication
        - symbol: Option symbol (e.g., NIFTY28NOV2424000CE)
        - exchange: Exchange code (NFO, BFO, CDS, MCX)

        Optional fields:
        - interest_rate: Risk-free interest rate (annualized %). Defaults to 0%
        - forward_price: Custom forward/synthetic futures price. If provided, skips underlying price fetch.
                        Useful for synthetic futures (Spot × e^rT) or illiquid underlyings.
        - underlying_symbol: Underlying symbol (e.g., NIFTY or NIFTY28NOV24FUT)
        - underlying_exchange: Underlying exchange (NSE_INDEX, NFO, etc.)
        - expiry_time: Custom expiry time in HH:MM format (e.g., "15:30")

        Example Request (with forward_price):
        {
            "apikey": "your_api_key",
            "symbol": "NIFTY02DEC2524000CE",
            "exchange": "NFO",
            "forward_price": 24550.75,
            "interest_rate": 7.0
        }

        Example Response:
        {
            "status": "success",
            "symbol": "NIFTY02DEC2524000CE",
            "exchange": "NFO",
            "underlying": "NIFTY",
            "strike": 24000,
            "option_type": "CE",
            "expiry_date": "02-Dec-2025",
            "days_to_expiry": 30.5,
            "forward_price": 24550.75,
            "option_price": 296.05,
            "interest_rate": 7.0,
            "implied_volatility": 15.25,
            "greeks": {
                "delta": 0.5234,
                "gamma": 0.000125,
                "theta": -4.9678,
                "vega": 30.7654,
                "rho": 0.001234
            }
        }

        From the expiry cut-off (15:30 for NFO and BFO, when the settlement
        price is fixed) to the close of that day's session the response is
        still a success: it carries intrinsic_value, time_value is 0,
        implied_volatility is null, delta is 1 or -1 for an in-the-money leg
        that is settled by delivery and 0 otherwise, the other Greeks are 0,
        and note says which price decided in or out of the money. After that
        close the response is an error: "Option has expired on DD-Mon-YYYY".
        """
        try:
            # Get request data
            data = request.json

            if data is None:
                return make_response(
                    jsonify(
                        {"status": "error", "message": "Request body is missing or invalid JSON"}
                    ),
                    400,
                )

            # Validate request data
            try:
                validated_data = option_greeks_schema.load(data)
            except ValidationError as err:
                logger.warning(f"Validation error in option greeks request: {err.messages}")
                return make_response(
                    jsonify(
                        {"status": "error", "message": "Validation failed", "errors": err.messages}
                    ),
                    400,
                )

            # Extract validated data
            api_key = validated_data.get("apikey")
            symbol = validated_data.get("symbol")
            exchange = validated_data.get("exchange")
            interest_rate = validated_data.get("interest_rate")
            forward_price = validated_data.get("forward_price")
            underlying_symbol = validated_data.get("underlying_symbol")
            underlying_exchange = validated_data.get("underlying_exchange")
            expiry_time = validated_data.get("expiry_time")

            # Verify API key
            if not verify_api_key(api_key):
                logger.warning(f"Invalid API key used for option greeks: sha256:{hashlib.sha256(api_key.encode()).hexdigest()[:12]}")
                return make_response(
                    jsonify({"status": "error", "message": "Invalid openalgo apikey"}), 401
                )

            # Get option Greeks
            logger.info(f"Calculating Greeks for {symbol} on {exchange}")
            if forward_price:
                logger.info(f"Using custom forward price: {forward_price}")
            elif underlying_symbol:
                logger.info(
                    f"Using custom underlying: {underlying_symbol} on {underlying_exchange or 'auto-detected'}"
                )
            if expiry_time:
                logger.info(f"Using custom expiry time: {expiry_time}")

            success, response, status_code = get_option_greeks(
                option_symbol=symbol,
                exchange=exchange,
                interest_rate=interest_rate,
                forward_price=forward_price,
                underlying_symbol=underlying_symbol,
                underlying_exchange=underlying_exchange,
                expiry_time=expiry_time,
                api_key=api_key,
            )

            if success:
                logger.info(f"Greeks calculated successfully: {symbol}")
            else:
                logger.error(f"Failed to calculate Greeks: {response.get('message')}")

            return make_response(jsonify(response), status_code)

        except Exception as e:
            logger.exception(f"Unexpected error in option greeks endpoint: {e}")
            return make_response(
                jsonify(
                    {
                        "status": "error",
                        "message": "Internal server error while calculating option Greeks",
                    }
                ),
                500,
            )
