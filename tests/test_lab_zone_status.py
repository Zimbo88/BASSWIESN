"""An unrelated topology is not evidence that the observed radio joined it."""
import pytest

from test_lab_observations import ID, PATH
from test_lab_observations import lab as lab
from test_lab_observations import rig as rig

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(("xml", "role"), [
    ("<zone/>", "solo"),
    (f'<zone master="{ID}"><member>{ID}</member></zone>', "solo"),
    (f'<zone master="{ID}"><member>B</member></zone>', "master"),
    (f'<zone master="B"><member>{ID.lower()}</member></zone>', "member"),
    ('<zone master="B"/>', None),
    ('<zone master="B"><member>C</member></zone>', None),
])
def test_zone_status_needs_explicit_membership(lab, xml, role):
    lab.raw["/netStats"] = OSError()
    lab.raw["/getZone"] = xml
    response = lab.web.post(PATH + "/observe", json={"confirm": True, "diagnostics": True})
    assert response.status_code == 200
    reading = response.json()
    assert reading["group"] == reading["display"]["role"] == role
    assert not lab.posts
