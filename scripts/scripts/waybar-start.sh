#!/usr/bin/env bash
# Keep the distro binary available; the local build fixes Hyprland 0.57 clicks.
set -e
# Check runtime dependencies too: system upgrades can invalidate this build.
if [ -x "$HOME/.local/libexec/waybar-hypr57" ] &&
   "$HOME/.local/libexec/waybar-hypr57" --version >/dev/null 2>&1; then
  exec "$HOME/.local/libexec/waybar-hypr57" "$@"
fi
exec /usr/bin/waybar "$@"
