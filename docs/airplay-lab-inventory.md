# AirPlay 2 LAB · Receiver inventory

This optional, offline CLI saves **identities**, not permission to broadcast
or play. It previews one stable `AP2 <radio name>` per selected radio. It
does not start a listener, reserve an address, test Apple pairing, open radio
connections or change the app database. The result always says
`LAB_INVENTORY_ONLY` and `advertised: false`.

## Create once and check later

Run from the source checkout as the unprivileged user who will maintain the
inventory. The configured local SQLite database must already exist and the
operator must have selected LAB. Use a separate **empty 0700 directory**
outside the project and app data. Use absolute paths without symlinks.
Replace the example IDs with the stable radio IDs from your catalog. The
receiver address must be reserved separately for this purpose, not the
server, speaker or a protected address. Availability is not probed.

```sh
python -m tools.airplay_lab_inventory --initialize \
  --inventory-dir /absolute/private/ap2 --receiver-address 10.77.0.72 \
  --device-id AA11BB22CC33 --device-id AB11BB22CC33
```

Save the returned `revision` separately. Back up the private inventory file
in protected storage. **Never send it in a support bundle.** To check it,
replace `RECORDED_REVISION` with that original value:

```sh
python -m tools.airplay_lab_inventory --check RECORDED_REVISION \
  --inventory-dir /absolute/private/ap2 --receiver-address 10.77.0.72 \
  --device-id AA11BB22CC33 --device-id AB11BB22CC33
```

Checking is read-only. Device ordering, renaming or a validated address
change does not rotate identity. The topology digest can change even when
the identity revision remains the same. A new profile, changed device set,
blocked device, conflicting name, missing file or wrong revision requires
review. There is no overwrite, implicit re-pairing or fallback to temporary
identities. The revision is an integrity comparison, not a signature.

## Integration boundary

The [topology planner](airplay-multi-instance-topology.md) supports up to 16
planned receivers; this is **not** a live receiver limit or a hardware test.
The [foreground trial](../modules/airplay-bridge/TIMED-REARM.md) still uses
fresh one-use seeds, labels ending in `Test <suffix>`, explicit confirmation
and bounded lifetimes. It does not consume this inventory. Do not copy
inventory material into a trial scope. Persistent discovery still needs a
separate owner that validates an actual network lease, enforces exclusive
ownership, checks fresh protection and radio state for each new session,
verifies teardown and supports explicit disable/recovery.
