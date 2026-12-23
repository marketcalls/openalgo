"""Connecting Slack and Discord from Agent settings, Chat apps: the tokens checked, sealed and
never shown again, the Discord channel, pairing codes, Disconnect, reports sent to a paired
app, and the turns they start booked as the chat app's.

The platforms' APIs are fakes and no socket is opened: each connection is a
stand-in that records its starts and stops.
"""

from __future__ import annotations

import json
import types
from collections.abc import Iterator
from typing import Any

import pytest
import test_agent_bots as bot_tests
import test_agent_chat_apps as chat_app_tests
from agent_engines_harness import agent_app, signed_in
from chat_app_fakes import (
    DISCORD_TOKEN,
    SLACK_APP_TOKEN,
    SLACK_BOT_TOKEN,
    Platform,
    discord,
    own_vault,
    slack,
)

import blueprints.agent as agent_routes
from blueprints.agent_chat_apps import agent_chat_apps_bp
from database import agent_db
from limiter import limiter
from services.agent import (
    channels,
    chat_app_service,
    chat_app_store,
    chat_bridge,
    discord_chat,
    outbound,
    report_delivery,
    slack_chat,
)
from services.agent.chat_app_socket import State
from utils.logging import redact_text

pytestmark = pytest.mark.usefixtures("rollover_half_a_day_away")

store = chat_app_tests.store
published = chat_app_tests.published

USER = bot_tests.USER
API = "/agent/api"
SLACK_TOKENS = {"app_token": SLACK_APP_TOKEN, "bot_token": SLACK_BOT_TOKEN}
DISCORD_TOKENS = {"bot_token": DISCORD_TOKEN}
CHANNEL = "666666666666666666"


class StandIn:
    """A connection that records what it was asked to do, and opens nothing."""

    def __init__(self) -> None:
        self.started: list[dict[str, str]] = []
        self.stopped = 0
        self.on = False

    def start(self, config: Any) -> bool:
        self.started.append(dict(config))
        self.on = True
        return True

    def stop(self, timeout: float = 0) -> bool:
        self.stopped += 1
        self.on = False
        return True

    @property
    def active(self) -> bool:
        return self.on

    def state(self) -> State:
        return State(running=self.on, connected=self.on)


@pytest.fixture
def apps(
    monkeypatch: pytest.MonkeyPatch, published: list[str], tmp_path: Any
) -> Iterator[types.SimpleNamespace]:
    own_vault(monkeypatch, tmp_path / "vault")
    monkeypatch.setattr(limiter, "enabled", False)
    stand_ins = {"slack": StandIn(), "discord": StandIn()}
    monkeypatch.setattr(chat_app_service, "_connections", stand_ins)
    platform = Platform()
    slack_client, discord_client = slack(platform), discord(platform)
    monkeypatch.setattr(slack_chat, "_shared_client", lambda: slack_client)
    monkeypatch.setattr(discord_chat, "_shared_client", lambda: discord_client)
    app = agent_app()
    app.register_blueprint(agent_chat_apps_bp)
    client = signed_in(app, USER)
    yield types.SimpleNamespace(client=client, platform=platform, **stand_ins)
    slack_client.close()
    discord_client.close()


def call(apps: types.SimpleNamespace, method: str, path: str, body: Any = None) -> tuple[int, Any]:
    response = getattr(apps.client, method)(f"{API}{path}", json=body)
    return response.status_code, response.get_json(silent=True)


