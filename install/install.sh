#!/bin/bash

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# openalgo Installation Banner
echo -e "${BLUE}"
echo "  ██████╗ ██████╗ ███████╗███╗   ██╗ █████╗ ██╗      ██████╗  ██████╗ "
echo " ██╔═══██╗██╔══██╗██╔════╝████╗  ██║██╔══██╗██║     ██╔════╝ ██╔═══██╗"
echo " ██║   ██║██████╔╝███████╗██╔██╗ ██║███████║██║     ██║  ███╗██║   ██║"
echo " ██║   ██║██╔═══╝ ██╔══╝  ██║╚██╗██║██╔══██║██║     ██║   ██║██║   ██║"
echo " ╚██████╔╝██╗     ███████╗██║ ╚████║██║  ██║███████╗╚██████╔╝╚██████╔╝"
echo "  ╚═════╝ ╚═╝     ╚══════╝╚═╝  ╚═══╝╚═╝  ╚═╝╚══════╝ ╚═════╝  ╚═════╝ "      
echo "                                                                        "
echo -e "${NC}"

# OpenAlgo Installation and Configuration Script



# Create logs directory if it doesn't exist
SCRIPT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"
LOGS_DIR="$SCRIPT_DIR/logs"
mkdir -p "$LOGS_DIR"

# Generate unique log file name for this deployment
TIMESTAMP=$(date +%Y%m%d_%H%M%S)
LOG_FILE="$LOGS_DIR/install_${TIMESTAMP}.log"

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

# Function to check current timezone
check_timezone() {
    current_tz=$(timedatectl | grep "Time zone" | awk '{print $3}')
    log_message "Current timezone: $current_tz" "$BLUE"
    
    if [[ "$current_tz" == "Asia/Kolkata" ]]; then
        log_message "Server is already set to IST timezone." "$GREEN"
        return 0
    fi
    
    log_message "Server is not set to IST timezone." "$YELLOW"
    read -p "Would you like to change the timezone to IST? (y/n): " change_tz
    if [[ $change_tz =~ ^[Yy]$ ]]; then
        log_message "Changing timezone to IST..." "$BLUE"
        sudo timedatectl set-timezone Asia/Kolkata
        check_status "Failed to change timezone"
        log_message "Timezone successfully changed to IST" "$GREEN"
    else
        log_message "Keeping current timezone: $current_tz" "$YELLOW"
    fi
}

# Function to wait for dpkg lock to be released (Ubuntu/Debian)
wait_for_dpkg_lock() {
    local max_wait=300  # 5 minutes max wait
    local waited=0

    while sudo fuser /var/lib/dpkg/lock-frontend >/dev/null 2>&1 || \
          sudo fuser /var/lib/dpkg/lock >/dev/null 2>&1 || \
          sudo fuser /var/lib/apt/lists/lock >/dev/null 2>&1; do

        if [ $waited -eq 0 ]; then
            log_message "Package manager is locked (unattended-upgrades running)" "$YELLOW"
            log_message "Waiting for it to complete... (max 5 minutes)" "$YELLOW"
        fi

        if [ $waited -ge $max_wait ]; then
            log_message "Timeout waiting for package manager lock" "$RED"
            log_message "Please run: sudo killall unattended-upgr && sudo rm /var/lib/dpkg/lock*" "$YELLOW"
            exit 1
        fi

        printf "."
        sleep 5
        waited=$((waited + 5))
    done

    if [ $waited -gt 0 ]; then
        echo ""
        log_message "Package manager is now available" "$GREEN"
    fi
}

# Function to generate random hex string
generate_hex() {
    $PYTHON_CMD -c "import secrets; print(secrets.token_hex(32))"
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
        log_message "fail2ban: skipped, this server has no apt-get." "$YELLOW"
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

# Optional bubblewrap, default No. It lets an agent bot's commands run in a box
# that hides OpenAlgo's folder, .env and database; without it the bot's
# Commands page says a command can read them. Only an interactive run is asked.
BWRAP_WANTED="false"

ask_bubblewrap() {
    BWRAP_WANTED="false"
    command -v apt-get >/dev/null 2>&1 || return 0
    command -v bwrap >/dev/null 2>&1 && return 0
    [ -t 0 ] || return 0
    local answer=""
    read -r -p "Install bubblewrap so agent bot commands cannot read OpenAlgo's keys? [y/N]: " answer || answer=""
    case "$answer" in
        [Yy]|[Yy][Ee][Ss]) BWRAP_WANTED="true" ;;
    esac
    return 0
}

setup_bubblewrap() {
    [ "$BWRAP_WANTED" = "true" ] || return 0
    if ! sudo apt-get install -y bubblewrap; then
        log_message "Warning: bubblewrap could not be installed. Agent bot commands will not be boxed." "$YELLOW"
    fi
    return 0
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
    log_message "\n=== Setting up fail2ban ===" "$BLUE"
    if ! sudo apt-get install -y fail2ban; then
        log_message "Warning: fail2ban could not be installed. The installation continues without it." "$YELLOW"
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
        sudo apt-get install -y python3-systemd >/dev/null 2>&1 || true
        conf="$conf
backend = systemd"
    fi

    if ! printf '%s\n' "$conf" | sudo tee "$FAIL2BAN_JAIL_FILE" >/dev/null; then
        log_message "Warning: could not write $FAIL2BAN_JAIL_FILE. The installation continues without fail2ban." "$YELLOW"
        return 0
    fi
    if ! { sudo systemctl enable fail2ban >/dev/null 2>&1 && sudo systemctl restart fail2ban; }; then
        log_message "Warning: fail2ban did not start (see: sudo journalctl -u fail2ban). The installation continues." "$YELLOW"
        return 0
    fi
    # fail2ban needs a moment after a restart before it answers
    local tries=0
    until sudo fail2ban-client status >/dev/null 2>&1; do
        tries=$((tries + 1))
        if [ "$tries" -ge 10 ]; then
            log_message "Warning: fail2ban is installed but not answering (see: sudo fail2ban-client status). The installation continues." "$YELLOW"
            return 0
        fi
        sleep 1
    done

    log_message "fail2ban is on for SSH logins (jail: sshd)." "$GREEN"
    log_message "An address is banned for 1 hour after 5 failed SSH logins within 10 minutes." "$BLUE"
    if [ -n "$ssh_ip" ]; then
        log_message "The address you are installing from ($ssh_ip) and this server itself are never banned." "$BLUE"
    else
        log_message "Your SSH address could not be detected, so it is not exempt; only this server itself is." "$YELLOW"
        log_message "To exempt it, add it to the ignoreip line in $FAIL2BAN_JAIL_FILE and run: sudo systemctl restart fail2ban" "$YELLOW"
    fi
    log_message "To unban an address: sudo fail2ban-client set sshd unbanip <ip>" "$BLUE"
    return 0
}




