# OpenAlgo Docker Installation

> **Advanced Users**: For multi-instance deployment with custom SSL (wildcard certificates) and Portainer, see [Docker-Multi-SSL-README.md](./Docker-Multi-SSL-README.md)

## Desktop Installation (Windows/macOS/Linux)

For **personal trading** on your desktop/laptop with Docker Desktop.

### Prerequisites

1. **Install Docker Desktop**
   - Windows: https://docs.docker.com/desktop/install/windows-install/
   - macOS: https://docs.docker.com/desktop/install/mac-install/
   - Linux: https://docs.docker.com/desktop/install/linux-install/

2. **Start Docker Desktop** and wait for it to fully initialize

### Quick Start (2 Commands)

#### Windows (PowerShell or Command Prompt)
```powershell
curl.exe -O https://raw.githubusercontent.com/marketcalls/openalgo/main/install/docker-run.bat
docker-run.bat
```

#### macOS / Linux (Terminal)
```bash
curl -O https://raw.githubusercontent.com/marketcalls/openalgo/main/install/docker-run.sh
chmod +x docker-run.sh
./docker-run.sh
```

### What Happens

1. Sets up in the **current directory** (where the script is located)
2. Downloads configuration template from GitHub
3. Generates secure APP_KEY and API_KEY_PEPPER, and leaves the broker empty. It does not ask for your broker: once OpenAlgo is running, sign in, open **Broker Configuration**, choose your broker and add its keys. Register `https://<your-domain>/<broker>/callback` in your broker's developer console; Broker Configuration shows it when you choose the broker.
4. Keeps an existing `.env` exactly as it is (keys and broker settings included); `setup` never overwrites it
5. Pulls and starts the Docker container
6. **Runs database migrations automatically** on startup

### After Setup

- **Web UI**: http://127.0.0.1:5000
- **WebSocket**: ws://127.0.0.1:8765
- **Config file**: `.env` (in script directory)
- **Database**: `db/` (in script directory)
- **Strategies**: `strategies/` (Python strategy scripts)
- **Logs**: `log/` (application and strategy logs)

### Management Commands

```bash
# Windows
docker-run.bat start     # Start OpenAlgo
docker-run.bat stop      # Stop OpenAlgo
docker-run.bat restart   # Restart (pulls latest + auto-migrates)
docker-run.bat logs      # View live logs
docker-run.bat status    # Check if running
docker-run.bat pull      # Pull latest image
docker-run.bat migrate   # Run database migrations manually
docker-run.bat shell     # Open bash shell in container
docker-run.bat setup     # Re-run setup (regenerate keys)

# macOS / Linux
./docker-run.sh start
./docker-run.sh stop
./docker-run.sh restart
./docker-run.sh logs
./docker-run.sh status
./docker-run.sh pull
./docker-run.sh migrate
./docker-run.sh shell
./docker-run.sh setup
```

### Updating OpenAlgo

Database migrations run **automatically** when the container starts.

```bash
# Windows - Pull latest and restart (auto-migrates)
docker-run.bat restart

# macOS/Linux - Pull latest and restart (auto-migrates)
./docker-run.sh restart

# Or step by step:
docker-run.bat pull      # Pull latest image
docker-run.bat restart   # Restart with new image

# Manual migration (if needed)
docker-run.bat migrate
```

### File Permissions

The scripts automatically handle file permissions:

