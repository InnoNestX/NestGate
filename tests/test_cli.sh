#!/bin/sh
# End-to-end test of bin/nestgate with fake lms / uvx / cloudflared (tests/stubs). Runs on macOS or Linux.
# Uses random high ports and a temporary NESTGATE_HOME, so it never touches a real setup.
set -u
ROOT=$(cd "$(dirname "$0")/.." && pwd)
LG="$ROOT/bin/nestgate"
T=$(mktemp -d)
export NESTGATE_HOME="$T/home" STUB_LOG="$T/stub.log" STUB_STATE="$T/state" NO_COLOR=1
mkdir -p "$STUB_STATE"
export PATH="$ROOT/tests/stubs:$PATH"
PASS=0; FAIL=0

port() { python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])'; }
check() { # $1 name, rest = command
  name=$1; shift
  if "$@" >/dev/null 2>&1; then PASS=$((PASS + 1)); echo "ok   $name"; else FAIL=$((FAIL + 1)); echo "FAIL $name"; fi
}
cleanup() {
  "$LG" down >/dev/null 2>&1
  [ -f "$STUB_STATE/lms.pid" ] && kill "$(cat "$STUB_STATE/lms.pid")" 2>/dev/null
  rm -rf "$T"
}
trap cleanup EXIT

LMSP=$(port); WEBP=$(port); GATEP=$(port)
set_ports() { # rewrite ports in config (init writes defaults)
  sed -i.bak -e "s/^LMS_PORT=.*/LMS_PORT='$LMSP'/" -e "s/^WEBUI_PORT=.*/WEBUI_PORT='$WEBP'/" -e "s/^GATE_PORT=.*/GATE_PORT='$GATEP'/" "$NESTGATE_HOME/config.env"
}

echo "# basics"
check "version" "$LG" version
check "help lists commands" sh -c "'$LG' help | grep -q doctor"
check "status before init fails" sh -c "! '$LG' status"
check "16 GB -> Qwen3.5-9B" sh -c "'$LG' model recommend | grep -q Qwen3.5-9B"
check "8 GB -> Qwen3.5-4B" sh -c "FAKE_MEMSIZE=8589934592 '$LG' model recommend | grep -q Qwen3.5-4B"
check "64 GB -> 35B-A3B" sh -c "FAKE_MEMSIZE=68719476736 '$LG' model recommend | grep -q 35B-A3B"
check "pull rejects non-repo" sh -c "! DRY_RUN=1 '$LG' model pull notarepo"

echo "# local mode"
NESTGATE_NONINTERACTIVE=1 NESTGATE_MODE=local "$LG" init >/dev/null
set_ports
check "config written" test -f "$NESTGATE_HOME/config.env"
check "secrets are 600" sh -c "[ \"\$(stat -c %a '$NESTGATE_HOME/secrets.env' 2>/dev/null || stat -f %Lp '$NESTGATE_HOME/secrets.env')\" = 600 ]"
check "admin password generated" grep -q "^WEBUI_ADMIN_PASSWORD='[0-9a-f]\{24\}'" "$NESTGATE_HOME/secrets.env"
check "up" "$LG" up
check "status shows running" sh -c "'$LG' status | grep 'Open WebUI' | grep -q running"
check "webui got admin env" grep -q "^WEBUI_ADMIN_EMAIL=admin@nestgate.local" "$STUB_STATE/webui.env"
check "webui offline mode" grep -q "^OFFLINE_MODE=True" "$STUB_STATE/webui.env"
check "webui signup closed" grep -q "^ENABLE_SIGNUP=False" "$STUB_STATE/webui.env"
check "webui uses LM Studio embeddings" grep -q "^RAG_EMBEDDING_ENGINE=openai" "$STUB_STATE/webui.env"
check "webui pinned version" grep -q "open-webui@0.13.5 serve" "$STUB_LOG"
check "no trusted-header auth in local mode" sh -c "! grep -q WEBUI_AUTH_TRUSTED_EMAIL_HEADER '$STUB_STATE/webui.env'"
check "no gate or tunnel in local mode" sh -c "! grep -q cloudflared '$STUB_LOG' && ! '$LG' status | grep -q tunnel"
n1=$(grep -c "lms server start" "$STUB_LOG")
check "second up is a no-op" "$LG" up
check "healthy LM Studio not restarted" test "$(grep -c 'lms server start' "$STUB_LOG")" = "$n1"
# on non-Apple-Silicon CI runners the platform check is expected to fail; nothing else may
check "doctor passes" sh -c "! '$LG' doctor | grep '^!' | grep -v 'Apple Silicon' | grep -q ."
check "models shared with all users" grep -q "^BYPASS_MODEL_ACCESS_CONTROL=True" "$STUB_STATE/webui.env"
check "forwarded IPs locked to loopback" grep -q "^FORWARDED_ALLOW_IPS=127.0.0.1" "$STUB_STATE/webui.env"
check "local mode keeps admin-panel settings" grep -q "^ENABLE_PERSISTENT_CONFIG=True" "$STUB_STATE/webui.env"
check "url" sh -c "'$LG' url | grep -q 'http://localhost:$WEBP'"
mkdir -p "$NESTGATE_HOME/open-webui" && : > "$NESTGATE_HOME/open-webui/webui.db"
check "restart webui" "$LG" restart webui
check "admin password only passed on first boot" sh -c "! grep -q '^WEBUI_ADMIN_PASSWORD=' '$STUB_STATE/webui.env'"
check "uninstall needs confirmation" sh -c "echo no | '$LG' uninstall; test -d '$NESTGATE_HOME'"
check "down" "$LG" down
check "webui stopped" sh -c "'$LG' status | grep 'Open WebUI' | grep -q down"
check "LM Studio left running by down" sh -c "'$LG' status | grep 'LM Studio' | grep -q running"

