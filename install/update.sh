#!/bin/bash

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
BLUE='\033[0;34m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

# OpenAlgo Update Banner
echo -e "${BLUE}"
echo "  ██████╗ ██████╗ ███████╗███╗   ██╗ █████╗ ██╗      ██████╗  ██████╗ "
echo " ██╔═══██╗██╔══██╗██╔════╝████╗  ██║██╔══██╗██║     ██╔════╝ ██╔═══██╗"
echo " ██║   ██║██████╔╝███████╗██╔██╗ ██║███████║██║     ██║  ███╗██║   ██║"
echo " ██║   ██║██╔═══╝ ██╔══╝  ██║╚██╗██║██╔══██║██║     ██║   ██║██║   ██║"
echo " ╚██████╔╝██╗     ███████╗██║ ╚████║██║  ██║███████╗╚██████╔╝╚██████╔╝"
echo "  ╚═════╝ ╚═╝     ╚══════╝╚═╝  ╚═══╝╚═╝  ╚═╝╚══════╝ ╚═════╝  ╚═════╝ "
echo "                          UPDATE  SCRIPT                                "
echo -e "${NC}"

# OpenAlgo Update Script
# Updates an existing OpenAlgo installation to the latest version using the UV method.
# Supports both server deployments (installed via install.sh) and local development setups.

# Create logs directory if it doesn't exist
SCRIPT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"
LOGS_DIR="$SCRIPT_DIR/logs"
mkdir -p "$LOGS_DIR"

# Generate unique log file name
TIMESTAMP=$(date +%Y%m%d_%H%M%S)
LOG_FILE="$LOGS_DIR/update_${TIMESTAMP}.log"

# Function to log messages to both console and log file
log_message() {
    local message="$1"
    local color="$2"
    echo -e "${color}${message}${NC}" | tee -a "$LOG_FILE"
}

# Function to check if command was successful
check_status() {
    if [ $? -ne 0 ]; then
        log_message "Error: $1" "$RED"
        exit 1
    fi
}

# >>> Telegram /chart browser (kept identical in install.sh, install-multi.sh and update.sh)
# Telegram /chart draws its images with Kaleido, which starts a headless Chrome or
# Chromium as the OpenAlgo service account. A snap browser cannot start as that
# account: snap needs a writable home, and a service account's home (/var/www) is not
# one ("cannot create snap home dir"), so every render fails with "The browser seemed
# to close immediately after starting". Ubuntu's chromium and chromium-browser packages
# only install that snap, so they are never used here.

# Prints the browser Kaleido will start and succeeds when it is one the service account
# can run. Kaleido looks for Google Chrome first, then takes the first Chromium on PATH,
# so the first name found below is the one it uses.
chart_browser_path() {
    local name path real
    for name in chrome google-chrome google-chrome-stable chromium chromium-browser; do
        path="$(command -v "$name" 2>/dev/null)" || continue
        real="$(readlink -f "$path")"
        # A snap command is /snap/bin/<name>, a link to /usr/bin/snap; Ubuntu's
        # chromium-browser is a small script that starts the snap.
        case "$path" in /snap/*) return 1 ;; esac
        [ "$(basename "$real")" = "snap" ] && return 1
        if [ "$(head -c 2 "$real" 2>/dev/null)" = "#!" ] && grep -qs "/snap/" "$real"; then
            return 1
        fi
        echo "$real"
        return 0
    done
    return 1
}

# Installs a browser for Telegram /chart when there is none the service account can run.
# With apt: Google Chrome's .deb on amd64 (it adds Google's apt source, so Chrome
# updates with the system), else Debian's own chromium package, never Ubuntu's snap.
# With dnf or yum: the distribution's chromium, else Google Chrome's rpm on x86_64.
# With pacman: chromium. Never fatal: OpenAlgo runs without it, only /chart cannot draw.
ensure_chart_browser() {
    local found tmp candidate
    if found="$(chart_browser_path)"; then
        log_message "Telegram /chart browser: $found" "$GREEN"
        return 0
    fi
    log_message "\nInstalling a browser for Telegram /chart rendering..." "$BLUE"
    if command -v apt-get >/dev/null 2>&1; then
        if [ "$(dpkg --print-architecture 2>/dev/null)" = "amd64" ]; then
            tmp="$(mktemp -d)"
            if curl -fsSL -o "$tmp/google-chrome.deb" https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb; then
                sudo apt-get install -y "$tmp/google-chrome.deb" fonts-liberation || true
            fi
            rm -rf "$tmp"
        fi
        if ! chart_browser_path >/dev/null; then
            # On Ubuntu the only candidate is the snap stub, whose version names the snap.
            candidate="$(apt-cache policy chromium 2>/dev/null | awk '/Candidate:/ {print $2}')"
            if [ -n "$candidate" ] && [ "$candidate" != "(none)" ] && [[ "$candidate" != *snap* ]]; then
                sudo apt-get install -y chromium fonts-liberation || true
            fi
        fi
    elif command -v dnf >/dev/null 2>&1 || command -v yum >/dev/null 2>&1; then
        local pm=dnf
        command -v dnf >/dev/null 2>&1 || pm=yum
        sudo "$pm" install -y chromium liberation-fonts || true
        if ! chart_browser_path >/dev/null && [ "$(uname -m)" = "x86_64" ]; then
            sudo "$pm" install -y https://dl.google.com/linux/direct/google-chrome-stable_current_x86_64.rpm liberation-fonts || true
        fi
    elif command -v pacman >/dev/null 2>&1; then
        sudo pacman -S --noconfirm --needed chromium ttf-liberation || true
    fi
    if found="$(chart_browser_path)"; then
        log_message "Telegram /chart will use $found" "$GREEN"
        if command -v snap >/dev/null 2>&1 && snap list chromium >/dev/null 2>&1; then
            log_message "The chromium snap is not used by OpenAlgo. If nothing else needs it: sudo snap remove chromium" "$YELLOW"
        fi
    else
        log_message "No browser the OpenAlgo service can start was installed, so Telegram /chart will not draw charts" "$YELLOW"
        log_message "Install Google Chrome (amd64) or your distribution's chromium package; on arm64 Ubuntu, Chromium exists only as a snap, which cannot run as a service" "$YELLOW"
    fi
    return 0
}
# <<< Telegram /chart browser

# Start logging
log_message "Starting OpenAlgo update log at: $LOG_FILE" "$BLUE"
log_message "----------------------------------------" "$BLUE"

# Detect OS type
OS_TYPE=$(grep -w "ID" /etc/os-release | cut -d "=" -f 2 | tr -d '"')

# Handle OS variants - map to base distributions
case "$OS_TYPE" in
    "pop"|"linuxmint"|"zorin")
        OS_TYPE="ubuntu"
        ;;
    "manjaro"|"manjaro-arm"|"endeavouros"|"cachyos")
        OS_TYPE="arch"
        ;;
    "rocky"|"almalinux"|"ol")
        OS_TYPE="rhel"
        ;;
esac

# Detect web server user and Python command based on OS
case "$OS_TYPE" in
    ubuntu|debian|raspbian)
        WEB_USER="www-data"
        WEB_GROUP="www-data"
        PYTHON_CMD="python3"
        ;;
    centos|fedora|rhel|amzn)
        WEB_USER="nginx"
        WEB_GROUP="nginx"
        PYTHON_CMD="python3"
        ;;
    arch)
        WEB_USER="http"
        WEB_GROUP="http"
        PYTHON_CMD="python"
        ;;
    *)
        log_message "Warning: Unrecognized OS ($OS_TYPE). Defaulting to python3." "$YELLOW"
        WEB_USER="www-data"
        WEB_GROUP="www-data"
        PYTHON_CMD="python3"
        ;;
esac

log_message "Detected OS: $OS_TYPE" "$BLUE"
log_message "Python command: $PYTHON_CMD" "$BLUE"

# Detect uv command
detect_uv() {
    if command -v uv >/dev/null 2>&1; then
        UV_CMD="uv"
    elif $PYTHON_CMD -m uv --version >/dev/null 2>&1; then
        UV_CMD="$PYTHON_CMD -m uv"
    else
        log_message "Error: uv is not installed." "$RED"
        log_message "Install with: pip install uv" "$YELLOW"
        exit 1
    fi
    log_message "Using uv: $UV_CMD" "$GREEN"
}

# Find server deployments installed via install.sh
#
# Three layouts are supported:
#   1. Simple (current install.sh)   /var/python/openalgo, service "openalgo"
#   2. Legacy multi-deploy           /var/python/openalgo-flask/<deploy>/openalgo,
#                                    service "openalgo-<deploy>"
#   3. install/install-multi.sh      /var/python/openalgo-flask/openalgoN,
#                                    service "openalgoN" (see find_multi_instances)
# We try the simple layout first because it's unambiguous; only fall back
# to scanning the legacy parent dir when the simple path is absent, and to
# install-multi.sh instances when neither is found.
SIMPLE_PATH="/var/python/openalgo"
DEPLOY_BASE="/var/python/openalgo-flask"
SERVER_MODE=false
STASHED=false

find_deployments() {
    local deployments=()
    if [ -d "$DEPLOY_BASE" ]; then
        for dir in "$DEPLOY_BASE"/*/; do
            if [ -d "${dir}openalgo/.git" ]; then
                deploy_name=$(basename "$dir")
                deployments+=("$deploy_name")
            fi
        done
    fi
    echo "${deployments[@]}"
}

