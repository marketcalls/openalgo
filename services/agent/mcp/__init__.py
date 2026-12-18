"""External data servers reached over the Model Context Protocol.

* :mod:`services.agent.mcp.modules` loads and validates the declarative
  connector modules under ``mcp_connectors/``: NSE's, built in and on, and any
  vendor's, off until the trader switches one on.
* :mod:`services.agent.mcp.store` keeps one ``ag_mcp_server`` row per
  connector, with its switch, its test and its trust, and the custom
  connectors' addresses; header values live encrypted in ``ag_secret``.
* :mod:`services.agent.mcp.registry` joins the modules and the rows into the
  connectors the agent may reach, cached for 30 seconds.
* :mod:`services.agent.mcp.manage` is what the Connectors section of
  /agent/config does: the listing, the edits and the connection test.
* :mod:`services.agent.mcp.client` is the synchronous streamable-HTTP client,
  with its timeouts, retry, circuit breaker and tool-list cache.
* :mod:`services.agent.mcp.prompt` writes the prompt section from the registry.
* ``services/agent/tools/mcp.py`` is the one toolkit that exposes every server
  to the model through ``list_mcp_tools``, ``call_mcp_tool`` and, for a tool
  that needs the trader's approval, ``request_mcp_action``; its ``show_media``
  shows in the chat a media address a server answered with, once the bot
  chooses it.

Importing this package does no network work and needs no agno.
"""
