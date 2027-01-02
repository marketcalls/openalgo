import os

from flask import jsonify, make_response, request
from flask_restx import Namespace, Resource
from marshmallow import Schema, ValidationError, validate
from marshmallow import fields as ma

from limiter import limiter
from restx_api.schemas import OrderSchema
from services.place_order_service import place_order
from utils.logging import get_logger

ORDER_RATE_LIMIT = os.getenv("ORDER_RATE_LIMIT", "10 per second")
api = Namespace("place_order", description="Place Order API")

# Initialize logger
logger = get_logger(__name__)

# Initialize schema
order_schema = OrderSchema()


@api.route("/", strict_slashes=False)
class PlaceOrder(Resource):
    @limiter.limit(ORDER_RATE_LIMIT)
    def post(self):
        """Place an order with the broker"""
        try:
            data = request.json

            # Validate and deserialize input
            try:
                order_data = order_schema.load(data)
            except ValidationError as err:
                error_response = {"status": "error", "message": str(err.messages)}
                return make_response(jsonify(error_response), 400)

            # Extract API key
            api_key = order_data.get("apikey", None)

            # Call the service function to place the order
            success, response_data, status_code = place_order(
                order_data=order_data, api_key=api_key
            )

            return make_response(jsonify(response_data), status_code)

        except Exception:
            logger.exception("An unexpected error occurred in PlaceOrder endpoint.")
            error_response = {
                "status": "error",
                "message": "An unexpected error occurred in the API endpoint",
            }
            return make_response(jsonify(error_response), 500)


class ProtectedOrderSchema(Schema):
    apikey = ma.Str(required=True, validate=validate.Length(min=1, max=256))
    request_id = ma.Str(required=True, validate=validate.Regexp(r"^[a-zA-Z0-9_-]{1,64}\Z"))
    operation = ma.Str(required=True, validate=validate.OneOf(["submit", "reconcile"]))
    strategy = ma.Str(required=True, validate=validate.Length(min=1, max=128))
    symbol = ma.Str(required=True, validate=validate.Length(min=1, max=64))
    exchange = ma.Str(required=True, validate=validate.Equal("CRYPTO"))
    product = ma.Str(required=True, validate=validate.Equal("NRML"))
    pricetype = ma.Str(required=True, validate=validate.Equal("MARKET"))
    action = ma.Str(required=True, validate=validate.OneOf(["BUY", "SELL"]))
    quantity = ma.Float(required=True, validate=validate.Range(min=0, min_inclusive=False))
    stop_loss = ma.Float(required=True, validate=validate.Range(min=0, min_inclusive=False))
    take_profit = ma.Float(required=True, validate=validate.Range(min=0, min_inclusive=False))


@api.route("/protected", strict_slashes=False)
class ProtectedOrder(Resource):
    @limiter.limit(ORDER_RATE_LIMIT)
    def post(self):
        """Submit or reconcile a CoinDCX futures entry with position TP/SL."""
        from services.protected_order_service import protected_order

        try:
            data = ProtectedOrderSchema().load(request.get_json(silent=True))
        except ValidationError as err:
            return {"status": "error", "message": str(err.messages)}, 400
        try:
            return protected_order(data)
        except Exception:
            logger.exception("Could not confirm protected order state")
            return {
                "status": "error",
                "message": "State unknown. Reconcile the same request_id and check CoinDCX. Do not resubmit.",
            }, 503
