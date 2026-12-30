# Battery, Bluetooth and remote controls · LAB

Open **LAB → Radio inspector**. To diagnose a saved capture, expand **Battery,
remote and Bluetooth · saved history**. You do not need to select a radio.
The two live checks only appear after **Load saved radios** and a room
selection. They never pair, unpair, change the source or send keys.

## Is the Portable losing power?

Paste records from **one radio**, oldest first. Supply one complete XML
document or native log entry per line; a single formatted XML document is
also accepted. Remove private data first. **Inspect history** sends the text
to your BASSWIESN server. It does not read anything from a radio. Clear the
input when done. Appending another record and running again recomputes the
history; there is no background job, saved session or battery polling.

Try these synthetic records:

```xml
<powerManagementResponse><powerState>FullPower</powerState><battery capable="true" present="true" runningOnBattery="true" percentCharge="56"><faults/></battery></powerManagementResponse>
<powerManagementResponse><powerState>FullPower</powerState><battery capable="true" present="true" runningOnBattery="true" percentCharge="53"><faults><fault>BatteryCommError</fault></faults></battery></powerManagementResponse>
<powerManagementResponse><powerState>NetworkStandby</powerState><battery capable="true" present="true" runningOnBattery="false" percentCharge="54"/></powerManagementResponse>
```

The first two readings differ by **−3 percentage points**. A communication
fault makes a percentage less trustworthy. The third reading starts a new
comparison segment because the power source changed. External power
does not establish that the pack is charging. Missing or invalid charge,
unknown supply, absent battery and unsupported battery break the comparison.
The inspector uses input order, not elapsed time. It does not estimate
battery health, discharge rate, remaining time or temperature in degrees.

A missing fault list is not an empty list. A reported audio block can explain
silence; an adjacent change of power source does not establish cause. Check
amplifier messages separately. Known native power events also count towards
source changes. A **format match only** identifies a message pattern from
firmware without an independently observed hardware sample for that pattern.

### What a battery software check tells you

The Portable profile (Taigan, SCM, product 0x0925) defines separate conditions
for communication loss, temperature, overvoltage, precharge, critical faults
and blocked audio. A raw gauge value is not necessarily a condition code.
Keep the original warnings visible. A normal charge reading does not clear
a fault or rule out a brief power interruption.

The stock monitor, a legacy modification and the later LAB revision are
distinct software versions. A check for one revision can leave another
unidentified. The monitor and the display application can also differ
independently. A matching software version, a manufacturer name or two
matching charge readings cannot establish pack compatibility, safe charging
or correct warning behaviour. An unknown result is not a recommendation
to modify the radio.

## Is a phone actually playing?

**Inspect Bluetooth** checks the selected room's identity, reads the player,
checks the [optional pairing count](firmware-lab.md#verification-boundary),
then reads the player and identity again. A
change of peer, source, account or player state invalidates the combined
interpretation. The experimental pairing count may be absent on some models.
Its absence alone does not mean there are no pairings. Generic radio log
captures skip this endpoint; the manual check still shows the selected
source and playback even when the counter is unavailable.

| Observation | Interpretation |
| --- | --- |
| Stored pairings, other source selected | No claim about background connections. |
| Bluetooth selected, connected, paused | Check the phone, not the pairing list. |
| Bluetooth selected, playing but disconnected | Conflicting readings. Wait for a stable selection and check again. |
| Bluetooth connected and playing | This is player state, not measured sound. Check both volumes and mute. |

The server does not return the Bluetooth address, peer name, source account
or track. This check is separate from the existing stereo channel view.

## Is the hardware remote working?

**Inspect hardware remote** compares a Lightswitch capability with the
component record in two identity reads. A placeholder can have an empty
serial number even on a capable model. A populated record proves neither a
working battery nor reception of the last press. Only a yes/no indicator is
returned for a stable record, never the number itself.

These synthetic records illustrate the saved-history parser, **not** a
procedure for sending keys. The sender field can occur in an API request
and does not prove a physical action.

```xml
<key state="press" sender="IrRemote">PRESET_1</key>
<key state="release" sender="IrRemote">PRESET_1</key>
<updates><err name="LIGHTSWITCH_PAIRING_FAILED_ERROR" value="2007"/></updates>
```

A release must match both sender and key. A repeat is not a new press.
A timeout or second press can leave an incomplete pair. Gaps in the capture
are also possible. Only IrRemote, LightswitchRemote and BoselinkRemote are
counted. An infrared event and a Lightswitch pairing failure concern
different paths. The latter is not evidence that the infrared receiver failed.

## What the 27.0.6 firmware describes

The following are static findings for the profiles examined, not proof of
playback or permission to write.

| Feature | Evidence and limit |
| --- | --- |
| Physical presets | The web and service key lists name `PRESET_1` through `PRESET_6`. No second physical bank was established. [Shortcuts 7–12](room-favorites.md) live in BASSWIESN. |
| Spotify presets | A service-specific preset record and playback request exist. They do not establish that a URI alone can recall a preset or that an account works today. Check [service and player observations](provider-observation.md) separately. |
| USB | Port detection and log export are distinct from audio input. Neither establishes a native USB music library or playback source. |
| Stereo | SoundTouch 10 (Rhino, SM2) has an application flag and both left and right DSP profiles. The Portable audio configuration sets the pairing flag but names neither channel profile. The flag is off for SoundTouch 20 (Spotty) and 30 (Mojo). |

For an [existing stereo pair](firmware-expansion.md#inspect-a-stereo-pair),
compare both radios' group and channel reports. A SoundTouch Zone does not
prove left/right separation. Pair creation and audible channel assignment
are not established by these findings.

## Boundaries and verification

- The local LAB endpoint is `POST /api/lab/firmware/accessory-history` with
  JSON field `text`. Limits: 256 KiB UTF-8, 10,000 input lines, 16 KiB per
  XML record and 512 matches. Unsupported records are counted as skipped.
  Broken XML records, conflicting device IDs and over-limit input are
  rejected. Records without an ID cannot be attributed independently.
- For live routes see the [radio inspector](firmware-lab.md). Both checks
  require explicit confirmation and the saved device policy. No SSH, pairing
  file, power management endpoint or automatic retry is involved.
- Software tests use a simulated client and browser-to-server loopback.
  **Manual acceptance required** on each intended radio profile: compare
  the readings to a known idle and playing Bluetooth selection, check the
  actual remote capability, and compare a saved Portable capture to its
  original records. Confirm unchanged source, volume and pairings. Do not
  treat missing evidence as a pass.