# Function to check and handle existing files/directories
handle_existing() {
    local path=$1
    local type=$2
    local name=$3

    if [ -e "$path" ]; then
        log_message "Warning: $name already exists at $path" "$YELLOW"
        read -p "Would you like to backup the existing $type? (y/n): " backup_choice
        if [[ $backup_choice =~ ^[Yy]$ ]]; then
            backup_path="${path}_backup_$(date +%Y%m%d_%H%M%S)"
            log_message "Creating backup at $backup_path" "$BLUE"
            sudo mv "$path" "$backup_path"
            check_status "Failed to create backup of $name"
            return 0
        else
            read -p "Would you like to remove the existing $type? (y/n): " remove_choice
            if [[ $remove_choice =~ ^[Yy]$ ]]; then
                log_message "Removing existing $type..." "$BLUE"
                if [ -d "$path" ]; then
                    sudo rm -rf "$path"
                else
                    sudo rm -f "$path"
                fi
                check_status "Failed to remove existing $type"
                return 0
            else
                log_message "Installation cannot proceed without handling existing $type" "$RED"
                exit 1
            fi
        fi
    fi
    return 0
}

# Function to check and configure swap memory
check_and_configure_swap() {
    # Get total RAM in MB
    TOTAL_RAM_KB=$(grep MemTotal /proc/meminfo | awk '{print $2}')
    TOTAL_RAM_MB=$((TOTAL_RAM_KB / 1024))
    TOTAL_RAM_GB=$((TOTAL_RAM_MB / 1024))
    
    log_message "System RAM: ${TOTAL_RAM_MB}MB (${TOTAL_RAM_GB}GB)" "$BLUE"
    
    # Check if RAM is less than 2GB
    if [ $TOTAL_RAM_MB -lt 2048 ]; then
        log_message "System has less than 2GB RAM. Checking swap configuration..." "$YELLOW"
        
        # Check current swap
        SWAP_TOTAL=$(free -m | grep Swap | awk '{print $2}')
        log_message "Current swap: ${SWAP_TOTAL}MB" "$BLUE"
        
        if [ $SWAP_TOTAL -lt 3072 ]; then
            log_message "Insufficient swap memory. Creating 3GB swap file..." "$YELLOW"
            
            # Check available disk space
            AVAILABLE_SPACE=$(df / | tail -1 | awk '{print $4}')
            REQUIRED_SPACE=3145728  # 3GB in KB
            
            if [ $AVAILABLE_SPACE -lt $REQUIRED_SPACE ]; then
                log_message "Error: Not enough disk space for swap file" "$RED"
                log_message "Available: ${AVAILABLE_SPACE}KB, Required: ${REQUIRED_SPACE}KB" "$RED"
                exit 1
            fi
            
            # Create swap file
            log_message "Creating 3GB swap file at /swapfile..." "$BLUE"
            sudo fallocate -l 3G /swapfile
            if [ $? -ne 0 ]; then
                # Fallback to dd if fallocate fails
                log_message "fallocate failed, using dd instead..." "$YELLOW"
                sudo dd if=/dev/zero of=/swapfile bs=1M count=3072 status=progress
            fi
            check_status "Failed to create swap file"
            
            # Set permissions
            sudo chmod 600 /swapfile
            check_status "Failed to set swap file permissions"
            
            # Setup swap
            sudo mkswap /swapfile
            check_status "Failed to setup swap"
            
            # Enable swap
            sudo swapon /swapfile
            check_status "Failed to enable swap"
            
            # Make swap permanent
            if ! grep -q "/swapfile" /etc/fstab; then
                echo "/swapfile none swap sw 0 0" | sudo tee -a /etc/fstab
                log_message "Swap file added to /etc/fstab for persistence" "$GREEN"
            fi
            
            # Verify swap is active
            NEW_SWAP=$(free -m | grep Swap | awk '{print $2}')
            log_message "Swap configured successfully. Total swap: ${NEW_SWAP}MB" "$GREEN"
            
            # Configure swappiness for better performance
            sudo sysctl vm.swappiness=10
            echo "vm.swappiness=10" | sudo tee -a /etc/sysctl.conf
            log_message "Swappiness set to 10 for better performance" "$GREEN"
        else
            log_message "Sufficient swap already exists: ${SWAP_TOTAL}MB" "$GREEN"
        fi
    else
        log_message "System has sufficient RAM (${TOTAL_RAM_GB}GB)" "$GREEN"
        
        # Still check swap for optimal performance
        SWAP_TOTAL=$(free -m | grep Swap | awk '{print $2}')
        if [ $SWAP_TOTAL -eq 0 ]; then
            log_message "No swap configured. Consider adding swap for optimal performance." "$YELLOW"
        else
            log_message "Swap configured: ${SWAP_TOTAL}MB" "$GREEN"
        fi
    fi
}

# Start logging
log_message "Starting OpenAlgo installation log at: $LOG_FILE" "$BLUE"
log_message "----------------------------------------" "$BLUE"

# Detect OS type and version
OS_TYPE=$(grep -w "ID" /etc/os-release | cut -d "=" -f 2 | tr -d '"')

# Handle OS variants - map to base distributions
case "$OS_TYPE" in
    "pop")
        OS_TYPE="ubuntu"
        log_message "Detected Pop!_OS, using Ubuntu packages" "$BLUE"
        ;;
    "linuxmint")
        OS_TYPE="ubuntu"
        log_message "Detected Linux Mint, using Ubuntu packages" "$BLUE"
        ;;
    "zorin")
        OS_TYPE="ubuntu"
        log_message "Detected Zorin OS, using Ubuntu packages" "$BLUE"
        ;;
    "manjaro" | "manjaro-arm" | "endeavouros" | "cachyos")
        OS_TYPE="arch"
        log_message "Detected $OS_TYPE, using Arch Linux packages" "$BLUE"
        ;;
    "rocky" | "almalinux" | "ol")
        OS_TYPE="rhel"
        log_message "Detected $OS_TYPE, using RHEL-compatible packages" "$BLUE"
        ;;
esac

# Get OS version
if [ "$OS_TYPE" = "arch" ]; then
    OS_VERSION="rolling"
else
    OS_VERSION=$(grep -w "VERSION_ID" /etc/os-release | cut -d "=" -f 2 | tr -d '"')
fi

# Validate supported OS
case "$OS_TYPE" in
    arch | ubuntu | debian | raspbian | centos | fedora | rhel | rocky | almalinux | amzn)
        log_message "Detected OS: $OS_TYPE $OS_VERSION" "$GREEN"
        ;;
    *)
        log_message "Error: Unsupported operating system: $OS_TYPE" "$RED"
        log_message "Supported: Ubuntu, Debian, Raspbian, CentOS, Fedora, RHEL, Rocky, AlmaLinux, Amazon Linux, Arch Linux" "$YELLOW"
        exit 1
        ;;
esac

# Detect web server user and Python command based on OS
case "$OS_TYPE" in
    ubuntu | debian | raspbian)
        WEB_USER="www-data"
        WEB_GROUP="www-data"
        PYTHON_CMD="python3"
        ;;
    centos | fedora | rhel | amzn)
        WEB_USER="nginx"
        WEB_GROUP="nginx"
        PYTHON_CMD="python3"
        ;;
    arch)
        WEB_USER="http"
        WEB_GROUP="http"
        PYTHON_CMD="python"
        ;;
esac

log_message "Web server user: $WEB_USER:$WEB_GROUP" "$BLUE"
log_message "Python command: $PYTHON_CMD" "$BLUE"

# Check system requirements (RAM and swap)
log_message "Checking system requirements..." "$BLUE"
check_and_configure_swap

# Check timezone before proceeding with installation
check_timezone

# Collect installation parameters
log_message "OpenAlgo Installation Configuration" "$BLUE"
log_message "----------------------------------------" "$BLUE"

