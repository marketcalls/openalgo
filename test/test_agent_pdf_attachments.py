"""PDFs attached to a chat: what is accepted, who can read one, and when it is sent.

No test calls a model. The provider and engine sides are checked at the seam
each one is handed the file: agno's ``File`` and the message agno formats for
LiteLLM, and the stream-json line Claude Code is sent.
"""

from __future__ import annotations

import base64
import json
from typing import Any

import pytest

from services.agent import attachments, builder, chatgpt_plan, litellm_model
from services.agent.engines import chat as engine_chat
from services.agent.engines.claude_stream import user_message
from services.agent.engines.spec import get_spec
from services.agent.engines.turn import TurnDocument, TurnRequest
from services.agent.providers import pdf_capable
from services.agent.tools import ToolContext

pytestmark = pytest.mark.usefixtures("rollover_half_a_day_away")

PDF = b"%PDF-1.7\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n"
PNG = bytes.fromhex("89504e470d0a1a0a") + b"\x00\x00\x00\rIHDR" + b"0" * 40


def attach(data: bytes, *, name: str = "statement.pdf", mime: str | None = None) -> dict:
    item: dict[str, Any] = {"name": name, "data": base64.b64encode(data).decode()}
    if mime is not None:
        item["mime"] = mime
    return item


def parsed(*items: dict) -> list[attachments.Attachment]:
    return attachments.parse_attachments(list(items))


class TestAccepting:
    def test_a_pdf_keeps_its_bytes_and_never_becomes_text(self):
        [pdf] = parsed(attach(PDF, mime="application/pdf"))

        assert (pdf.kind, pdf.mime, pdf.data, pdf.text) == ("pdf", "application/pdf", PDF, "")
        assert attachments.with_text_files("Summarise it", [pdf]) == "Summarise it"
        assert attachments.stored_metadata([pdf])[0]["kind"] == "pdf"

    @pytest.mark.parametrize("declared", [None, "application/pdf", "application/x-pdf", ""])
    def test_a_pdf_may_be_declared_as_a_pdf_or_not_at_all(self, declared):
        [pdf] = parsed(attach(PDF, mime=declared))

        assert pdf.kind == "pdf"

    def test_a_pdf_sent_as_an_image_is_refused(self):
        with pytest.raises(attachments.AttachmentError, match="its bytes are application/pdf"):
            parsed(attach(PDF, mime="image/png"))

    def test_an_image_sent_as_a_pdf_is_refused(self):
        with pytest.raises(attachments.AttachmentError, match="its bytes are image/png"):
            parsed(attach(PNG, name="chart.pdf", mime="application/pdf"))

    def test_a_password_protected_pdf_is_refused_with_what_to_do(self):
        locked = PDF + b"trailer\n<< /Encrypt 9 0 R /Root 1 0 R >>\n"

        with pytest.raises(attachments.AttachmentError) as caught:
            parsed(attach(locked, name="locked.pdf"))

        assert caught.value.message == (
            "locked.pdf is a password-protected PDF. Save a copy without the password, "
            "then attach it."
        )

    def test_a_turn_with_a_pdf_needs_a_model_that_reads_one_and_no_vision(self):
        files = parsed(attach(PDF), attach(b"R1 24450", name="levels.txt"))

        assert attachments.has_pdf(files) is True
        assert attachments.has_image(files) is False
        assert attachments.has_pdf(parsed(attach(b"R1", name="a.txt"))) is False


