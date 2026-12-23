#!/bin/sh
# Build SP2Link.dll against the game's own libraries and the installed BepInEx.
# Uses the C# compiler that ships with the .NET SDK; downloads nothing.
set -eu

HERE="$(cd "$(dirname "$0")" && pwd)"
GAME="${SP2_GAME_DIR:-$HOME/Library/Application Support/Steam/steamapps/common/SimplePlanes 2}"
MANAGED="$GAME/SimplePlanes 2.app/Contents/Resources/Data/Managed"
CORE="$GAME/BepInEx/core"

SDK_LINE="$(dotnet --list-sdks | tail -1)"
SDK_VERSION="${SDK_LINE%% *}"
SDK_ROOT="$(echo "$SDK_LINE" | sed -E 's/^[^[]*\[(.*)\]$/\1/')"
CSC="$SDK_ROOT/$SDK_VERSION/Roslyn/bincore/csc.dll"

for f in "$CSC" "$MANAGED/mscorlib.dll" "$MANAGED/UnityEngine.CoreModule.dll" "$CORE/BepInEx.dll"; do
    [ -f "$f" ] || { echo "Missing: $f" >&2; exit 1; }
done

mkdir -p "$HERE/bin"
dotnet "$CSC" -nologo -noconfig -nostdlib -target:library -optimize+ -deterministic -langversion:9 \
    -warnaserror+ -out:"$HERE/bin/SP2Link.dll" \
    -r:"$MANAGED/mscorlib.dll" \
    -r:"$MANAGED/System.dll" \
    -r:"$MANAGED/System.Core.dll" \
    -r:"$MANAGED/netstandard.dll" \
    -r:"$MANAGED/UnityEngine.dll" \
    -r:"$MANAGED/UnityEngine.CoreModule.dll" \
    -r:"$MANAGED/UnityEngine.ImageConversionModule.dll" \
    -r:"$MANAGED/UnityEngine.ScreenCaptureModule.dll" \
    -r:"$MANAGED/UnityEngine.PhysicsModule.dll" \
    -r:"$MANAGED/System.Xml.Linq.dll" \
    -r:"$MANAGED/System.Xml.dll" \
    -r:"$CORE/BepInEx.dll" \
    "$HERE"/*.cs

echo "Built $HERE/bin/SP2Link.dll"

# The Python package ships this file, so users never need to build it.
cp "$HERE/bin/SP2Link.dll" "$HERE/../src/simpleplanes2_mcp/SP2Link.dll"