echo "# worker mode"
NESTGATE_NONINTERACTIVE=1 NESTGATE_MODE=worker NESTGATE_PUBLIC_URL=https://chat.example.com NESTGATE_TUNNEL_TOKEN=eyJfake-token-for-tests "$LG" init >/dev/null
set_ports
check "secrets kept on re-init" grep -q "^WEBUI_ADMIN_PASSWORD=" "$NESTGATE_HOME/secrets.env"
check "up (lms, webui, gate, tunnel)" "$LG" up
check "gate rejects without secret" sh -c "[ \"\$(curl -s -o /dev/null -w %{http_code} http://127.0.0.1:$GATEP/health)\" = 403 ]"
# shellcheck disable=SC1091
. "$NESTGATE_HOME/secrets.env"
check "gate passes with secret" sh -c "curl -s -H 'X-Gateway-Secret: $GATE_SECRET' http://127.0.0.1:$GATEP/health | grep -q true"
check "tunnel token not on argv" sh -c "! grep -q eyJ '$STUB_LOG'"
check "tunnel running" sh -c "'$LG' status | grep tunnel | grep -q running"
check "worker mode trusts identity headers" grep -q "^WEBUI_AUTH_TRUSTED_EMAIL_HEADER=X-Auth-Email" "$STUB_STATE/webui.env"
check "worker mode disables login form" grep -q "^ENABLE_LOGIN_FORM=False" "$STUB_STATE/webui.env"
check "worker mode does not create a password admin" sh -c "! grep -q '^WEBUI_ADMIN_PASSWORD=' '$STUB_STATE/webui.env'"
check "worker mode ignores admin-panel overrides" grep -q "^ENABLE_PERSISTENT_CONFIG=False" "$STUB_STATE/webui.env"
check "url is the public URL" sh -c "'$LG' url | grep -q https://chat.example.com"
check "share refused in worker mode" sh -c "! '$LG' share"
check "restart gate" "$LG" restart gate
check "down" "$LG" down

echo "# v0.3: boost, pause/resume, lab commands"
NESTGATE_NONINTERACTIVE=1 NESTGATE_MODE=local "$LG" init >/dev/null
set_ports
BOOSTP=$(port)
sed -i.bak "s/^BOOST_PORT=.*/BOOST_PORT='$BOOSTP'/" "$NESTGATE_HOME/config.env"
check "boost on writes config" sh -c "'$LG' boost on && grep -q \"^BOOST='1'\" '$NESTGATE_HOME/config.env'"
check "up starts boost" "$LG" up
check "status shows boost" sh -c "'$LG' status | grep Boost | grep -q running"
check "webui talks to boost" grep -q "^OPENAI_API_BASE_URL=http://127.0.0.1:$BOOSTP/v1" "$STUB_STATE/webui.env"
check "boost lists strategy models" sh -c "curl -s http://127.0.0.1:$BOOSTP/v1/models | grep -q '@sc5'"
check "pause stops chat and unloads models" sh -c "'$LG' pause && grep -q 'lms unload --all' '$STUB_LOG' && '$LG' status | grep 'Open WebUI' | grep -q down"
check "resume brings chat back" sh -c "'$LG' resume && '$LG' status | grep 'Open WebUI' | grep -q running"
check "boost off points webui back to LM Studio" sh -c "'$LG' boost off && grep -q '^OPENAI_API_BASE_URL=http://127.0.0.1:$LMSP/v1' '$STUB_STATE/webui.env'"
check "unlock needs a model argument" sh -c "! '$LG' unlock"
check "unlock dry run" sh -c "DRY_RUN=1 '$LG' unlock /tmp/some-model --quick 2>&1 | grep -q 'nestgate_lab.unlock' || [ \"\$(uname -m)\" != arm64 ]"
check "down" "$LG" down

echo
echo "passed $PASS, failed $FAIL"
[ "$FAIL" = 0 ]
