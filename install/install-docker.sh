#!/bin/bash

# OpenAlgo Docker Installation Script
# Simplified installation for Docker deployment with custom domain

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
BLUE='\033[0;34m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

# OpenAlgo Banner
echo -e "${BLUE}"
echo "  ██████╗ ██████╗ ███████╗███╗   ██╗ █████╗ ██╗      ██████╗  ██████╗ "
echo " ██╔═══██╗██╔══██╗██╔════╝████╗  ██║██╔══██╗██║     ██╔════╝ ██╔═══██╗"
echo " ██║   ██║██████╔╝███████╗██╔██╗ ██║███████║██║     ██║  ███╗██║   ██║"
echo " ██║   ██║██╔═══╝ ██╔══╝  ██║╚██╗██║██╔══██║██║     ██║   ██║██║   ██║"
echo " ╚██████╔╝██╗     ███████╗██║ ╚████║██║  ██║███████╗╚██████╔╝╚██████╔╝"
echo "  ╚═════╝ ╚═╝     ╚══════╝╚═╝  ╚═══╝╚═╝  ╚═╝╚══════╝ ╚═════╝  ╚═════╝ "      
echo "                    DOCKER INSTALLATION                                 "
echo -e "${NC}"

# Function to log messages
log() {
    echo -e "${2}${1}${NC}"
}

# Function to check command status
check_status() {
    if [ $? -ne 0 ]; then
        log "Error: $1" "$RED"
        exit 1
    fi
}

# Function to generate random hex string
generate_hex() {
    python3 -c "import secrets; print(secrets.token_hex(32))"
}

# ---------------------------------------------------------------------------
# Optional fail2ban for this server. Asked once on a fresh install, default No.
# It guards SSH logins to the server and nothing else: OpenAlgo has its own IP
# ban for the app, and nginx jails are left off on purpose, because the nginx
# rate limit also covers the webhook paths and a burst of alerts would get the
# sender banned. Nothing in this step may stop the installation.
# This block is repeated in each server installer on purpose: they are
# downloaded and run on their own, before the repository (and install/lib) exists.
# ---------------------------------------------------------------------------
FAIL2BAN_WANTED="false"
FAIL2BAN_JAIL_FILE="/etc/fail2ban/jail.d/openalgo.conf"
FAIL2BAN_AUTH_LOG="/var/log/auth.log"

# Only an interactive run is asked; a piped or unattended run means No
fail2ban_can_ask() {
    [ -t 0 ]
}

ask_fail2ban() {
    FAIL2BAN_WANTED="false"
    if ! command -v apt-get >/dev/null 2>&1; then
        log "fail2ban: skipped, this server has no apt-get." "$YELLOW"
        return 0
    fi
    fail2ban_can_ask || return 0
    local answer=""
    read -r -p "Set up fail2ban to block repeated failed logins on this server? [y/N]: " answer || answer=""
    case "$answer" in
        [Yy]|[Yy][Ee][Ss]) FAIL2BAN_WANTED="true" ;;
    esac
    return 0
}

# The engines' own installers put them in appuser's home inside the container
# (the openalgo_home volume). The sign-ins are the trader's to run.
ask_engines() {
    ENGINES_WANTED="false"
    [ -t 0 ] || return 0
    local answer=""
    read -r -p "Install Claude Code, Codex, Grok Build, OpenCode and Antigravity in the container for the Agent's engines? You sign in to each yourself. [y/N]: " answer || answer=""
    case "$answer" in
        [Yy]|[Yy][Ee][Ss]) ENGINES_WANTED="true" ;;
    esac
    return 0
}

install_engines() {
    log "\n=== Installing Claude Code, Codex, Grok Build, OpenCode and Antigravity in the container ===" "$BLUE"
    sudo docker exec openalgo-web bash -c 'curl -fsSL https://claude.ai/install.sh | bash' \
        || log "Claude Code did not install. Agent settings > Engines shows the command to try again." "$YELLOW"
    sudo docker exec openalgo-web sh -c 'curl -fsSL https://chatgpt.com/codex/install.sh | sh' \
        || log "Codex did not install. Agent settings > Engines shows the command to try again." "$YELLOW"
    sudo docker exec openalgo-web bash -c 'curl -fsSL https://x.ai/cli/install.sh | bash' \
        || log "Grok Build did not install. Agent settings > Engines shows the command to try again." "$YELLOW"
    # OpenCode's default installer installs OpenCode 1, over an OpenCode 2 too.
    if sudo docker exec openalgo-web test -e /home/appuser/.opencode/bin/opencode; then
        log "OpenCode is already in the container and is kept as it is." "$GREEN"
    else
        sudo docker exec openalgo-web bash -c 'curl -fsSL https://opencode.ai/install | bash' \
            || log "OpenCode did not install. Agent settings > Engines shows the command to try again." "$YELLOW"
    fi
    sudo docker exec openalgo-web bash -c 'curl -fsSL https://antigravity.google/cli/install.sh | bash' \
        || log "Antigravity did not install. Agent settings > Engines shows the command to try again." "$YELLOW"
}

ask_remote_mcp_orders() {
    MCP_ALLOW_ORDERS="false"
    local answer=""
    read -r -p "Allow AI clients connected through Remote MCP to place, modify and cancel live orders? (y/N): " answer || answer=""
    case "$answer" in
        [Yy]|[Yy][Ee][Ss]) MCP_ALLOW_ORDERS="true" ;;
    esac
    return 0
}

# A real IP address, as Python's ipaddress module reads one
fail2ban_valid_ip() {
    [ -n "$1" ] && command -v python3 >/dev/null 2>&1 \
        && python3 -c 'import ipaddress, sys; ipaddress.ip_address(sys.argv[1])' "$1" >/dev/null 2>&1
}

# The address of the SSH session running this installer, or nothing. A
# terminal multiplexer or a local console leaves other text where the address
# would be (for example "tmux(12345).%0" or ":0"); that is not used.
fail2ban_ssh_client_ip() {
    local ip="${SSH_CLIENT%% *}"
    if [ -z "$ip" ]; then
        ip="${SSH_CONNECTION%% *}"
    fi
    if [ -z "$ip" ]; then
        # sudo drops SSH_CLIENT; this terminal's login record may still have it
        ip=$(who -m 2>/dev/null | sed -n 's/.*(\([^)]*\)).*/\1/p' | head -n 1)
    fi
    # [2001:db8::1] and fe80::1%eth0 forms
    ip="${ip#\[}"
    ip="${ip%\]}"
    ip="${ip%%\%*}"
    if fail2ban_valid_ip "$ip"; then
        printf '%s' "$ip"
    fi
}