class TestApiModels:
    def test_a_pdf_becomes_an_agno_file_carrying_its_bytes_and_name(self):
        files = parsed(attach(PNG, name="chart.png"), attach(PDF, name="report.pdf"))

        [document] = attachments.files_for_run(files)

        assert document.content == PDF
        assert (document.mime_type, document.filename, document.name) == (
            "application/pdf",
            "report.pdf",
            "report.pdf",
        )
        assert document.url is None and document.filepath is None
        assert len(attachments.images_for_run(files)) == 1

    def test_litellm_decides_which_models_read_a_pdf(self):
        assert pdf_capable("gpt-4o-mini") is True
        assert pdf_capable("anthropic/claude-haiku-4-5") is True
        assert pdf_capable("deepseek/deepseek-chat") is False

    def test_a_model_litellm_has_never_heard_of_reads_no_pdf(self):
        assert pdf_capable("openai/a-model-nobody-has-heard-of") is False

    def test_the_build_is_refused_by_name_when_the_model_reads_no_pdf(self, monkeypatch):
        stub_build(monkeypatch, supports_pdf=False)

        with pytest.raises(builder.PdfUnsupported) as caught:
            builder.build_agent(ToolContext(api_key="k"), require_pdf=True)

        assert caught.value.message == (
            "A Model cannot read PDF files. Remove the PDF, or choose a model that reads them."
        )
        assert (caught.value.status, caught.value.kind) == (400, "input")

    def test_a_model_that_reads_pdfs_is_built(self, monkeypatch):
        built = stub_build(monkeypatch, supports_pdf=True)

        builder.build_agent(ToolContext(api_key="k"), require_pdf=True)

        assert built["agents"] == 1

    def test_every_api_model_and_every_plan_model_is_built_from_the_one_class(self):
        model_class = litellm_model.model_class()

        assert builder._require_agno()[1] is model_class
        assert issubclass(chatgpt_plan._build_model_class(), model_class)


def stub_build(monkeypatch, *, supports_pdf: bool) -> dict:
    built = {"agents": 0}

    class StubAgent:
        def __init__(self, **_kwargs):
            built["agents"] += 1

    resolved = builder.ResolvedModel(
        id=1,
        provider_kind="openai",
        model_name="a-model",
        display_name="A Model",
        base_url=None,
        litellm_id="openai/a-model",
        supports_reasoning=False,
        default_reasoning_effort="off",
        supports_vision=True,
        tools_unreliable=False,
        is_default=True,
        has_key=True,
        secret_name=None,
        supports_pdf=supports_pdf,
    )
    monkeypatch.setattr(builder, "_require_agno", lambda: (StubAgent, object, object))
    monkeypatch.setattr(builder, "resolve_model", lambda *_a, **_k: resolved)
    monkeypatch.setattr(builder, "build_model", lambda *_a, **_k: object())
    monkeypatch.setattr(builder, "session_db", lambda: None)
    monkeypatch.setattr(builder.settings, "get_system_prompt_override", lambda: None)
    return built


class TestOnlyOnItsOwnTurn:
    def messages(self) -> list[Any]:
        from agno.media import File
        from agno.models.message import Message

        report = File(content=PDF, mime_type="application/pdf", filename="report.pdf")
        earlier = Message(role="user", content="Summarise this", files=[report], from_history=True)
        answer = Message(role="assistant", content="It reports a net loss.", from_history=True)
        now = Message(
            role="user",
            content="And this one?",
            files=[File(content=PDF, mime_type="application/pdf", filename="q3.pdf")],
        )
        return [earlier, answer, now]

    def test_a_replayed_message_goes_without_its_pdf_and_says_it_had_one(self):
        messages = self.messages()

        kept = litellm_model.without_earlier_files(messages)

        assert kept[0].files is None
        assert kept[0].content == (
            "Summarise this\n\n[report.pdf was attached to this earlier message and is not "
            "attached now. If the question needs it, ask for it to be attached again.]"
        )
        assert kept[1] is messages[1]
        assert kept[2] is messages[2]
        assert messages[0].files is not None and messages[0].content == "Summarise this"

    def test_a_replayed_message_in_parts_gets_the_note_as_a_part(self):
        from agno.media import File
        from agno.models.message import Message

        earlier = Message(
            role="user",
            content=[{"type": "text", "text": "Compare"}],
            files=[File(content=PDF, filename="a.pdf"), File(content=PDF, filename="b.pdf")],
            from_history=True,
        )

        [kept] = litellm_model.without_earlier_files([earlier])

        assert kept.content[-1]["text"].startswith("[a.pdf, b.pdf was attached")

    def test_the_provider_is_sent_only_the_pdf_attached_now(self):
        model = litellm_model.model_class()(id="gpt-4o-mini")

        formatted = model._format_messages(self.messages())

        parts = [
            part
            for message in formatted
            if isinstance(message["content"], list)
            for part in message["content"]
        ]
        files = [part for part in parts if part["type"] == "file"]
        assert [part["file"]["filename"] for part in files] == ["q3.pdf"]
        assert files[0]["file"]["file_data"] == (
            "data:application/pdf;base64," + base64.b64encode(PDF).decode()
        )
        assert "report.pdf was attached to this earlier message" in json.dumps(formatted)


