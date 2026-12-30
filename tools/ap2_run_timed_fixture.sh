#!/usr/bin/env bash
# Opt-in container integration fixture. No published ports or household peers.
set -euo pipefail

if [[ ${1:-} == --run-isolated-audio && ( $# == 5 || $# == 7 ) ]]; then
  [[ $4 == buffered || $4 == realtime || ( ( $4 == group || $4 == join || $4 == mix || $4 == soak || $4 == pause ) && $5 == 2 ) ]]
  [[ $5 == 1 || $5 == 2 ]]
  if [[ $# == 7 ]]; then
    [[ $4 == buffered && $5 == 1 && ( $6 == --sample || $6 == --cold-sample ) && $7 == /* && -f $7 && ! -L $7 ]] || {
      printf '%s\n' 'Use buffered 1 --sample|--cold-sample /absolute/path/to/local.flac' >&2
      exit 2
    }
  fi
elif [[ ${1:-} != --run-isolated-fixture || $# -gt 2 ]]; then
  printf '%s\n' 'Usage: bash tools/ap2_run_timed_fixture.sh --run-isolated-fixture [linux/amd64|linux/arm64]' >&2
  printf '%s\n' '   or: bash tools/ap2_run_timed_fixture.sh --run-isolated-audio ARCH PATH_TO_CLIAIRPLAY buffered|realtime|group|join|mix|soak|pause 1|2' >&2
  printf '%s\n' '   optional after buffered 1: --sample /absolute/path/to/local.flac (6 s after calibration, requires FFmpeg)' >&2
  printf '%s\n' '                          or --cold-sample /absolute/path/to/local.flac (6 s at startup)' >&2
  exit 2
fi
unset DOCKER_CONTEXT DOCKER_TLS_VERIFY DOCKER_CERT_PATH
export DOCKER_HOST=unix:///var/run/docker.sock
cd -- "$(dirname -- "$0")/.."
fixture_python=${BASSWIESN_PYTHON:-python3}
fixture_arch=${2:-linux/amd64}
case "$fixture_arch" in
  linux/amd64)
    fixture_base=basswiesn-ap2-timed:lab-amd64-verified-volume-pause-20261202
    ;;
  linux/arm64)
    fixture_base=basswiesn-ap2-timed:lab-arm64-verified-volume-pause-20261202
    ;;
  *) printf '%s\n' 'Unsupported fixture architecture' >&2; exit 2 ;;
esac
fixture_base=${BASSWIESN_TIMED_FIXTURE_BASE:-$fixture_base}
# A trial must run from its own copy with all reviewed architecture pins.
# Never grant an alternate digest, or silently change the gain test on the
# standard receiver. The fixture has neither a real radio nor write access.
gain_probe=${BASSWIESN_AP2_FIXTURE_RADIO_VOLUME-0}
if [[ $gain_probe == 1 ]]; then
  [[ $1 == --run-isolated-audio && ( $4 == buffered || $4 == realtime ) ]]
  [[ -n ${BASSWIESN_TIMED_FIXTURE_BASE:-} ]]
fi
expected_base=$("$fixture_python" -c '
import sys
from basswiesn.app.services.airplay_bridge.runtime_contract import (
    RADIO_VOLUME_PATCH_SHA256, reviewed_runtime_artifact,
)
artifact = reviewed_runtime_artifact(sys.argv[1])
if sys.argv[2] != ("1" if artifact.backend_patch_sha256 == RADIO_VOLUME_PATCH_SHA256 else "0"):
    raise SystemExit("fixture volume mode does not match the reviewed backend")
print(artifact.image_digest)
' "$fixture_arch" "$gain_probe")
# Require the exact cached image; no fallback to a registry.
[[ $(docker image inspect "$fixture_base" --format '{{.Id}}') == "$expected_base" ]]

fixture_root=$(mktemp -d "${TMPDIR:-/tmp}/bw-ap2-timed.XXXXXXXX")
fixture_suffix=${fixture_root##*.}
context=$fixture_root/staged
runtime_tag=basswiesn-ap2-timed:fixture-runtime-${fixture_suffix,,}
fixture_tag=basswiesn-ap2-timed:fixture-${fixture_suffix,,}
fixture_network=
runtime_id=
fixture_id=
untag_own_build() {
  local tag=$1 expected=$2
  if [[ -n $expected && $(docker image inspect "$tag" --format '{{.Id}}') == "$expected" ]]; then
    docker image rm --no-prune "$tag" >/dev/null || printf 'Retained test tag: %s\n' "$tag" >&2
  fi
}
cleanup() {
  if [[ -n $fixture_network ]]; then
    docker network rm "$fixture_network" >/dev/null || true
  fi
  # Never prune shared base images or previously staged user tags.
  untag_own_build "$fixture_tag" "$fixture_id"
  untag_own_build "$runtime_tag" "$runtime_id"
  printf 'Private fixture build context: %s\n' "$fixture_root"
}
trap cleanup EXIT
"$fixture_python" -m tools.stage_timed_airplay_image --output "$context"
"$fixture_python" -m tools.ap2_stage_timed_fixture --context "$context" --architecture "$fixture_arch"
install -m 644 tests/fixtures/ap2-timed/Dockerfile "$context/Dockerfile.fixture"
# The classic local builder consumes the checked daemon image without a pull.
export DOCKER_BUILDKIT=0
runtime_id=$(docker build -q --platform "$fixture_arch" --pull=false --network none \
  --build-arg BASSWIESN_TIMED_BASE="$fixture_base" -t "$runtime_tag" "$context")
[[ $(docker image inspect "$runtime_tag" --format '{{.Id}}') == "$runtime_id" ]]
fixture_id=$(docker build -q --platform "$fixture_arch" --pull=false --network none -f "$context/Dockerfile.fixture" \
  --build-arg TIMED_TEST_IMAGE="$runtime_tag" -t "$fixture_tag" "$context")

if [[ $1 == --run-isolated-audio ]]; then
  "$fixture_python" tools/ap2_run_timed_audio.py "$fixture_id" "${@:3}"
  exit
fi

fixture_network=$(docker network create --internal --ipv6=false --subnet 10.77.240.0/29 \
  --opt com.docker.network.bridge.gateway_mode_ipv4=isolated \
  "bw-ap2-timed-fixture-$fixture_suffix")
[[ $(docker network inspect "$fixture_network" --format '{{.Internal}} {{.EnableIPv6}}') == 'true false' ]]

# Use the real supervisor synchronously so the test cannot sit in READY or
# leave an unattended advertisement. Tracebacks are synthetic-only diagnostics.
docker run --pull=never --rm --platform "$fixture_arch" --network "$fixture_network" --ip 10.77.240.2 \
  --read-only --cap-drop ALL --security-opt no-new-privileges:true --ipc private \
  --tmpfs /run/avahi-daemon:rw,nosuid,nodev,noexec,mode=0700,uid=10001,gid=10001 \
  --tmpfs /run/basswiesn-ap2:rw,nosuid,nodev,noexec,mode=0700,uid=10001,gid=10001 \
  --sysctl net.ipv4.ip_unprivileged_port_start=0 \
  --entrypoint /usr/bin/python3.12 "$fixture_id" -E -B -S -c '
from pathlib import Path
from secrets import token_hex
import subprocess
from basswiesn.app.services.airplay_bridge.timed_runtime_bundle import load_launch_bundle
from basswiesn.app.services.airplay_bridge.timed_provider import TimedBosePullProvider
from basswiesn.app.services.airplay_bridge.timed_provider_runtime import TimedProviderRuntime
from basswiesn.app.services.airplay_bridge.timed_runtime_supervisor import TimedRuntimeSupervisor

original_run = subprocess.run
last_probe_error = b""

def trace_fixture_probe(argv, *args, **kwargs):
    global last_probe_error
    result = original_run(argv, *args, **kwargs)
    if str(argv[0]) == "/usr/bin/gdbus" and result.returncode and result.stderr != last_probe_error:
        last_probe_error = result.stderr
        print("Synthetic mDNS probe:", last_probe_error[:500].decode(errors="replace"), flush=True)
    return result

subprocess.run = trace_fixture_probe
s = load_launch_bundle(Path("/run/basswiesn-ap2-config/activation.json"), activation_nonce=token_hex(16))
providers = {
    r.instance_id: TimedProviderRuntime(
        TimedBosePullProvider(instance_id=r.instance_id),
        backend_socket=r.backend_socket,
        backend_uid=10001,
        provider_host=r.provider_host,
        provider_port=r.provider_port,
        expected_apserver_ips=frozenset({r.radio_ip}),
        receiver_only=True,
    ) for r in s.receivers
}
supervisor = TimedRuntimeSupervisor.real(s, provider_runtimes=providers)
ready = supervisor.start()
try:
    assert ready["state"] == "READY" and len(ready["receivers"]) == 2
    assert ready["radio_writes"] == 0 and ready["hardware_validation"] == "NOT_RUN"
    print("READY (two receiver processes, no radio writes)", flush=True)
finally:
    stopped = supervisor.stop()
assert stopped["state"] == "STOPPED"
assert not supervisor.lock_path.exists()
print("STOPPED (both receiver processes and their runtime resources)", flush=True)
'
