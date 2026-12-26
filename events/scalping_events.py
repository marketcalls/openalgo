"""Events about the stops of the /scalping terminal."""

from dataclasses import dataclass

from utils.event_bus import Event

#: The topic an unfinished exit of a stop is published on.
STOP_EXIT_TOPIC = "scalping.stop_exit"


@dataclass
class StopExitEvent(Event):
    """A stop fired and did not close its position, or one that did not has closed it now.

    Published by ``services.scalping_risk_monitor_service``. Every alert channel
    that receives any kind of order delivers it, because the trader may be away
    from the browser with a position that nothing protects.

    Attributes:
        username: The trader to tell.
        symbol: The contract.
        exchange: Its exchange.
        product: The product the position is held under.
        mode: ``live`` or ``analyze``.
        text: What happened and what to do, as the terminal says it.
        needs_trader: False once it is over.
    """

    topic: str = STOP_EXIT_TOPIC
    username: str = ""
    symbol: str = ""
    exchange: str = ""
    product: str = ""
    mode: str = "live"
    text: str = ""
    needs_trader: bool = True