setup_fail2ban() {
    [ "$FAIL2BAN_WANTED" = "true" ] || return 0
    log "\n=== Setting up fail2ban ===" "$BLUE"
    if ! $SUDO apt-get install -y fail2ban; then
        log "Warning: fail2ban could not be installed. The installation continues without it." "$YELLOW"
        return 0
    fi

    local ssh_ip ignore conf
    ssh_ip=$(fail2ban_ssh_client_ip)
    ignore="127.0.0.1/8 ::1"
    if [ -n "$ssh_ip" ]; then
        ignore="$ignore $ssh_ip"
    fi

    conf="# Written by the OpenAlgo installer. Running it again replaces this file.
[sshd]
enabled = true
maxretry = 5
findtime = 10m
bantime = 1h
ignoreip = $ignore"
    # Without rsyslog (Debian 12) SSH logins are only in the journal
    if [ ! -f "$FAIL2BAN_AUTH_LOG" ]; then
        $SUDO apt-get install -y python3-systemd >/dev/null 2>&1 || true
        conf="$conf
backend = systemd"
    fi

    if ! printf '%s\n' "$conf" | $SUDO tee "$FAIL2BAN_JAIL_FILE" >/dev/null; then
        log "Warning: could not write $FAIL2BAN_JAIL_FILE. The installation continues without fail2ban." "$YELLOW"
        return 0
    fi
    if ! { $SUDO systemctl enable fail2ban >/dev/null 2>&1 && $SUDO systemctl restart fail2ban; }; then
        log "Warning: fail2ban did not start (see: sudo journalctl -u fail2ban). The installation continues." "$YELLOW"
        return 0
    fi
    # fail2ban needs a moment after a restart before it answers
    local tries=0
    until $SUDO fail2ban-client status >/dev/null 2>&1; do
        tries=$((tries + 1))
        if [ "$tries" -ge 10 ]; then
            log "Warning: fail2ban is installed but not answering (see: sudo fail2ban-client status). The installation continues." "$YELLOW"
            return 0
        fi
        sleep 1
    done

    log "fail2ban is on for SSH logins (jail: sshd)." "$GREEN"
    log "An address is banned for 1 hour after 5 failed SSH logins within 10 minutes." "$BLUE"
    if [ -n "$ssh_ip" ]; then
        log "The address you are installing from ($ssh_ip) and this server itself are never banned." "$BLUE"
    else
        log "Your SSH address could not be detected, so it is not exempt; only this server itself is." "$YELLOW"
        log "To exempt it, add it to the ignoreip line in $FAIL2BAN_JAIL_FILE and run: sudo systemctl restart fail2ban" "$YELLOW"
    fi
    log "To unban an address: sudo fail2ban-client set sshd unbanip <ip>" "$BLUE"
    return 0
}

# Start installation
log "Starting OpenAlgo Docker Installation..." "$GREEN"
log "========================================" "$GREEN"

# Check if running as root
if [[ $EUID -eq 0 ]]; then
   log "WARNING: Running as root user is not recommended for production." "$YELLOW"
   log "For better security, consider creating a non-root user with sudo privileges." "$YELLOW"
   read -p "Do you want to continue as root? (y/n): " continue_as_root
   if [[ ! $continue_as_root =~ ^[Yy]$ ]]; then
       log "Installation cancelled. Create a non-root user with:" "$BLUE"
       log "  adduser yourusername" "$BLUE"
       log "  usermod -aG sudo yourusername" "$BLUE"
       log "  su - yourusername" "$BLUE"
       exit 0
   fi
   log "Continuing as root user..." "$YELLOW"
   SUDO=""
else
   SUDO="sudo"
fi

# Check OS
if [ ! -f /etc/os-release ]; then
    log "Unsupported operating system" "$RED"
    exit 1
fi

OS_TYPE=$(grep -w "ID" /etc/os-release | cut -d "=" -f 2 | tr -d '"')
log "Detected OS: $OS_TYPE" "$BLUE"

# Support Ubuntu/Debian for now
if [[ "$OS_TYPE" != "ubuntu" && "$OS_TYPE" != "debian" ]]; then
    log "This script currently supports Ubuntu/Debian. Detected: $OS_TYPE" "$YELLOW"
    read -p "Do you want to continue anyway? (y/n): " continue_anyway
    if [[ ! $continue_anyway =~ ^[Yy]$ ]]; then
        exit 1
    fi
fi

# Collect installation information
log "\n=== Installation Configuration ===" "$BLUE"

# Get domain name
while true; do
    read -p "Enter your domain name (e.g., demo.openalgo.in): " DOMAIN
    if [ -z "$DOMAIN" ]; then
        log "Error: Domain name is required" "$RED"
        continue
    fi
    if [[ ! $DOMAIN =~ ^[a-zA-Z0-9]([a-zA-Z0-9-]*[a-zA-Z0-9])?(\.[a-zA-Z0-9]([a-zA-Z0-9-]*[a-zA-Z0-9])?)*\.[a-zA-Z]{2,}$ ]]; then
        log "Error: Invalid domain format" "$RED"
        continue
    fi
    break
done

# Get email for SSL certificate
read -p "Enter your email for SSL certificate notifications: " ADMIN_EMAIL
if [ -z "$ADMIN_EMAIL" ]; then
    ADMIN_EMAIL="admin@${DOMAIN#*.}"
fi

# Optional: Remote MCP for hosted AI clients (Claude.ai, ChatGPT).
# Same-domain mode — /mcp and /oauth/* are served from the same nginx
# vhost as the dashboard, so the existing reverse-proxy config covers it.
# Local stdio MCP (Claude Desktop / Cursor / Windsurf) works regardless.
log "\nRemote MCP lets hosted AI clients (Claude.ai, ChatGPT) connect to OpenAlgo over HTTPS." "$BLUE"
log "Skip this if you only use the local MCP server with Claude Desktop / Cursor." "$YELLOW"
read -p "Enable Remote MCP? (y/N): " enable_mcp_input
ENABLE_REMOTE_MCP="false"
MCP_ALLOW_ORDERS="false"
if [[ $enable_mcp_input =~ ^[Yy]$ ]]; then
    ENABLE_REMOTE_MCP="true"
    log "Remote MCP will be enabled at https://$DOMAIN/mcp" "$GREEN"
    log "Each new AI connector waits for your approval under Admin > Remote MCP." "$YELLOW"
    ask_remote_mcp_orders
