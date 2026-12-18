"""Agent engines: the operator's own coding-agent CLIs, run beside agno.

The build contract is ``docs/design/57-agent-engines/README.md`` and the
per-engine reference is ``engines.md`` beside it. Nothing is re-exported here,
so importing a submodule (a spec, the status parsers) never starts a thread or
a process.
"""