# Get domain name
while true; do
    read -p "Enter your domain name (e.g., yourdomain.com or sub.yourdomain.com): " DOMAIN
    if [ -z "$DOMAIN" ]; then
        log_message "Error: Domain name is required" "$RED"
        continue
    fi
    # Domain validation that accepts subdomains
    if [[ ! $DOMAIN =~ ^[a-zA-Z0-9]([a-zA-Z0-9-]*[a-zA-Z0-9])?(\.[a-zA-Z0-9]([a-zA-Z0-9-]*[a-zA-Z0-9])?)*\.[a-zA-Z]{2,}$ ]]; then
        log_message "Error: Invalid domain format. Please enter a valid domain name" "$RED"
        continue
    fi

    # Check if it's a subdomain
    if [[ $DOMAIN =~ ^[^.]+\.[^.]+\.[^.]+$ ]]; then
        IS_SUBDOMAIN=true
    else
        IS_SUBDOMAIN=false
    fi
    break
done

# Optional: Remote MCP for hosted AI clients (Claude.ai, ChatGPT).
# Same-domain mode — /mcp and /oauth/* are served from the same nginx
# vhost as the dashboard, so the existing reverse-proxy config covers it.
# Local stdio MCP (Claude Desktop / Cursor / Windsurf) works regardless.
log_message "\nRemote MCP lets hosted AI clients (Claude.ai, ChatGPT) connect to OpenAlgo over HTTPS." "$BLUE"
log_message "Skip this if you only use the local MCP server with Claude Desktop / Cursor." "$YELLOW"
read -p "Enable Remote MCP? (y/N): " enable_mcp_input
ENABLE_REMOTE_MCP="false"
MCP_ALLOW_ORDERS="false"
if [[ $enable_mcp_input =~ ^[Yy]$ ]]; then
    ENABLE_REMOTE_MCP="true"
    log_message "Remote MCP will be enabled at https://$DOMAIN/mcp" "$GREEN"
    log_message "Each new AI connector waits for your approval under Admin > Remote MCP." "$YELLOW"
    ask_remote_mcp_orders
fi

# Optional fail2ban for this server (default No)
ask_fail2ban

# Optional bubblewrap for agent bot commands (default No)
ask_bubblewrap

# Generate random keys
APP_KEY=$(generate_hex)
API_KEY_PEPPER=$(generate_hex)

# Installation paths — single deployment per server. For 2+ deployments
# side-by-side use install/install-multi.sh (different scheme).
#
#   App, venv, socket, .env all live under /var/python/openalgo
#   systemd unit:  openalgo.service
#   nginx vhost:   openalgo.conf
DEPLOY_NAME="openalgo"
OPENALGO_PATH="/var/python/openalgo"
BASE_PATH="$OPENALGO_PATH"
VENV_PATH="$OPENALGO_PATH/.venv"
SOCKET_PATH="$OPENALGO_PATH"
SOCKET_FILE="$SOCKET_PATH/openalgo.sock"
SERVICE_NAME="openalgo"

# Set Nginx configuration paths based on OS
case "$OS_TYPE" in
    ubuntu | debian | raspbian)
        NGINX_AVAILABLE="/etc/nginx/sites-available"
        NGINX_ENABLED="/etc/nginx/sites-enabled"
        NGINX_CONFIG_MODE="sites"
        ;;
    centos | fedora | rhel | amzn | arch)
        NGINX_AVAILABLE="/etc/nginx/conf.d"
        NGINX_ENABLED="/etc/nginx/conf.d"
        NGINX_CONFIG_MODE="confd"
        # Create conf.d directory if it doesn't exist (Arch Linux)
        sudo mkdir -p "$NGINX_AVAILABLE"
        ;;
esac
NGINX_CONFIG_FILE="$NGINX_AVAILABLE/openalgo.conf"

log_message "\nStarting OpenAlgo installation for $DEPLOY_NAME..." "$YELLOW"

# Update system packages
log_message "\nUpdating system packages..." "$BLUE"
case "$OS_TYPE" in
    ubuntu | debian | raspbian)
        # Wait for any running package manager operations to complete
        wait_for_dpkg_lock
        sudo apt-get update && sudo apt-get upgrade -y
        check_status "Failed to update system packages"
        ;;
    centos | fedora | rhel | amzn)
        if ! command -v dnf >/dev/null 2>&1; then
            sudo yum update -y
        else
            sudo dnf update -y
        fi
        check_status "Failed to update system packages"
        ;;
    arch)
        sudo pacman -Syu --noconfirm
        check_status "Failed to update system packages"
        ;;
esac

# Install required packages including Certbot
log_message "\nInstalling required packages..." "$BLUE"
case "$OS_TYPE" in
    ubuntu | debian | raspbian)
        # Wait for any running package manager operations to complete
        wait_for_dpkg_lock
        sudo apt-get install -y python3 python3-venv python3-pip nginx git software-properties-common \
            libopenblas0 libgomp1 libgfortran5
        # Try to install python3-full if available (Ubuntu 23.04+)
        sudo apt-get install -y python3-full 2>/dev/null || log_message "python3-full not available, skipping" "$YELLOW"
        # Try to install snapd, but don't fail if unavailable
        sudo apt-get install -y snapd 2>/dev/null || log_message "snapd not available, will use pip for uv installation" "$YELLOW"
        check_status "Failed to install required packages"
        ;;
    centos | fedora | rhel | amzn)
        if ! command -v dnf >/dev/null 2>&1; then
            sudo yum install -y python3 python3-pip nginx git epel-release \
                openblas-devel gcc-gfortran libgomp
            # Install SELinux management tools for RHEL-based systems
            sudo yum install -y policycoreutils-python-utils 2>/dev/null || log_message "SELinux tools already installed" "$YELLOW"
            # Try to install snapd, but don't fail if unavailable (we use pip for uv anyway)
            sudo yum install -y snapd 2>/dev/null || log_message "snapd not available, will use pip for uv installation" "$YELLOW"
        else
            # Install EPEL repository first for access to additional packages
            sudo dnf install -y epel-release 2>/dev/null || log_message "EPEL repository already installed or not available" "$YELLOW"
            sudo dnf install -y python3 python3-pip nginx git \
                openblas-devel gcc-gfortran libgomp
            # Install SELinux management tools for RHEL-based systems
            sudo dnf install -y policycoreutils-python-utils 2>/dev/null || log_message "SELinux tools already installed" "$YELLOW"
            # Try to install snapd, but don't fail if unavailable (we use pip for uv anyway)
            sudo dnf install -y snapd 2>/dev/null || log_message "snapd not available, will use pip for uv installation" "$YELLOW"
        fi
        check_status "Failed to install required packages"
        # Enable and start snapd if it was successfully installed
        if command -v snap >/dev/null 2>&1; then
            sudo systemctl enable --now snapd.socket
        fi
        ;;
    arch)
        sudo pacman -Sy --noconfirm --needed python python-pip nginx git \
            openblas gcc-fortran
        # Try to install snapd, but don't fail if unavailable (we use pip for uv anyway)
        sudo pacman -Sy --noconfirm --needed snapd 2>/dev/null || log_message "snapd not available, will use pip for uv installation" "$YELLOW"
        check_status "Failed to install required packages"
        # Enable and start snapd if it was successfully installed
        if command -v snap >/dev/null 2>&1; then
            sudo systemctl enable --now snapd.socket
        fi
        ;;
