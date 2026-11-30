#!/usr/bin/env bash
set -euo pipefail

# One-click Ubuntu 24.04 deployment script for Narrative Radar (Plan A: public open access + bounded AI chat).
# Usage (as root on the Aliyun server):
#   PUBLIC_ORIGIN="http://47.100.253.118:8080" bash /opt/narrative-radar/workspace/deploy/setup_ubuntu.sh

APP_ROOT="${APP_ROOT:-/opt/narrative-radar}"
WORKSPACE="$APP_ROOT/workspace"
STATE_DIR="$APP_ROOT/state"
VENV_DIR="$APP_ROOT/.venv"
ENV_DIR="/etc/narrative-radar"
ENV_FILE="$ENV_DIR/deepseek.env"
PUBLIC_ORIGIN="${PUBLIC_ORIGIN:-http://47.100.253.118:8080}"
PUBLIC_PORT="${PUBLIC_PORT:-8080}"
DAILY_GLOBAL_LIMIT="${DAILY_GLOBAL_LIMIT:-100000}"
DAILY_VISITOR_LIMIT="${DAILY_VISITOR_LIMIT:-100000}"
DAILY_MODEL_LIMIT="${DAILY_MODEL_LIMIT:-100000}"
DAILY_TOOL_LIMIT="${DAILY_TOOL_LIMIT:-200000}"
DEEPSEEK_MODEL="${DEEPSEEK_MODEL:-}"

if [[ "$(id -u)" -ne 0 ]]; then
  echo "Please run as root: sudo bash $0" >&2
  exit 1
fi

echo "[1/7] Checking 2 GiB swap for 1 GiB RAM safety..."
if ! swapon --show | grep -q '/swapfile'; then
  if [[ ! -f /swapfile ]]; then
    fallocate -l 2G /swapfile
    chmod 600 /swapfile
    mkswap /swapfile
  fi
  swapon /swapfile
  if ! grep -q '^/swapfile ' /etc/fstab; then
    echo '/swapfile none swap sw 0 0' >> /etc/fstab
  fi
fi

echo "[2/7] Installing Ubuntu system dependencies..."
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq python3 python3-venv python3-pip nginx curl

echo "[3/7] Preparing system user and directories..."
if ! id -u radar >/dev/null 2>&1; then
  useradd --system --home "$APP_ROOT" --shell /usr/sbin/nologin radar
fi
mkdir -p "$STATE_DIR" "$ENV_DIR"
chown -R radar:radar "$APP_ROOT"

if [[ ! -f "$ENV_FILE" ]]; then
  cat > "$ENV_FILE" <<'EOF'
# Fill in your DeepSeek API Key (kept strictly outside the web workspace).
DEEPSEEK_API_KEY=REPLACE_WITH_YOUR_DEEPSEEK_API_KEY
EOF
  chown radar:radar "$ENV_FILE"
  chmod 600 "$ENV_FILE"
fi

echo "[4/7] Creating Python virtual environment and installing workbench dependencies..."
if [[ ! -x "$VENV_DIR/bin/python" ]]; then
  sudo -u radar python3 -m venv "$VENV_DIR"
fi
sudo -u radar "$VENV_DIR/bin/pip" install --upgrade pip -q
sudo -u radar "$VENV_DIR/bin/pip" install -r "$WORKSPACE/requirements-workbench.txt"