fi

# Optional fail2ban for this server (default No)
ask_fail2ban

# Optional engines for the Agent (default No)
ask_engines

# Generate security keys
log "\nGenerating security keys..." "$BLUE"
APP_KEY=$(generate_hex)
API_KEY_PEPPER=$(generate_hex)

# Set installation path
INSTALL_PATH="/opt/openalgo"

log "\n=== Installation Summary ===" "$YELLOW"
log "Domain: $DOMAIN" "$BLUE"
log "Installation Path: $INSTALL_PATH" "$BLUE"
log "Email: $ADMIN_EMAIL" "$BLUE"
echo ""

read -p "Proceed with installation? (y/n): " proceed
if [[ ! $proceed =~ ^[Yy]$ ]]; then
    log "Installation cancelled." "$YELLOW"
    exit 0
fi

# Update system
log "\n=== Updating System ===" "$BLUE"
$SUDO apt-get update -y
$SUDO apt-get upgrade -y
check_status "System update failed"

# Install required packages
log "\n=== Installing Required Packages ===" "$BLUE"
$SUDO apt-get install -y \
    apt-transport-https \
    ca-certificates \
    curl \
    gnupg \
    lsb-release \
    git \
    nginx \
    certbot \
    python3-certbot-nginx \
    ufw
check_status "Package installation failed"

# Install Docker
log "\n=== Installing Docker ===" "$BLUE"
if ! command -v docker &> /dev/null; then
    curl -fsSL https://get.docker.com -o get-docker.sh
    $SUDO sh get-docker.sh
    $SUDO usermod -aG docker $USER
    rm get-docker.sh
    check_status "Docker installation failed"
else
    log "Docker already installed" "$GREEN"
fi

# Verify Docker Compose
if ! docker compose version &> /dev/null; then
    log "Error: Docker Compose not found" "$RED"
    exit 1
fi
log "Docker Compose version: $(docker compose version --short)" "$GREEN"

# Clone OpenAlgo repository
log "\n=== Cloning OpenAlgo Repository ===" "$BLUE"
# An existing .env survives a reinstall: its keys protect the data in the
# Docker volumes, which removing the folder below does not touch.
KEPT_ENV_PATH="${INSTALL_PATH}.env.kept"
if [ -d "$INSTALL_PATH" ]; then
    log "Warning: $INSTALL_PATH already exists" "$YELLOW"
    read -p "Remove existing installation? (y/n): " remove_existing
    if [[ $remove_existing =~ ^[Yy]$ ]]; then
        # Stop the running container first; its data volumes are kept
        if [ -f "$INSTALL_PATH/docker-compose.yaml" ]; then
            log "Stopping the running OpenAlgo container first..." "$BLUE"
            (cd "$INSTALL_PATH" && $SUDO docker compose down) || log "Warning: could not stop the running container; continuing." "$YELLOW"
        fi
        if [ -f "$INSTALL_PATH/.env" ]; then
            $SUDO mv "$INSTALL_PATH/.env" "$KEPT_ENV_PATH"
        fi
        $SUDO rm -rf $INSTALL_PATH
    else
        log "Installation cancelled" "$RED"
        exit 1
    fi
fi

# --filter=blob:none makes this a partial clone: the server sends every
# commit and tree but no file contents, so it pulls ~20 MB instead of
# ~280 MB. Blobs outside the current checkout are fetched on demand, so
# the full history stays usable -- all 4,824 commits, 62 tags, every
# branch -- which keeps `git reset --hard HEAD~n`, tag checkouts and
# branch switching working. Nearly all of that 280 MB is superseded
# frontend/dist bundles that a server never reads. A host without filter
# support just full-clones, so this is never worse than no flag at all.
$SUDO git clone --filter=blob:none https://github.com/marketcalls/openalgo.git $INSTALL_PATH
check_status "Git clone failed"

cd $INSTALL_PATH
if [ -f "$KEPT_ENV_PATH" ]; then
    $SUDO mv "$KEPT_ENV_PATH" .env
fi

# Create required directories
log "\n=== Creating Required Directories ===" "$BLUE"
$SUDO mkdir -p log logs keys db strategies/scripts strategies/examples
$SUDO chown -R 1000:1000 log logs strategies db
$SUDO chmod -R 755 strategies log db
$SUDO chmod 700 keys
check_status "Directory creation failed"

# Configure environment file
log "\n=== Configuring Environment File ===" "$BLUE"
ENV_KEPT="false"
if [ -e .env ]; then
    ENV_KEPT="true"
    log "Kept the existing .env and its keys. Only its OPENALGO_GIT_BRANCH and OPENALGO_GIT_COMMIT lines are refreshed." "$GREEN"
    if ! $SUDO grep -qE "^HOST_SERVER *= *'https://$DOMAIN'" .env; then
        log "Note: that .env is set for a different domain than $DOMAIN; HOST_SERVER and CORS in it were left as they are." "$YELLOW"
    fi
    # Report Remote MCP as the kept .env has it, not as answered above
    if $SUDO grep -qiE "^[[:space:]]*MCP_HTTP_ENABLED[[:space:]]*=[[:space:]]*['\"]?true" .env; then
        ENABLE_REMOTE_MCP="true"
    else
        ENABLE_REMOTE_MCP="false"
    fi
    # The diagnostics page shows these two; point them at the code just cloned.
    # Edited in place (GNU sed on this Linux server), so no copy of .env is
    # written anywhere else; a missing line is appended.
    GIT_BRANCH=$(git rev-parse --abbrev-ref HEAD 2>/dev/null | tr -cd 'A-Za-z0-9._/-')
    GIT_COMMIT=$(git rev-parse --short HEAD 2>/dev/null | tr -cd '0-9a-f')
    for GIT_KEY in BRANCH COMMIT; do
        if [ "$GIT_KEY" = BRANCH ]; then GIT_VALUE=$GIT_BRANCH; else GIT_VALUE=$GIT_COMMIT; fi
        if $SUDO grep -qE "^OPENALGO_GIT_${GIT_KEY}[[:space:]]*=" .env; then
            $SUDO sed -i "s|^OPENALGO_GIT_${GIT_KEY}[[:space:]]*=.*|OPENALGO_GIT_${GIT_KEY} = '${GIT_VALUE}'|" .env
        else
            echo "OPENALGO_GIT_${GIT_KEY} = '${GIT_VALUE}'" | $SUDO tee -a .env > /dev/null
        fi
    done
