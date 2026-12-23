#!/bin/sh
# Starts the Talkies on this computer as an MCP server, wherever it was installed: Claude Code
# opened from the Dock or an app grid doesn't have the shell's PATH.

for talkies in "$(command -v talkies)" "$HOME/.local/bin/talkies" /usr/bin/talkies; do
  if [ -x "$talkies" ]; then
    exec "$talkies" mcp
  fi
done

# The Mac app from the disk image carries its own Python and puts no command on the PATH.
for app in /Applications/Talkies.app "$HOME/Applications/Talkies.app"; do
  for python in "$app"/Contents/Resources/python/bin/python3.[0-9]*; do
    case "$python" in *-config) continue ;; esac
    if [ -x "$python" ]; then
      exec "$python" -IB -m talkies mcp
    fi
  done
done

echo "Talkies isn't installed on this computer: https://github.com/hmishra2250/talkies#install" >&2
exit 127