class TestConnecting:
    def test_slack_tokens_are_checked_sealed_and_the_connection_started(
        self, apps: types.SimpleNamespace
    ) -> None:
        status, body = call(apps, "put", "/chat-apps/slack", {"tokens": SLACK_TOKENS})

        assert status == 200, body
        assert body["data"] == {
            "tokens": "set",
            "bot_name": "openalgo",
            "workspace": "Desk",
            "channel_id": None,
            "running": True,
            "connected": True,
            "problem": None,
        }
        (started,) = apps.slack.started
        assert started["app_token"] == SLACK_APP_TOKEN and started["bot_user_id"] == "UBOT"
        assert chat_app_store.tokens("slack") == SLACK_TOKENS
        assert SLACK_BOT_TOKEN not in json.dumps(body)

    def test_a_discord_token_is_checked_sealed_and_the_connection_started(
        self, apps: types.SimpleNamespace
    ) -> None:
        status, body = call(apps, "put", "/chat-apps/discord", {"tokens": DISCORD_TOKENS})

        assert status == 200, body
        assert body["data"]["bot_name"] == "openalgo"
        (started,) = apps.discord.started
        assert (started["bot_token"], started["application_id"]) == (DISCORD_TOKEN, "800")
        assert DISCORD_TOKEN not in json.dumps(body)

    def test_no_token_is_ever_returned_or_stored_in_the_clear(
        self, apps: types.SimpleNamespace
    ) -> None:
        call(apps, "put", "/chat-apps/slack", {"tokens": SLACK_TOKENS})
        call(apps, "put", "/chat-apps/discord", {"tokens": DISCORD_TOKENS})

        _status, listing = call(apps, "get", "/channels")
        raw_settings = [row.value for row in agent_db.db_session.query(agent_db.AgSetting).all()]
        raw_secrets = [row.ciphertext for row in agent_db.db_session.query(agent_db.AgSecret).all()]

        for token in (SLACK_APP_TOKEN, SLACK_BOT_TOKEN, DISCORD_TOKEN):
            assert token not in json.dumps(listing)
            assert all(token not in str(value) for value in raw_settings + raw_secrets)

    def test_saved_tokens_are_masked_in_logs_and_outgoing_text(
        self, apps: types.SimpleNamespace
    ) -> None:
        call(apps, "put", "/chat-apps/slack", {"tokens": SLACK_TOKENS})
        call(apps, "put", "/chat-apps/discord", {"tokens": DISCORD_TOKENS})

        for token in (SLACK_APP_TOKEN, SLACK_BOT_TOKEN, DISCORD_TOKEN):
            assert token not in redact_text(f"Slack said {token} was wrong")
            assert token not in outbound.redacted(f"the token is {token}")

    @pytest.mark.parametrize(
        ("kind", "tokens"),
        [
            ("slack", {"app_token": SLACK_BOT_TOKEN, "bot_token": SLACK_BOT_TOKEN}),
            ("slack", {"app_token": SLACK_APP_TOKEN, "bot_token": "xoxp-user-token-1234567890"}),
            ("slack", {"bot_token": SLACK_BOT_TOKEN}),
            ("discord", {"bot_token": "not a token"}),
            ("discord", {"bot_token": DISCORD_TOKEN, "extra": "zq9"}),
            ("discord", {"bot_token": 12}),
        ],
    )
    def test_a_token_of_the_wrong_shape_is_refused_before_asking_the_platform(
        self, apps: types.SimpleNamespace, kind: str, tokens: dict[str, Any]
    ) -> None:
        status, body = call(apps, "put", f"/chat-apps/{kind}", {"tokens": tokens})

        assert status == 400
        assert apps.platform.calls == []
        assert all(str(value) not in body["message"] for value in tokens.values())
        assert chat_app_store.identity(kind) is None

    def test_tokens_the_platform_refuses_are_not_saved(self, apps: types.SimpleNamespace) -> None:
        apps.platform.refuse.add("auth.test")

        status, body = call(apps, "put", "/chat-apps/slack", {"tokens": SLACK_TOKENS})

        assert (status, body["message"]) == (409, slack_chat.BOT_TOKEN_REFUSED)
        assert chat_app_store.token_state("slack") == "missing"
        assert apps.slack.started == []

    def test_an_unknown_app_is_not_found(self, apps: types.SimpleNamespace) -> None:
        assert call(apps, "put", "/chat-apps/teams", {"tokens": {}})[0] == 404
        assert call(apps, "delete", "/chat-apps/telegram")[0] == 404

    def test_the_routes_need_a_signed_in_trader(self, apps: types.SimpleNamespace) -> None:
        anonymous = apps.client.application.test_client()

        response = anonymous.put(f"{API}/chat-apps/slack", json={"tokens": SLACK_TOKENS})

        assert response.status_code in (302, 401)
        assert chat_app_store.identity("slack") is None


