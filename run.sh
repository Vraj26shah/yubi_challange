#!/usr/bin/env bash
# callaudit launcher for macOS and Linux.
#
#   ./run.sh                 auto: Docker if possible, otherwise Python
#   ./run.sh --python        force the no-Docker path
#   ./run.sh --port 8080     use another port
#   ./run.sh --stop          stop the Docker container
#
# Order of preference:
#   1. Docker running                      -> docker compose up --build
#   2. Docker Desktop installed, closed    -> start it (macOS) / ask to start the daemon (Linux), then as above
#   3. No Docker, Python 3.12-3.14         -> local .venv, pip install, run
#   4. Nothing usable                      -> offer to install Python 3.13 (Homebrew), else print install links
# The browser opens on the dashboard once it answers.
set -euo pipefail
cd "$(dirname "$0")"

MODE=auto
PORT=8000
BROWSER=1
while [ $# -gt 0 ]; do
  case "$1" in
    --python) MODE=python ;;
    --docker) MODE=docker ;;
    --port) PORT="$2"; shift ;;
    --no-browser) BROWSER=0 ;;
    --stop) docker compose down && echo "==> Stopped."; exit 0 ;;
    -h|--help) sed -n '2,15p' "$0"; exit 0 ;;
    *) echo "unknown option: $1"; exit 2 ;;
  esac
  shift
done

say()  { printf '\033[36m==> %s\033[0m\n' "$*"; }
warn() { printf '\033[33m!!  %s\033[0m\n' "$*" >&2; }
fail() { printf '\033[31mXX  %s\033[0m\n' "$*" >&2; exit 1; }

healthy() { curl -fs -m 2 "http://localhost:$1/api/health" >/dev/null 2>&1; }
port_busy() { (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null; }
free_port() {
  local p=$1
  for _ in $(seq 1 20); do port_busy "$p" || { echo "$p"; return; }; p=$((p + 1)); done
  fail "No free port near $1."
}
open_url() {
  if command -v open >/dev/null 2>&1; then open "$1"
  elif command -v xdg-open >/dev/null 2>&1; then xdg-open "$1" >/dev/null 2>&1
  else echo "    open $1 in your browser"; fi
}
SEEN=$(mktemp)      # becomes non-empty once the dashboard has answered
rm -f "$SEEN"
watch_browser() {   # background: when the dashboard answers, note it and open the browser
  ( for _ in $(seq 1 300); do
      if healthy "$1"; then echo up > "$SEEN"; [ "$BROWSER" = 1 ] && open_url "http://localhost:$1"; exit 0; fi
      sleep 2
    done ) &
  WATCHER=$!
}
WATCHER=""
VPY=.venv/bin/python
case "$(uname -s)" in MINGW*|MSYS*|CYGWIN*) VPY=.venv/Scripts/python.exe ;; esac
cleanup() {
  if [ -n "$WATCHER" ]; then kill "$WATCHER" 2>/dev/null || true; fi
  rm -f "$SEEN" || true
}
trap cleanup EXIT

pick_port() {
  local p=$PORT
  if port_busy "$p"; then p=$(free_port $((PORT + 1))); warn "Port $PORT is busy; using $p instead."; fi
  echo "$p"
}

# ------------------------------------------------------------------ Docker
docker_up() { command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; }

start_docker() {
  docker_up && return 0
  command -v docker >/dev/null 2>&1 || [ -d /Applications/Docker.app ] || return 1
  if [ "$(uname)" = Darwin ] && [ -d /Applications/Docker.app ]; then
    say "Docker Desktop is installed but not running. Starting it..."
    open -a Docker
  elif command -v systemctl >/dev/null 2>&1; then
    say "Docker is installed but the daemon is not running. Trying: sudo systemctl start docker"
    sudo systemctl start docker || return 1
  else
    return 1
  fi
  for i in $(seq 1 90); do
    sleep 2
    docker_up && { say "Docker engine is up."; return 0; }
    [ $((i % 10)) = 0 ] && echo "    still waiting for the Docker engine..."
  done
  warn "Docker did not start within 3 minutes."
  return 1
}