esac

ensure_chart_browser

# Install uv package installer
log_message "\nInstalling uv package installer..." "$BLUE"
case "$OS_TYPE" in
    ubuntu | debian | raspbian)
        UV_INSTALLED=false
        # 1) Try snap first (native on Ubuntu/Debian)
        if command -v snap >/dev/null 2>&1; then
            if [ ! -e /snap ] && [ -d /var/lib/snapd/snap ]; then
                sudo ln -s /var/lib/snapd/snap /snap
            fi
            sleep 2
            if sudo snap install astral-uv --classic 2>/dev/null; then
                log_message "uv installed via snap" "$GREEN"
                UV_INSTALLED=true
            else
                log_message "Snap installation failed (snap store unreachable or astral-uv unavailable)" "$YELLOW"
            fi
        fi
        # 2) Astral standalone installer — required on PEP 668 systems
        #    (Ubuntu 24.04+, Debian 12+, Python 3.12+) where 'pip install'
        #    refuses with externally-managed-environment. Installs a single
        #    static binary to /usr/local/bin so it is on root's PATH for the
        #    rest of this script and on every user's PATH for later use.
        if [ "$UV_INSTALLED" = false ]; then
            log_message "Installing uv via astral standalone installer..." "$BLUE"
            if curl -LsSf https://astral.sh/uv/install.sh | sudo env UV_INSTALL_DIR=/usr/local/bin INSTALLER_NO_MODIFY_PATH=1 sh; then
                log_message "uv installed to /usr/local/bin" "$GREEN"
                UV_INSTALLED=true
            fi
        fi
        # 3) Last resort: pip with --break-system-packages (PEP 668 override).
        if [ "$UV_INSTALLED" = false ]; then
            log_message "Astral installer failed, using pip with --break-system-packages..." "$YELLOW"
            sudo $PYTHON_CMD -m pip install --break-system-packages uv
            UV_INSTALLED=true
        fi
        check_status "Failed to install uv"
        ;;
    centos | fedora | rhel | amzn)
        UV_INSTALLED=false
        # Prefer astral standalone installer — works on PEP 668 systems
        # (Fedora 38+, RHEL/Rocky/Alma 9+ with newer Python) and avoids the
        # 'externally-managed-environment' error from system pip.
        log_message "Installing uv via astral standalone installer..." "$BLUE"
        if curl -LsSf https://astral.sh/uv/install.sh | sudo env UV_INSTALL_DIR=/usr/local/bin INSTALLER_NO_MODIFY_PATH=1 sh; then
            log_message "uv installed to /usr/local/bin" "$GREEN"
            UV_INSTALLED=true
        fi
        # Fallback to pip with --break-system-packages.
        if [ "$UV_INSTALLED" = false ]; then
            log_message "Astral installer failed, using pip fallback..." "$YELLOW"
            sudo $PYTHON_CMD -m pip install --break-system-packages uv
            UV_INSTALLED=true
        fi
        check_status "Failed to install uv"
        ;;
    arch)
        # Try pacman first, then pip with --break-system-packages for Arch
        log_message "Installing uv for Arch Linux..." "$BLUE"
        if sudo pacman -Sy --noconfirm --needed python-uv 2>/dev/null; then
            log_message "uv installed via pacman" "$GREEN"
        else
            log_message "uv not available in pacman, using pip..." "$YELLOW"
            sudo $PYTHON_CMD -m pip install --break-system-packages uv
            check_status "Failed to install uv"
        fi
        ;;
esac

# Install Certbot
log_message "\nInstalling Certbot..." "$BLUE"
case "$OS_TYPE" in
    ubuntu | debian | raspbian)
        # Wait for any running package manager operations to complete
        wait_for_dpkg_lock
        sudo apt-get install -y certbot python3-certbot-nginx
        check_status "Failed to install Certbot"
        ;;
    centos | fedora | rhel | amzn)
        # Try to install from package manager first
        CERTBOT_INSTALLED=false
        if ! command -v dnf >/dev/null 2>&1; then
            if sudo yum install -y certbot python3-certbot-nginx >/dev/null 2>&1; then
                CERTBOT_INSTALLED=true
                log_message "Certbot installed via yum" "$GREEN"
            fi
        else
            if sudo dnf install -y certbot python3-certbot-nginx >/dev/null 2>&1; then
                CERTBOT_INSTALLED=true
                log_message "Certbot installed via dnf" "$GREEN"
            fi
        fi

        # If package manager installation failed, try snap
        if [ "$CERTBOT_INSTALLED" = false ]; then
            log_message "Certbot not available in repositories, trying snap installation..." "$YELLOW"
            if command -v snap >/dev/null 2>&1; then
                if sudo snap install --classic certbot >/dev/null 2>&1; then
                    CERTBOT_INSTALLED=true
                    # Create symlink if installed via snap
                    sudo ln -sf /snap/bin/certbot /usr/bin/certbot 2>/dev/null || true
                    log_message "Certbot installed via snap" "$GREEN"
                fi
            fi
        fi

        # If still not installed, use pip as last resort
        if [ "$CERTBOT_INSTALLED" = false ]; then
            log_message "Installing Certbot via pip..." "$YELLOW"
            sudo $PYTHON_CMD -m pip install certbot certbot-nginx >/dev/null 2>&1
            if [ $? -eq 0 ]; then
                CERTBOT_INSTALLED=true
                log_message "Certbot installed via pip" "$GREEN"
            fi
        fi

        if [ "$CERTBOT_INSTALLED" = false ]; then
            log_message "Failed to install Certbot via all methods" "$RED"
            exit 1
        fi
        ;;
    arch)
        sudo pacman -Sy --noconfirm --needed certbot certbot-nginx
        check_status "Failed to install Certbot"
        ;;
esac

# Verify certbot is accessible
if ! command -v certbot >/dev/null 2>&1; then
    log_message "Error: Certbot installation failed - command not found" "$RED"
    exit 1
fi
log_message "Certbot installed successfully" "$GREEN"

# Check and handle existing OpenAlgo installation. A backup carries its .env
# (security keys) and db/ (your data) into the fresh copy below; deleting it
# asks first, because the keys and the database go with it.
CARRY_FROM=""

# Stop the running service before its folder is moved or deleted: the database
# is then complete (SQLite folds its write-ahead log in when it closes), and no
# old process keeps serving from the moved folder.
stop_running_service() {
    if command -v systemctl >/dev/null 2>&1 && sudo systemctl is-active --quiet "$SERVICE_NAME" 2>/dev/null; then
        log_message "Stopping the running $SERVICE_NAME service first..." "$BLUE"
        sudo systemctl stop "$SERVICE_NAME"
        check_status "Failed to stop the $SERVICE_NAME service"
    fi
}

