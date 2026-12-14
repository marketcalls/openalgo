# OpenAlgo PRD Index

The current-state PRD for this codebase is:

- [PRD.md](./PRD.md)
- [PRD_TRACEABILITY.md](./PRD_TRACEABILITY.md)
- [CONFLICTS.md](./CONFLICTS.md)

Use `PRD.md` as the source for current behavior. It is grounded in `DISCOVERY_MAP.md` and the BDD suite in `docs/bdd`.

## Current Snapshot

- Documented HTTP endpoints: 500
- RESTX `/api/v1` endpoints: 57
- Flask blueprint routes: 442
- App-level routes: 1
- Broker plugins: 36
- RESTX Swagger UI: deliberately disabled (`doc=False`)
- BDD feature files: 18
- BDD scenario definitions: 119
- BDD expanded cases: 219
- Application / SDK: `2.0.1.4` / `2.0.2`

## Existing Module PRDs

The files below are module-level PRDs. Treat historical modules as secondary
references until reconciled against the current-state PRD. The Strategy Module
and RMS PRD is actively maintained as the current contract for that isolated
surface; if it conflicts with the global PRD, record and resolve the conflict
rather than silently choosing one.

- [Flow](./flow.md)
- [Flow Execution](./flow-execution.md)
- [Flow Node Creation](./flow-node-creation.md)
- [Flow Node Reference](./flow-node-reference.md)
- [Flow UI Components](./flow-ui-components.md)
- [Sandbox](./sandbox.md)
- [Sandbox Architecture](./sandbox-architecture.md)
- [Sandbox Execution Engine](./sandbox-execution-engine.md)
- [Sandbox Margin System](./sandbox-margin-system.md)
- [Strategy Module and RMS](./strategy-module-rms.md)
- [Python Strategies](./python-strategies.md)
- [Python Strategies API Reference](./python-strategies-api-reference.md)
- [Python Strategies Process Management](./python-strategies-process-management.md)
- [Python Strategies Scheduling](./python-strategies-scheduling.md)
- [Historify](./historify.md)
- [Historify API Reference](./historify-api-reference.md)
- [Historify Data Model](./historify-data-model.md)
- [Historify Download Engine](./historify-download-engine.md)
- [WebSocket Proxy](./websocket-proxy.md)
- [Event Bus](./event-bus.md)
- [Remote MCP](./remote-mcp.md)
- [Session Lifecycle](./session-lifecycle.md)
- [Scalping Terminal](./scalping.md)
- [Analytics Tools](./analytics-tools.md)
- [CI/CD](./ci-cd.md)
- [CI/CD Workflows](./ci-cd-workflows.md)
- [CI/CD Security](./ci-cd-security.md)
- [CI/CD Local Development](./ci-cd-local-development.md)
