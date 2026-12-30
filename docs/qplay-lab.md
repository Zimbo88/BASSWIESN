# QPlay service descriptions · LAB

Open **Media/NAS → QPlay · Inspect queue features** in LAB mode and
choose a saved QPlay service description (UTF-8 XML, at most 32 KiB).
The browser reads it locally. Closing the panel or leaving the view
clears the result. No XML is uploaded or stored. This does not discover
radios, log in, send requests or put anything in a queue.

The view compares the declared argument names, order, directions, state
variable references and types against the observed service profile:

| Question | Declaration | What it cannot establish |
|---|---|---|
| Can a client ask for the track count? | `GetTracksCount` | Actual queue length |
| Can it ask for capacity? | `GetMaxTracks` | Any numeric limit |
| Is track information described? | `GetTracksInfo` | Availability or content of a particular title |
| Are queue changes described? | `InsertTracks`, `RemoveTracks`, `SetTracksInfo` | Authorization or successful changes |

**Matches** means the signature matches, **differs** means the name
exists but the expected parameters do not match, and **not listed**
applies to this file only. Duplicate or malformed descriptions, unrelated
services, DTDs, entity references and processing instructions are rejected.
Do not enter credentials or session data. No authentication is tested.

This is static evidence: matching XML in firmware images does not mean
the service is enabled at runtime. QPlay is independent of the
[browser audio shelf](media-shelf.md) and its BMX preview.

Offline regression: `.venv/bin/python -m pytest -q tests/test_qplay_browser.py`.