else
    # No .env, but Docker may still hold the database of an earlier install in
    # this folder (removing the folder does not remove its volumes). New keys
    # would make that data unreadable, so stop and ask for the old .env.
    DB_VOLUME="$(basename "$INSTALL_PATH" | tr '[:upper:]' '[:lower:]' | sed 's/[^a-z0-9_-]//g')_openalgo_db"
    if $SUDO docker volume inspect "$DB_VOLUME" >/dev/null 2>&1; then
        log "Error: there is no .env in $INSTALL_PATH, but Docker still holds the OpenAlgo database of an earlier install (volume $DB_VOLUME)." "$RED"
        log "Put your old .env back at $INSTALL_PATH/.env and run this script again. New keys would make the saved passwords and broker keys unreadable." "$RED"
        log "Or, to start over without that data: sudo docker volume rm $DB_VOLUME" "$YELLOW"
        exit 1
    fi
    $SUDO cp .sample.env .env

    # No broker in .env: the trader adds broker keys in OpenAlgo after signing in
    # (Broker Configuration). VALID_BROKERS keeps the full list of brokers keys can be saved for.
    $SUDO sed -i \
        -e "s|^BROKER_API_KEY *=.*|BROKER_API_KEY = ''|" \
        -e "s|^BROKER_API_SECRET *=.*|BROKER_API_SECRET = ''|" \
        -e "s|^BROKER_API_KEY_MARKET *=.*|BROKER_API_KEY_MARKET = ''|" \
        -e "s|^BROKER_API_SECRET_MARKET *=.*|BROKER_API_SECRET_MARKET = ''|" \
        -e "s|^REDIRECT_URL *=.*|REDIRECT_URL = ''|" \
        .env

    # Update .env file
    $SUDO sed -i "s|http://127.0.0.1:5000|https://$DOMAIN|g" .env
    $SUDO sed -i "s|OPENALGO_PLACEHOLDER_APP_KEY_REGENERATE_BEFORE_USE|$APP_KEY|g" .env
    $SUDO sed -i "s|OPENALGO_PLACEHOLDER_API_KEY_PEPPER_REGENERATE_BEFORE_USE|$API_KEY_PEPPER|g" .env

    # Capture build-time git info for the diagnostics page (issue #1388).
    # .git/ is dockerignored, so the running container has no .git/HEAD to read —
    # we surface the values via env instead. Both lines are appended only when not
    # already present so re-runs of this script don't accumulate duplicates.
    GIT_BRANCH=$(git rev-parse --abbrev-ref HEAD 2>/dev/null || echo "")
    GIT_COMMIT=$(git rev-parse --short HEAD 2>/dev/null || echo "")
    if ! grep -qE "^OPENALGO_GIT_BRANCH\s*=" .env 2>/dev/null; then
        echo "OPENALGO_GIT_BRANCH = '${GIT_BRANCH}'" | $SUDO tee -a .env > /dev/null
    fi
    if ! grep -qE "^OPENALGO_GIT_COMMIT\s*=" .env 2>/dev/null; then
        echo "OPENALGO_GIT_COMMIT = '${GIT_COMMIT}'" | $SUDO tee -a .env > /dev/null
    fi

    # Container is published only on 127.0.0.1:5000 with nginx in front; trust the
    # proxy's X-Forwarded-For / X-Real-IP so IP-based features see the real client.
    $SUDO sed -i "s|TRUST_PROXY_HEADERS = 'FALSE'|TRUST_PROXY_HEADERS = 'TRUE'|g" .env

    # .env is bind-mounted read+write into the container at /app/.env so the
    # auto-rotation in utils/env_check.py can replace publicly-known APP_KEY /
    # API_KEY_PEPPER values on first run (see issue #1039 follow-up). The
    # container runs as `appuser` (UID 1000 from the Dockerfile), so chown the
    # file to UID 1000 and tighten to 0600 — only appuser can read or write it
    # from inside the container, and the file is no longer world-readable on
    # the host. Earlier versions used mode 644 because the mount was :ro and
    # 600 + root ownership made it unreadable to UID 1000 (issue #960). With
    # the mount switched to read-write and the file owned by UID 1000, 600 is
    # both safe and necessary.
    $SUDO chown 1000:1000 .env
    $SUDO chmod 600 .env

    # Update WebSocket and host configurations
    $SUDO sed -i "s|WEBSOCKET_URL='.*'|WEBSOCKET_URL='wss://$DOMAIN/ws'|g" .env
    # WEBSOCKET_HOST / FLASK_HOST_IP must be 0.0.0.0 *inside* the container so the
    # Docker port mapping (-p host:container) can route traffic. nginx on the host
    # reverse-proxies /ws and / onto these ports over the Docker bridge.
    $SUDO sed -i "s|WEBSOCKET_HOST='127.0.0.1'|WEBSOCKET_HOST='0.0.0.0'|g" .env
    $SUDO sed -i "s|FLASK_HOST_IP='127.0.0.1'|FLASK_HOST_IP='0.0.0.0'|g" .env
    # ZMQ_HOST is NOT rewritten: ZeroMQ is an internal message bus between broker
    # adapters and the WS proxy, both of which run in the same container. Keeping
    # it on loopback prevents the raw tick feed from being reachable via any port
    # that might be accidentally exposed.
    # CORS: Add domain if not already present (preserves custom domains)
    # NOTE: Flask-CORS expects comma-separated origins (see cors.py line 25)
    if ! grep "CORS_ALLOWED_ORIGINS" .env | grep -q "https://$DOMAIN"; then
        CURRENT_CORS=$(grep "CORS_ALLOWED_ORIGINS" .env | sed "s/.*= '\\(.*\\)'/\\1/")
        if [ -n "$CURRENT_CORS" ]; then
            NEW_CORS="$CURRENT_CORS,https://$DOMAIN"
            NEW_CORS=$(echo "$NEW_CORS" | tr ',' '\n' | sort -u | tr '\n' ',' | sed 's/,$//')
            $SUDO sed -i "s|CORS_ALLOWED_ORIGINS = '.*'|CORS_ALLOWED_ORIGINS = '$NEW_CORS'|g" .env
        fi
    fi

    # CSP: Set connect sources with domain (delete-and-append avoids sed regex issues with nested quotes)
    # See: https://github.com/marketcalls/openalgo/issues/938
    $SUDO sed -i '/^CSP_CONNECT_SRC/d' .env
    echo "CSP_CONNECT_SRC = \"'self' wss: ws: https://cdn.socket.io https://$DOMAIN wss://$DOMAIN\"" | $SUDO tee -a .env > /dev/null

    # Enable Remote MCP if the operator opted in. Same-domain mode: /mcp and
    # /oauth/* are served from the same nginx vhost as the dashboard, no
    # extra config needed. Approval of new connectors and the CORS allowlist
    # keep their .sample.env values; order placement is on only after a yes.
    if [ "$ENABLE_REMOTE_MCP" = "true" ]; then
        $SUDO sed -i "s|MCP_HTTP_ENABLED = 'False'|MCP_HTTP_ENABLED = 'True'|g" .env
        $SUDO sed -i "s|MCP_PUBLIC_URL = ''|MCP_PUBLIC_URL = 'https://$DOMAIN'|g" .env
        if [ "$MCP_ALLOW_ORDERS" = "true" ]; then
            $SUDO sed -i "s|^MCP_OAUTH_WRITE_SCOPE_ENABLED *=.*|MCP_OAUTH_WRITE_SCOPE_ENABLED = 'True'|" .env
        fi
        log "Remote MCP enabled at https://$DOMAIN/mcp" "$GREEN"
    fi
