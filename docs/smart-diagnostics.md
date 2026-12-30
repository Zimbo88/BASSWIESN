# LAB · Inspect a saved radio report

Paste **one** saved XML document into **Inspect a saved radio report**
(*Gespeicherte Radiomeldung prüfen*). Remove identifiers and credentials first.
**Inspect XML** sends the sample to your BASSWIESN server, not to the radio.
The panel does not poll, store the document or associate it with the selected
room. A saved report does not establish a current fault or its cause.

Try these synthetic samples separately:

```xml
<powerManagementResponse>
  <battery>
    <percentCharge>94</percentCharge>
    <runningOnBattery>false</runningOnBattery>
    <faults><fault>TempOutOfRange</fault><fault>AudioDisabled</fault></faults>
  </battery>
</powerManagementResponse>
```

High charge does not rule out an audio block. The Portable fault list can
also report `Precharge`, `Failed`, `CannotCharge`, `VoltageTooHigh` and
`BatteryCommError`. Repeated codes appear once. A missing list differs from
an explicitly empty one. Neither establishes battery health.

```xml
<criticalErrorUpdate><criticalError type="ERROR_AMP_FAULT"/></criticalErrorUpdate>
```

An amplifier fault can explain missing sound without proving a permanent
defect. Only the structured event type counts. No description is interpreted
or returned. The event is not a command or an instruction to query a device.

```xml
<soundTouchConfigurationStatus status="SOUNDTOUCH_CONFIGURING"/>
```

Setup can be in progress, configured or not configured. A saved
`updates → soundTouchConfigurationUpdated → soundTouchConfigurationStatus`
envelope is also accepted. This does not verify connectivity or initiate setup.

```xml
<clockDisplay><clockConfig userEnable="true" brightnessLevel="0"/></clockDisplay>
```

Brightness zero can leave an enabled standby clock dark. Missing or invalid
brightness stays unknown. No setting is changed, including a deliberate zero.

The LAB API takes `POST /api/lab/smart/diagnostics` with JSON
`{"xml":"<clockConfig brightnessLevel=\"0\"/>"}` (XML up to 16 KiB UTF-8).
Results contain `source: saved_xml`, a diagnostic kind, allowlisted codes and
bounded values only. Unrecognized values do not fall back to a healthy state.
Unsafe XML declarations, ambiguous duplicate fields and unrelated documents
are rejected. XML mappings are software-tested, not hardware acceptance.