class TestTheDiscordChannel:
    def test_picking_a_channel_connects_again_with_it(self, apps: types.SimpleNamespace) -> None:
        call(apps, "put", "/chat-apps/discord", {"tokens": DISCORD_TOKENS})

        status, body = call(apps, "patch", "/chat-apps/discord", {"channel_id": CHANNEL})

        assert status == 200, body
        assert body["data"]["channel_id"] == CHANNEL
        assert [started["channel_id"] for started in apps.discord.started] == ["", CHANNEL]

    def test_connecting_again_keeps_the_picked_channel(self, apps: types.SimpleNamespace) -> None:
        call(apps, "put", "/chat-apps/discord", {"tokens": DISCORD_TOKENS})
        call(apps, "patch", "/chat-apps/discord", {"channel_id": CHANNEL})

        call(apps, "put", "/chat-apps/discord", {"tokens": DISCORD_TOKENS})

        assert apps.discord.started[-1]["channel_id"] == CHANNEL

    def test_clearing_it_answers_in_direct_messages_only(self, apps: types.SimpleNamespace) -> None:
        call(apps, "put", "/chat-apps/discord", {"tokens": DISCORD_TOKENS})
        call(apps, "patch", "/chat-apps/discord", {"channel_id": CHANNEL})

        status, body = call(apps, "patch", "/chat-apps/discord", {"channel_id": None})

        assert (status, body["data"]["channel_id"]) == (200, None)
        assert apps.discord.started[-1]["channel_id"] == ""

    @pytest.mark.parametrize("channel_id", ["general", "12", 666666666666666666, "1" * 30])
    def test_a_channel_id_of_the_wrong_shape_is_refused(
        self, apps: types.SimpleNamespace, channel_id: Any
    ) -> None:
        call(apps, "put", "/chat-apps/discord", {"tokens": DISCORD_TOKENS})

        assert call(apps, "patch", "/chat-apps/discord", {"channel_id": channel_id})[0] == 400

    def test_slack_has_no_channel_to_pick(self, apps: types.SimpleNamespace) -> None:
        assert call(apps, "patch", "/chat-apps/slack", {"channel_id": CHANNEL})[0] == 400

    def test_no_channel_before_connecting(self, apps: types.SimpleNamespace) -> None:
        status, body = call(apps, "patch", "/chat-apps/discord", {"channel_id": CHANNEL})

        assert (status, body["message"]) == (409, chat_app_service.NOT_CONNECTED)


class TestPairingCodes:
    def test_a_code_needs_the_app_connected(self, apps: types.SimpleNamespace) -> None:
        status, body = call(apps, "post", "/channels/slack/code")

        assert status == 409
        assert "Connect Slack" in body["message"]

    def test_a_code_names_the_bot_to_send_it_to(self, apps: types.SimpleNamespace) -> None:
        call(apps, "put", "/chat-apps/discord", {"tokens": DISCORD_TOKENS})

        status, body = call(apps, "post", "/channels/discord/code")

        assert status == 200, body
        assert body["data"]["bot_username"] == "openalgo"
        assert (
            channels.pair(
                agent_db.ChannelAccount("discord", "111", "222", "@t"), body["data"]["code"]
            ).user_id
            == USER
        )

    def test_the_listing_shows_both_apps_and_their_pairings(
        self, apps: types.SimpleNamespace
    ) -> None:
        call(apps, "put", "/chat-apps/slack", {"tokens": SLACK_TOKENS})
        channels.pair(
            agent_db.ChannelAccount("slack", "U1", "D1", "@trader"),
            channels.new_code(USER, "slack").text,
        )

        status, body = call(apps, "get", "/channels")

        assert status == 200
        assert body["data"]["slack"]["bot_name"] == "openalgo"
        assert body["data"]["discord"]["tokens"] == "missing"
        assert [(row["kind"], row["label"]) for row in body["data"]["channels"]] == [
            ("slack", "@trader")
        ]
        assert "telegram" in body["data"] and "whatsapp" in body["data"]


