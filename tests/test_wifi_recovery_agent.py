"""Exercise the worker and its cleanup process against a synthetic CLI.

Set BASSWIESN_WIFI_QEMU=1 to run exactly the same scenarios on a static ARM build.
"""

from __future__ import annotations

import os
import signal
import socket
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event
from time import monotonic, sleep

import pytest

pytestmark = pytest.mark.integration
SOURCE = Path(__file__).resolve().parents[1] / "modules/radio-patches/wifi/wifi_agent.c"
ARM = os.environ.get("BASSWIESN_WIFI_QEMU") == "1"
FULL_TIMING = os.environ.get("BASSWIESN_WIFI_FULL_TIMING") == "1"
DISABLE = "airplay disable profile manager"
ENABLE = "airplay enable profile manager"
STATE = "airplay get connection state"
CANARY = "PRIVATE_FRAME_DO_NOT_LOG"
OK = "->OK\r\n->"

# Link observations only: the radio CLI does not identify a router channel.
# A short gap on each of several switches must never become one long loss.
BEFORE = {
    "split_loss": ("lost",) * 16 + ("dhcp",) + ("lost",) * 11 + ("static", "end"),
    "switch_burst": ("lost", "lost", "dhcp", "lost", "lost", "static", "end"),
    "interrupted_join": ("lost", "joining", "lost", "lost", "lost", "lost", "end"),
    "stale_ip": ("lost", "stale", "lost", "lost", "lost", "end"),
    "new_baseline": ("lost", "joining", "lost", "static", "no_address"),
    "profile_drift": ("lost", "new_profile"),
}
AFTER = {
    "unstable_join": ("dhcp", "joining", "static", "dhcp"),
    "post_profile_drift": ("dhcp", "new_profile"),
}


