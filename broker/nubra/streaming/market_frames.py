"""Decodes the binary frames of Nubra's Market Data V2 WebSocket.

A frame is one protobuf ``MdsWsApiBatch``. Nubra publishes the message layout in
its documentation rather than as a file, so it is written out here and built when
the module loads.
"""

from dataclasses import dataclass
from typing import Any

from google.protobuf import descriptor_pb2, descriptor_pool, message_factory

_PACKAGE = "protos.zanskarsecurities.marketdata"

_LEVEL = "OrderBookLevel"
_CANDLE = [
    "bucket int64",
    "bucket_timestamp int64",
    "open_price int64",
    "high_price int64",
    "low_price int64",
    "close_price int64",
]

#: Each message's fields as "name type", numbered from 1 in this order. An enum
#: is read as the integer it is on the wire.
_MESSAGES: dict[str, list[str]] = {
    _LEVEL: ["price int64", "quantity int64", "orders int64"],
    "InstrumentFast": ["ref_id int64", "timestamp int64", "last_traded_price int64"],
    "IndexFast": ["index_symbol string", "timestamp int64", "price int64"],
    "InstrumentStats": [
        "ref_id int64",
        "timestamp int64",
        "reference_price int64",
        "indicative_price int64",
        "last_traded_quantity int64",
        "vwap_price int64",
        "volume_quantity int64",
        "open_interest int64",
    ],
    "InstrumentOrderbook": [
        "ref_id int64",
        "timestamp int64",
        f"bids repeated {_LEVEL}",
        f"asks repeated {_LEVEL}",
        "total_buy_quantity int64",
        "total_sell_quantity int64",
    ],
    "InstrumentCandle": ["ref_id int64", *_CANDLE, "bucket_volume_quantity int64"],
    "IndexCandle": ["index_symbol string", *_CANDLE],
    "Fast": ["instruments repeated InstrumentFast", "indexes repeated IndexFast"],
    "Stats": ["instruments repeated InstrumentStats"],
    "Orderbook": ["instruments repeated InstrumentOrderbook"],
    "Candles": ["instruments repeated InstrumentCandle", "indexes repeated IndexCandle"],
    "Batch": [
        "timestamp int64",
        "update_type int64",
        "fast Fast",
        "stats Stats",
        "orderbook Orderbook",
        "candles Candles",
    ],
}


def _batch_class() -> Any:
    """Build the protobuf class of a frame from the layout above."""
    field_type = descriptor_pb2.FieldDescriptorProto
    scalars = {"int64": field_type.TYPE_INT64, "string": field_type.TYPE_STRING}
    file = descriptor_pb2.FileDescriptorProto(
        name="nubra_market_data_v2.proto", package=_PACKAGE, syntax="proto3"
    )
    for message_name, fields in _MESSAGES.items():
        message = file.message_type.add(name=message_name)
        for number, text in enumerate(fields, start=1):
            name, *repeated, kind = text.split()
            field = message.field.add(
                name=name,
                number=number,
                label=field_type.LABEL_REPEATED if repeated else field_type.LABEL_OPTIONAL,
                type=scalars.get(kind, field_type.TYPE_MESSAGE),
            )
            if kind not in scalars:
                field.type_name = f".{_PACKAGE}.{kind}"
    pool = descriptor_pool.DescriptorPool()
    pool.Add(file)
    return message_factory.GetMessageClass(pool.FindMessageTypeByName(f"{_PACKAGE}.Batch"))


Batch = _batch_class()


@dataclass(frozen=True)
class Update:
    """What one channel says about one instrument (by ref id) or index (by name).

    ``at`` is in nanoseconds: the time of the update, or for a candle the start
    of its period. Prices are in rupees. A value Nubra left out or sent as zero
    is not available, and is absent from ``values``.
    """

    channel: str
    item: int | str
    at: int
    values: dict[str, Any]


def _known(**values: Any) -> dict[str, Any]:
    return {name: value for name, value in values.items() if value}


def _levels(side: Any) -> list[dict[str, Any]]:
    return [
        {"price": level.price / 100, "quantity": level.quantity, "orders": level.orders}
        for level in side
    ]


def _candle_values(candle: Any) -> dict[str, Any]:
    return _known(
        open=candle.open_price / 100,
        high=candle.high_price / 100,
        low=candle.low_price / 100,
    )


def read_frame(raw: bytes) -> list[Update]:
    """Decode a frame into its updates.

    Raises:
        google.protobuf.message.DecodeError: The frame is not a V2 batch.
    """
    batch = Batch.FromString(raw)
    updates = [
        Update("fast", i.ref_id, i.timestamp, _known(ltp=i.last_traded_price / 100))
        for i in batch.fast.instruments
    ]
    updates += [
        Update("fast", i.index_symbol, i.timestamp, _known(ltp=i.price / 100))
        for i in batch.fast.indexes
    ]
    updates += [
        Update(
            "stats",
            i.ref_id,
            i.timestamp,
            # vwap_price is left out: on 23-12-2026 it was below the day's low
            # (RELIANCE 1196.54 against 1223.40).
            _known(
                volume=i.volume_quantity,
                oi=i.open_interest,
                last_quantity=i.last_traded_quantity,
            ),
        )
        for i in batch.stats.instruments
    ]
    updates += [
        Update(
            "orderbook",
            i.ref_id,
            i.timestamp,
            # An empty side is a fact about the book, not a missing value.
            {
                "bids": _levels(i.bids),
                "asks": _levels(i.asks),
                "total_buy_quantity": i.total_buy_quantity,
                "total_sell_quantity": i.total_sell_quantity,
            },
        )
        for i in batch.orderbook.instruments
    ]
    updates += [
        Update("candle", i.ref_id, i.bucket_timestamp, _candle_values(i))
        for i in batch.candles.instruments
    ]
    updates += [
        Update("candle", i.index_symbol, i.bucket_timestamp, _candle_values(i))
        for i in batch.candles.indexes
    ]
    return updates