class TestDisconnecting:
    def test_disconnect_stops_removes_the_tokens_and_ends_the_pairing(
        self, apps: types.SimpleNamespace
    ) -> None:
        call(apps, "put", "/chat-apps/slack", {"tokens": SLACK_TOKENS})
        channels.pair(
            agent_db.ChannelAccount("slack", "U1", "D1", "@trader"),
            channels.new_code(USER, "slack").text,
        )

        status, body = call(apps, "delete", "/chat-apps/slack")

        assert status == 200, body
        assert apps.slack.stopped >= 1 and not apps.slack.active
        assert chat_app_store.tokens("slack") is None
        assert chat_app_store.identity("slack") is None
        assert agent_db.channels_of(USER) == []
        assert body["data"]["tokens"] == "missing"

    def test_disconnecting_one_app_leaves_the_others(self, apps: types.SimpleNamespace) -> None:
        call(apps, "put", "/chat-apps/slack", {"tokens": SLACK_TOKENS})
        call(apps, "put", "/chat-apps/discord", {"tokens": DISCORD_TOKENS})
        channels.pair(
            agent_db.ChannelAccount("telegram", "5", "5", "@t"),
            channels.new_code(USER, "telegram").text,
        )

        call(apps, "delete", "/chat-apps/discord")

        assert apps.slack.active and chat_app_store.tokens("slack") == SLACK_TOKENS
        assert [row["kind"] for row in agent_db.channels_of(USER) or []] == ["telegram"]

    def test_saved_connections_start_with_the_server(self, apps: types.SimpleNamespace) -> None:
        call(apps, "put", "/chat-apps/discord", {"tokens": DISCORD_TOKENS})
        apps.discord.stop()

        chat_app_service.start_saved()

        assert apps.discord.active and not apps.slack.active
        assert len(apps.discord.started) == 2