if [ -e "$BASE_PATH" ]; then
    log_message "Warning: OpenAlgo directory for $DEPLOY_NAME already exists at $BASE_PATH" "$YELLOW"
    read -p "Would you like to backup the existing installation directory? (y/n): " backup_choice
    if [[ $backup_choice =~ ^[Yy]$ ]]; then
        CARRY_FROM="${BASE_PATH}_backup_$(date +%Y%m%d_%H%M%S)"
        stop_running_service
        log_message "Creating backup at $CARRY_FROM" "$BLUE"
        sudo mv "$BASE_PATH" "$CARRY_FROM"
        check_status "Failed to create backup of the OpenAlgo directory"
        log_message "Its .env (security keys), db/ (your data), strategies/ and keys/ will be copied into the new installation." "$GREEN"
    else
        log_message "Deleting it also deletes its .env (security keys) and db/ (users, saved broker keys, history)." "$RED"
        log_message "They cannot be recovered afterwards." "$RED"
        read -p "Type DELETE to remove the existing installation, or press Enter to stop: " remove_choice
        if [ "$remove_choice" = "DELETE" ]; then
            stop_running_service
            log_message "Removing existing installation directory..." "$BLUE"
            sudo rm -rf "$BASE_PATH"
            check_status "Failed to remove existing installation directory"
        else
            log_message "Installation stopped. Nothing was changed." "$YELLOW"
            exit 1
        fi
    fi
fi

# Create base directory
log_message "\nCreating base directory..." "$BLUE"
sudo mkdir -p $BASE_PATH
check_status "Failed to create base directory"

# Clone repository
log_message "\nCloning OpenAlgo repository..." "$BLUE"
# --filter=blob:none makes this a partial clone: the server sends every
# commit and tree but no file contents, so it pulls ~20 MB instead of
# ~280 MB. Blobs outside the current checkout are fetched on demand, so
# the full history stays usable -- all 4,824 commits, 62 tags, every
# branch -- which keeps `git reset --hard HEAD~n`, tag checkouts and
# branch switching working. Nearly all of that 280 MB is superseded
# frontend/dist bundles that a server never reads. A host without filter
# support just full-clones, so this is never worse than no flag at all.
sudo git clone --filter=blob:none https://github.com/marketcalls/openalgo.git $OPENALGO_PATH
check_status "Failed to clone OpenAlgo repository"

# Bring the backed-up .env and the trader's own files into the fresh copy,
# unchanged. From db/ (databases, their -wal/-shm files, the strategy key,
# backups), strategies/ (scripts, configs, indicators, OpenScript) and keys/,
# every file the new checkout does not already have is copied; files that ship
# with OpenAlgo come from the new checkout. The backup folder is left as it was.
carry_user_files() {
    local dir rel failed=0
    for dir in db strategies keys; do
        [ -d "$CARRY_FROM/$dir" ] || continue
        while IFS= read -r rel; do
            [ -e "$OPENALGO_PATH/$rel" ] && continue
            sudo mkdir -p "$OPENALGO_PATH/$(dirname "$rel")" && sudo cp -a "$CARRY_FROM/$rel" "$OPENALGO_PATH/$rel" || failed=1
        done < <(cd "$CARRY_FROM" && sudo find "$dir" ! -type d)
    done
    return $failed
}
if [ -n "$CARRY_FROM" ]; then
    if [ -f "$CARRY_FROM/.env" ]; then
        sudo cp -p "$CARRY_FROM/.env" "$OPENALGO_PATH/.env"
        check_status "Failed to copy .env from $CARRY_FROM"
    fi
    carry_user_files
    check_status "Failed to copy your files from $CARRY_FROM"
    log_message "Copied .env, db/, strategies/ and keys/ from $CARRY_FROM into the new installation." "$GREEN"
    log_message "Logs and anything else stay in $CARRY_FROM." "$BLUE"
fi

# Create virtual environment using uv
log_message "\nSetting up Python virtual environment with uv..." "$BLUE"
if [ -d "$VENV_PATH" ]; then
    log_message "Warning: Virtual environment already exists, removing..." "$YELLOW"
    sudo rm -rf "$VENV_PATH"
fi
# Create directory if it doesn't exist
sudo mkdir -p $(dirname $VENV_PATH)

# Detect how uv is installed and set the appropriate command
if command -v uv >/dev/null 2>&1; then
    # uv is available as a standalone command (snap or astral installer)
    UV_CMD="uv"
    log_message "Using standalone uv command" "$GREEN"
elif $PYTHON_CMD -m uv --version >/dev/null 2>&1; then
    # uv is available as a Python module
    UV_CMD="$PYTHON_CMD -m uv"
    log_message "Using uv as Python module" "$GREEN"
else
    log_message "Error: uv is not available" "$RED"
    exit 1
fi

# Create virtual environment using uv
sudo $UV_CMD venv $VENV_PATH
check_status "Failed to create virtual environment with uv"

# Install Python dependencies using uv (faster installation)
log_message "\nInstalling Python dependencies with uv..." "$BLUE"
# First activate the virtual environment path for uv
ACTIVATE_CMD="source $VENV_PATH/bin/activate"
# Install dependencies using uv
sudo $UV_CMD pip install --python $VENV_PATH/bin/python -r $OPENALGO_PATH/requirements-nginx.txt
check_status "Failed to install Python dependencies"

# Verify gunicorn and eventlet installation
log_message "\nVerifying gunicorn and eventlet installation..." "$BLUE"
if ! sudo bash -c "$ACTIVATE_CMD && pip freeze | grep -q 'gunicorn=='"; then
    log_message "Installing gunicorn..." "$YELLOW"
    sudo $UV_CMD pip install --python $VENV_PATH/bin/python "gunicorn>=25.0,<26"
    check_status "Failed to install gunicorn"
fi
if ! sudo bash -c "$ACTIVATE_CMD && pip freeze | grep -q 'eventlet=='"; then
    log_message "Installing eventlet..." "$YELLOW"
    sudo $UV_CMD pip install --python $VENV_PATH/bin/python eventlet
    check_status "Failed to install eventlet"
fi

# Configure .env file
log_message "\nConfiguring environment file..." "$BLUE"

# A .env is written only for a new install. An existing one keeps its keys
# and broker settings untouched.
ENV_KEPT="false"
if [ -e "$OPENALGO_PATH/.env" ]; then
    log_message "Kept the existing .env and its keys. It was not changed." "$GREEN"
    if ! sudo grep -qE "^HOST_SERVER *= *'https://$DOMAIN'" "$OPENALGO_PATH/.env"; then
        log_message "Note: that .env is set for a different domain than $DOMAIN; its HOST_SERVER and CORS were left as they are." "$YELLOW"
    fi
    # Report Remote MCP as the kept .env has it, not as answered above
    ENV_KEPT="true"
    if sudo grep -qiE "^[[:space:]]*MCP_HTTP_ENABLED[[:space:]]*=[[:space:]]*['\"]?true" "$OPENALGO_PATH/.env"; then
        ENABLE_REMOTE_MCP="true"
    else
        ENABLE_REMOTE_MCP="false"
    fi
