"""API-key access to the installation's Historify watchlist and download scheduler."""

import os
from typing import Any
from uuid import uuid4

from flask import Response, jsonify, make_response, request
from flask_restx import Namespace, Resource
from marshmallow import Schema, ValidationError, fields, validate

from database.auth_db import verify_api_key
from database.user_db import find_user_by_exact_username
from limiter import limiter

api = Namespace("historify", description="Historify watchlist, downloads and schedules")
API_RATE_LIMIT = os.getenv("API_RATE_LIMIT", "10 per second")


class Symbol(Schema):
    symbol = fields.String(required=True, validate=validate.Regexp(r"^\S{1,128}\Z"))
    exchange = fields.String(required=True, validate=validate.Regexp(r"^[A-Z0-9_]{1,32}\Z"))


class Bulk(Schema):
    symbols = fields.List(
        fields.Nested(Symbol), required=True, validate=validate.Length(min=1, max=500)
    )


class Interval(Schema):
    data_interval = fields.String(
        load_default="daily", validate=validate.OneOf(["daily", "D", "1m"])
    )


class Download(Interval):
    from_date = fields.Date(required=True)
    to_date = fields.Date(required=True)
    incremental = fields.Boolean(load_default=False)


class Schedule(Interval):
    name = fields.String(validate=validate.Length(min=1, max=100))
    schedule_type = fields.String(required=True, validate=validate.OneOf(["daily", "interval"]))
    run_time = fields.String(validate=validate.Regexp(r"^(?:[01]\d|2[0-3]):[0-5]\d\Z"))
    interval_value = fields.Integer(strict=True, validate=validate.Range(min=1, max=1440))
    interval_unit = fields.String(validate=validate.OneOf(["minutes", "hours"]))
    lookback_days = fields.Integer(
        strict=True, load_default=1, validate=validate.Range(min=1, max=365)
    )


class Job(Schema):
    job_id = fields.String(required=True, validate=validate.Regexp(r"^[0-9a-f]{8}\Z"))


def _error(message: str, code: int = 400) -> Response:
    return make_response(jsonify(status="error", message=message), code)


def _result(result: tuple[bool, dict, int]) -> Response:
    _, body, code = result
    if code >= 500:
        return _error("Historify operation failed", code)
    return make_response(jsonify(body), code)


class HistorifyResource(Resource):
    schema: Schema

    @limiter.limit(API_RATE_LIMIT)
    def post(self) -> Response:
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return _error("A JSON object with an apikey is required")
        data = body.copy()
        key = data.pop("apikey", None)
        if not isinstance(key, str) or not 1 <= len(key) <= 256:
            return _error("A valid apikey is required")
        username = verify_api_key(key)
        # Historify tables and recurring jobs are installation-wide.
        user = find_user_by_exact_username(username) if username else None
        if not user or not user.is_admin:
            return _error("Invalid OpenAlgo API key", 403)
        if "incremental" in data and not isinstance(data["incremental"], bool):
            return _error("incremental must be a boolean")
        try:
            values = self.schema.load(data)
        except ValidationError as exc:
            return make_response(jsonify(status="error", message=exc.messages), 400)
        if values.get("data_interval") == "daily":
            values["data_interval"] = "D"
        return self.run(values, key)

    def run(self, data: dict[str, Any], key: str) -> Response:
        raise NotImplementedError


@api.route("/watchlist/list", strict_slashes=False)
class WatchlistList(HistorifyResource):
    schema = Schema()

    def run(self, data: dict, key: str) -> Response:
        from services.historify_service import get_watchlist

        return _result(get_watchlist())


@api.route("/watchlist/add", strict_slashes=False)
class WatchlistAdd(HistorifyResource):
    schema = Symbol()

    def run(self, data: dict, key: str) -> Response:
        from services.historify_service import add_to_watchlist

        return _result(add_to_watchlist(**data))


@api.route("/watchlist/bulk", strict_slashes=False)
class WatchlistBulk(HistorifyResource):
    schema = Bulk()

    def run(self, data: dict, key: str) -> Response:
        from services.historify_service import bulk_add_to_watchlist

        return _result(bulk_add_to_watchlist(data["symbols"]))


@api.route("/watchlist/remove", strict_slashes=False)
class WatchlistRemove(HistorifyResource):
    schema = Symbol()

    def run(self, data: dict, key: str) -> Response:
        from services.historify_service import remove_from_watchlist

        return _result(remove_from_watchlist(**data))


@api.route("/download", strict_slashes=False)
class DownloadWatchlist(HistorifyResource):
    schema = Download()

    def run(self, data: dict, key: str) -> Response:
        from services.historify_service import create_and_start_job, get_watchlist

        if data["from_date"] > data["to_date"]:
            return _error("from_date must not be later than to_date")
        ok, watchlist, code = get_watchlist()
        if not ok:
            return _error("Cannot read the watchlist", code)
        symbols = [
            {"symbol": row["symbol"], "exchange": row["exchange"]} for row in watchlist["data"]
        ]
        return _result(
            create_and_start_job(
                job_type="watchlist",
                symbols=symbols,
                interval=data["data_interval"],
                start_date=data["from_date"].isoformat(),
                end_date=data["to_date"].isoformat(),
                api_key=key,
                incremental=data["incremental"],
            )
        )


@api.route("/jobs/status", strict_slashes=False)
class JobStatus(HistorifyResource):
    schema = Job()

    def run(self, data: dict, key: str) -> Response:
        from database.historify_db import get_download_job

        job = get_download_job(data["job_id"])
        if not job or job["job_type"] != "watchlist":
            return _error("Job not found", 404)
        summary = {
            k: job[k]
            for k in ("id", "status", "total_symbols", "completed_symbols", "failed_symbols")
        }
        return jsonify(status="success", job=summary)


@api.route("/schedules/create", strict_slashes=False)
class CreateSchedule(HistorifyResource):
    schema = Schedule()

    def run(self, data: dict, key: str) -> Response:
        from services.historify_scheduler_service import get_historify_scheduler

        daily = data["schedule_type"] == "daily"
        if daily and (
            "run_time" not in data or "interval_value" in data or "interval_unit" in data
        ):
            return _error("Daily schedules require run_time and no interval settings")
        if not daily and ("interval_value" not in data or "run_time" in data):
            return _error("Interval schedules require interval_value and no run_time")
        name = data.pop("name", "Historify watchlist").strip()
        if not name:
            return _error("Schedule name cannot be blank")
        scheduler = get_historify_scheduler()
        try:
            if not scheduler.scheduler.running:
                return _error("Historify scheduler unavailable", 503)
        except RuntimeError:
            return _error("Historify scheduler unavailable", 503)
        schedule_id = uuid4().hex[:8]
        ok, _ = scheduler.add_schedule(
            schedule_id=schedule_id,
            name=name,
            time_of_day=data.pop("run_time", None),
            interval_unit=data.pop("interval_unit", "minutes"),
            **data,
        )
        if not ok:
            return _error("Could not register schedule. Check Historify before retrying.", 500)
        return jsonify(status="success", schedule_id=schedule_id)
