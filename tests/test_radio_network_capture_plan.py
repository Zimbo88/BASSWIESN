from basswiesn.app.services.catalogs import (
    RADIO_LOG_SSH_CLASSIFICATION_COMMANDS,
    RADIO_LOG_SSH_PLAN,
)


def _network_snapshot_commands() -> list[str]:
    markers = (
        "netstat -anup",
        "/proc/net/udp",
        'pidof "$name"',
        "/proc/net/snmp",
        "/proc/net/dev",
        "/sys/class/net/eth0/operstate",
    )
    return [command for command in RADIO_LOG_SSH_PLAN if any(marker in command for marker in markers)]


def test_radio_network_snapshot_can_attribute_udp_backlog_and_count_drops():
    commands = _network_snapshot_commands()

    assert len(commands) == 6
    assert any("netstat -anup" in command for command in commands)
    assert any("/proc/net/udp6" in command for command in commands)
    assert any(
        all(process in command for process in ("BoseApp", "UpnpSource", "STSCertified", "wpa_supplicant", "hostapd"))
        and 'pidof "$name"' in command
        and '"/proc/$pid/fd"' in command
        and "head -800" in command
        for command in commands
    )
    assert any("/proc/net/snmp" in command and "/proc/net/netstat" in command for command in commands)
    assert any(
        all(path in command for path in ("/proc/net/dev", "/proc/net/route", "/proc/net/wireless"))
        for command in commands
    )
    assert any(
        all(
            path in command
            for path in (
                "/sys/class/net/eth0/operstate",
                "/sys/class/net/eth0/carrier",
                "/sys/class/net/eth0/carrier_changes",
            )
        )
        for command in commands
    )


def test_radio_network_snapshot_is_bounded_read_only_and_not_classifier_input():
    commands = _network_snapshot_commands()
    forbidden = (
        " >",
        "tee ",
        "kill ",
        "reboot",
        "restart",
        "rm ",
        "ip link set",
        "ifconfig eth0 up",
        "ifconfig eth0 down",
    )

    for command in commands:
        assert " | head -" in command or " | tail -" in command
        assert not any(token in command for token in forbidden)
        assert command not in RADIO_LOG_SSH_CLASSIFICATION_COMMANDS