else
    sudo cp $OPENALGO_PATH/.sample.env $OPENALGO_PATH/.env

    # No broker in .env: the trader adds broker keys in OpenAlgo after signing in
    # (Broker Configuration). VALID_BROKERS keeps the full list of brokers keys can be saved for.
    sudo sed -i \
        -e "s|^BROKER_API_KEY *=.*|BROKER_API_KEY = ''|" \
        -e "s|^BROKER_API_SECRET *=.*|BROKER_API_SECRET = ''|" \
        -e "s|^BROKER_API_KEY_MARKET *=.*|BROKER_API_KEY_MARKET = ''|" \
        -e "s|^BROKER_API_SECRET_MARKET *=.*|BROKER_API_SECRET_MARKET = ''|" \
        -e "s|^REDIRECT_URL *=.*|REDIRECT_URL = ''|" \
        $OPENALGO_PATH/.env

    sudo sed -i "s|http://127.0.0.1:5000|https://$DOMAIN|g" $OPENALGO_PATH/.env
    # Explicitly set HOST_SERVER in case the default value didn't match
    sudo sed -i "s|HOST_SERVER = '.*'|HOST_SERVER = 'https://$DOMAIN'|g" $OPENALGO_PATH/.env
    sudo sed -i "s|OPENALGO_PLACEHOLDER_APP_KEY_REGENERATE_BEFORE_USE|$APP_KEY|g" $OPENALGO_PATH/.env
    sudo sed -i "s|OPENALGO_PLACEHOLDER_API_KEY_PEPPER_REGENERATE_BEFORE_USE|$API_KEY_PEPPER|g" $OPENALGO_PATH/.env

    # This deployment runs gunicorn behind the nginx reverse proxy configured below
    # (Unix socket bind, not directly reachable from the internet). The proxy sets
    # X-Forwarded-For / X-Real-IP for IP-based features; trust those headers.
    sudo sed -i "s|TRUST_PROXY_HEADERS = 'FALSE'|TRUST_PROXY_HEADERS = 'TRUE'|g" $OPENALGO_PATH/.env

    # Update WebSocket URL for production
    sudo sed -i "s|WEBSOCKET_URL='.*'|WEBSOCKET_URL='wss://$DOMAIN/ws'|g" $OPENALGO_PATH/.env

    # Enable Remote MCP if the operator opted in. Same-domain mode: /mcp and
    # /oauth/* are served from the same nginx vhost as the dashboard, no
    # extra config needed. Approval of new connectors and the CORS allowlist
    # keep their .sample.env values; order placement is on only after a yes.
    if [ "$ENABLE_REMOTE_MCP" = "true" ]; then
        sudo sed -i "s|MCP_HTTP_ENABLED = 'False'|MCP_HTTP_ENABLED = 'True'|g" $OPENALGO_PATH/.env
        sudo sed -i "s|MCP_PUBLIC_URL = ''|MCP_PUBLIC_URL = 'https://$DOMAIN'|g" $OPENALGO_PATH/.env
        if [ "$MCP_ALLOW_ORDERS" = "true" ]; then
            sudo sed -i "s|^MCP_OAUTH_WRITE_SCOPE_ENABLED *=.*|MCP_OAUTH_WRITE_SCOPE_ENABLED = 'True'|" $OPENALGO_PATH/.env
        fi
        log_message "Remote MCP enabled at https://$DOMAIN/mcp" "$GREEN"
    fi
fi

# Host bindings intentionally left at 127.0.0.1 (the .sample.env default):
# - nginx on this host reverse-proxies /ws -> 127.0.0.1:WEBSOCKET_PORT, so the
#   WebSocket server does not need to listen on all interfaces.
# - ZMQ is an internal message bus between broker adapters and the WS proxy;
#   binding it to 0.0.0.0 would expose the raw tick feed to the public IP.

check_status "Failed to configure environment file"

# Check and handle existing Nginx configuration
handle_existing "$NGINX_CONFIG_FILE" "Nginx configuration" "Nginx config file"

# Fix Arch Linux nginx.conf to include conf.d directory
if [ "$OS_TYPE" = "arch" ]; then
    if ! grep -q "include.*conf.d/\*.conf" /etc/nginx/nginx.conf; then
        log_message "Adding conf.d include to nginx.conf for Arch Linux..." "$YELLOW"
        sudo sed -i '/http {/a\    include /etc/nginx/conf.d/*.conf;' /etc/nginx/nginx.conf
        log_message "conf.d include added to nginx.conf" "$GREEN"
    fi
fi

# Configure initial Nginx for SSL certificate obtention
log_message "\nConfiguring initial Nginx setup..." "$BLUE"
sudo tee $NGINX_CONFIG_FILE > /dev/null << EOL
server {
    listen 80;
    listen [::]:80;
    server_name $DOMAIN;
    root /var/www/html;

    # OPENALGO_WEBHOOK_LOG_GUARD: URL credentials never enter nginx access logs.
    set \$openalgo_loggable 1;
    if (\$uri ~ ^/(strategy|flow|chartink|agent)/webhook/) {
        set \$openalgo_loggable 0;
    }
    access_log /var/log/nginx/${DOMAIN}_access.log combined if=\$openalgo_loggable;
    
    location / {
        try_files \$uri \$uri/ =404;
    }
}
EOL

# Enable site and remove default configuration
if [ "$NGINX_CONFIG_MODE" = "sites" ]; then
    sudo rm -f /etc/nginx/sites-enabled/default
    sudo ln -sf $NGINX_CONFIG_FILE /etc/nginx/sites-enabled/
    check_status "Failed to enable Nginx site"
else
    # For conf.d mode, config is already active, just remove default if it exists
    sudo rm -f /etc/nginx/conf.d/default.conf
fi

# Start or reload Nginx for initial configuration
log_message "\nTesting and starting/reloading Nginx..." "$BLUE"
sudo nginx -t
check_status "Failed to validate Nginx configuration"

# Check if nginx is running, start or reload accordingly
if sudo systemctl is-active --quiet nginx; then
    sudo systemctl reload nginx
    log_message "Nginx reloaded successfully" "$GREEN"
else
    sudo systemctl enable nginx
    sudo systemctl start nginx
    log_message "Nginx started successfully" "$GREEN"
fi
check_status "Failed to start/reload Nginx"

# Configure firewall
log_message "\nConfiguring firewall rules..." "$BLUE"
case "$OS_TYPE" in
    ubuntu | debian | raspbian)
        # Wait for any running package manager operations to complete
        wait_for_dpkg_lock
        sudo apt-get install -y ufw
        sudo ufw default deny incoming
        sudo ufw default allow outgoing
        sudo ufw allow ssh
        sudo ufw allow 'Nginx Full'
        sudo ufw --force enable
        check_status "Failed to configure firewall"
        ;;
    centos | fedora | rhel | amzn)
        # Install and configure firewalld
        if ! command -v firewall-cmd >/dev/null 2>&1; then
            if ! command -v dnf >/dev/null 2>&1; then
                sudo yum install -y firewalld
            else
                sudo dnf install -y firewalld
            fi
        fi
        sudo systemctl enable firewalld
        sudo systemctl start firewalld
        sudo firewall-cmd --permanent --add-service=ssh
        sudo firewall-cmd --permanent --add-service=http
        sudo firewall-cmd --permanent --add-service=https
        sudo firewall-cmd --reload
        check_status "Failed to configure firewall"
        ;;
    arch)
        # Install ufw on Arch
        if ! command -v ufw >/dev/null 2>&1; then
            sudo pacman -Sy --noconfirm --needed ufw
        fi
        sudo systemctl enable ufw
        sudo systemctl start ufw
        sudo ufw default deny incoming
        sudo ufw default allow outgoing
        sudo ufw allow ssh
        # Use direct port rules instead of application profile on Arch
        sudo ufw allow 80/tcp
        sudo ufw allow 443/tcp
        sudo ufw --force enable
        check_status "Failed to configure firewall"
        ;;
esac

