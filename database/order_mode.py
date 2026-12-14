"""Whether an account's API orders are sent at once or wait for the trader's approval."""

from enum import Enum


class OrderMode(Enum):
    """The order mode stored with an account's API key.

    ``UNKNOWN`` is a mode that could not be read: the database failed, the
    account has no API key row, or the row holds neither mode. The trader may
    have asked to approve every order, so every order path refuses it instead
    of sending the order.
    """

    AUTO = "auto"
    SEMI_AUTO = "semi_auto"
    UNKNOWN = "unknown"

    @classmethod
    def from_stored(cls, value: object) -> "OrderMode":
        """The mode an ``api_keys.order_mode`` value names, or UNKNOWN for any other value."""
        if value == cls.AUTO.value:
            return cls.AUTO
        if value == cls.SEMI_AUTO.value:
            return cls.SEMI_AUTO
        return cls.UNKNOWN
