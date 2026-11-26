#!/usr/bin/env bash
# TaaS 2 control script: terminal menu without arguments, subcommands otherwise.
# Works on Linux and Git Bash (Windows). See docs/IMPLEMENTATION_PLAN.md section 8.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

DATA_DIR="$ROOT/data"
PID_FILE="$DATA_DIR/taas.pid"
LOG_FILE="$DATA_DIR/logs/taas.jsonl"
TUNNEL_PID_FILE="$DATA_DIR/tunnel.pid"

if [ -t 1 ]; then
  C_RESET=$'\e[0m'; C_BOLD=$'\e[1m'; C_DIM=$'\e[2m'; C_RED=$'\e[31m'; C_GREEN=$'\e[32m'; C_YELLOW=$'\e[33m'; C_CYAN=$'\e[36m'
else
  C_RESET=""; C_BOLD=""; C_DIM=""; C_RED=""; C_GREEN=""; C_YELLOW=""; C_CYAN=""
fi

info() { printf '%s\n' "${C_CYAN}==>${C_RESET} $*"; }
ok()   { printf '%s\n' "${C_GREEN}ok${C_RESET}  $*"; }
warn() { printf '%s\n' "${C_YELLOW}!!${C_RESET}  $*" >&2; }
die()  { printf '%s\n' "${C_RED}error${C_RESET} $*" >&2; exit 1; }

# A feature that arrives in a later phase prints a notice instead of failing.
need() {
  local path="$1" phase="$2"
  if [ ! -e "$ROOT/$path" ]; then
    warn "available after $phase"
    return 1
  fi
}

have() { command -v "$1" >/dev/null 2>&1; }