# Obtain SSL certificate
log_message "\nObtaining SSL certificate..." "$BLUE"
if [ "$IS_SUBDOMAIN" = true ]; then
    sudo certbot --nginx -d $DOMAIN --non-interactive --agree-tos --email admin@${DOMAIN#*.}
else
    sudo certbot --nginx -d $DOMAIN -d www.$DOMAIN --non-interactive --agree-tos --email admin@$DOMAIN
fi

# Check if certificate was obtained (even if auto-install failed)
if [ ! -f "/etc/letsencrypt/live/$DOMAIN/fullchain.pem" ]; then
    log_message "Failed to obtain SSL certificate" "$RED"
    exit 1
else
    log_message "SSL certificate obtained successfully" "$GREEN"
fi

# Configure final Nginx setup with SSL and socket
log_message "\nConfiguring final Nginx setup..." "$BLUE"
# Remove the existing openalgo nginx config and any legacy domain-keyed
# files left over from older installs (pre-simple-paths) so the rewrite
# below leaves exactly one openalgo vhost on disk.
sudo rm -f $NGINX_CONFIG_FILE
sudo rm -f ${NGINX_AVAILABLE}/${DOMAIN} ${NGINX_AVAILABLE}/${DOMAIN}.conf
if [ "$NGINX_CONFIG_MODE" = "sites" ]; then
    sudo rm -f /etc/nginx/sites-enabled/openalgo.conf
    sudo rm -f /etc/nginx/sites-enabled/${DOMAIN}
    sudo rm -f /etc/nginx/sites-enabled/${DOMAIN}.conf
fi
# Write the new configuration
sudo tee $NGINX_CONFIG_FILE > /dev/null << EOL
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

    # WebSocket path exceptions to avoid 301 redirect loop
    location = /ws {
        return 301 https://\$host\$request_uri;
    }

    location /ws/ {
        return 301 https://\$host\$request_uri;
    }

    # All other HTTP requests get redirected to HTTPS
    location / {
        return 301 https://\$host\$request_uri;
    }
}

server {
    listen 443 ssl;
    listen [::]:443 ssl;
    
    server_name $DOMAIN;

    # OPENALGO_WEBHOOK_LOG_GUARD: URL credentials never enter nginx access logs.
    set \$openalgo_loggable 1;
    if (\$uri ~ ^/(strategy|flow|chartink|agent)/webhook/) {
        set \$openalgo_loggable 0;
    }
    access_log /var/log/nginx/${DOMAIN}_access.log combined if=\$openalgo_loggable;
    
    ssl_certificate /etc/letsencrypt/live/$DOMAIN/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/$DOMAIN/privkey.pem;
    
    # SSL configuration
    ssl_protocols TLSv1.2 TLSv1.3;
    ssl_prefer_server_ciphers on;
    ssl_ciphers EECDH+AESGCM:EDH+AESGCM;
    ssl_ecdh_curve secp384r1;
    ssl_session_timeout 10m;
    ssl_session_cache shared:SSL:10m;
    ssl_session_tickets off;
    ssl_stapling on;
    ssl_stapling_verify on;
    
    # Security headers
    add_header X-Frame-Options DENY;
    add_header X-Content-Type-Options nosniff;
    add_header X-XSS-Protection "1; mode=block";
    add_header Strict-Transport-Security "max-age=63072000" always;

    # WebSocket without trailing slash
    location = /ws {
        proxy_pass http://127.0.0.1:8765;
        proxy_http_version 1.1;
        
        # Extended timeouts for long-running connections (up to 24 hours)
        proxy_read_timeout 86400s;
        proxy_send_timeout 86400s;
        
        # Disable proxy buffering for real-time data
        proxy_buffering off;
        
        # WebSocket headers
        proxy_set_header Upgrade \$http_upgrade;
        proxy_set_header Connection "upgrade";
        
        # Other headers
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_set_header X-Forwarded-Host \$host;
    }

    # WebSocket with trailing slash
    location /ws/ {
        proxy_pass http://127.0.0.1:8765/;
        proxy_http_version 1.1;

        # Extended timeouts for long-running connections (up to 24 hours)
        proxy_read_timeout 86400s;
        proxy_send_timeout 86400s;

        # Disable proxy buffering for real-time data
        proxy_buffering off;

        # WebSocket headers
        proxy_set_header Upgrade \$http_upgrade;
        proxy_set_header Connection "upgrade";

        # Other headers
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_set_header X-Forwarded-Host \$host;
    }

    # Socket.IO (Flask-SocketIO real-time events)
    location /socket.io/ {
        proxy_pass http://unix:$SOCKET_FILE;
        proxy_http_version 1.1;

        # Extended timeouts for long-lived Socket.IO sessions
        proxy_read_timeout 86400s;
        proxy_send_timeout 86400s;

        # Disable proxy buffering for real-time events
        proxy_buffering off;

        # WebSocket upgrade headers (required for Socket.IO WebSocket transport)
        proxy_set_header Upgrade \$http_upgrade;
        proxy_set_header Connection "upgrade";

        # Other headers
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_set_header X-Forwarded-Host \$host;
    }

    # Main app (Gunicorn UDS)
    location / {
        proxy_pass http://unix:$SOCKET_FILE;
        proxy_http_version 1.1;

        # Extended timeouts for broker authentication (cold start can take 60-90s)
        proxy_read_timeout 300s;
        proxy_connect_timeout 300s;
        proxy_send_timeout 300s;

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
        proxy_redirect off;
    }
}
EOL

# Recreate symlink for sites-enabled if needed
if [ "$NGINX_CONFIG_MODE" = "sites" ]; then
    sudo ln -sf $NGINX_CONFIG_FILE /etc/nginx/sites-enabled/
    log_message "Recreated nginx symlink" "$GREEN"
fi

# Test Nginx configuration
log_message "\nTesting Nginx configuration..." "$BLUE"
sudo nginx -t
check_status "Failed to validate Nginx configuration"

# Check and handle existing systemd service
handle_existing "/etc/systemd/system/$SERVICE_NAME.service" "systemd service" "OpenAlgo service file"

# Create systemd service with unique name
log_message "\nCreating systemd service..." "$BLUE"
sudo tee /etc/systemd/system/$SERVICE_NAME.service > /dev/null << EOL
[Unit]
Description=OpenAlgo Gunicorn Daemon ($DEPLOY_NAME)
After=network.target

[Service]
User=$WEB_USER
Group=$WEB_GROUP
WorkingDirectory=$OPENALGO_PATH
# Set HOME so Kaleido/choreographer can write temp files for Telegram /chart.
# Kaleido 1.x creates temp dirs in Path.home() (not TMPDIR); the default
# www-data home /var/www/ is typically root-owned and not writable.
Environment="HOME=$OPENALGO_PATH/tmp"
# Environment variables for numba/scipy support
Environment="TMPDIR=$OPENALGO_PATH/tmp"
Environment="NUMBA_CACHE_DIR=$OPENALGO_PATH/tmp/numba_cache"
Environment="LLVMLITE_TMPDIR=$OPENALGO_PATH/tmp"
Environment="MPLCONFIGDIR=$OPENALGO_PATH/tmp/matplotlib"
# Thread limits for OpenBLAS/NumPy to prevent RLIMIT_NPROC issues
# See: https://github.com/marketcalls/openalgo/issues/822
Environment="OPENBLAS_NUM_THREADS=2"
Environment="OMP_NUM_THREADS=2"
Environment="MKL_NUM_THREADS=2"
Environment="NUMEXPR_NUM_THREADS=2"
Environment="NUMBA_NUM_THREADS=2"
# Simplified approach to ensure Python environment is properly loaded
ExecStart=/bin/bash -c 'source $VENV_PATH/bin/activate && $VENV_PATH/bin/gunicorn \
    --worker-class eventlet \
    -w 1 \
    --bind unix:$SOCKET_FILE \
    --timeout 300 \
    --log-level info \
    app:app'
