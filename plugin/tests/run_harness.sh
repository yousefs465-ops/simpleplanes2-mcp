#!/bin/sh
# Build the plugin, then run the harness that tests it outside the game.
set -eu
HERE="$(cd "$(dirname "$0")" && pwd)"
GAME="${SP2_GAME_DIR:-$HOME/Library/Application Support/Steam/steamapps/common/SimplePlanes 2}"
"$HERE/../build.sh" >/dev/null
dotnet run --project "$HERE/harness" -v q \
    -p:PluginDll="$HERE/../bin/SP2Link.dll" \
    -p:GameManaged="$GAME/SimplePlanes 2.app/Contents/Resources/Data/Managed" \
    -p:BepInExCore="$GAME/BepInEx/core"
