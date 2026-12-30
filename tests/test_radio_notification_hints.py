import pytest

from basswiesn.app.services.radio_notifications import changes


def test_hints_deduplicate_and_ignore_untrusted_nested_values():
    assert changes(b'<updates deviceID="A"><volumeUpdated>99</volumeUpdated>'
                   b'<other><zoneUpdated/></other><nowSelectionUpdated/>'
                   b'<nowPlayingUpdated/><volumeUpdated/><errorNotification>private</errorNotification>'
                   b'</updates>', "a") == ("volume", "playback", "radio_error")
    assert changes('<updates deviceID="A"><unsupported/></updates>', "A") == ()


@pytest.mark.parametrize("payload", [
    "<updates/>", '<updates deviceID="B"/>', '<unrelated deviceID="A"/>',
    '<updates deviceID="A">', '<!DOCTYPE updates><updates deviceID="A"/>',
    '<updates deviceID="A">' + 'ö' * 33000 + '</updates>',
])
def test_unbound_frames_fail_closed(payload):
    with pytest.raises(ValueError):
        changes(payload, "A")