echo "[4.5/7] Fetching self-hosted React 18 UMD runtime for DeepSeek Harness Web UI..."
VENDOR_DIR="$WORKSPACE/deploy/web/vendor"
mkdir -p "$VENDOR_DIR"
if [[ ! -s "$VENDOR_DIR/react.production.min.js" ]]; then
  (curl -fsSL https://registry.npmmirror.com/react/-/react-18.3.1.tgz || curl -fsSL https://registry.npmjs.org/react/-/react-18.3.1.tgz) \
    | tar -xz -C "$VENDOR_DIR" --strip-components=2 package/umd/react.production.min.js
fi
if [[ ! -s "$VENDOR_DIR/react-dom.production.min.js" ]]; then
  (curl -fsSL https://registry.npmmirror.com/react-dom/-/react-dom-18.3.1.tgz || curl -fsSL https://registry.npmjs.org/react-dom/-/react-dom-18.3.1.tgz) \
    | tar -xz -C "$VENDOR_DIR" --strip-components=2 package/umd/react-dom.production.min.js
fi
chown -R radar:radar "$WORKSPACE/deploy/web"
chmod -R a+rX "$APP_ROOT" "$WORKSPACE/deploy/web"

echo "[5/7] Writing systemd services (relay -> workbench -> gateway)..."
cat > /etc/systemd/system/narrative-radar-relay.service <<EOF
[Unit]
Description=Narrative Radar Daily-Bounded DeepSeek Relay
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=radar
Group=radar
WorkingDirectory=$WORKSPACE
EnvironmentFile=$ENV_FILE
ExecStart=$VENV_DIR/bin/python -X utf8 $WORKSPACE/deploy/public_model_relay.py \\
  --state-dir $STATE_DIR \\
  --port 8789 \\
  --model-limit $DAILY_MODEL_LIMIT \\
  --tool-limit $DAILY_TOOL_LIMIT
Restart=on-failure
RestartSec=3
NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
EOF

cat > /etc/systemd/system/narrative-radar-workbench.service <<EOF
[Unit]
Description=Narrative Radar Isolated Public Workbench
After=narrative-radar-relay.service
Requires=narrative-radar-relay.service

[Service]
Type=simple
User=radar
Group=radar
WorkingDirectory=$WORKSPACE
ExecStartPre=/bin/sh -c 'for i in 1 2 3 4 5 6 7 8 9 10; do [ -s $STATE_DIR/relay-token.txt ] && exit 0; sleep 0.5; done; echo "Relay token missing" >&2; exit 1'
ExecStart=$VENV_DIR/bin/python -X utf8 $WORKSPACE/deploy/launch_public_workspace.py \\
  --workspace $WORKSPACE \\
  --port 8788 \\
  --relay-token-file $STATE_DIR/relay-token.txt \\
  --relay-port 8789 \\
  --model "$DEEPSEEK_MODEL"
Restart=on-failure
RestartSec=3
NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
EOF

cat > /etc/systemd/system/narrative-radar-gateway.service <<EOF
[Unit]
Description=Narrative Radar Public Open-Access Gateway
After=narrative-radar-workbench.service
Requires=narrative-radar-workbench.service

[Service]
Type=simple
User=radar
Group=radar
WorkingDirectory=$WORKSPACE
ExecStart=$VENV_DIR/bin/python -X utf8 $WORKSPACE/deploy/public_web_gateway.py \\
  --state-dir $STATE_DIR \\
  --public-origin $PUBLIC_ORIGIN \\
  --port 8787 \\
  --upstream-port 8788 \\
  --frontend-root $WORKSPACE/frontend \\
  --daily-global-limit $DAILY_GLOBAL_LIMIT \\
  --daily-visitor-limit $DAILY_VISITOR_LIMIT \\
  --relay-port 8789 \\
  --relay-token-file $STATE_DIR/relay-token.txt \\
  --trust-nginx-real-ip
Restart=on-failure
RestartSec=3
NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
EOF

echo "[6/7] Configuring Nginx reverse proxy on port $PUBLIC_PORT..."
sed "s/listen 8080;/listen $PUBLIC_PORT;/g; s/listen \[::\]:8080;/listen [::]:$PUBLIC_PORT;/g" \
  "$WORKSPACE/deploy/nginx-narrative-radar.conf" > /etc/nginx/sites-available/narrative-radar
ln -sf /etc/nginx/sites-available/narrative-radar /etc/nginx/sites-enabled/narrative-radar
rm -f /etc/nginx/sites-enabled/default
nginx -t
systemctl enable --now nginx
systemctl reload nginx

echo "[7/7] Reloading systemd..."
systemctl daemon-reload
systemctl enable narrative-radar-relay narrative-radar-workbench narrative-radar-gateway

if grep -q 'REPLACE_WITH_YOUR_DEEPSEEK_API_KEY' "$ENV_FILE"; then
  echo ""
  echo "==================================================================="
  echo "Setup complete! One final step before starting the services:"
  echo "1. Edit $ENV_FILE and put your real DEEPSEEK_API_KEY:"
  echo "     nano $ENV_FILE"
  echo "2. Start the 3 services:"
  echo "     systemctl restart narrative-radar-relay narrative-radar-workbench narrative-radar-gateway"
  echo "3. Check status and open: $PUBLIC_ORIGIN"
  echo "     systemctl status narrative-radar-relay narrative-radar-workbench narrative-radar-gateway --no-pager"
  echo "==================================================================="
else
  systemctl restart narrative-radar-relay narrative-radar-workbench narrative-radar-gateway
  sleep 3
  systemctl status narrative-radar-relay narrative-radar-workbench narrative-radar-gateway --no-pager || true
  echo ""
  echo "Deployment live at: $PUBLIC_ORIGIN"
fi