class TestReports:
    def paired(self, apps: types.SimpleNamespace, kind: str, tokens: dict[str, str]) -> None:
        call(apps, "put", f"/chat-apps/{kind}", {"tokens": tokens})
        external, chat = ("U1", "D1") if kind == "slack" else ("111", "222")
        channels.pair(
            agent_db.ChannelAccount(kind, external, chat, "@t"), channels.new_code(USER, kind).text
        )
        apps.platform.calls.clear()

    def test_a_report_with_figures_goes_to_the_slack_direct_message_as_a_table(
        self, apps: types.SimpleNamespace
    ) -> None:
        self.paired(apps, "slack", SLACK_TOKENS)
        text = report_delivery.laid_out(
            "slack", "Morning check", "| Symbol | LTP |\n|---|---|\n| NIFTY | 24,100 |"
        )

        said = report_delivery.send_one("slack", USER, text)

        assert said == report_delivery.DELIVERED
        (sent,) = apps.platform.made("chat.postMessage")
        assert sent.body["channel"] == "D1"
        assert (
            sent.body["text"]
            == "Morning check\n\n```Symbol    LTP\n------ ------\nNIFTY  24,100```"
        )

    def test_a_report_with_figures_goes_to_the_discord_direct_message_as_a_table(
        self, apps: types.SimpleNamespace
    ) -> None:
        self.paired(apps, "discord", DISCORD_TOKENS)
        text = report_delivery.laid_out(
            "discord", "Positions", "| Symbol | LTP |\n|---|---|\n| NIFTY | 24,100 |"
        )

        said = report_delivery.send_one("discord", USER, text)

        assert said == report_delivery.DELIVERED
        (sent,) = apps.platform.made("/messages")
        assert sent.path == "/api/v10/channels/222/messages"
        assert (
            sent.body["content"]
            == "Positions\n\n```\nSymbol    LTP\n------ ------\nNIFTY  24,100\n```"
        )

    def test_a_long_discord_report_is_cut_within_its_limit(
        self, apps: types.SimpleNamespace
    ) -> None:
        self.paired(apps, "discord", DISCORD_TOKENS)
        lines = "\n".join(f"Leg {n}: sold at {n * 10}" for n in range(400))

        said = report_delivery.send_one(
            "discord", USER, report_delivery.laid_out("discord", "Positions", lines)
        )

        assert said == report_delivery.DELIVERED
        (sent,) = apps.platform.made("/messages")
        assert len(sent.body["content"]) <= discord_chat.MESSAGE_CHARS
        assert sent.body["content"].endswith(report_delivery.REST_IN_OPENALGO)

    def test_a_disconnected_app_says_so(self, apps: types.SimpleNamespace) -> None:
        self.paired(apps, "slack", SLACK_TOKENS)
        apps.slack.stop()

        said = report_delivery.send_one("slack", USER, "NIFTY is up.")

        assert said == report_delivery.DISCONNECTED.format(label="Slack")
        assert apps.platform.calls == []

    def test_the_webhook_is_used_when_it_was_chosen(
        self, apps: types.SimpleNamespace, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        webhook = types.SimpleNamespace(
            label="Slack", status=lambda: types.SimpleNamespace(configured=False)
        )
        monkeypatch.setattr(report_delivery, "_channel", lambda _name: webhook)
        call(apps, "put", "/chat-apps/slack", {"tokens": SLACK_TOKENS})
        apps.platform.calls.clear()

        said = report_delivery.send_one(
            "slack", USER, "NIFTY is up.", place=report_delivery.WEBHOOK
        )

        assert said == report_delivery.NOT_SET_UP.format(label="Slack")
        assert apps.platform.calls == []

    @pytest.mark.parametrize(
        ("kind", "tokens"), [("slack", SLACK_TOKENS), ("discord", DISCORD_TOKENS)]
    )
    def test_a_paired_app_is_a_place_to_send_reports_without_a_webhook(
        self,
        apps: types.SimpleNamespace,
        monkeypatch: pytest.MonkeyPatch,
        kind: str,
        tokens: dict[str, str],
    ) -> None:
        no_webhook = types.SimpleNamespace(
            label=kind.title(), status=lambda: types.SimpleNamespace(configured=False)
        )
        monkeypatch.setattr(report_delivery, "_channel", lambda _name: no_webhook)
        self.paired(apps, kind, tokens)

        assert report_delivery.channels_set_up(USER) == [kind]
        assert report_delivery.checked([kind], user_id=USER) == [kind]
        assert report_delivery.channels_set_up("someone-else") == []
        with pytest.raises(report_delivery.SendToRefused, match="is not set up"):
            report_delivery.checked([kind], user_id="someone-else")

    def test_slack_and_discord_are_offered_as_chat_apps(self) -> None:
        assert {"slack", "discord"} <= set(report_delivery.CHAT_APPS)


class TestTheBridgeKnowsBothApps:
    def test_each_app_has_a_name_and_a_messenger(self) -> None:
        assert chat_bridge.APP_NAMES["slack"] == "Slack"
        assert chat_bridge.APP_NAMES["discord"] == "Discord"
        assert isinstance(
            chat_bridge.messenger_for({"kind": "slack", "chat_id": "D1"}), slack_chat.SlackMessenger
        )
        found = chat_bridge.messenger_for({"kind": "discord", "chat_id": "222"})
        assert isinstance(found, discord_chat.DiscordMessenger) and found.channel == "222"

    def test_telegram_and_whatsapp_messengers_are_unchanged(self) -> None:
        from services.agent.telegram_chat import TelegramMessenger
        from services.agent.whatsapp_chat import WhatsAppMessenger

        telegram = chat_bridge.messenger_for(
            {"kind": "telegram", "chat_id": "42", "external_id": "42"}
        )
        whatsapp = chat_bridge.messenger_for(
            {"kind": "whatsapp", "chat_id": "x", "external_id": "9198"}
        )
        assert isinstance(telegram, TelegramMessenger) and isinstance(whatsapp, WhatsAppMessenger)
        assert chat_bridge.channel_of(chat_app_tests.ACCOUNT, False) == {
            "kind": "telegram",
            "external_id": "5550001",
            "chat_id": "5550001",
            "trading": False,
        }


def test_the_agent_blueprint_is_unchanged_for_the_trading_panel() -> None:
    assert agent_routes.CHAT_APP_FIELD == "chat_app"