- **db/** directory: Created with write access for the container
- **strategies/** directory: Python strategy scripts (persisted locally)
- **log/** directory: Application and strategy logs (persisted locally)
- **.env** file: Mounted read/write inside the container, because OpenAlgo saves to it: startup replaces the public sample keys, and server settings are saved there. On Linux the script gives the file to UID 1000 with mode 600, so only the container user can read or write it.
- **Container user**: Runs as non-root user `appuser` (UID 1000)

If you encounter permission issues on Linux:
```bash
# Fix directory permissions
sudo chown -R 1000:1000 db/ strategies/ log/
chmod -R 755 db/ strategies/ log/

# .env must be readable and writable by the container user
sudo chown 1000:1000 .env
sudo chmod 600 .env
```

### XTS Brokers

These brokers require **additional market data credentials**:
- fivepaisaxts
- compositedge
- ibulls
- iifl
- jainamxts
- rmoney
- wisdom

Add them together with the broker's API key and secret in **Broker Configuration** after you sign in.

### Claude Code and Codex for the Agent (optional)

The image does not include them. Install either inside the container with the vendor's own installer, then sign in once yourself. Run these on the machine that runs Docker (add `sudo` if your Docker needs it):

```bash
# Claude Code
docker exec -it openalgo-web bash -c 'curl -fsSL https://claude.ai/install.sh | bash'
docker exec -it openalgo-web /home/appuser/.local/bin/claude auth login

# Codex
docker exec -it openalgo-web sh -c 'curl -fsSL https://chatgpt.com/codex/install.sh | sh'
```

Claude Code's sign-in shows a link; open it, approve, and paste the code back into the terminal. Codex signs in from **Agent settings > Engines** with a code, or with `docker exec -it openalgo-web /home/appuser/.local/bin/codex login --device-auth`. Agent settings shows these same commands for your container. Both programs and your sign-ins live on the `openalgo_home` volume, so updating the image keeps them.

What to know before you install them:

- **OpenAlgo never signs in for you, and its code never reads the sign-in files.** Everything in the container runs as the same user, `appuser`, as on a direct install: the Python strategies you upload can read appuser's home, sign-ins included. Upload only strategies you trust.
- **Anything written to that home now survives an image update**: a replaced `~/.local/bin/claude`, `~/.claude/settings.json` or `~/.profile` stays until you change it back. Before this volume, an update reset the home.
- **`docker compose down -v` deletes the volume**, and with it the engines and your sign-ins. `docker compose down` without `-v` keeps them.
- **Engine transcripts stay too.** Claude Code keeps its own record of each session under `~/.claude/projects` on the volume. `openalgo-backup` does not copy the volume.
- **The installers are the vendors' own** (`curl | bash` and `curl | sh`, the latest version, run as `appuser`), the same trust as following their install instructions on a computer.
- **The volume hides `/home/appuser` in the image.** Anything a future image puts there is not seen while the volume is mounted.
- **Bot commands run only at Full access inside Docker.** OpenAlgo cannot box a command in the container, so at Ask for approval and Approve for me a bot runs no command there. At Full access a command runs without a sandbox and without approval cards, as the user that owns `/app`, so it can read OpenAlgo's own files, `.env` with the broker keys in it, and the database, and could place an order without the order approval card. OpenAlgo asks you to confirm this before Full access, and refuses it without that confirmation. If you install bubblewrap in the image, an API model runs no command at all; the Commands page says so.
- **Codex's own sandbox does not start inside Docker**, which blocks the user namespace it needs (so do some Linux hosts, such as Ubuntu 23.10 and later). Codex runs no command unless a bot's commands allow it, and in the container they run only at Full access; Agent settings says so on Codex's row.

### OpenCode for the Agent (optional)

The image does not include it either. Install it inside the container with OpenCode's own installer, which needs no Node.js:

```bash
docker exec -it openalgo-web bash -c 'curl -fsSL https://opencode.ai/install | bash'
```

That installer installs OpenCode 1, OpenCode's default. OpenAlgo runs OpenCode 1 and OpenCode 2 alike. To choose OpenCode 2, upgrade the one in the container, or install a pinned OpenCode 2 release with OpenCode's installer for it:

```bash
docker exec -it openalgo-web /home/appuser/.opencode/bin/opencode upgrade --major
docker exec -it openalgo-web bash -c 'curl -fsSL https://opencode.ai/v2/install | bash -s -- --version 2.5.1'
```

Then choose Check again in Agent settings. OpenAlgo then runs OpenCode 2 in a profile of its own, with its own sign-in, apart from OpenCode 1's: sign in again with the command Agent settings shows.

OpenCode runs its free models with no sign-in. To use a provider you have an account with, sign in once yourself, with the command Agent settings shows for your container (`install-docker.sh` prints it too when it installs OpenCode). From OpenCode 2, OpenAlgo runs an OpenCode of its own, with its own sign-ins, apart from any other; its sign-in names this install's folder for it, where `<id>` is a 12-character name OpenAlgo makes once:

```bash
docker exec -it openalgo-web env HOME=/home/appuser/.local/state/openalgo/engines/home-opencode-<id>/home OPENCODE_CONFIG_DIR=/home/appuser/.local/state/openalgo/engines/home-opencode-<id>/config OPENCODE_DB=/home/appuser/.local/state/openalgo/engines/home-opencode-<id>/data/opencode/opencode.db OPENCODE_DISABLE_AUTOUPDATE=1 OPENCODE_DISABLE_CLAUDE_CODE=1 OPENCODE_DISABLE_CLAUDE_CODE_PROMPT=1 OPENCODE_DISABLE_CLAUDE_CODE_SKILLS=1 OPENCODE_DISABLE_PROJECT_CONFIG=1 USERPROFILE=/home/appuser/.local/state/openalgo/engines/home-opencode-<id>/home XDG_CACHE_HOME=/home/appuser/.local/state/openalgo/engines/home-opencode-<id>/cache XDG_CONFIG_HOME=/home/appuser/.local/state/openalgo/engines/home-opencode-<id>/config XDG_DATA_HOME=/home/appuser/.local/state/openalgo/engines/home-opencode-<id>/data XDG_STATE_HOME=/home/appuser/.local/state/openalgo/engines/home-opencode-<id>/state /home/appuser/.opencode/bin/opencode auth login --standalone
```

With OpenCode 1.x the sign-in is:

```bash
docker exec -it openalgo-web /home/appuser/.opencode/bin/opencode auth login
```

The program and your sign-in live on the `openalgo_home` volume, so updating the image keeps them.

- **A sign-in that waits for a browser on the same machine cannot finish inside the container.** Choose one that gives you a code to paste or takes an API key, or use OpenCode's free models.
- **OpenCode runs only OpenAlgo's tools**, in the container as on a computer: it runs no command and reads no file, even for a bot whose commands are on, and OpenCode settings in appuser's home do not load.
- **A sign-in that loads settings from a server stops OpenCode.** OpenCode fetches the settings of such a sign-in (a `wellknown` one) into every session, so OpenAlgo does not run it while one is stored; Agent settings names it. Remove it with the sign-out command Agent settings shows (`auth logout --standalone` in OpenAlgo's folder for it from OpenCode 2, `docker exec -it openalgo-web /home/appuser/.opencode/bin/opencode auth logout` with 1.x).
- **OpenCode's record of each chat is kept on the `openalgo_home` volume too**, in `/home/appuser/.local/state/openalgo/engines/home-opencode-<id>` (`home-opencode` with 1.x), so a chat goes on after the container is recreated. If that record is gone, the chat starts afresh and says so.

### Google Antigravity for the Agent (optional)

Google ships the Antigravity CLI (`agy`, 1.5.30 or newer) for Linux on x64 and arm64, so it runs in the container on both. Install it with Google's installer, which puts `agy` in `/home/appuser/.local/bin` on the `openalgo_home` volume:

```bash
docker exec -it openalgo-web bash -c 'curl -fsSL https://antigravity.google/cli/install.sh | bash'
```

Then open Agent settings, Engines, and choose Check again: OpenAlgo finds `agy` and makes its own home for Antigravity, a folder only appuser can open. Choose **Sign in with Google**, then **Open Google sign-in**: Google's page opens in your own browser. Sign in there, paste the code Google shows, or the full address of the page you end on, into the field, and choose **Send code**. The container needs no browser: `agy` waits for the code you paste. OpenAlgo checks the code before it hands it to `agy`, and never logs or keeps it.

If you would rather sign in from a terminal, run this in the same home:

```bash
docker exec -it openalgo-web env AGY_CLI_DISABLE_AUTO_UPDATE=true AGY_CLI_FORCE_FILE_TOKEN_STORAGE=1 HOME=/home/appuser/.local/state/openalgo/engines/home-antigravity/home USERPROFILE=/home/appuser/.local/state/openalgo/engines/home-antigravity/home XDG_CONFIG_HOME=/home/appuser/.local/state/openalgo/engines/home-antigravity/config XDG_DATA_HOME=/home/appuser/.local/share /home/appuser/.local/bin/agy login
```

- **The `HOME=` and `XDG_CONFIG_HOME=` parts matter.** OpenAlgo runs Antigravity in a home of its own, so your own Antigravity settings, MCP servers, plugins and rules never load in a chat. The sign-in has to be made in that home, which is on the volume, so an image update keeps it. Agent settings shows the command with the right home for your container.
- **Only OpenAlgo's tools.** Before each reply OpenAlgo rewrites Antigravity's settings in that home: its shell, file and web actions are denied and every action of its own must ask, and OpenAlgo refuses each request. Orders are not offered to Antigravity.
- **An Antigravity administrator policy file** (`/etc/antigravity/admin_settings.json`) in the container keeps Antigravity off, with a sentence naming the file. The image has none.

### Grok Build for the Agent (optional)

The image does not include it either. Install it inside the container with xAI's own installer, then sign in once yourself. Run these on the machine that runs Docker (add `sudo` if your Docker needs it):

```bash
docker exec -it openalgo-web bash -c 'curl -fsSL https://x.ai/cli/install.sh | bash'
docker exec -it openalgo-web /home/appuser/.grok/bin/grok login --device-auth
```

The sign-in shows a page and a code; open the page, enter the code and approve. Grok Build also signs in from **Agent settings > Engines** with a code. The program (`~/.grok/bin/grok`) and your sign-in (under `~/.grok`) live on the `openalgo_home` volume, so updating the image keeps them, and Agent settings shows these same commands for your container. What to know above applies to it too: OpenAlgo never signs in for you, the installer is xAI's own (`curl | bash`, the latest version, run as `appuser`), and `docker compose down -v` deletes it with your sign-in. OpenAlgo finds Grok Build, reads its sign-in and lists its models, but does not run Grok Build replies yet.

---

## Server Installation (Ubuntu/Debian with SSL)

For **production deployment** on a cloud server with custom domain and SSL certificate.

### Quick Start

This script provides a simplified, automated installation of OpenAlgo using Docker on Ubuntu/Debian systems with custom domain and SSL.

### One-Line Installation

```bash
wget https://raw.githubusercontent.com/marketcalls/openalgo/refs/heads/main/install/install-docker.sh && chmod +x install-docker.sh && ./install-docker.sh
```

### Prerequisites

- Fresh Ubuntu 20.04+ or Debian 11+ server
- Root access OR non-root user with sudo privileges
- Domain name pointed to your server IP
- Server with at least 1GB RAM (2GB recommended)

### Installation Steps

#### Option 1: As Non-Root User (Recommended)

```bash
# If you're logged in as root, create a non-root user first
adduser openalgo
usermod -aG sudo openalgo
su - openalgo

# Download and run the script
wget https://raw.githubusercontent.com/marketcalls/openalgo/refs/heads/main/install/install-docker.sh
chmod +x install-docker.sh
./install-docker.sh
```

#### Option 2: As Root User

```bash
# Download and run directly
wget https://raw.githubusercontent.com/marketcalls/openalgo/refs/heads/main/install/install-docker.sh
chmod +x install-docker.sh
./install-docker.sh
# (Confirm when prompted to proceed as root)
```

**Note:** While the script works as root, using a non-root user is recommended for better security in production environments.

### Follow the Prompts

The script will ask you for:
- Domain name (e.g., demo.openalgo.in)
- Email for SSL certificate notifications
- Whether to enable Remote MCP (optional)
- Whether AI clients connected through Remote MCP may place, modify and cancel live orders (asked only when you enable it; defaults to No)
- Whether to set up fail2ban (optional, default No)
- Whether to install Claude Code, Codex, Grok Build, OpenCode and Antigravity in the container for the Agent (optional, default No). It installs them only; you run each sign-in yourself, and the script prints the commands at the end
- Confirmation to proceed

It does not ask for your broker. After installation, sign in, open **Broker Configuration**, choose your broker and add its keys. Register `https://<your-domain>/<broker>/callback` in your broker's developer console; Broker Configuration shows it when you choose the broker. Reinstalling over an existing `/opt/openalgo` keeps its `.env` and keys.

### What the Script Does

1. Updates system packages
2. Installs Docker & Docker Compose
3. Installs Nginx web server
4. Installs Certbot for SSL
5. Clones OpenAlgo repository to `/opt/openalgo`
6. Configures environment variables
7. Sets up firewall (UFW)
8. Obtains SSL certificate from Let's Encrypt
9. Configures Nginx with SSL and WebSocket support
10. Builds and starts Docker container
11. Creates management helper scripts

**Installation typically takes 5-10 minutes.**

### After Installation

1. Visit `https://yourdomain.com` in your browser
2. Create your admin account
3. Login to OpenAlgo
4. Complete broker authentication using OAuth

### Management Commands

The installation creates these helper commands:

```bash
# View application status
openalgo-status

# View live logs (follow mode)
openalgo-logs

# Restart application
openalgo-restart

# Create backup
openalgo-backup
```

### Docker Commands

```bash
# Navigate to installation directory
cd /opt/openalgo

# Restart container
sudo docker compose restart

# Stop container
sudo docker compose stop

# Start container
sudo docker compose start

# View logs
sudo docker compose logs -f

# Rebuild from scratch
sudo docker compose down
sudo docker compose build --no-cache
sudo docker compose up -d
```

### File Locations

| Item | Location |
|------|----------|
| Installation | `/opt/openalgo` |
| Configuration | `/opt/openalgo/.env` |
| Database | Docker volume `openalgo_db` |
| Strategies | Docker volume `openalgo_strategies` |
| Agent engines and their sign-ins | Docker volume `openalgo_home` (not in backups) |
| Application Logs | `/opt/openalgo/log` |
| Nginx Config | `/etc/nginx/sites-available/yourdomain.com` |
| SSL Certificates | `/etc/letsencrypt/live/yourdomain.com/` |
| Backups | `/opt/openalgo-backups/` |

### Updating OpenAlgo

Database migrations run **automatically** when the container starts.

```bash
cd /opt/openalgo

# Create backup first
openalgo-backup

# Stop container
sudo docker compose down

# Pull latest code
sudo git pull origin main

# Rebuild and restart (migrations run automatically)
sudo docker compose build --no-cache
sudo docker compose up -d

# Verify
openalgo-status

# Manual migration (if needed)
sudo docker compose exec web python /app/upgrade/migrate_all.py
```

### Troubleshooting

**Container not starting:**
```bash
# Check container status
sudo docker ps -a

# View detailed logs
sudo docker compose logs -f

# Check container health
sudo docker inspect openalgo-web --format='{{.State.Health.Status}}'
```

**Permission errors with logs:**
```bash
# Fix log directory permissions
cd /opt/openalgo
sudo chown -R 1000:1000 log
sudo docker compose restart
```

**WebSocket connection issues:**
```bash
# Check if ports are listening
sudo netstat -tlnp | grep -E ':(5000|8765)'

# Test WebSocket connection
curl -i -N \
  -H "Connection: Upgrade" \
  -H "Upgrade: websocket" \
  https://yourdomain.com/ws
```

**Nginx issues:**
```bash
# Test configuration
sudo nginx -t

# View error logs
sudo tail -f /var/log/nginx/yourdomain.com_error.log

# Restart Nginx
sudo systemctl restart nginx
```

**SSL certificate issues:**
```bash
# Test renewal
sudo certbot renew --dry-run

# Force renewal
sudo certbot renew --force-renewal

# Check certificate status
sudo certbot certificates
```

**Docker issues:**
```bash
# Check Docker status
sudo systemctl status docker

# Restart Docker
sudo systemctl restart docker

# View Docker logs
sudo journalctl -u docker -f
```

### Firewall Configuration

The script automatically configures UFW:
- **Port 22** (SSH) - Open
- **Port 80** (HTTP) - Open (for SSL renewal)
- **Port 443** (HTTPS) - Open
- **Ports 5000, 8765** - Only accessible via localhost (Docker ports)

### Security Best Practices

1. **Change default credentials** immediately after first login
2. **Keep system updated**: 
   ```bash
   sudo apt update && sudo apt upgrade -y
   ```
3. **Monitor logs regularly**:
   ```bash
   openalgo-logs
   ```
4. **Setup automated backups**: Create a cron job
   ```bash
   # Backup daily at 2 AM
   crontab -e
   # Add: 0 2 * * * /usr/local/bin/openalgo-backup
   ```
5. **Use strong passwords** for your OpenAlgo account
6. **Never share broker credentials** with anyone
7. **Review firewall rules periodically**:
   ```bash
   sudo ufw status
   ```

### Cloudflare Setup (Optional)

For additional security and CDN benefits:

1. **Add domain to Cloudflare**
   - Sign up at cloudflare.com
   - Add your domain

2. **Update DNS**
   - In Cloudflare DNS settings:
   - Create A record pointing to your server IP
   - Enable proxy (orange cloud icon)

3. **Configure SSL/TLS**
   - Go to SSL/TLS settings
   - Set mode to **"Full (strict)"**
   - Enable "Always Use HTTPS"

4. **Enable WebSockets**
   - Go to Network settings
   - Enable "WebSockets"
   - Enable "HTTP/2"

5. **Security Settings** (Optional)
   - Enable "Under Attack Mode" if needed
   - Set up Page Rules for caching
   - Configure Firewall Rules

### Backup and Restore

**Create Backup:**
```bash
openalgo-backup
```
Backups are stored in `/opt/openalgo-backups/` and include:
- Database
- Configuration (.env file)
- Strategy files
- Last 7 backups are kept automatically

**Restore from Backup:**
```bash
# Stop container
cd /opt/openalgo
sudo docker compose stop

# Extract backup (replace TIMESTAMP with actual value)
sudo tar -xzf /opt/openalgo-backups/openalgo_backup_TIMESTAMP.tar.gz -C /opt/openalgo

# Fix permissions
sudo chown -R 1000:1000 log

# Start container
sudo docker compose start

# Verify
openalgo-status
```

### Complete Uninstallation

```bash
# Stop and remove container
cd /opt/openalgo
sudo docker compose down -v

# Remove installation directory
sudo rm -rf /opt/openalgo

# Remove backups (optional)
sudo rm -rf /opt/openalgo-backups

# Remove Nginx configuration
sudo rm /etc/nginx/sites-available/yourdomain.com
sudo rm /etc/nginx/sites-enabled/yourdomain.com
sudo systemctl reload nginx

# Remove SSL certificate
sudo certbot delete --cert-name yourdomain.com

# Remove management scripts
sudo rm /usr/local/bin/openalgo-*

# Optional: Remove Docker (if not needed for other apps)
sudo apt remove -y docker-ce docker-ce-cli containerd.io docker-compose-plugin
sudo rm -rf /var/lib/docker
```

### Getting Help

- **Documentation**: https://docs.openalgo.in
- **Discord Community**: https://discord.com/invite/UPh7QPsNhP
- **GitHub Issues**: https://github.com/marketcalls/openalgo/issues
- **YouTube Tutorials**: https://youtube.com/@openalgoHQ
- **Website**: https://openalgo.in

### Supported Brokers

| Broker | Code | XTS API |
|--------|------|---------|
| 5paisa | `fivepaisa` | No |
| 5paisa XTS | `fivepaisaxts` | Yes |
| AliceBlue | `aliceblue` | No |
| Angel One | `angel` | No |
| Arrow | `arrow` | No |
| Compositedge | `compositedge` | Yes |
| Definedge | `definedge` | No |
| Delta Exchange | `deltaexchange` | No |
| Dhan | `dhan` | No |
| Dhan Sandbox | `dhan_sandbox` | No |
| Firstock | `firstock` | No |
| Flattrade | `flattrade` | No |
| Fyers | `fyers` | No |
| Groww | `groww` | No |
| HDFC Sky | `hdfcsky` | No |
| IBulls | `ibulls` | Yes |
| IIFL | `iifl` | Yes |
| Iiflcapital | `iiflcapital` | No |
| IndMoney | `indmoney` | No |
| Jainam XTS | `jainamxts` | Yes |
| Kotak | `kotak` | No |
| Motilal Oswal | `motilal` | No |
| MStock | `mstock` | No |
| Nubra | `nubra` | No |
| Nuvama | `nuvama` | No |
| Paytm Money | `paytm` | No |
| Pocketful | `pocketful` | No |
| RMoney | `rmoney` | Yes |
| Rupeezy | `rupeezy` | No |
| Sahi | `sahi` | No |
| Samco | `samco` | No |
| Shoonya | `shoonya` | No |
| Tradejini | `tradejini` | No |
| TradeSmart | `tradesmart` | No |
| Upstox | `upstox` | No |
| Wisdom Capital | `wisdom` | Yes |
| Zebu | `zebu` | No |
| Zerodha | `zerodha` | No |

**Note:** XTS API brokers also need market data API credentials, added in **Broker Configuration**.

### System Requirements

**Minimum:**
- 1 vCPU
- 1GB RAM
- 10GB disk space
- Ubuntu 20.04+ or Debian 11+
- Internet connection

**Recommended:**
- 2 vCPU
- 2GB RAM
- 20GB SSD storage
- Ubuntu 22.04 LTS
- Stable internet connection

### Architecture

```
┌─────────────────┐
│   Internet      │
└────────┬────────┘
         │ HTTPS (443)
         │
┌────────▼────────┐
│   Nginx         │ ← SSL/TLS, Rate Limiting
│   Reverse Proxy │
└────────┬────────┘
         │
    ┌────┴────┐
    │         │
    ▼         ▼
┌───────┐ ┌──────────┐
│ Flask │ │WebSocket │ ← Docker Container
│ :5000 │ │  :8765   │   (openalgo-web)
└───────┘ └──────────┘
    │
    ▼
┌──────────┐
│ SQLite   │ ← Docker Volume
│ Database │   (openalgo_db)
└──────────┘
```

### FAQ

**Q: Can I use this on a server with existing Nginx?**
A: Yes, but you may need to manually merge configurations to avoid conflicts.

**Q: Can I use a different port instead of 443?**
A: Yes, but you'll need to modify the Nginx configuration manually.

**Q: Will this work with a subdomain?**
A: Yes, the script supports both root domains and subdomains.

**Q: Can I run multiple OpenAlgo instances?**
A: Not with this script. Each installation assumes it's the only instance.

**Q: How do I change my broker after installation?**
A: Sign in, open **Broker Configuration**, choose the broker and add or change its keys there. A broker set in `/opt/openalgo/.env` (older installs) still works; edit it and run `sudo docker compose restart`.

**Q: Is my broker data secure?**
A: Yes, all data is encrypted in transit (HTTPS/WSS) and stored locally on your server.

**Q: Can I use this in production?**
A: Yes, this script is designed for production use with SSL, security headers, and proper firewall configuration.

**Q: What if my domain doesn't have an A record yet?**
A: Wait for DNS propagation (usually 5-60 minutes) before running the script.

### Changelog

**Version 1.1.0** (October 19, 2024)
- Added support for running as root user (with warning)
- Fixed permission issues with docker-compose.yaml creation
- Improved error handling
- Enhanced management scripts

**Version 1.0.0** (Initial Release)
- Complete automated installation
- SSL certificate automation
- Docker containerization
- Management helper scripts

### License

OpenAlgo is released under the **AGPL V3.0 License**.

### Contributing

Contributions are welcome! Please see our [Contributing Guide](../CONTRIBUTING.md).

---

**Note**: This script is designed for fresh server installations. If you have an existing OpenAlgo installation or other applications on the server, please review the script and make necessary adjustments to avoid conflicts.

For production deployments, we strongly recommend:
1. Using a non-root user
2. Setting up automated backups
3. Monitoring logs regularly
4. Keeping the system updated
5. Using Cloudflare or similar CDN/DDoS protection

**Need help?** Join our [Discord community](https://discord.com/invite/UPh7QPsNhP) for support and discussions!
