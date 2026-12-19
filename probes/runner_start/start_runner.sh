#!/bin/sh
# Start the WebDriverAgent test runner on the iPhone without Xcode.
# Uses Apple's own remoted tunnel on macOS (--native): no sudo, no new pairing.
# Keep this process running: the runner stops when it exits.
BUNDLE=${1:-ai.luka.gekai.WebDriverAgentRunner.xctrunner}
cd "$(dirname "$0")/../ax_service" && exec uv run pymobiledevice3 developer dvt xcuitest "$BUNDLE" --native
