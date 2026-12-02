from basswiesn.app.services.standby_clock_recovery import (
    _classify_clock_readback,
    _parse_clock_enabled,
)


def test_clock_display_readback_confirms_configuration_not_visible_clock():
    assert _parse_clock_enabled(
        '<clockDisplay><clockConfig userEnable="true" /></clockDisplay>'
    ) is True
    assert _classify_clock_readback(
        readback_ok=True, readback_enabled=True
    ) == ("manual_verification_required", True, True)


def test_clock_display_explicit_false_is_a_readback_mismatch():
    assert _parse_clock_enabled(
        '<clockDisplay><clockConfig userEnable="false" /></clockDisplay>'
    ) is False
    assert _classify_clock_readback(
        readback_ok=True, readback_enabled=False
    ) == ("failed", False, False)


def test_unknown_or_failed_clock_readback_never_claims_restoration():
    assert _classify_clock_readback(
        readback_ok=True, readback_enabled=None
    ) == ("manual_verification_required", False, True)
    assert _classify_clock_readback(
        readback_ok=False, readback_enabled=None
    ) == ("failed", False, False)
