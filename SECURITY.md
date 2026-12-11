# Security Policy

## Our Commitment

OpenAlgo handles sensitive financial operations and broker credentials. We take security seriously and appreciate responsible disclosure of vulnerabilities.

## Supported Versions

| Version | Supported |
|---------|-----------|
| Latest release | Yes |
| Previous release | Security fixes only |
| Older versions | No |

We recommend always running the latest version.

## Reporting a Vulnerability

**Email:** rajandran@openalgo.in

**Please include:**
- Description of the vulnerability
- Steps to reproduce
- Affected component (API, WebSocket, broker integration, etc.)
- Potential impact assessment
- Suggested fix (if any)

**Response Timeline:**
- Acknowledgment: Within 48 hours
- Initial assessment: Within 7 days
- Fix timeline: Based on severity

**Please do NOT:**
- Disclose publicly before we've addressed it
- Access other users' data
- Perform destructive testing

## Security Best Practices for Users

### API Keys
- Never share your API key publicly
- Regenerate keys if compromised
- Use environment variables, not hardcoded values

### Deployment
- Use HTTPS in production (install.sh configures this)
- Keep your server and dependencies updated
- Use strong passwords and enable TOTP
- Restrict firewall to necessary ports only (22, 80, 443)

### Broker Credentials
- Broker tokens are encrypted at rest
- Tokens expire daily (re-authentication required)
- Never commit `.env` files to version control

### Agent bots that run commands (known open risk)

A bot can run commands on the computer OpenAlgo runs on. This is off for
every bot until you turn it on for that bot, and a routine that may place
orders without asking never runs commands. Read this before you turn it on.

- **Where commands are not boxed, a command can reach OpenAlgo itself.** On
  Windows, on macOS, in Docker, and on Linux without bubblewrap, a command at
  any level runs with your user's rights. It can read OpenAlgo's keys (the
  `.env` file and the database) and call OpenAlgo's own API on 127.0.0.1, so
  it could place an order without the order approval card. OpenAlgo removes
  its own settings from a command's environment, but that does not stop a
  command from reading the files.
- **Docker is not a boundary here.** Commands run inside the container, which
  holds `.env` and the database.
- **Linux with bubblewrap.** An API model's commands run in a box that hides
  the OpenAlgo folder, `.env` and the database. The box checks itself when
  OpenAlgo starts and the setting says the keys are hidden only when that
  check passes. If bubblewrap is installed but its check fails, OpenAlgo
  refuses to run commands rather than running them unboxed. A boxed command
  can still use the network, including 127.0.0.1, but without OpenAlgo's keys.
- **Claude Code and Codex run commands with their own shell**, which OpenAlgo
  does not box on any computer.
- **Order tools still ask.** OpenAlgo's own order tools raise the order
  approval card at every command level. The risk above is a command that goes
  around them.

## Architecture Security

| Component | Protection |
|-----------|------------|
| API Keys | Hashed with pepper before storage |
| Broker Tokens | AES encryption at rest |
| Sessions | Secure cookies, CSRF protection |
| Passwords | Bcrypt hashing |
| WebSocket | API key authentication required |

## Scope

**In Scope:**
- Authentication/authorization bypass
- API key exposure or leakage
- Injection vulnerabilities (SQL, XSS, command)
- Broker credential exposure
- Unauthorized order placement
- Session hijacking

**Out of Scope:**
- Denial of service attacks
- Social engineering
- Physical security
- Third-party broker API vulnerabilities

## Recognition

We acknowledge security researchers who responsibly disclose vulnerabilities. With your permission, we'll credit you in release notes.

## Contact

- **Security issues:** rajandran@openalgo.in
- **General issues:** https://github.com/marketcalls/openalgo/issues
- **Documentation:** https://docs.openalgo.in