@pytest.fixture(scope="module")
def agent(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_agent(tmp_path_factory, full_timing=False)


def build_agent(tmp_path_factory: pytest.TempPathFactory, *, full_timing: bool) -> Path:
    binary = tmp_path_factory.mktemp("wifi-worker") / "agent"
    # Even a regression in the fixture transport must not reach a real CLI.
    guard = """
        #include <stdlib.h>
        #include <sys/socket.h>
        #include <unistd.h>
        int __real_fsync(int);
        int __wrap_fsync(int fd) {
            int rc = __real_fsync(fd);
            if (getenv("BW_FIXTURE_SLOW_LEDGER")) usleep(550000);
            return rc;
        }
        int __real_socket(int, int, int);
        int __wrap_socket(int family, int type, int protocol) {
            if (family != AF_UNIX) abort();
            return __real_socket(family, type, protocol);
        }
    """
    subprocess.run(
        [
            *(["arm-linux-gnueabihf-gcc", "-static"] if ARM else ["gcc"]),
            "-std=c11",
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-DBW_WIFI_FIXTURE",
            *(["-DBW_WIFI_FULL_TIMING"] if full_timing else []),
            "-D_DEFAULT_SOURCE",
            "-Wl,--wrap=socket",
            "-Wl,--wrap=fsync",
            str(SOURCE),
            "-x",
            "c",
            "-",
            "-o",
            str(binary),
        ],
        check=True,
        text=True,
        input=guard,
        timeout=30,
    )
    return binary


@dataclass
class RadioPeer:
    case: str
    async_on: bool = False
    samples: int = 0
    readbacks: int = 0
    loss_started: float | None = None
    commands: list[str] = field(default_factory=list)

    @property
    def actions(self) -> list[str]:
        return [c for c in self.commands if c in {DISABLE, ENABLE}]

    def reply(self, command: str, worker: subprocess.Popen[str]) -> str:
        self.commands.append(command)
        if command == "airplay async":
            return f"->airplay async is {'on' if self.async_on else 'off'}\r\n{OK}"
        if command in {"airplay async on", "airplay async off"}:
            enable = command.endswith(" on")
            self.async_on = enable or self.case == "cleanup_diverged"
            return f"{'Enabling' if enable else 'Disabling'} airplay async\r\n{OK}"
        if command == DISABLE:
            assert Path("recovery-used").is_file(), "attempt must be recorded before dispatch"
            # The C fixture measures a 250 ms loss window in integer milliseconds.
            assert self.loss_started is not None and monotonic() - self.loss_started >= 0.249
            if self.case == "worker_exit":
                worker.kill()  # only this fixture child; its cleanup process must survive
            if self.case == "unknown_ack":
                return "->UNKNOWN\r\n->"
            return OK
        if command == ENABLE:
            if self.case == "stop_after_write":
                Path("stop-request").touch()
            return OK
        if command == STATE:
            self.samples += 1
            if ENABLE in self.commands:
                self.readbacks += 1
            # Keep blocked cases bounded, but allow much more than the fixture grace period.
            if self.samples == 7 and self.case in {
                "transient",
                "no_baseline",
                "setup",
                "wired",
                "auth",
                "auth_then_loss",
                "observe",
                "no_profile",
            }:
                Path("stop-request").touch()
            if self.case == "stop" and self.samples == 3:
                Path("stop-request").touch()

        # Two clean initial samples, then a loss. A manager acknowledgement alone
        # must not be enough: some cases never regain a usable link.
        connected = self.samples <= 2 and self.case != "no_baseline"
        if self.case == "transient" and self.samples >= 4:
            connected = True
        # Two initial samples and three disconnected samples. The radio has
        # rejoined on its own by the immediate pre-dispatch readback.
        if self.case == "precommit_rejoin" and self.samples >= 6:
            connected = True
        if self.readbacks:
            connected = self.case != "stuck" and (self.case != "flap" or self.readbacks == 1)
        observation = ""
        if self.readbacks and self.case in AFTER:
            sequence = AFTER[self.case]
            observation = sequence[min(self.readbacks, len(sequence)) - 1]
        elif not self.readbacks and self.samples > 2 and self.case in BEFORE:
            sequence = BEFORE[self.case]
            observation = sequence[min(self.samples - 2, len(sequence)) - 1]
        if observation:
            connected = observation in {"dhcp", "static"}
            if command == STATE:
                if observation == "end":
                    Path("stop-request").touch()
                if connected or observation in {"joining", "stale"}:
                    self.loss_started = None
        if command == STATE and self.loss_started is None and not connected:
            if observation not in {"joining", "stale"}:
                self.loss_started = monotonic()
        fault = self.case if not connected else ""
        if self.case == "auth_then_loss" and self.samples == 3:
            fault = "auth"
        if command == "airplay get rssi level":
            return "-><BCO OUTPUT RSSI Band>\nRSSI_LQ_GOOD_52_TO_37\n</BCO OUTPUT RSSI Band>\n\n->OK\n->"
        if command == "getpdo WiFiSetupActive":
            if self.case == "unknown_pdo":
                return f"->{CANARY}\r\n{OK}"
            return f"->{int(fault == 'setup')}\r\n{OK}"
        if command == "getpdo NetworkConnectionType":
            if self.case == "stop_last_probe":
                Path("stop-request").touch()
            return f"->{1 if fault == 'wired' else 2}\r\n{OK}"
        if self.case == "slow_rejoin" and self.readbacks == 2 and command in {
            STATE, "airplay get connection type", "airplay get ip status",
        }:
            # Each individual field arrives before its 300 ms deadline,
            # but together they exceed the 500 ms freshness budget.
            sleep(0.14)
        ip = "DHCP_IP_ADDRESS_ASSIGNED" if connected else "SSID_NOT_FOUND"
        ip = {"static": "STATIC_IP_ADDRESS_ASSIGNED", "stale": "DHCP_IP_ADDRESS_ASSIGNED",
              "no_address": "NO_IP_ADDRESS_ASSIGNED"}.get(observation, ip)
        tag, value = {
            STATE: (
                "Network Connnection State",
                "NETWORK_CONNECTED_STATE" if connected else "NETWORK_DISCONNECTED_STATE",
            ),
            "airplay get connection type": (
                "Network Connnection Type",
                "WIFI_CONNECTION" if connected else "NO_CONNECTION",
            ),
            "airplay get ip status": (
                "IP Address Status",
                "AUTHENTICATION_FAILED" if fault == "auth" else ip,
            ),
            "airplay get profile count": ("Wifi Profile Count", "0" if fault == "no_profile" else "1"),
        }[command]
        if command == STATE and observation == "joining":
            value = "NETWORK_RECONNECTING_STATE"
        if command == "airplay get profile count" and observation == "new_profile":
            value = "2"
        frame = f"->OK\r\n<BCO OUTPUT {tag}>\r\n{value}\r\n</BCO OUTPUT {tag}>\r\n->"
        if self.case == "duplicate" or (self.case == "bad_readback" and self.readbacks):
            return frame + frame
        if self.case == "nul":
            return frame.replace(value, value + "\0" + CANARY)
        if self.case == "incomplete" and command == STATE:
            return frame.split("</BCO")[0]
        if self.case == "ack_only" and command == STATE:
            return OK
        if self.case == "conflict" and command == STATE:
            return "->ERROR\n" + frame
        return frame

    def serve(self, server: socket.socket, worker: subprocess.Popen[str], stop: Event) -> None:
        server.settimeout(0.05)
        while not stop.is_set():
            try:
                client, _ = server.accept()
            except TimeoutError:
                continue
            with client, client.makefile("rb") as lines:
                # With the real timers the worker sleeps five seconds between
                # queries. This peer must not close just as the interval ends.
                client.settimeout(10 if FULL_TIMING else 5)
                try:
                    client.sendall(b"->")
                    for line in lines:
                        assert line.endswith(b"\r\n")
                        command = line[:-2].decode("ascii")
                        data = self.reply(command, worker).encode("ascii")
                        if ((self.case == "lost_diagnostic" and command == STATE and self.samples == 4)
                                or (self.case == "lost_disable" and command == DISABLE)
                                or (self.case == "lost_confirmation" and command == STATE and self.readbacks == 2)):
                            # Drop this CLI connection mid-response. The guardian
                            # must be able to connect independently for cleanup.
                            client.sendall(data[:3])
                            client.shutdown(socket.SHUT_RDWR)
                            break
                        client.sendall(data[:9])
                        client.sendall(data[9:])
                except (BrokenPipeError, ConnectionResetError):
                    continue


@pytest.fixture
def radio_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # A relative socket name works even when pytest's temporary path exceeds sun_path.
    monkeypatch.chdir(tmp_path)


def simulate(binary: Path, case: str, mode: str = "--recover-once", *, timeout: int = 14) -> tuple[RadioPeer, int, str]:
    peer = RadioPeer(case, async_on=case == "busy")
    stop = Event()
    with socket.socket(socket.AF_UNIX) as server, ThreadPoolExecutor(max_workers=1) as pool:
        server.bind("cli.sock")
        server.listen()
        with subprocess.Popen(
            [*(["qemu-arm"] if ARM else []), str(binary), mode],
            env={**os.environ, "BW_FIXTURE_SLOW_LEDGER": "1"} if case == "slow_ledger" else None,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        ) as worker:
            task = pool.submit(peer.serve, server, worker, stop)
            try:
                output, _ = worker.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                worker.kill()
                raise
            finally:
                stop.set()
                task.result(timeout=6)
    assert CANARY not in output
    assert peer.async_on == (case in {"busy", "cleanup_diverged"}), output
    assert peer.commands.count(DISABLE) <= 1
    return peer, worker.returncode, output


@pytest.mark.usefixtures("radio_dir")
class TestWifiAgent:
    @pytest.mark.parametrize(("case", "event"), [
        ("lost_diagnostic", "UNKNOWN_INCOMPLETE_EVIDENCE_NO_ACTION"),
        ("lost_disable", "DISABLE_UNCONFIRMED_GUARD_REQUIRED"),
        ("lost_confirmation", "POST_WRITE_READBACK_UNKNOWN"),
    ])
    def test_interrupted_cli_does_not_repeat_a_cycle(self, agent: Path, case: str, event: str) -> None:
        peer, code, output = simulate(agent, case)
        assert code != 0 and event in output, output
        assert "LINK_RECOVERED" not in output and "ASYNC_RESTORED_OFF" in output
        consumed = case != "lost_diagnostic"
        assert peer.actions == ([DISABLE, ENABLE] if consumed else [])
        assert Path("recovery-used").exists() is consumed
        if case == "lost_disable":
            assert "GUARD_ENABLE_ACK_LINK_UNVERIFIED" in output
        if case == "lost_confirmation":
            assert peer.readbacks == 2

    @pytest.mark.parametrize("sustained", [True, False], ids=["sustained", "split"])
    def test_loss_timing_from_worker_events(
        self, agent: Path, tmp_path_factory: pytest.TempPathFactory, sustained: bool,
    ) -> None:
        # Opt into the unscaled production timers without changing the Unix
        # transport, test paths or socket-family guard.
        binary = build_agent(tmp_path_factory, full_timing=True) if FULL_TIMING else agent
        grace = 120000 if FULL_TIMING else 250
        case = "recover" if sustained else ("split_loss" if FULL_TIMING else "switch_burst")
        peer, code, output = simulate(binary, case, timeout=210 if FULL_TIMING else 14)

        def times(label: str) -> list[int]:
            return [int(line.split()[0]) for line in output.splitlines() if line.endswith(" " + label)]

        losses = times("WIFI_DISCONNECTED_CANDIDATE")
        assert losses[-1] - losses[0] >= grace, output
        starts = times("PROFILE_MANAGER_CYCLE_STARTED")
        if sustained:
            assert code == 0 and peer.actions == [DISABLE, ENABLE], output
            assert len(starts) == 1 and starts[0] >= losses[0] + grace, output
            restored = times("LINK_RECOVERED_PLAYBACK_NOT_VERIFIED")
            assert len(restored) == 1 and restored[0] >= starts[0] + (10000 if FULL_TIMING else 80)
        else:
            assert code != 0 and not starts and not peer.actions, output
            assert len(times("NATIVE_REJOIN_NO_ACTION")) == 2, output
            assert not Path("recovery-used").exists()

    @pytest.mark.parametrize("case", ["switch_burst", "stale_ip", "interrupted_join"])
    def test_separate_losses_do_not_share_a_grace_period(self, agent: Path, case: str) -> None:
        peer, code, output = simulate(agent, case)
        assert code != 0 and not peer.actions, output
        assert not Path("recovery-used").exists()
        assert peer.samples == 2 + len(BEFORE[case])
        if case == "switch_burst":
            assert output.count("NATIVE_REJOIN_NO_ACTION") == 2
        else:
            assert "STATE_INELIGIBLE_NO_ACTION" in output

    def test_fresh_baseline_can_arm_a_new_full_loss_window(self, agent: Path) -> None:
        peer, code, output = simulate(agent, "new_baseline")
        # The fixture checks the entire grace period starting at the new
        # loss, not the one before the association attempt.
        assert code == 0 and peer.actions == [DISABLE, ENABLE], output
        assert peer.readbacks == 2 and "LINK_RECOVERED_PLAYBACK_NOT_VERIFIED" in output

    def test_reconnecting_between_good_samples_requires_two_fresh_ones(self, agent: Path) -> None:
        peer, code, output = simulate(agent, "unstable_join")
        assert code == 0 and peer.actions == [DISABLE, ENABLE], output
        assert peer.readbacks == 4, output

    @pytest.mark.parametrize("case", ["profile_drift", "post_profile_drift"])
    def test_profile_count_change_invalidates_the_trial(self, agent: Path, case: str) -> None:
        peer, code, output = simulate(agent, case)
        assert code != 0 and "NETWORK_POLICY_CHANGED_STOP" in output, output
        assert "LINK_RECOVERED" not in output
        after = case == "post_profile_drift"
        assert peer.actions == ([DISABLE, ENABLE] if after else [])
        assert Path("recovery-used").exists() is after

    def test_stop_during_last_probe_field_cancels_authorization(self, agent: Path) -> None:
        peer, code, output = simulate(agent, "stop_last_probe", "--probe")
        assert code != 0 and not peer.actions, output
        assert "WIFI_LINK_READBACK_CONNECTED" not in output
        assert "ASYNC_RESTORED_OFF" in output

    def test_slow_marker_sync_invalidates_last_observation(self, agent: Path) -> None:
        peer, code, output = simulate(agent, "slow_ledger")
        assert code != 0 and not peer.actions, output
        assert Path("recovery-used").is_file()
        assert "PRECONDITION_CHANGED_NO_ACTION" in output

    def test_long_readback_gap_cannot_confirm_link(self, agent: Path) -> None:
        peer, code, output = simulate(agent, "slow_rejoin")
        assert code != 0 and peer.actions == [DISABLE, ENABLE], output
        assert peer.readbacks == 2 and "LINK_RECOVERED" not in output
        assert "POST_WRITE_READBACK_UNKNOWN" in output

    def test_selftest_never_connects(self, agent: Path) -> None:
        peer, code, output = simulate(agent, "selftest", "--selftest")
        assert code == 0 and not peer.commands, output
        assert not Path("recovery-used").exists()

    def test_successful_probe_is_read_only_for_the_profile_manager(self, agent: Path) -> None:
        peer, code, output = simulate(agent, "probe", "--probe")
        assert code == 0 and peer.samples == 1, output
        assert not peer.actions and not Path("recovery-used").exists()
        assert "LINK_RECOVERED" not in output

    def test_cleanup_requires_readback_not_only_disable_ack(self, agent: Path) -> None:
        peer, code, output = simulate(agent, "cleanup_diverged", "--probe")
        assert code != 0 and not peer.actions, output
        assert "airplay async off" in peer.commands and peer.commands[-1] == "airplay async"

    def test_loss_then_verified_recovery(self, agent: Path) -> None:
        peer, code, output = simulate(agent, "recover")
        assert code == 0, output
        assert peer.actions == [DISABLE, ENABLE]
        assert peer.readbacks >= 2
        assert "LINK_RECOVERED_PLAYBACK_NOT_VERIFIED" in output

    def test_native_rejoin_during_final_check_cancels_write(self, agent: Path) -> None:
        peer, code, output = simulate(agent, "precommit_rejoin")
        assert code != 0 and not peer.actions, output
        assert "PRECONDITION_CHANGED_NO_ACTION" in output
        assert not Path("recovery-used").exists()

    def test_ambiguous_post_write_evidence_stops_with_attempt_consumed(self, agent: Path) -> None:
        peer, code, output = simulate(agent, "bad_readback")
        assert code != 0 and peer.actions == [DISABLE, ENABLE], output
        assert "POST_WRITE_READBACK_UNKNOWN" in output and "LINK_RECOVERED" not in output
        assert Path("recovery-used").is_file()

    @pytest.mark.parametrize("case", ["stuck", "flap"])
    def test_ack_or_one_good_sample_is_not_success(self, agent: Path, case: str) -> None:
        peer, code, output = simulate(agent, case)
        assert code != 0, output
        assert peer.actions == [DISABLE, ENABLE]
        assert peer.readbacks >= 2
        assert "LINK_RECOVERED" not in output

    @pytest.mark.parametrize(
        "case",
        [
            "transient",
            "no_baseline",
            "wired",
            "auth",
            "auth_then_loss",
            "setup",
            "no_profile",
            "stop",
            "observe",
        ],
    )
    def test_ineligible_loss_never_cycles(self, agent: Path, case: str) -> None:
        peer, code, output = simulate(agent, case, "--observe" if case == "observe" else "--recover-once")
        assert not peer.actions, output
        assert peer.samples >= (1 if case == "no_baseline" else 3), output
        assert not Path("recovery-used").exists()
        assert "LINK_RECOVERED" not in output
        if case == "no_baseline":
            assert code != 0 and "HEALTHY_BASELINE_REQUIRED" in output
        if case == "transient":
            assert "NATIVE_REJOIN_NO_ACTION" in output

    @pytest.mark.parametrize("case", ["busy", "duplicate", "nul", "unknown_pdo", "incomplete", "ack_only", "conflict"])
    def test_invalid_probe_fails_closed(self, agent: Path, case: str) -> None:
        peer, code, output = simulate(agent, case, "--probe")
        assert code != 0 and not peer.actions, output
        if case == "busy":
            assert peer.commands == ["airplay async"]
        if case in {"incomplete", "ack_only"}:
            assert "RSSI_FRAME_PRESENT_LINK_UNKNOWN" in output
            assert "getpdo NetworkConnectionType" in peer.commands
            assert "EVIDENCE_CONNECTION_STATE_INVALID" in output
            assert (
                "CLI_ACK_WITHOUT_FRAME" if case == "ack_only" else "CLI_INCOMPLETE_OR_OTHER_FRAME"
            ) in output

    def test_prior_attempt_is_not_replayed(self, agent: Path) -> None:
        ledger = Path("recovery-used")
        ledger.write_bytes(b"already used")
        peer, code, output = simulate(agent, "recover")
        assert code != 0 and not peer.actions, output
        assert ledger.read_bytes() == b"already used"

    @pytest.mark.parametrize("case", ["unknown_ack", "worker_exit", "stop_after_write"])
    def test_interruption_restores_manager_without_repeating_disable(
        self,
        agent: Path,
        case: str,
    ) -> None:
        peer, code, output = simulate(agent, case)
        assert code != 0, output
        assert peer.actions == [DISABLE, ENABLE]
        assert "LINK_RECOVERED" not in output
        if case == "worker_exit":
            assert code == -signal.SIGKILL