fi

check_status "Environment configuration failed"

# Calculate dynamic resource limits based on system specs
TOTAL_RAM_MB=$(($(grep MemTotal /proc/meminfo | awk '{print $2}') / 1024))
CPU_CORES=$(nproc 2>/dev/null || echo 2)

# shm_size: 25% of RAM (min 256MB, max 2GB)
SHM_SIZE_MB=$((TOTAL_RAM_MB / 4))
[ $SHM_SIZE_MB -lt 256 ] && SHM_SIZE_MB=256
[ $SHM_SIZE_MB -gt 2048 ] && SHM_SIZE_MB=2048

# Thread limits based on RAM (conservative for strategy subprocess compatibility)
# 2GB: 1 thread | 4GB: 2 threads | 8GB+: min(4, cores)
if [ $TOTAL_RAM_MB -lt 3000 ]; then
    THREAD_LIMIT=1
elif [ $TOTAL_RAM_MB -lt 6000 ]; then
    THREAD_LIMIT=2
else
    THREAD_LIMIT=$((CPU_CORES < 4 ? CPU_CORES : 4))
fi

# Strategy memory limit based on RAM
# 2GB: 256MB | 4GB: 512MB | 8GB+: 1024MB
if [ $TOTAL_RAM_MB -lt 3000 ]; then
    STRATEGY_MEM_LIMIT=256
elif [ $TOTAL_RAM_MB -lt 6000 ]; then
    STRATEGY_MEM_LIMIT=512
else
    STRATEGY_MEM_LIMIT=1024
fi

log "System: ${TOTAL_RAM_MB}MB RAM, ${CPU_CORES} cores" "$BLUE"
log "Config: shm=${SHM_SIZE_MB}MB, threads=${THREAD_LIMIT}, strategy_mem=${STRATEGY_MEM_LIMIT}MB" "$BLUE"

# Create docker-compose.yaml
log "\n=== Creating Docker Compose Configuration ===" "$BLUE"
$SUDO tee docker-compose.yaml > /dev/null << EOF
services:
  openalgo:
    image: openalgo:latest
    build:
      context: .
      dockerfile: Dockerfile

    container_name: openalgo-web

    ports:
      - "127.0.0.1:5000:5000"
      - "127.0.0.1:8765:8765"

    # Use named volumes to avoid permission issues with non-root container user
    volumes:
      - openalgo_db:/app/db
      - openalgo_log:/app/log
      - openalgo_strategies:/app/strategies
      - openalgo_keys:/app/keys
      - openalgo_tmp:/app/tmp
      # appuser's home: the engines installed in the container and their sign-ins.
      - openalgo_home:/home/appuser
      # Fails instead of creating a folder named .env when the file is missing.
      - type: bind
        source: ./.env
        target: /app/.env
        bind:
          create_host_path: false

    environment:
      - FLASK_ENV=production
      - FLASK_DEBUG=0
      - APP_MODE=standalone
      - TZ=Asia/Kolkata
      # Resource limits auto-calculated based on system specs
      # See: https://github.com/marketcalls/openalgo/issues/822
      - OPENBLAS_NUM_THREADS=${THREAD_LIMIT}
      - OMP_NUM_THREADS=${THREAD_LIMIT}
      - MKL_NUM_THREADS=${THREAD_LIMIT}
      - NUMEXPR_NUM_THREADS=${THREAD_LIMIT}
      - NUMBA_NUM_THREADS=${THREAD_LIMIT}
      - STRATEGY_MEMORY_LIMIT_MB=${STRATEGY_MEM_LIMIT}

    # Shared memory for scipy/numba operations (auto-calculated: 25% of RAM)
    shm_size: '${SHM_SIZE_MB}m'

    healthcheck:
      test: ["CMD", "curl", "-f", "http://127.0.0.1:5000/auth/check-setup"]
      interval: 30s
      timeout: 10s
      retries: 3
      start_period: 40s

    restart: unless-stopped

# Named volumes for data persistence with proper permissions
volumes:
  openalgo_db:
    driver: local
  openalgo_log:
    driver: local
  openalgo_strategies:
    driver: local
  openalgo_keys:
    driver: local
  openalgo_tmp:
    driver: local
  openalgo_home:
    driver: local
EOF

check_status "Docker Compose configuration failed"

# Configure firewall
log "\n=== Configuring Firewall ===" "$BLUE"
$SUDO ufw --force enable
$SUDO ufw default deny incoming
$SUDO ufw default allow outgoing
$SUDO ufw allow ssh
$SUDO ufw allow 80/tcp
$SUDO ufw allow 443/tcp
check_status "Firewall configuration failed"

# Initial Nginx configuration
log "\n=== Configuring Nginx (Initial) ===" "$BLUE"
$SUDO tee /etc/nginx/sites-available/$DOMAIN > /dev/null << EOF
server {
    listen 80;
    listen [::]:80;
    server_name $DOMAIN;

    # OPENALGO_WEBHOOK_LOG_GUARD: URL credentials never enter nginx access logs.
    set \$openalgo_loggable 1;
    if (\$uri ~ ^/(strategy|flow|chartink|agent)/webhook/) {
        set \$openalgo_loggable 0;
    }
    access_log /var/log/nginx/${DOMAIN}_access.log combined if=\$openalgo_loggable;
    
    location /.well-known/acme-challenge/ {
        root /var/www/html;
    }
    
    location / {
        return 301 https://\$server_name\$request_uri;
    }
}
EOF