# Restart settings
Restart=always
RestartSec=5
TimeoutSec=300

[Install]
WantedBy=multi-user.target
EOL
check_status "Failed to create systemd service"

# Set correct permissions
log_message "\nSetting permissions..." "$BLUE"

# Set permissions for base directory
sudo chown -R $WEB_USER:$WEB_GROUP $BASE_PATH
sudo chmod -R 755 $BASE_PATH

# Create and set permissions for required directories
sudo mkdir -p $OPENALGO_PATH/db
sudo mkdir -p $OPENALGO_PATH/tmp/numba_cache
sudo mkdir -p $OPENALGO_PATH/tmp/matplotlib
# Create directories for Python strategy feature
sudo mkdir -p $OPENALGO_PATH/strategies/scripts
sudo mkdir -p $OPENALGO_PATH/strategies/examples
sudo mkdir -p $OPENALGO_PATH/log/strategies
sudo mkdir -p $OPENALGO_PATH/keys
# Set ownership and permissions
sudo chown -R $WEB_USER:$WEB_GROUP $OPENALGO_PATH
sudo chmod -R 755 $OPENALGO_PATH
# Set more restrictive permissions for sensitive directories
sudo chmod 700 $OPENALGO_PATH/keys
# Restrict .env to the service account only — contains APP_KEY, API_KEY_PEPPER,
# broker API credentials, and SMTP password. The recursive chmod 755 above
# would otherwise leave it world-readable on shared boxes.
sudo chmod 600 $OPENALGO_PATH/.env

# Remove existing socket file if it exists
[ -S "$SOCKET_FILE" ] && sudo rm -f $SOCKET_FILE

# Ensure socket directory is accessible to nginx
sudo chmod 755 $SOCKET_PATH

# Verify permissions
log_message "\nVerifying permissions..." "$BLUE"
ls -la $OPENALGO_PATH
check_status "Failed to set permissions"

# Reload systemd and start services
log_message "\nStarting services..." "$BLUE"
sudo systemctl daemon-reload
sudo systemctl enable $SERVICE_NAME
# restart, not start: a reinstall over a still-running unit must load the new code
sudo systemctl restart $SERVICE_NAME
sudo systemctl restart nginx
check_status "Failed to start services"

# Configure SELinux for RHEL-based systems
if [ "$OS_TYPE" = "centos" ] || [ "$OS_TYPE" = "fedora" ] || [ "$OS_TYPE" = "rhel" ] || [ "$OS_TYPE" = "amzn" ]; then
    if command -v getenforce >/dev/null 2>&1 && [ "$(getenforce)" != "Disabled" ]; then
        log_message "\nConfiguring SELinux permissions..." "$BLUE"

        # Set SELinux context for the application directory
        sudo semanage fcontext -a -t httpd_sys_rw_content_t "$BASE_PATH(/.*)?" 2>/dev/null || true
        sudo restorecon -Rv $BASE_PATH >/dev/null 2>&1

        # Enable httpd network connections
        sudo setsebool -P httpd_can_network_connect on 2>/dev/null || true

        # Check for SELinux denials and create policy if needed
        if sudo ausearch -m avc -ts recent 2>/dev/null | grep -q "httpd_t.*initrc_t.*unix_stream_socket"; then
            log_message "Creating SELinux policy for nginx-gunicorn connection..." "$YELLOW"

            # Generate and install SELinux policy for httpd to connect to gunicorn socket
            sudo ausearch -m avc -ts recent 2>/dev/null | sudo audit2allow -M httpd_gunicorn 2>/dev/null || true
            if [ -f httpd_gunicorn.pp ]; then
                sudo semodule -i httpd_gunicorn.pp 2>/dev/null || true
                sudo rm -f httpd_gunicorn.pp httpd_gunicorn.te 2>/dev/null || true
                log_message "SELinux policy installed successfully" "$GREEN"

                # Restart nginx to apply new policy
                sudo systemctl restart nginx
            fi
        fi

        log_message "SELinux configuration completed" "$GREEN"
    fi
fi

setup_fail2ban
setup_bubblewrap

log_message "\nInstallation completed successfully!" "$GREEN"
log_message "\nInstallation Summary:" "$YELLOW"
log_message "Operating System: $OS_TYPE $OS_VERSION" "$BLUE"
log_message "Deployment Name: $DEPLOY_NAME" "$BLUE"
log_message "Domain: $DOMAIN" "$BLUE"
log_message "Installation Directory: $OPENALGO_PATH" "$BLUE"
if [ "$ENV_KEPT" = "true" ]; then
    log_message "Environment File: $OPENALGO_PATH/.env (kept from before, not changed)" "$BLUE"
else
    log_message "Environment File: $OPENALGO_PATH/.env" "$BLUE"
fi
log_message "Socket File: $SOCKET_FILE" "$BLUE"
log_message "Service Name: $SERVICE_NAME" "$BLUE"
log_message "Nginx Config: $NGINX_CONFIG_FILE" "$BLUE"
log_message "SSL: Enabled with Let's Encrypt" "$BLUE"
if [ "$ENABLE_REMOTE_MCP" = "true" ]; then
    log_message "Remote MCP: Enabled at https://$DOMAIN/mcp" "$BLUE"
    if sudo grep -qiE "^[[:space:]]*MCP_OAUTH_WRITE_SCOPE_ENABLED[[:space:]]*=[[:space:]]*['\"]?true['\"]?[[:space:]]*$" "$OPENALGO_PATH/.env"; then
        log_message "Remote MCP order placement: On" "$BLUE"
    else
        log_message "Remote MCP order placement: Off (turn it on under Admin > Remote MCP)" "$BLUE"
    fi
else
    log_message "Remote MCP: Disabled" "$BLUE"
fi
log_message "Installation Log: $LOG_FILE" "$BLUE"

log_message "\nNext Steps:" "$YELLOW"
log_message "1. Visit https://$DOMAIN to access your OpenAlgo instance" "$GREEN"
log_message "2. Sign in, open Broker Configuration and add your broker's keys. The page shows the redirect URL to register in your broker's developer console." "$GREEN"
log_message "3. Review the logs using: sudo journalctl -u $SERVICE_NAME" "$GREEN"
log_message "4. Monitor the application status: sudo systemctl status $SERVICE_NAME" "$GREEN"

log_message "\nUseful Commands:" "$YELLOW"
log_message "Restart OpenAlgo: sudo systemctl restart $SERVICE_NAME" "$BLUE"
log_message "View Logs: sudo journalctl -u $SERVICE_NAME" "$BLUE"
log_message "Check Status: sudo systemctl status $SERVICE_NAME" "$BLUE"
log_message "View Installation Log: cat $LOG_FILE" "$BLUE"