def test_an_api_chat_hands_the_pdf_to_the_run_and_asks_for_a_model_that_reads_it(
    monkeypatch, tmp_path
):
    from agent_engines_harness import agent_app, scratch_agent_db, signed_in

    import blueprints.agent as agent_routes
    from database import agent_db
    from limiter import limiter
    from utils import stream_registry

    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    seen: dict[str, Any] = {}

    def build_agent(*_args: Any, **kwargs: Any) -> object:
        seen["build"] = kwargs
        return object()

    def stream_run(*_args: Any, **kwargs: Any):
        seen["run"] = kwargs
        yield 'data: {"type": "done", "reason": "stop"}\n\n'

    monkeypatch.setattr(limiter, "enabled", False)
    monkeypatch.setattr(agent_routes, "_openalgo_api_key", lambda _username: "oa-test-key")
    monkeypatch.setattr(agent_routes.builder, "build_agent", build_agent)
    monkeypatch.setattr(agent_routes.agent_stream, "stream_run", stream_run)
    stream_registry._reset_for_tests()
    try:
        created, failure = agent_db.create_model(
            {"provider_kind": "openai", "model_name": "gpt-test", "display_name": "gpt-test"}
        )
        assert created is not None, failure
        assert agent_db.record_model_test(created["id"], True) == (True, None)
        assert agent_db.set_default_model(created["id"]) == (True, None)
        client = signed_in(agent_app(), "pdf-tests")

        response = client.post(
            "/agent/api/chat/stream",
            json={"message": "What were Q3 margins?", "attachments": [attach(PDF, name="q3.pdf")]},
        )
        response.get_data()
    finally:
        stream_registry._reset_for_tests()
        cleanup()

    assert response.status_code == 200
    assert seen["build"]["require_pdf"] is True and seen["build"]["require_vision"] is False
    [document] = seen["run"]["files"]
    assert (document.content, document.filename) == (PDF, "q3.pdf")
    assert seen["run"]["images"] is None


def test_the_model_list_says_which_models_read_a_pdf():
    import blueprints.agent as agent_routes

    rows = agent_routes._with_resolved_capabilities(
        [
            {"provider_kind": "openai", "model_name": "gpt-4o-mini", "supports_reasoning": False},
            {"provider_kind": "litellm", "model_name": "deepseek/deepseek-chat"},
            {"provider_kind": "engine", "model_name": "claude_code"},
        ]
    )

    assert [row.get("supports_pdf") for row in rows] == [True, False, None]


class TestEngines:
    def test_claude_code_is_sent_a_pdf_as_a_document_block(self):
        data = base64.b64encode(PDF).decode()

        line = json.loads(
            user_message(
                "Summarise it", documents=[TurnDocument("q3.pdf", "application/pdf", data)]
            )
        )

        assert line["message"]["content"] == [
            {"type": "text", "text": "Summarise it"},
            {
                "type": "document",
                "source": {"type": "base64", "media_type": "application/pdf", "data": data},
                "title": "q3.pdf",
            },
        ]

    def test_the_turn_request_carries_the_pdfs(self):
        files = parsed(attach(PDF, name="q3.pdf"), attach(PNG, name="chart.png"))

        [document] = engine_chat._documents(files)

        assert document == TurnDocument("q3.pdf", "application/pdf", base64.b64encode(PDF).decode())

    def test_a_compaction_carries_no_pdf(self):
        with pytest.raises(ValueError, match="no tools or files"):
            TurnRequest(
                engine_kind="claude_code",
                conversation_id=1,
                message="",
                system_prompt="",
                documents=(TurnDocument("a.pdf", "application/pdf", "JVBERi0="),),
                session_id="0f0e1d2c-3b4a-5968-7766-554433221100",
                compact=True,
            )

    def test_codex_refuses_a_pdf_by_name_and_claude_code_takes_it(self):
        files = parsed(attach(PDF))

        assert engine_chat.file_refusal(get_spec("codex"), files) == (
            "Codex cannot read PDF files. Ask in a Claude Code chat, or with an API model "
            "that reads them."
        )
        assert engine_chat.file_refusal(get_spec("claude_code"), files) is None
        assert engine_chat.file_refusal(get_spec("codex"), parsed(attach(PNG))) is None