$SUDO ln -sf /etc/nginx/sites-available/$DOMAIN /etc/nginx/sites-enabled/
$SUDO rm -f /etc/nginx/sites-enabled/default
$SUDO nginx -t
check_status "Nginx configuration test failed"

$SUDO systemctl enable nginx
$SUDO systemctl reload nginx
check_status "Nginx reload failed"

# Obtain SSL certificate
log "\n=== Obtaining SSL Certificate ===" "$BLUE"
log "Please wait while we obtain SSL certificate from Let's Encrypt..." "$YELLOW"
$SUDO certbot --nginx -d $DOMAIN --non-interactive --agree-tos --email $ADMIN_EMAIL
check_status "SSL certificate obtention failed"

# Final Nginx configuration with SSL
log "\n=== Configuring Nginx (Production with SSL) ===" "$BLUE"
$SUDO tee /etc/nginx/sites-available/$DOMAIN > /dev/null << EOF
# Rate limiting zones
limit_req_zone \$binary_remote_addr zone=api_limit:10m rate=50r/s;
limit_req_zone \$binary_remote_addr zone=general_limit:10m rate=10r/s;

# Upstream definitions
upstream openalgo_flask {
    server 127.0.0.1:5000;
    keepalive 64;
}

upstream openalgo_websocket {
    server 127.0.0.1:8765;
    keepalive 64;
}

# HTTP - Redirect to HTTPS
server {
    listen 80;
    listen [::]:80;
    server_name $DOMAIN;

    # OPENALGO_WEBHOOK_LOG_GUARD: suppress URL-secret routes before redirect logs.
    set \$openalgo_loggable 1;
    if (\$uri ~ ^/(strategy|flow|chartink|agent)/webhook/) {
        set \$openalgo_loggable 0;
    }
    access_log /var/log/nginx/${DOMAIN}_access.log combined if=\$openalgo_loggable;

    # Allow Certbot renewals
    location /.well-known/acme-challenge/ {
        root /var/www/html;
    }

    # WebSocket paths
    location = /ws {
        return 301 https://\$host\$request_uri;
    }

    location /ws/ {
        return 301 https://\$host\$request_uri;
    }

    # All other HTTP traffic
    location / {
        return 301 https://\$host\$request_uri;
    }
}

# HTTPS - Main Configuration
server {
    listen 443 ssl http2;
    listen [::]:443 ssl http2;
    
    server_name $DOMAIN;

    # OPENALGO_WEBHOOK_LOG_GUARD: URL credentials never enter nginx access logs.
    set \$openalgo_loggable 1;
    if (\$uri ~ ^/(strategy|flow|chartink|agent)/webhook/) {
        set \$openalgo_loggable 0;
    }
    
    # SSL Configuration
    ssl_certificate /etc/letsencrypt/live/$DOMAIN/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/$DOMAIN/privkey.pem;
    include /etc/letsencrypt/options-ssl-nginx.conf;
    ssl_dhparam /etc/letsencrypt/ssl-dhparams.pem;
    
    # Security Headers
    add_header Strict-Transport-Security "max-age=63072000; includeSubDomains; preload" always;
    add_header X-Frame-Options "SAMEORIGIN" always;
    add_header X-Content-Type-Options "nosniff" always;
    add_header X-XSS-Protection "1; mode=block" always;
    add_header Referrer-Policy "strict-origin-when-cross-origin" always;
    
    # Client settings
    client_max_body_size 100M;
    client_body_timeout 300s;
    
    # Logging
    access_log /var/log/nginx/${DOMAIN}_access.log combined if=\$openalgo_loggable;
    error_log /var/log/nginx/${DOMAIN}_error.log;

    # WebSocket Proxy Server (Port 8765)
    location = /ws {
        proxy_pass http://openalgo_websocket;
        proxy_http_version 1.1;
        proxy_read_timeout 86400s;
        proxy_send_timeout 86400s;
        proxy_connect_timeout 60s;
        proxy_buffering off;
        proxy_cache off;
        proxy_set_header Upgrade \$http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_set_header X-Forwarded-Host \$host;
        proxy_set_header X-Forwarded-Port \$server_port;
        proxy_redirect off;
    }

    location /ws/ {
        proxy_pass http://openalgo_websocket/;
        proxy_http_version 1.1;
        proxy_read_timeout 86400s;
        proxy_send_timeout 86400s;
        proxy_connect_timeout 60s;
        proxy_buffering off;
        proxy_cache off;
        proxy_set_header Upgrade \$http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_set_header X-Forwarded-Host \$host;
        proxy_set_header X-Forwarded-Port \$server_port;
        proxy_redirect off;
    }

    # Socket.IO WebSocket
    location /socket.io/ {
        proxy_pass http://openalgo_flask/socket.io/;
        proxy_http_version 1.1;
        proxy_read_timeout 86400s;
        proxy_send_timeout 86400s;
        proxy_connect_timeout 60s;
        proxy_buffering off;
        proxy_set_header Upgrade \$http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_set_header X-Forwarded-Host \$host;
        proxy_set_header X-Forwarded-Port \$server_port;
        proxy_redirect off;
    }

    # API Endpoints
    location /api/ {
        limit_req zone=api_limit burst=100 nodelay;
        limit_req_status 429;
        proxy_pass http://openalgo_flask;
        proxy_http_version 1.1;
        proxy_read_timeout 300s;
        proxy_connect_timeout 300s;
        proxy_send_timeout 300s;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_set_header X-Forwarded-Host \$host;
        proxy_set_header X-Forwarded-Port \$server_port;
        proxy_set_header Connection "";
        proxy_redirect off;
    }

    # Static Files
    location /static/ {
        proxy_pass http://openalgo_flask;
        proxy_http_version 1.1;
        proxy_cache_valid 200 1d;
        proxy_cache_bypass \$http_pragma \$http_authorization;
        expires 1d;
        add_header Cache-Control "public, max-age=86400";
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
    }

    # Main Application
    location / {
        limit_req zone=general_limit burst=20 nodelay;
        proxy_pass http://openalgo_flask;
        proxy_http_version 1.1;
        proxy_read_timeout 300s;
        proxy_connect_timeout 300s;
        proxy_send_timeout 300s;
        proxy_buffering off;

        # Increased buffer sizes for large headers (auth tokens, session cookies)
        proxy_buffer_size 128k;
        proxy_buffers 4 256k;
        proxy_busy_buffers_size 256k;

        # Plain HTTP only: /ws, /ws/ and /socket.io/ have their own blocks.
        # Forcing "Connection: upgrade" here sent every ordinary request
        # upstream with a bogus upgrade header and an empty Upgrade:, which
        # breaks HTTP/1.1 keep-alive to gunicorn and shows up as intermittent
        # truncated asset responses and 5xx (GitHub issue #1807).
        proxy_set_header Connection "";
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_set_header X-Forwarded-Host \$host;
        proxy_set_header X-Forwarded-Port \$server_port;
        proxy_set_header Connection "";
        proxy_redirect off;
    }

    # Deny hidden files. /.well-known/ (RFC 8615) stays open: Remote MCP's
    # OAuth discovery lives there, and a 403 makes ChatGPT report no OAuth.
    location ~ /\.(?!well-known/) {
        deny all;
        access_log off;
        log_not_found off;
    }

    # Gzip compression
    gzip on;
    gzip_vary on;
    gzip_proxied any;
    gzip_comp_level 6;
    gzip_types text/plain text/css text/xml text/javascript 
               application/json application/javascript application/xml+rss 
               application/x-javascript;
}
EOF

