#!/bin/sh
# Install nestgate from a clone of this repository:
#   git clone https://github.com/InnoNestX/NestGate && cd NestGate && ./install.sh
# Installs missing Homebrew packages (uv, cloudflared, LM Studio) and links `nestgate` into your PATH.
# It does not install Homebrew itself and never runs scripts downloaded from the internet.
set -e
ROOT=$(cd "$(dirname "$0")" && pwd -P)
say() { printf '%s\n' "$*"; }

[ "$(uname -s)" = Darwin ] || { say "nestgate targets macOS (Apple Silicon)."; exit 1; }
[ "$(uname -m)" = arm64 ] || say "warning: this is not an Apple Silicon Mac; MLX models will not run."
command -v brew >/dev/null 2>&1 || { say "Homebrew is required: see https://brew.sh, then run ./install.sh again."; exit 1; }

for f in uv cloudflared; do
  if brew list --formula "$f" >/dev/null 2>&1 || command -v "$f" >/dev/null 2>&1; then say "ok  $f"
  else say "installing $f"; brew install "$f"; fi
done
if [ -d "/Applications/LM Studio.app" ] || [ -x "$HOME/.lmstudio/bin/lms" ]; then say "ok  LM Studio"
else say "installing LM Studio"; brew install --cask lm-studio; fi

BIN=$(brew --prefix)/bin
ln -sf "$ROOT/bin/nestgate" "$BIN/nestgate"
say "linked $BIN/nestgate -> $ROOT/bin/nestgate"

if [ ! -x "$HOME/.lmstudio/bin/lms" ]; then
  say ""
  say "one manual step: open LM Studio once (it sets up its CLI), then run:"
  say "  ~/.lmstudio/bin/lms bootstrap"
fi
say ""
say "next:  nestgate init"
