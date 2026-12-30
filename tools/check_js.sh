#!/usr/bin/env bash
set -Eeuo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
command -v node >/dev/null || { echo 'Node.js is required for the JavaScript gate.' >&2; exit 1; }
# Required entry points must not silently disappear from the recursive scan.
assets=basswiesn/app/static
required=(
  {app,remote,reboots}.js
  js/{translations,lab-workbench,firmware-lab,native-media,radio-watch,nas-compare,local-media-queue}.js
  js/{ma-player,room-favorites,provider-status,provider-observation,provider-audio-profiles}.mjs
  js/{media-shelf,shelf-library,shelf-player,qplay-lab,bmx-lab,local-descriptor,overview-reader}.mjs
  js/smart-{lab,diagnostics,timeline,announcement,stereo}.js
  js/{remote-playback,room-copy,easy-rooms}.mjs
  js/{dashboard-health,dashboard-health-view,main-remote,battery-patch-view}.mjs
  js/{listening-view,radio-health-panel,radio-health-view,radio-discovery}.mjs
  js/{setup-controller,setup-selection,setup-patch-choice,setup-completion,setup-job-view,setup-job-monitor}.mjs
  js/{schedule-panel,schedule-actions}.mjs
  js/{device-targets,device-directory,factory-reset,station-start,station-catalogue}.mjs
  js/{preset-panel,preset-actions,multiroom-controller,multiroom-plan,multiroom-view}.mjs
  js/{input-labels,locale-301,locale-302,locale-radio,accessibility,lab-learning,help-content,help}.js
)
for script in "${required[@]}"; do
  [[ -f "$assets/$script" && -s "$assets/$script" && ! -L "$assets/$script" ]] || {
    echo "Missing or invalid frontend asset: $script" >&2
    exit 1
  }
done

# pipefail propagates traversal and syntax failures. Bound Node concurrency
# even on large CI hosts and keep spaces in filenames intact.
find "$assets" tools -type f \( -name '*.js' -o -name '*.mjs' \) -print0 |
  xargs -0 -P 4 -n 1 node --check
node --experimental-vm-modules --test tests/test_browser_modules.mjs
node --test tests/test_lab_tools_*.mjs
node --test tests/js/*.test.mjs