run_docker() {
  local p; p=$(pick_port)
  export CALLAUDIT_PORT=$p
  say "Building and starting with Docker (first build: 1-3 minutes)."
  say "The dashboard opens at http://localhost:$p when ready. Press Ctrl+C to stop."
  watch_browser "$p"
  trap 'docker compose down >/dev/null 2>&1; cleanup' EXIT
  local code=0
  docker compose up --build || code=$?
  if [ "$code" != 0 ] && [ ! -s "$SEEN" ]; then
    docker compose down >/dev/null 2>&1 || true
    kill "$WATCHER" 2>/dev/null || true
    trap cleanup EXIT
    warn "Docker build or start failed (exit code $code) before the dashboard came up."
    return 1
  fi
  exit 0
}

# ------------------------------------------------------------------ Python
SUPPORTED="3.13 3.12 3.14"   # 3.13 is what the pins were made with; 3.12 and 3.14 also pass the tests
supported() { case " $SUPPORTED " in *" $1 "*) return 0 ;; esac; return 1; }

find_python() {
  for want in $SUPPORTED; do
    if command -v py >/dev/null 2>&1; then   # Windows py launcher (Git Bash)
      v=$(py -"$want" -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null || true)
      if [ "$v" = "$want" ]; then echo "py -$want"; return 0; fi
    fi
    for c in "python$want" python3 python; do
      command -v "$c" >/dev/null 2>&1 || continue
      v=$("$c" -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null || true)
      if [ "$v" = "$want" ]; then echo "$c"; return 0; fi
    done
    # Homebrew installs python@3.x without a plain "python3" link
    for c in "/opt/homebrew/bin/python$want" "/usr/local/bin/python$want"; do
      if [ -x "$c" ]; then echo "$c"; return 0; fi
    done
  done
  return 0
}

install_python() {
  if command -v brew >/dev/null 2>&1; then
    read -r -p "No supported Python (3.12-3.14) found. Install Python 3.13 now with Homebrew? [Y/n] " a
    case "${a:-y}" in y|Y|yes) brew install python@3.13 && return 0 ;; esac
  fi
  return 1
}

run_python() {
  local py; py=$(find_python)
  if [ -z "$py" ] && install_python; then py=$(find_python); fi
  if [ -z "$py" ]; then
    echo
    fail "Neither Docker nor Python 3.12-3.14 is available. Install one and run this script again:
    Docker:      https://docs.docker.com/get-docker/
    Python 3.13: https://www.python.org/downloads/   (Ubuntu/Debian: sudo apt install python3.13 python3.13-venv)"
  fi

  if [ -x "$VPY" ]; then
    vv=$("$VPY" -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null || true)
    if ! supported "$vv"; then warn "Existing .venv uses Python $vv; recreating it."; rm -rf .venv; fi
  fi
  if [ ! -x "$VPY" ]; then
    say "Creating a virtual environment in .venv"
    $py -m venv .venv || fail "Could not create the virtual environment (Debian/Ubuntu: install python3.13-venv)."
  fi

  local hash old=""
  hash=$( (sha256sum requirements.txt 2>/dev/null || shasum -a 256 requirements.txt) | cut -d' ' -f1)
  [ -f .venv/.requirements.sha256 ] && old=$(cat .venv/.requirements.sha256)
  if [ "$hash" != "$old" ]; then
    say "Installing pinned dependencies (about 100 MB, first time only)"
    "$VPY" -m pip install --disable-pip-version-check -q --no-deps -r requirements.txt \
      || fail "pip install failed. Check your internet connection and try again."
    echo "$hash" > .venv/.requirements.sha256
  fi

  local p; p=$(pick_port)
  say "Running: generate -> audit -> evaluate -> verify -> test -> serve (about 90 seconds)."
  say "The dashboard opens at http://localhost:$p when ready. Press Ctrl+C to stop."
  watch_browser "$p"
  "$VPY" -m src.callaudit run --port "$p"
}

# ------------------------------------------------------------------ main
if healthy "$PORT"; then
  say "callaudit is already running at http://localhost:$PORT"
  [ "$BROWSER" = 1 ] && open_url "http://localhost:$PORT"
  exit 0
fi

if [ "$MODE" != python ]; then
  if start_docker && docker compose version >/dev/null 2>&1; then run_docker || true; fi
  [ "$MODE" = docker ] && fail "Docker with Compose v2 is not available."
  warn "Docker is not available. Falling back to plain Python."
fi
run_python