$SUDO nginx -t
check_status "Nginx configuration test failed"

$SUDO systemctl reload nginx
check_status "Nginx reload failed"

# Build and start Docker container
log "\n=== Building Docker Image ===" "$BLUE"
log "Includes automated frontend build. This may take 2-5 minutes depending on your server..." "$YELLOW"
sudo docker compose build
check_status "Docker build failed"

log "\n=== Starting Docker Container ===" "$BLUE"
sudo docker compose up -d
check_status "Docker container start failed"

# Wait for container to be healthy
log "\nWaiting for container to be healthy..." "$YELLOW"
sleep 10

# Check container status
CONTAINER_STATUS=$(sudo docker ps --filter "name=openalgo-web" --format "{{.Status}}")
if [[ $CONTAINER_STATUS == *"Up"* ]]; then
    log "Container started successfully!" "$GREEN"
    if [ "$ENGINES_WANTED" = "true" ]; then
        install_engines
    fi
else
    log "Warning: Container may not have started correctly" "$YELLOW"
    log "Check logs with: sudo docker compose logs -f" "$BLUE"
fi

# Create management scripts
log "\n=== Creating Management Scripts ===" "$BLUE"

# Status script
$SUDO tee /usr/local/bin/openalgo-status > /dev/null << 'EOFSCRIPT'
#!/bin/bash
echo "=========================================="
echo "OpenAlgo Status"
echo "=========================================="
echo ""
echo "Container Status:"
sudo docker ps --filter "name=openalgo-web" --format "table {{.Names}}\t{{.Status}}\t{{.Ports}}"
echo ""
echo "Container Health:"
sudo docker inspect openalgo-web --format='{{.State.Health.Status}}' 2>/dev/null || echo "Container not found"
echo ""
echo "Recent Logs:"
sudo docker compose -f /opt/openalgo/docker-compose.yaml logs --tail=30
EOFSCRIPT

$SUDO chmod +x /usr/local/bin/openalgo-status

# Restart script
$SUDO tee /usr/local/bin/openalgo-restart > /dev/null << 'EOFSCRIPT'
#!/bin/bash
echo "Restarting OpenAlgo..."
cd /opt/openalgo
sudo docker compose restart
sleep 10
echo "Container Status:"
sudo docker ps --filter "name=openalgo-web"
EOFSCRIPT

$SUDO chmod +x /usr/local/bin/openalgo-restart

# Logs script
$SUDO tee /usr/local/bin/openalgo-logs > /dev/null << 'EOFSCRIPT'
#!/bin/bash
cd /opt/openalgo
sudo docker compose logs -f --tail=100
EOFSCRIPT

$SUDO chmod +x /usr/local/bin/openalgo-logs

# Backup script
$SUDO tee /usr/local/bin/openalgo-backup > /dev/null << 'EOFSCRIPT'
#!/bin/bash
BACKUP_DIR="/opt/openalgo-backups"
TIMESTAMP=$(date +%Y%m%d_%H%M%S)
BACKUP_FILE="$BACKUP_DIR/openalgo_backup_$TIMESTAMP.tar.gz"
mkdir -p $BACKUP_DIR
echo "Creating backup..."
cd /opt/openalgo

# Resolve the REAL volume names before stopping anything.
#
# Compose prefixes named volumes with the project name, which comes from the
# directory: the compose file declares "openalgo_db" but the actual volume in
# /opt/openalgo is "openalgo_openalgo_db". This script used to pass the
# declared name, and `docker run -v <unknown-name>:/data` does not fail -- it
# CREATES an empty volume. The tar then succeeded with nothing in it, so the
# backup archive looked fine and restored nothing.
# Ask the container what it is ACTUALLY using, rather than guessing from
# names. Name matching is unsafe here: the old buggy command created a stray
# empty "openalgo_db" volume on every run, so a name pattern would happily
# match that debris and archive nothing all over again.
CONTAINER=$(sudo docker compose ps -q openalgo 2>/dev/null | head -1)
[ -z "$CONTAINER" ] && CONTAINER=openalgo-web
mount_for() {
    sudo docker inspect "$CONTAINER" \
        --format "{{range .Mounts}}{{if eq .Destination \"$1\"}}{{.Name}}{{end}}{{end}}" 2>/dev/null
}
DB_VOL=$(mount_for /app/db)
ST_VOL=$(mount_for /app/strategies)

if [ -z "$DB_VOL" ]; then
    echo "ERROR: could not find the OpenAlgo database volume." >&2
    echo "       Volumes present:" >&2
    sudo docker volume ls --format '  {{.Name}}' >&2
    echo "       Aborting without stopping the stack." >&2
    exit 1
fi
echo "Database volume:   $DB_VOL"
[ -n "$ST_VOL" ] && echo "Strategies volume: $ST_VOL"

# Backup .env file and Docker volume data
echo "Backing up configuration and volume data..."
sudo docker compose stop

# Whatever happens from here, bring the stack back up. A failed backup must
# never leave a trading platform stopped.
TEMP_DIR=$(mktemp -d)
restore_stack() {
    sudo rm -rf "$TEMP_DIR"
    sudo docker compose start
}
trap restore_stack EXIT

# Export data from Docker volumes. No 2>/dev/null: if this fails you need to
# know, because the whole point is having a restorable copy.
sudo docker run --rm -v "$DB_VOL":/data -v $TEMP_DIR:/backup alpine tar -czf /backup/db.tar.gz -C /data . || {
    echo "ERROR: failed to archive the database volume." >&2
    exit 1
}

