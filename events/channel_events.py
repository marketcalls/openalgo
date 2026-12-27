"""Events about the alert channels themselves."""

from dataclasses import dataclass

from utils.event_bus import Event

#: The topic WhatsApp logging OpenAlgo's linked device out is published on.
WHATSAPP_LOGGED_OUT_TOPIC = "whatsapp.logged_out"


@dataclass
class WhatsAppLoggedOutEvent(Event):
    """WhatsApp logged out the linked device OpenAlgo sends from.

    Published once per logout by ``services.whatsapp_logout_notice``. Every
    other alert channel that is switched on delivers it, whatever event groups
    it has: it says the WhatsApp alerts stopped.

    Attributes:
        username: The trader to tell: the one who paired the device, or the admin.
        link: The full address of the /whatsapp page, where it is paired again.
    """

    topic: str = WHATSAPP_LOGGED_OUT_TOPIC
    username: str = ""
    link: str = ""