if [ -d "$SIMPLE_PATH/.git" ] && [ -f "$SIMPLE_PATH/.env" ]; then
    SERVER_MODE=true
    SELECTED_DEPLOY="openalgo"
    BASE_PATH="$SIMPLE_PATH"
    OPENALGO_PATH="$SIMPLE_PATH"
    VENV_PATH="$SIMPLE_PATH/.venv"
    SERVICE_NAME="openalgo"

    log_message "Found OpenAlgo install at $SIMPLE_PATH" "$GREEN"
    log_message "Service: $SERVICE_NAME" "$BLUE"
else
    DEPLOYMENTS=($(find_deployments))
fi

if [ "$SERVER_MODE" = false ] && [ ${#DEPLOYMENTS[@]} -gt 0 ]; then
    SERVER_MODE=true
    log_message "Found ${#DEPLOYMENTS[@]} legacy server deployment(s):" "$GREEN"

    for i in "${!DEPLOYMENTS[@]}"; do
        log_message "  $((i+1)). ${DEPLOYMENTS[$i]}" "$BLUE"
    done

    if [ ${#DEPLOYMENTS[@]} -eq 1 ]; then
        SELECTED_DEPLOY="${DEPLOYMENTS[0]}"
        log_message "\nAuto-selected: $SELECTED_DEPLOY" "$GREEN"
    else
        echo ""
        while true; do
            read -p "Select deployment to update (1-${#DEPLOYMENTS[@]}): " choice
            if [[ "$choice" =~ ^[0-9]+$ ]] && [ "$choice" -ge 1 ] && [ "$choice" -le ${#DEPLOYMENTS[@]} ]; then
                SELECTED_DEPLOY="${DEPLOYMENTS[$((choice-1))]}"
                break
            else
                log_message "Invalid choice. Please enter a number between 1 and ${#DEPLOYMENTS[@]}." "$RED"
            fi
        done
    fi

    # Derive paths from deployment name (legacy multi-deploy layout)
    BASE_PATH="$DEPLOY_BASE/$SELECTED_DEPLOY"
    OPENALGO_PATH="$BASE_PATH/openalgo"
    VENV_PATH="$BASE_PATH/venv"
    SERVICE_NAME="openalgo-$SELECTED_DEPLOY"

    log_message "\nUpdating deployment: $SELECTED_DEPLOY" "$BLUE"
    log_message "Path: $OPENALGO_PATH" "$BLUE"
    log_message "Service: $SERVICE_NAME" "$BLUE"
fi

# Instances made by install/install-multi.sh
#
# install-multi.sh clones each instance straight into its own folder under
# $DEPLOY_BASE (openalgo1, openalgo2, ...), with its Python environment in
# <folder>/venv and a systemd service named after the folder. Neither layout
# above matches that, so the updater used to fall through to local development
# mode and update the instance as root, with no service restart. An instance is
# a checkout (.git, app.py, .env and venv) whose service file's
# WorkingDirectory is that folder, the same test the web server switch script
# uses to find OpenAlgo services. Only looked for when neither layout above was
# found, so those behave exactly as before.
MULTI_SYSTEMD_DIR="/etc/systemd/system"

find_multi_instances() {
    local dir name unit workdir
    [ -d "$DEPLOY_BASE" ] || return 0
    for dir in "$DEPLOY_BASE"/*/; do
        dir="${dir%/}"
        [ -d "$dir/.git" ] && [ -f "$dir/app.py" ] && [ -f "$dir/.env" ] || continue
        [ -x "$dir/venv/bin/python" ] || continue
        name="$(basename "$dir")"
        unit="$MULTI_SYSTEMD_DIR/$name.service"
        [ -f "$unit" ] || continue
        workdir="$(tr -d '\r' < "$unit" | grep -E '^[[:space:]]*WorkingDirectory=' | tail -n 1 \
            | sed -E 's/^[[:space:]]*WorkingDirectory=//')"
        [ "${workdir%/}" = "$dir" ] || continue
        printf '%s\n' "$name"
    done
}

if [ "$SERVER_MODE" = false ]; then
    MULTI_INSTANCES=($(find_multi_instances))
fi

# The instance this updater belongs to, else the one it was run from.
SELECTED_DEPLOY=""
OWN_CHECKOUT=""
if [ "$SERVER_MODE" = false ] && [ ${#MULTI_INSTANCES[@]} -gt 0 ]; then
    for here in "$(cd "$SCRIPT_DIR/.." 2>/dev/null && pwd -P)" "$(pwd -P)"; do
        for name in "${MULTI_INSTANCES[@]}"; do
            instance_dir="$(cd "$DEPLOY_BASE/$name" 2>/dev/null && pwd -P)"
            case "$here/" in
                "$instance_dir"/*) SELECTED_DEPLOY="$name"; break 2 ;;
            esac
        done
    done

    # Run from an OpenAlgo checkout that is none of the instances, such as a
    # developer clone on the same server: that checkout is the one asked for,
    # and it is updated in local development mode exactly as before these
    # instances were recognised. Picking an instance here instead would stop
    # and restart its service, in the middle of a trading day, for an update
    # nobody asked it to take.
    if [ -z "$SELECTED_DEPLOY" ]; then
        if [ -d ".git" ] && [ -f "app.py" ]; then
            OWN_CHECKOUT="$(pwd -P)"
        elif [ -d "$SCRIPT_DIR/../.git" ] && [ -f "$SCRIPT_DIR/../app.py" ]; then
            OWN_CHECKOUT="$(cd "$SCRIPT_DIR/.." && pwd -P)"
        fi
    fi
    if [ -n "$OWN_CHECKOUT" ]; then
        log_message "This updater was run from $OWN_CHECKOUT, which is not one of the OpenAlgo instances made by install-multi.sh, so that checkout is the one updated and no instance is touched." "$YELLOW"
        log_message "To update an instance, run the updater from inside it, for example:" "$YELLOW"
        log_message "  cd $DEPLOY_BASE/${MULTI_INSTANCES[0]} && sudo bash install/update.sh" "$YELLOW"
    fi
fi

if [ "$SERVER_MODE" = false ] && [ ${#MULTI_INSTANCES[@]} -gt 0 ] && [ -z "$OWN_CHECKOUT" ]; then
    SERVER_MODE=true
    log_message "Found ${#MULTI_INSTANCES[@]} OpenAlgo instance(s) made by install-multi.sh:" "$GREEN"
    for i in "${!MULTI_INSTANCES[@]}"; do
        log_message "  $((i+1)). ${MULTI_INSTANCES[$i]}" "$BLUE"
    done

    if [ -n "$SELECTED_DEPLOY" ]; then
        log_message "\nSelected the instance this updater was run from: $SELECTED_DEPLOY" "$GREEN"
    elif [ ${#MULTI_INSTANCES[@]} -eq 1 ]; then
        SELECTED_DEPLOY="${MULTI_INSTANCES[0]}"
        log_message "\nAuto-selected: $SELECTED_DEPLOY" "$GREEN"
    else
        echo ""
        while true; do
            if ! read -p "Select instance to update (1-${#MULTI_INSTANCES[@]}): " choice; then
                log_message "\nNo instance was chosen, so nothing was changed. Run the updater from inside the instance you want to update, for example:" "$RED"
                log_message "  cd $DEPLOY_BASE/${MULTI_INSTANCES[0]} && sudo bash install/update.sh" "$YELLOW"
                exit 1
            fi
            if [[ "$choice" =~ ^[0-9]+$ ]] && [ "$choice" -ge 1 ] && [ "$choice" -le ${#MULTI_INSTANCES[@]} ]; then
                SELECTED_DEPLOY="${MULTI_INSTANCES[$((choice-1))]}"
                break
            else
                log_message "Invalid choice. Please enter a number between 1 and ${#MULTI_INSTANCES[@]}." "$RED"
            fi
        done
    fi

    # Derive paths from the instance folder (install-multi.sh layout)
    BASE_PATH="$DEPLOY_BASE/$SELECTED_DEPLOY"
    OPENALGO_PATH="$BASE_PATH"
    VENV_PATH="$BASE_PATH/venv"
    SERVICE_NAME="$SELECTED_DEPLOY"

    log_message "\nUpdating instance: $SELECTED_DEPLOY" "$BLUE"
    log_message "Path: $OPENALGO_PATH" "$BLUE"
    log_message "Service: $SERVICE_NAME" "$BLUE"
fi

if [ "$SERVER_MODE" = false ]; then
    # Check if we're in or near an openalgo git repo (local development)
    if [ -d ".git" ] && [ -f "app.py" ]; then
        OPENALGO_PATH="$(pwd)"
    elif [ -d "$SCRIPT_DIR/../.git" ] && [ -f "$SCRIPT_DIR/../app.py" ]; then
        OPENALGO_PATH="$(cd "$SCRIPT_DIR/.." && pwd)"
    else
        log_message "Error: No OpenAlgo deployment found." "$RED"
        log_message "For server deployments, ensure install.sh was run first." "$YELLOW"
        log_message "For local development, run this script from the openalgo directory." "$YELLOW"
        exit 1
    fi

    log_message "Detected local development setup at: $OPENALGO_PATH" "$GREEN"
fi

# Detect uv
detect_uv

# Get current version info before update
cd "$OPENALGO_PATH"
if [ "$SERVER_MODE" = true ]; then
    CURRENT_COMMIT=$(sudo git -C "$OPENALGO_PATH" rev-parse --short HEAD 2>/dev/null || echo "unknown")
    CURRENT_BRANCH=$(sudo git -C "$OPENALGO_PATH" branch --show-current 2>/dev/null || echo "main")
else
    CURRENT_COMMIT=$(git rev-parse --short HEAD 2>/dev/null || echo "unknown")
    CURRENT_BRANCH=$(git branch --show-current 2>/dev/null || echo "main")
fi
log_message "\nCurrent version: $CURRENT_COMMIT (branch: $CURRENT_BRANCH)" "$BLUE"

# ============================================
# Step 1: Stop service (server mode only)
# ============================================
if [ "$SERVER_MODE" = true ]; then
    log_message "\n[Step 1/7] Stopping service: $SERVICE_NAME..." "$BLUE"
    if sudo systemctl is-active --quiet "$SERVICE_NAME" 2>/dev/null; then
        sudo systemctl stop "$SERVICE_NAME"
        check_status "Failed to stop $SERVICE_NAME"
        log_message "Service stopped successfully" "$GREEN"
    else
        log_message "Service is not currently running" "$YELLOW"
    fi
else
    log_message "\n[Step 1/7] Skipping service stop (local development mode)" "$BLUE"
fi

# ============================================
# Step 2: Backup databases
# ============================================
log_message "\n[Step 2/7] Backing up databases..." "$BLUE"
BACKUP_DIR="$OPENALGO_PATH/db/backup_${TIMESTAMP}"
BACKUP_COUNT=0

if [ -d "$OPENALGO_PATH/db" ]; then
    if [ "$SERVER_MODE" = true ]; then
        sudo mkdir -p "$BACKUP_DIR"
    else
        mkdir -p "$BACKUP_DIR"
    fi

    # Backup SQLite databases
    for db_file in openalgo.db logs.db latency.db sandbox.db; do
        if [ -f "$OPENALGO_PATH/db/$db_file" ]; then
            if [ "$SERVER_MODE" = true ]; then
                sudo cp "$OPENALGO_PATH/db/$db_file" "$BACKUP_DIR/$db_file"
            else
                cp "$OPENALGO_PATH/db/$db_file" "$BACKUP_DIR/$db_file"
            fi
            log_message "  Backed up: $db_file" "$GREEN"
            BACKUP_COUNT=$((BACKUP_COUNT + 1))
        fi
    done

    # Backup DuckDB database
    if [ -f "$OPENALGO_PATH/db/historify.duckdb" ]; then
        if [ "$SERVER_MODE" = true ]; then
            sudo cp "$OPENALGO_PATH/db/historify.duckdb" "$BACKUP_DIR/historify.duckdb"
        else
            cp "$OPENALGO_PATH/db/historify.duckdb" "$BACKUP_DIR/historify.duckdb"
        fi
        log_message "  Backed up: historify.duckdb" "$GREEN"
        BACKUP_COUNT=$((BACKUP_COUNT + 1))
    fi

    if [ $BACKUP_COUNT -eq 0 ]; then
        log_message "  No databases found to backup (fresh installation)" "$YELLOW"
        if [ "$SERVER_MODE" = true ]; then
            sudo rmdir "$BACKUP_DIR" 2>/dev/null
        else
            rmdir "$BACKUP_DIR" 2>/dev/null
        fi
    else
        log_message "  Backup location: $BACKUP_DIR ($BACKUP_COUNT files)" "$GREEN"
    fi
else
    log_message "  No database directory found (fresh installation)" "$YELLOW"
fi

# ============================================
# Step 3: Pull latest code
# ============================================
log_message "\n[Step 3/7] Pulling latest code from repository..." "$BLUE"
cd "$OPENALGO_PATH"

# Check for local modifications (excluding untracked files)
if [ "$SERVER_MODE" = true ]; then
    LOCAL_CHANGES=$(sudo git -C "$OPENALGO_PATH" status --porcelain 2>/dev/null | grep -v "^??" | head -20)
else
    LOCAL_CHANGES=$(git status --porcelain 2>/dev/null | grep -v "^??" | head -20)
fi

if [ -n "$LOCAL_CHANGES" ]; then
    log_message "Local modifications detected:" "$YELLOW"
    echo "$LOCAL_CHANGES" | tee -a "$LOG_FILE"
    log_message "\nStashing local changes..." "$YELLOW"
    if [ "$SERVER_MODE" = true ]; then
        sudo git -C "$OPENALGO_PATH" stash push -m "auto-stash before update $TIMESTAMP"
    else
        git stash push -m "auto-stash before update $TIMESTAMP"
    fi
    STASHED=true
fi

# Pull latest code
if [ "$SERVER_MODE" = true ]; then
    sudo git -C "$OPENALGO_PATH" pull origin "$CURRENT_BRANCH"
else
    git pull origin "$CURRENT_BRANCH"
fi
check_status "Failed to pull latest code. Please resolve any conflicts and try again"

# Get new commit hash
if [ "$SERVER_MODE" = true ]; then
    NEW_COMMIT=$(sudo git -C "$OPENALGO_PATH" rev-parse --short HEAD 2>/dev/null || echo "unknown")
else
    NEW_COMMIT=$(git rev-parse --short HEAD 2>/dev/null || echo "unknown")
fi

if [ "$CURRENT_COMMIT" = "$NEW_COMMIT" ]; then
    log_message "Already up to date ($CURRENT_COMMIT)" "$GREEN"
else
    log_message "Updated: $CURRENT_COMMIT -> $NEW_COMMIT" "$GREEN"
fi

if [ "$STASHED" = true ]; then
    log_message "Note: Local changes were stashed. Use 'git stash pop' to restore if needed." "$YELLOW"
fi

# ============================================
# Step 4: Check environment configuration
# ============================================
log_message "\n[Step 4/7] Checking environment configuration..." "$BLUE"

if [ -f "$OPENALGO_PATH/.env" ] && [ -f "$OPENALGO_PATH/.sample.env" ]; then
    # Extract variable names from both files and compare
    SAMPLE_VARS=$(grep -oP "^[A-Z_][A-Z_0-9]+ *=" "$OPENALGO_PATH/.sample.env" 2>/dev/null | sed 's/ *=$//' | sort -u)
    CURRENT_VARS=$(grep -oP "^[A-Z_][A-Z_0-9]+ *=" "$OPENALGO_PATH/.env" 2>/dev/null | sed 's/ *=$//' | sort -u)

    NEW_VARS=$(comm -23 <(echo "$SAMPLE_VARS") <(echo "$CURRENT_VARS") 2>/dev/null)

    if [ -n "$NEW_VARS" ]; then
        log_message "New environment variables found in .sample.env:" "$YELLOW"
        while IFS= read -r var; do
            [ -n "$var" ] && log_message "  + $var" "$YELLOW"
        done <<< "$NEW_VARS"
        log_message "Please review .sample.env and add these to your .env if needed." "$YELLOW"
    else
        log_message "Environment configuration is up to date" "$GREEN"
    fi
elif [ ! -f "$OPENALGO_PATH/.env" ]; then
    # Never create .env here. OpenAlgo creates it on its next start, with new
    # security keys, only when there is no database yet; over an existing
    # database new keys would make every stored password, API key and broker
    # key unreadable, so that case is left to the trader to restore.
    # Any database counts (install-multi.sh names them db/openalgoN.db)
    HAS_DATABASE=false
    for db_file in "$OPENALGO_PATH"/db/*.db; do
        if [ -f "$db_file" ]; then
            HAS_DATABASE=true
            break
        fi
    done
    if [ "$HAS_DATABASE" = true ]; then
        log_message "Warning: No .env file found, but this install has a database." "$RED"
        log_message "Restore your .env from a backup before starting OpenAlgo. A new .env would" "$RED"
        log_message "carry new security keys and make your saved password, API key and broker" "$RED"
        log_message "keys unreadable." "$RED"
    else
        log_message "No .env file yet. OpenAlgo creates one with new security keys on its next" "$YELLOW"
        log_message "start. Add your broker keys in OpenAlgo after you sign in." "$YELLOW"
    fi
fi

# ============================================
# Step 4b: Existing-install hardening
# ============================================
# Two one-time fixups for deployments that predate the v2.0.0.6 security
# release: they may carry world-readable .env perms (the old install.sh did
# `chmod -R 755`) and they don't have TRUST_PROXY_HEADERS set so the
# default-secure value of FALSE would silently disable IP-based features
# behind their nginx proxy.
if [ -f "$OPENALGO_PATH/.env" ]; then
    # Tighten .env to mode 0o600 if it isn't already (server mode only —
    # the file is owned by the web user and gunicorn runs as that user, so
    # owner-only read is correct).
    if [ "$SERVER_MODE" = true ]; then
        ENV_PERMS=$(stat -c '%a' "$OPENALGO_PATH/.env" 2>/dev/null || stat -f '%Lp' "$OPENALGO_PATH/.env" 2>/dev/null)
        if [ "$ENV_PERMS" != "600" ]; then
            sudo chmod 600 "$OPENALGO_PATH/.env"
            log_message "Tightened .env perms: $ENV_PERMS -> 600 (owner-only)" "$GREEN"
        fi
    fi

    # Add TRUST_PROXY_HEADERS to .env if missing. Auto-detect whether nginx
    # is configured for this deployment so the default matches reality.
    if ! grep -q "^TRUST_PROXY_HEADERS" "$OPENALGO_PATH/.env"; then
        # Detect nginx in front of openalgo: any sites-enabled/ or conf.d/
        # config that mentions a unix-socket proxy_pass or the deployment name.
        BEHIND_NGINX="false"
        if [ -d /etc/nginx/sites-enabled ]; then
            if find /etc/nginx/sites-enabled -type f -o -type l 2>/dev/null | xargs grep -l "unix:.*\.sock\|openalgo\|gunicorn" 2>/dev/null | head -1 | grep -q .; then
                BEHIND_NGINX="true"
            fi
        fi
        if [ "$BEHIND_NGINX" = "false" ] && [ -d /etc/nginx/conf.d ]; then
            if find /etc/nginx/conf.d -type f -name "*.conf" 2>/dev/null | xargs grep -l "unix:.*\.sock\|openalgo\|gunicorn" 2>/dev/null | head -1 | grep -q .; then
                BEHIND_NGINX="true"
            fi
        fi
        if [ "$BEHIND_NGINX" = "true" ]; then
            echo "" | sudo tee -a "$OPENALGO_PATH/.env" >/dev/null
            echo "# Auto-added by update.sh — nginx reverse proxy detected." | sudo tee -a "$OPENALGO_PATH/.env" >/dev/null
            echo "TRUST_PROXY_HEADERS = 'TRUE'" | sudo tee -a "$OPENALGO_PATH/.env" >/dev/null
            log_message "Added TRUST_PROXY_HEADERS=TRUE to .env (nginx reverse proxy detected)" "$GREEN"
        else
            echo "" | sudo tee -a "$OPENALGO_PATH/.env" >/dev/null
            echo "# Auto-added by update.sh — set to TRUE only if behind a reverse proxy" | sudo tee -a "$OPENALGO_PATH/.env" >/dev/null
            echo "# that strips client-supplied X-Forwarded-For / CF-Connecting-IP / X-Real-IP." | sudo tee -a "$OPENALGO_PATH/.env" >/dev/null
            echo "TRUST_PROXY_HEADERS = 'FALSE'" | sudo tee -a "$OPENALGO_PATH/.env" >/dev/null
            log_message "Added TRUST_PROXY_HEADERS=FALSE to .env (no proxy detected)" "$YELLOW"
        fi
    fi
fi

# ============================================
# Step 5: Update Python dependencies
# ============================================
log_message "\n[Step 5/7] Updating Python dependencies..." "$BLUE"

if [ "$SERVER_MODE" = true ]; then
    # Server mode: use uv pip install with the deployment venv
    sudo $UV_CMD pip install --python "$VENV_PATH/bin/python" -r "$OPENALGO_PATH/requirements-nginx.txt"
    check_status "Failed to update Python dependencies"

    # pip install never removes a package that left the requirements. orjson has
    # known vulnerabilities and no fixed release (GHSA-x24x-6cph-g679,
    # GHSA-8w9h-qcf8-jg86, GHSA-xx49-6mph-j9xm), and plotly and curl_cffi use it
    # whenever it is installed.
    sudo $UV_CMD pip uninstall --python "$VENV_PATH/bin/python" orjson
    check_status "Failed to remove orjson"

    # Ensure gunicorn and eventlet are installed
    ACTIVATE_CMD="source $VENV_PATH/bin/activate"
    if ! sudo bash -c "$ACTIVATE_CMD && pip freeze | grep -q 'gunicorn=='"; then
        log_message "  Installing gunicorn..." "$YELLOW"
        sudo $UV_CMD pip install --python "$VENV_PATH/bin/python" "gunicorn>=25.0,<26"
    fi
    if ! sudo bash -c "$ACTIVATE_CMD && pip freeze | grep -q 'eventlet=='"; then
        log_message "  Installing eventlet..." "$YELLOW"
        sudo $UV_CMD pip install --python "$VENV_PATH/bin/python" eventlet
    fi
else
    # Local mode: use uv sync (reads pyproject.toml)
    cd "$OPENALGO_PATH"
    $UV_CMD sync
    check_status "Failed to update Python dependencies"
fi

log_message "Dependencies updated successfully" "$GREEN"

# ============================================
# Step 6: Set permissions (server mode) and run database migrations
# ============================================
if [ "$SERVER_MODE" = true ]; then
    log_message "\n[Step 6/7] Setting permissions and running database migrations..." "$BLUE"

    # Fix ownership and permissions before running migrations
    sudo chown -R "$WEB_USER:$WEB_GROUP" "$BASE_PATH"
    sudo chmod -R 755 "$BASE_PATH"

    # Ensure required directories exist with correct ownership
    sudo mkdir -p "$OPENALGO_PATH/db"
    sudo mkdir -p "$OPENALGO_PATH/tmp/numba_cache"
    sudo mkdir -p "$OPENALGO_PATH/tmp/matplotlib"
    sudo mkdir -p "$OPENALGO_PATH/strategies/scripts"
    sudo mkdir -p "$OPENALGO_PATH/strategies/examples"
    sudo mkdir -p "$OPENALGO_PATH/log/strategies"
    sudo mkdir -p "$OPENALGO_PATH/keys"
    sudo chown -R "$WEB_USER:$WEB_GROUP" "$OPENALGO_PATH"
    sudo chmod 700 "$OPENALGO_PATH/keys"

    # The recursive chmod 755 above opens every file to all local accounts,
    # undoing step 4b. Close the files that hold secrets again, as install.sh
    # and install-multi.sh do: .env (APP_KEY, API_KEY_PEPPER, broker
    # credentials) and the databases (sessions, auth tokens, orders).
    # gunicorn and the migrations run as the owner, so owner-only is enough.
    if [ -f "$OPENALGO_PATH/.env" ]; then
        sudo chmod 600 "$OPENALGO_PATH/.env"
    fi
    sudo find "$OPENALGO_PATH/db" -type f -exec chmod 600 {} +

    log_message "Permissions set successfully" "$GREEN"

    # Run migrations as the web user (database files are owned by web user)
    if [ -f "$OPENALGO_PATH/upgrade/migrate_all.py" ]; then
        log_message "Running database migrations..." "$BLUE"
        sudo -u "$WEB_USER" bash -c "source $VENV_PATH/bin/activate && cd $OPENALGO_PATH && python upgrade/migrate_all.py" 2>&1 | tee -a "$LOG_FILE"
        migration_status=${PIPESTATUS[0]}
        if [ "$migration_status" -ne 0 ]; then
            log_message "Retrying migrations with elevated permissions..." "$YELLOW"
            sudo bash -c "source $VENV_PATH/bin/activate && cd $OPENALGO_PATH && python upgrade/migrate_all.py" 2>&1 | tee -a "$LOG_FILE"
            migration_status=${PIPESTATUS[0]}
            if [ "$migration_status" -ne 0 ]; then
                log_message "Database migrations failed after retry; update aborted." "$RED"
                exit 1
            fi
        fi
        # The migrations create a database that is missing (sandbox.db,
        # historify.duckdb) with the default umask, readable by every local
        # account, and the retry above creates it as root.
        sudo chown -R "$WEB_USER:$WEB_GROUP" "$OPENALGO_PATH/db"
        sudo find "$OPENALGO_PATH/db" -type f -exec chmod 600 {} +
        log_message "Database migrations completed" "$GREEN"
    else
        log_message "No migration script found (upgrade/migrate_all.py)" "$YELLOW"
    fi
else
    log_message "\n[Step 6/7] Running database migrations..." "$BLUE"
    if [ -f "$OPENALGO_PATH/upgrade/migrate_all.py" ]; then
        cd "$OPENALGO_PATH"
        $UV_CMD run upgrade/migrate_all.py 2>&1 | tee -a "$LOG_FILE"
        migration_status=${PIPESTATUS[0]}
        if [ "$migration_status" -ne 0 ]; then
            log_message "Database migrations failed; update aborted." "$RED"
            exit 1
        fi
        log_message "Database migrations completed" "$GREEN"
    else
        log_message "No migration script found (upgrade/migrate_all.py)" "$YELLOW"
    fi
fi

# ============================================
# Telegram /chart browser
# ============================================
# Installs made before this check could hold only Ubuntu's chromium snap, which the
# service account cannot start, so /chart never drew. A server gets a working browser
# here; a local install, running as its own user, is told what to install.
if [ "$SERVER_MODE" = true ]; then
    ensure_chart_browser
elif ! chart_browser_path >/dev/null; then
    log_message "Telegram /chart needs Google Chrome or a Chromium that is not a snap, and none was found" "$YELLOW"
fi

# ============================================
# Step 7: Restart services (server mode) or finish (local mode)
# ============================================
if [ "$SERVER_MODE" = true ]; then
    log_message "\n[Step 7/7] Restarting services..." "$BLUE"

    # Reload systemd in case service file changed
    sudo systemctl daemon-reload

    # Retrofit deployments created by older installers. The guard is written
    # into each OpenAlgo server block, so inherited/default nginx access logs
    # are replaced by a conditional log that excludes replayable URL secrets.
    # Every edit is backed up and nginx -t must pass before the backup is
    # discarded; otherwise all touched files are restored.
    harden_nginx_webhook_logs() {
        local backup_dir manifest conf temp_file backup_file changed=0 index=0 guarded=0
        backup_dir=$(mktemp -d /tmp/openalgo-nginx-log-guard-XXXXXX) || return 1
        manifest="$backup_dir/manifest"
        : > "$manifest"

        cleanup_nginx_log_guard_temp() {
            sudo find "$backup_dir" -type f -delete 2>/dev/null || true
            sudo rmdir "$backup_dir" 2>/dev/null || true
        }

        restore_nginx_log_guard_backups() {
            while IFS="$(printf '\t')" read -r conf backup_file; do
                [ -n "$conf" ] || continue
                sudo cp "$backup_file" "$conf"
            done < "$manifest"
        }

        for conf in /etc/nginx/sites-available/* /etc/nginx/conf.d/*.conf; do
            [ -f "$conf" ] || continue
            grep -q 'unix:.*\.sock\|openalgo\|gunicorn' "$conf" 2>/dev/null || continue
            guarded=0
            if grep -q 'OPENALGO_WEBHOOK_LOG_GUARD' "$conf" 2>/dev/null; then
                # A guard without /agent/webhook/ is widened in place.
                grep -qF '^/(strategy|flow|chartink)/webhook/' "$conf" 2>/dev/null || continue
                guarded=1
            fi

            index=$((index + 1))
            backup_file="$backup_dir/config-$index"
            temp_file="$backup_dir/rendered-$index"
            sudo cp "$conf" "$backup_file" || {
                restore_nginx_log_guard_backups
                cleanup_nginx_log_guard_temp
                return 1
            }
            printf '%s\t%s\n' "$conf" "$backup_file" >> "$manifest"

            if [ "$guarded" -eq 1 ]; then
                sed 's#\^/(strategy|flow|chartink)/webhook/#^/(strategy|flow|chartink|agent)/webhook/#g' "$conf" > "$temp_file" || {
                    restore_nginx_log_guard_backups
                    cleanup_nginx_log_guard_temp
                    return 1
                }
            elif ! awk '
                function emit_guard(indent) {
                    print indent "# OPENALGO_WEBHOOK_LOG_GUARD: URL credentials never enter nginx access logs."
                    print indent "set $openalgo_loggable 1;"
                    print indent "if ($uri ~ ^/(strategy|flow|chartink|agent)/webhook/) {"
                    print indent "    set $openalgo_loggable 0;"
                    print indent "}"
                    print indent "access_log /var/log/nginx/openalgo_access.log combined if=$openalgo_loggable;"
                }
                {
                    line = $0
                    trimmed = line
                    sub(/^[[:space:]]+/, "", trimmed)
                    if (trimmed ~ /^access_log[[:space:]]+/ &&
                        trimmed !~ /^access_log[[:space:]]+off[[:space:]]*;/ &&
                        trimmed !~ /if=\$openalgo_loggable/) {
                        if (trimmed ~ /^access_log[[:space:]]+[^[:space:];]+[[:space:]]*;/) {
                            sub(/;[[:space:]]*$/, " combined if=$openalgo_loggable;", line)
                        } else {
                            sub(/;[[:space:]]*$/, " if=$openalgo_loggable;", line)
                        }
                    }
                    print line
                    if (trimmed ~ /^server_name[[:space:]]+/) {
                        match(line, /^[[:space:]]*/)
                        emit_guard(substr(line, 1, RLENGTH))
                    }
                }
            ' "$conf" > "$temp_file"; then
                restore_nginx_log_guard_backups
                cleanup_nginx_log_guard_temp
                return 1
            fi
            sudo cp "$temp_file" "$conf" || {
                restore_nginx_log_guard_backups
                cleanup_nginx_log_guard_temp
                return 1
            }
            changed=1
        done

        if [ "$changed" -eq 1 ] && ! sudo nginx -t; then
            restore_nginx_log_guard_backups
            sudo nginx -t >/dev/null 2>&1 || true
            log_message "Restored nginx configs after webhook log guard validation failed" "$RED"
            cleanup_nginx_log_guard_temp
            return 1
        fi

        if [ "$changed" -eq 1 ]; then
            log_message "Installed OPENALGO_WEBHOOK_LOG_GUARD in existing nginx config(s)" "$GREEN"
        fi
        cleanup_nginx_log_guard_temp
        return 0
    }

    harden_nginx_webhook_logs
    check_status "Failed to harden nginx webhook access logs"

    # Start the OpenAlgo service
    sudo systemctl start "$SERVICE_NAME"
    check_status "Failed to start $SERVICE_NAME"

    # --------------------------------------------------------------
    # Warn about the forced WebSocket upgrade header on the main proxy
    # block. Configs written by earlier installers set
    #     proxy_set_header Upgrade $http_upgrade;
    #     proxy_set_header Connection "upgrade";
    # inside `location / {`, which carries ordinary HTTP, not WebSockets
    # (/ws, /ws/ and /socket.io/ have their own blocks). Every normal
    # request then reaches gunicorn claiming an upgrade with an empty
    # Upgrade:, which breaks HTTP/1.1 keep-alive and shows up as
    # intermittent truncated asset responses and 5xx (issue #1807).
    #
    # This only reports; it does not edit nginx configs. A wrong automated
    # rewrite of a live reverse proxy takes the whole instance offline, and
    # admins routinely hand-customise these files, so the edit is left to a
    # human who can run `nginx -t` and watch the reload.
    # --------------------------------------------------------------
    check_nginx_upgrade_header() {
        local conf found=""
        for conf in /etc/nginx/sites-available/* /etc/nginx/conf.d/*.conf; do
            [ -f "$conf" ] || continue
            grep -q 'unix:.*\.sock\|openalgo\|gunicorn' "$conf" 2>/dev/null || continue
            # Report only when `location / {` still forces the header.
            if awk '
                /location \/ \{/           { inroot = 1 }
                inroot && /^[[:space:]]*\}/ { inroot = 0 }
                inroot && /proxy_set_header[[:space:]]+Connection[[:space:]]+"upgrade";/ { hit = 1 }
                END { exit !hit }
            ' "$conf" 2>/dev/null; then
                found="$found $conf"
            fi
        done

        [ -n "$found" ] || return 0

        log_message "
Nginx: the main proxy block forces a WebSocket upgrade header" "$YELLOW"
        log_message "Affected config(s):$found" "$YELLOW"
        log_message "Inside the 'location / {' block only, replace these two lines:" "$YELLOW"
        log_message "    proxy_set_header Upgrade \$http_upgrade;" "$YELLOW"
        log_message "    proxy_set_header Connection \"upgrade\";" "$YELLOW"
        log_message "with this single line:" "$YELLOW"
        log_message "    proxy_set_header Connection \"\";" "$YELLOW"
        log_message "Leave the /ws, /ws/ and /socket.io/ blocks unchanged, then run:" "$YELLOW"
        log_message "    sudo nginx -t && sudo systemctl reload nginx" "$YELLOW"
        log_message "Background: https://github.com/marketcalls/openalgo/issues/1807
" "$YELLOW"
    }

    check_nginx_upgrade_header

    # Reload Nginx
    sudo systemctl reload nginx
    check_status "Failed to reload Nginx"

    log_message "Services restarted successfully" "$GREEN"

    # Verify service is running
    sleep 3
    if sudo systemctl is-active --quiet "$SERVICE_NAME"; then
        log_message "Service $SERVICE_NAME is running" "$GREEN"
    else
        log_message "Warning: Service $SERVICE_NAME may not have started correctly" "$RED"
        log_message "Check logs with: sudo journalctl -u $SERVICE_NAME -n 50" "$YELLOW"
    fi
else
    log_message "\n[Step 7/7] Finalizing update..." "$BLUE"

    # Build frontend if dist/ directory is missing and npm is available
    if [ ! -d "$OPENALGO_PATH/frontend/dist" ]; then
        if command -v npm >/dev/null 2>&1; then
            log_message "Building React frontend (dist/ not found)..." "$BLUE"
            cd "$OPENALGO_PATH/frontend"
            # @openuidev/lang-core sends install telemetry unless this is set.
            OPENUI_TELEMETRY_DISABLED=1 npm ci && npm run build
            if [ $? -eq 0 ]; then
                log_message "Frontend built successfully" "$GREEN"
            else
                log_message "Frontend build failed. Run manually: cd frontend && npm ci && npm run build" "$YELLOW"
            fi
        else
            log_message "Warning: frontend/dist/ not found and Node.js is not installed." "$YELLOW"
            log_message "Install Node.js 20.20+, 22.22+, or 24.13+ and run: cd frontend && npm ci && npm run build" "$YELLOW"
        fi
    fi

    log_message "Update finalized" "$GREEN"
fi

# ============================================
# Summary
# ============================================
log_message "\n========================================" "$GREEN"
log_message "  OpenAlgo Update Summary" "$GREEN"
log_message "========================================" "$GREEN"
log_message "Version: $CURRENT_COMMIT -> $NEW_COMMIT" "$BLUE"
log_message "Branch: $CURRENT_BRANCH" "$BLUE"
log_message "Path: $OPENALGO_PATH" "$BLUE"
if [ -d "$BACKUP_DIR" ]; then
    log_message "Database Backup: $BACKUP_DIR" "$BLUE"
fi
if [ "$SERVER_MODE" = true ]; then
    log_message "Service: $SERVICE_NAME" "$BLUE"
    log_message "Mode: Server (Nginx + Gunicorn)" "$BLUE"
else
    log_message "Mode: Local Development" "$BLUE"
fi
log_message "Update Log: $LOG_FILE" "$BLUE"

if [ "$SERVER_MODE" = true ]; then
    log_message "\nUseful Commands:" "$YELLOW"
    log_message "  Check status:  sudo systemctl status $SERVICE_NAME" "$BLUE"
    log_message "  View logs:     sudo journalctl -u $SERVICE_NAME -n 50" "$BLUE"
    log_message "  Restart:       sudo systemctl restart $SERVICE_NAME" "$BLUE"
else
    log_message "\nNext Steps:" "$YELLOW"
    log_message "  Start application: uv run app.py" "$BLUE"
    log_message "  API documentation: https://docs.openalgo.in/api-documentation/v1" "$BLUE"
fi

if [ -n "$NEW_VARS" ]; then
    log_message "\nReminder: New environment variables were found. Please review .sample.env." "$YELLOW"
fi

if [ "$STASHED" = true ]; then
    log_message "\nReminder: Local changes were stashed. Run 'git stash pop' to restore." "$YELLOW"
fi

log_message "\nUpdate completed successfully!" "$GREEN"

# OPENALGO WEB SERVER SWITCH: begin
# Only for an install whose .env asks for the gthread web server
# (OPENALGO_WORKER_CLASS = 'gthread') and whose service does not use the
# launcher yet. Every other install skips this silently: nothing is printed
# and nothing changes. The switch script comes from the code just pulled and
# keeps its own backup, checks OpenAlgo after the restart and puts the
# previous service file back if anything fails. It refuses to restart
# OpenAlgo between 09:00 and 23:30 IST. Guide: docs/gthread/README.md
if [ "$SERVER_MODE" = true ] && [ -f "$OPENALGO_PATH/install/switch-worker.sh" ] \
    && sudo -n bash "$OPENALGO_PATH/install/switch-worker.sh" --check --service "$SERVICE_NAME" > /dev/null 2>&1; then
    log_message "\nYour .env asks for the gthread web server. Switching $SERVICE_NAME to it..." "$BLUE"
    sudo bash "$OPENALGO_PATH/install/switch-worker.sh" --service "$SERVICE_NAME" --yes 2>&1 | tee -a "$LOG_FILE"
    switch_status=${PIPESTATUS[0]}
    if [ "$switch_status" -eq 2 ]; then
        log_message "OpenAlgo is not running after the switch. See the messages above." "$RED"
        exit 1
    fi
fi
# OPENALGO WEB SERVER SWITCH: end