BACKUP_MEMBERS="db.tar.gz"
if [ -n "$ST_VOL" ]; then
    if sudo docker run --rm -v "$ST_VOL":/data -v $TEMP_DIR:/backup alpine tar -czf /backup/strategies.tar.gz -C /data .; then
        BACKUP_MEMBERS="$BACKUP_MEMBERS strategies.tar.gz"
    else
        echo "WARNING: could not archive strategies; continuing with the database only." >&2
    fi
fi

# Verify the database archive actually contains something before declaring
# success. An empty archive is the failure mode this whole block exists to stop.
if ! sudo tar -tzf "$TEMP_DIR/db.tar.gz" | grep -q .; then
    echo "ERROR: the database archive is empty - not writing a misleading backup." >&2
    exit 1
fi

# Create final backup
sudo tar -czf $BACKUP_FILE .env -C $TEMP_DIR $BACKUP_MEMBERS || {
    echo "ERROR: failed to create $BACKUP_FILE" >&2
    exit 1
}

echo "Backup created: $BACKUP_FILE ($(sudo du -h "$BACKUP_FILE" | cut -f1))"

# Keep only last 7 backups
cd $BACKUP_DIR
ls -t openalgo_backup_*.tar.gz 2>/dev/null | tail -n +8 | xargs -r rm
echo "Backup completed!"
EOFSCRIPT

$SUDO chmod +x /usr/local/bin/openalgo-backup

log "Management scripts created successfully!" "$GREEN"

# Setup SSL auto-renewal
log "\n=== Setting Up SSL Auto-Renewal ===" "$BLUE"
$SUDO mkdir -p /etc/letsencrypt/renewal-hooks/deploy
$SUDO tee /etc/letsencrypt/renewal-hooks/deploy/reload-nginx.sh > /dev/null << 'EOFSCRIPT'
#!/bin/bash
systemctl reload nginx
EOFSCRIPT
$SUDO chmod +x /etc/letsencrypt/renewal-hooks/deploy/reload-nginx.sh

setup_fail2ban

# Installation complete
log "\n============================================" "$GREEN"
log "OpenAlgo Docker Installation Complete!" "$GREEN"
log "============================================" "$GREEN"

log "\nInstallation Summary:" "$YELLOW"
log "Domain: https://$DOMAIN" "$BLUE"
log "Installation Path: $INSTALL_PATH" "$BLUE"
log "Container: openalgo-web" "$BLUE"
if [ "$ENABLE_REMOTE_MCP" = "true" ]; then
    log "Remote MCP: Enabled at https://$DOMAIN/mcp" "$BLUE"
    if $SUDO grep -qiE "^[[:space:]]*MCP_OAUTH_WRITE_SCOPE_ENABLED[[:space:]]*=[[:space:]]*['\"]?true['\"]?[[:space:]]*$" "$INSTALL_PATH/.env"; then
        log "Remote MCP order placement: On" "$BLUE"
    else
        log "Remote MCP order placement: Off (turn it on under Admin > Remote MCP)" "$BLUE"
    fi
else
    log "Remote MCP: Disabled" "$BLUE"
fi
if [ "$ENV_KEPT" = "true" ]; then
    log "Settings: the existing .env was kept; Remote MCP above is what it says." "$BLUE"
fi

# OpenCode's sign-in depends on the release installed and, from 2.x, names
# this install's own folder for it, so the container prints it.
OPENCODE_SIGN_IN=$(sudo docker exec openalgo-web /app/.venv/bin/python /app/scripts/engine_sign_in_command.py opencode 2>/dev/null) || OPENCODE_SIGN_IN=""

log "\nNext Steps:" "$YELLOW"
log "1. Visit https://$DOMAIN to access OpenAlgo" "$GREEN"
log "2. Create your admin account and login" "$GREEN"
log "3. Open Broker Configuration and add your broker's keys. The page shows the redirect URL to register in your broker's developer console." "$GREEN"
log "4. Optional: Agent settings > Engines shows how to install Claude Code, Codex, Grok Build, OpenCode or Antigravity in the container and sign in. You run each sign-in yourself, for example:" "$GREEN"
log "   sudo docker exec -it openalgo-web /home/appuser/.local/bin/claude auth login" "$BLUE"
log "   Codex signs in from Agent settings with a code, or: sudo docker exec -it openalgo-web /home/appuser/.local/bin/codex login --device-auth" "$BLUE"
log "   Grok Build signs in from Agent settings with a code, or: sudo docker exec -it openalgo-web /home/appuser/.grok/bin/grok login --device-auth" "$BLUE"
if [ -n "$OPENCODE_SIGN_IN" ]; then
    log "   OpenCode runs its free models with no sign-in. To use a provider's account, sign in to OpenAlgo's OpenCode: sudo $OPENCODE_SIGN_IN" "$BLUE"
fi
log "   Antigravity signs in from Agent settings with Sign in with Google, or: sudo docker exec -it openalgo-web env AGY_CLI_DISABLE_AUTO_UPDATE=true AGY_CLI_FORCE_FILE_TOKEN_STORAGE=1 HOME=/home/appuser/.local/state/openalgo/engines/home-antigravity/home USERPROFILE=/home/appuser/.local/state/openalgo/engines/home-antigravity/home XDG_CONFIG_HOME=/home/appuser/.local/state/openalgo/engines/home-antigravity/config XDG_DATA_HOME=/home/appuser/.local/share /home/appuser/.local/bin/agy login" "$BLUE"

log "\nUseful Commands:" "$YELLOW"
log "View status:  openalgo-status" "$BLUE"
log "View logs:    openalgo-logs" "$BLUE"
log "Restart:      openalgo-restart" "$BLUE"
log "Backup:       openalgo-backup" "$BLUE"

log "\nDocker Commands:" "$YELLOW"
log "Restart:      cd $INSTALL_PATH && sudo docker compose restart" "$BLUE"
log "Stop:         cd $INSTALL_PATH && sudo docker compose stop" "$BLUE"
log "Start:        cd $INSTALL_PATH && sudo docker compose start" "$BLUE"
log "Rebuild:      cd $INSTALL_PATH && sudo docker compose down && sudo docker compose build --no-cache && sudo docker compose up -d" "$BLUE"

log "\nFor support, visit: https://discord.com/invite/UPh7QPsNhP" "$BLUE"

log "\n============================================" "$GREEN"
log "Installation completed successfully!" "$GREEN"
log "============================================" "$GREEN"
