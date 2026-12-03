#!/bin/sh
# Worker users (password + TOTP). Usage: ./manage-users.sh <init [user]|list|add|remove|reset-password|reset-totp|push> [user]
# Files go to $NESTGATE_HOME/worker-users (default ~/.config/nestgate/worker-users), never into git.
DIR=$(cd "$(dirname "$0")" && pwd)
PATH="$PATH:/opt/homebrew/bin:/usr/local/bin"
if command -v uv >/dev/null 2>&1; then
  exec uv run --no-project --quiet --with "qrcode[pil]" python "$DIR/manage_users.py" "$@"
fi
exec python3 "$DIR/manage_users.py" "$@"