# Reads a key from taas.toml ([section] key = "value"), falling back to a default.
toml_get() {
  local section="$1" key="$2" default="$3" file="$ROOT/taas.toml"
  if [ -f "$file" ]; then
    local value
    value="$(awk -v s="[$section]" -v k="$key" '
      /^\s*\[/ { in_s = ($0 ~ "^\\s*\\" s "\\s*$") ; next }
      in_s && $0 ~ "^\\s*" k "\\s*=" { sub(/^[^=]*=\s*/, ""); gsub(/^"|"\s*$/, ""); sub(/\s*#.*$/, ""); print; exit }
    ' "$file")"
    if [ -n "$value" ]; then printf '%s' "$value"; return; fi
  fi
  printf '%s' "$default"
}

port() { toml_get server port 8000; }
base_url() { printf 'http://127.0.0.1:%s' "$(port)"; }

is_running() {
  [ -f "$PID_FILE" ] || return 1
  local pid; pid="$(cat "$PID_FILE")"
  [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null
}

http_get() {
  # Prints the body of a GET request against the local server, or nothing.
  if have curl; then curl -fsS --max-time 2 "$1" 2>/dev/null || true
  else uv run python -c "import sys,httpx; r=httpx.get(sys.argv[1], timeout=2); print(r.text)" "$1" 2>/dev/null || true
  fi
}

# ------------------------------------------------------------------ commands

cmd_setup() {
  info "checking tools"
  have uv || die "uv is missing. Install it: https://docs.astral.sh/uv/getting-started/installation/ (Windows: winget install astral-sh.uv)"
  have node || die "node is missing. Install Node 24: https://nodejs.org/"
  have npm || die "npm is missing (it ships with Node)."
  ok "uv $(uv --version | awk '{print $2}'), node $(node --version)"
  info "python environment"
  uv sync
  if [ -f frontend/package.json ]; then
    info "frontend dependencies"
    if [ -f frontend/package-lock.json ]; then npm --prefix frontend ci; else npm --prefix frontend install; fi
  fi
  mkdir -p "$DATA_DIR/logs" "$DATA_DIR/content" "$DATA_DIR/cache"
  if [ ! -f taas.toml ]; then cp taas.toml.example taas.toml; ok "created taas.toml from taas.toml.example"; fi
  ok "setup done"
}

cmd_dev() {
  need src/taas/__main__.py P1 || return 0
  mkdir -p "$DATA_DIR/logs"
  info "backend on :$(port) (reload) and Vite dev server on :5173. Ctrl+C stops both."
  uv run uvicorn taas.app:create_default_app --factory --reload --reload-dir src --port "$(port)" &
  local backend=$!
  local frontend=""
  if [ -f frontend/package.json ]; then
    npm --prefix frontend run dev &
    frontend=$!
  fi
  trap 'kill $backend ${frontend:+$frontend} 2>/dev/null || true; wait 2>/dev/null || true' INT TERM EXIT
  wait
}

frontend_stale() {
  [ -f frontend/package.json ] || return 1
  [ -f frontend/dist/index.html ] || return 0
  [ -n "$(find frontend/src frontend/index.html frontend/package.json -newer frontend/dist/index.html -print -quit 2>/dev/null)" ]
}

cmd_start() {
  need src/taas/__main__.py P1 || return 0
  if is_running; then ok "already running (pid $(cat "$PID_FILE")) at $(base_url)"; return 0; fi
  mkdir -p "$DATA_DIR/logs"
  if frontend_stale; then info "building frontend"; npm --prefix frontend run build; fi
  info "starting backend"
  nohup uv run python -m taas serve >"$DATA_DIR/logs/stdout.log" 2>&1 &
  echo $! >"$PID_FILE"
  local i
  for i in $(seq 1 60); do
    if [ -n "$(http_get "$(base_url)/api/health")" ]; then ok "running at $(base_url) (pid $(cat "$PID_FILE"))"; return 0; fi
    is_running || { tail -n 30 "$DATA_DIR/logs/stdout.log" >&2 || true; die "backend exited during startup"; }
    sleep 0.5
  done
  die "backend did not answer /api/health within 30 s (see data/logs/stdout.log)"
}

cmd_stop() {
  if ! is_running; then rm -f "$PID_FILE"; ok "not running"; return 0; fi
  local pid; pid="$(cat "$PID_FILE")"
  info "stopping pid $pid"
  kill -TERM "$pid" 2>/dev/null || true
  local i
  for i in $(seq 1 20); do
    kill -0 "$pid" 2>/dev/null || { rm -f "$PID_FILE"; ok "stopped"; return 0; }
    sleep 0.5
  done
  warn "still running after 10 s, sending KILL"
  kill -KILL "$pid" 2>/dev/null || true
  rm -f "$PID_FILE"
  ok "killed"
}

cmd_restart() { cmd_stop; cmd_start; }

cmd_status() {
  if is_running; then
    ok "running (pid $(cat "$PID_FILE")) at $(base_url)"
    local health; health="$(http_get "$(base_url)/api/health")"
    if [ -n "$health" ]; then
      printf '%s\n' "$health" | uv run python -c "
import json, sys
h = json.load(sys.stdin)
print(f\"  turtles online: {h.get('turtles_online', 0)}\")
print(f\"  content snapshot: {h.get('content_snapshot') or 'none'}\")
print(f\"  version: {h.get('version')}\")
"
    else
      warn "process exists but /api/health does not answer"
    fi
  else
    printf '%s\n' "${C_DIM}stopped${C_RESET}"
  fi
}

cmd_logs() {
  [ -f "$LOG_FILE" ] || die "no log file yet ($LOG_FILE)"
  tail -n 50 -F "$LOG_FILE" | uv run python -u -c "
import json, sys
colors = {'DEBUG': '\033[2m', 'INFO': '', 'WARNING': '\033[33m', 'ERROR': '\033[31m', 'CRITICAL': '\033[31m'}
tty = sys.stdout.isatty()
for line in sys.stdin:
    try:
        r = json.loads(line)
    except ValueError:
        print(line, end=''); continue
    ctx = ' '.join(f'{k}={r[k]}' for k in ('turtle_id', 'task_id', 'swarm_id', 'request_id') if r.get(k) is not None)
    msg = f\"{r.get('time', '')} {r.get('level', ''):<7} {r.get('logger', '')}: {r.get('message', '')} {ctx}\".rstrip()
    print((colors.get(r.get('level'), '') + msg + '\033[0m') if tty else msg)
"
}

cmd_test() { uv run pytest "$@"; }

cmd_check() {
  local failed=0 e2e=0
  [ "${1:-}" = "--e2e" ] && e2e=1
  step() {
    local name="$1"; shift
    printf '%s\n' "${C_BOLD}-- $name${C_RESET}"
    if "$@"; then ok "$name"; else warn "$name failed"; failed=1; fi
  }
  step "ruff lint" uv run ruff check
  step "ruff format" uv run ruff format --check
  step "pyright" uv run pyright
  step "import contracts" uv run lint-imports
  step "pytest" uv run pytest -q
  if [ -f frontend/package.json ]; then
    step "frontend lint" npm --prefix frontend run lint
    step "frontend typecheck" npm --prefix frontend run typecheck
    step "frontend tests" npm --prefix frontend run test
    step "frontend build" npm --prefix frontend run build
    # needs Google Chrome installed (Playwright's `chrome` channel); starts its own server on port 8799
    [ "$e2e" = 1 ] && step "frontend e2e" npm --prefix frontend run e2e
  fi
  if [ -f scripts/gen_types.py ]; then
    step "generated API types" uv run python scripts/gen_types.py --check
  fi
  [ "$failed" = 0 ] || die "checks failed"
  ok "all checks passed"
}

cmd_import() {
  need src/taas/content/__init__.py P8 || return 0
  uv run python -m taas import "$@"
}

# Scenario groups: whole-system runs on the simulator (tests/scenarios), asserting on the end state and budgets.
SIM_GROUPS="mining:test_tasks.py building:test_building.py coordination:test_coordination.py production:test_production.py llm:test_llm_drive.py"

cmd_sim() {
  [ -d tests/scenarios ] || die "no tests/scenarios folder"
  local what="${1:-all}"; shift || true
  local group file
  case "$what" in
    list)
      for group in $SIM_GROUPS; do printf '%s%s%s
' "$C_BOLD" "${group%%:*}" "$C_RESET"
        uv run pytest "tests/scenarios/${group#*:}" --collect-only -q -p no:cacheprovider 2>/dev/null | sed -n 's/.*::test_/  /p' | tr _ ' '
      done
      return 0 ;;
    all) uv run pytest tests/scenarios -v -p no:cacheprovider "$@"; return ;;
  esac
  for group in $SIM_GROUPS; do
    [ "${group%%:*}" = "$what" ] && file="${group#*:}"
  done
  if [ -n "${file:-}" ]; then uv run pytest "tests/scenarios/$file" -v -p no:cacheprovider "$@"
  else uv run pytest tests/scenarios -v -p no:cacheprovider -k "$what" "$@"  # any part of a scenario name
  fi
}

cmd_tunnel() {
  local cfg="$ROOT/tunnel.yml"
  if [ -f "$TUNNEL_PID_FILE" ] && kill -0 "$(cat "$TUNNEL_PID_FILE")" 2>/dev/null; then
    kill -TERM "$(cat "$TUNNEL_PID_FILE")" 2>/dev/null || true
    rm -f "$TUNNEL_PID_FILE"
    ok "tunnel stopped"
    return 0
  fi
  [ -f "$cfg" ] || die "no tunnel.yml at the repo root. Create a cloudflared config whose ingress points at http://localhost:$(port) (one port serves everything)."
  have cloudflared || die "cloudflared is not installed"
  mkdir -p "$DATA_DIR/logs"
  nohup cloudflared tunnel --config "$cfg" run >"$DATA_DIR/logs/tunnel.log" 2>&1 &
  echo $! >"$TUNNEL_PID_FILE"
  ok "tunnel started (pid $!), log in data/logs/tunnel.log"
}

cmd_firmware() {
  local url; url="$(toml_get server public_url "$(base_url)")"
  printf 'Run this on a turtle:\n\n  %swget run %s/firmware/install.lua%s\n\n' "$C_BOLD" "${url%/}" "$C_RESET"
}

usage() {
  cat <<EOF
Usage: ./taas.sh [command] [args]

  1  setup     install dependencies, create data/ and taas.toml
  2  dev       backend (reload) + Vite dev server
  3  start     build the frontend if stale, start the backend in the background
  4  stop      stop the background backend
  5  restart   stop + start
  6  status    process state, turtles online, active content snapshot
  7  logs      follow data/logs/taas.jsonl
  8  test      run pytest (extra arguments are passed through)
  9  check     every quality gate
 10  import    import mod-pack content from the configured client path
 11  sim       simulated scenarios: all | list | mining | building | coordination | production | llm | <name part>
 12  tunnel    start or stop cloudflared with tunnel.yml
 13  firmware  print the turtle install command
  0  quit
EOF
}

run() {
  local cmd="$1"; shift || true
  case "$cmd" in
    1|setup) cmd_setup "$@" ;;
    2|dev) cmd_dev "$@" ;;
    3|start) cmd_start "$@" ;;
    4|stop) cmd_stop "$@" ;;
    5|restart) cmd_restart "$@" ;;
    6|status) cmd_status "$@" ;;
    7|logs) cmd_logs "$@" ;;
    8|test) cmd_test "$@" ;;
    9|check) cmd_check "$@" ;;
    10|import) cmd_import "$@" ;;
    11|sim) cmd_sim "$@" ;;
    12|tunnel) cmd_tunnel "$@" ;;
    13|firmware) cmd_firmware "$@" ;;
    0|q|quit|exit) exit 0 ;;
    -h|--help|help) usage ;;
    *) warn "unknown command: $cmd"; usage; return 1 ;;
  esac
}

menu() {
  while true; do
    printf '\n%s\n' "${C_BOLD}TaaS 2${C_RESET} ${C_DIM}($(is_running && echo "running on :$(port)" || echo stopped))${C_RESET}"
    usage | tail -n +3
    printf '> '
    local choice
    IFS= read -r choice || exit 0
    [ -z "$choice" ] && continue
    # shellcheck disable=SC2086
    run $choice || true
  done
}

if [ "$#" -eq 0 ]; then menu; else run "$@"; fi
