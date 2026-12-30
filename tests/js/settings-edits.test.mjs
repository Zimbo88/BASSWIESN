import test from "node:test";
import assert from "node:assert/strict";
import { changedSettings, editsConfirmed } from "../../basswiesn/app/static/js/settings-edits.mjs";

const settings = { ui_mode: "standard", web_language: "de", safe_startup_volume: 0 };

test("pasted server address is checked after the same whitespace trimming as storage", () => {
  assert.ok(editsConfirmed({lan_host: " 192.0.2.34 "}, {...settings, lan_host: "192.0.2.34"}));
  assert.ok(editsConfirmed({lan_host: " "}, {...settings, lan_host: ""}));
  assert.equal(editsConfirmed({lan_host: " 192.0.2.34 "}, {...settings, lan_host: "192.0.2.35"}), false);
});

test("only deliberate edits, not disabled fields or new defaults, are submitted", () => {
  const prior = {web_language: "de", support_latest_firmware_only: "true", safe_startup_volume: "1"};
  const after = {web_language: "de", ip_write_guard: "false", safe_startup_volume: "0"};
  assert.deepEqual(changedSettings(prior, after), {safe_startup_volume: "0"});
  assert.deepEqual(changedSettings(after, after), {});
});

test("zero and a normalized protection list require positive readback", () => {
  const values = {safe_startup_volume: "00", protected_device_ips: "2001:0db8::1; 192.0.2.1",
    protected_device_ids: "room2,room1,room2", offline_allowed_stream_hosts: "Test.invalid"};
  const read = {...settings, protected_device_ips: "192.0.2.1,2001:db8::1",
    protected_device_ids: "ROOM1,ROOM2", offline_allowed_stream_hosts: "test.invalid"};
  assert.ok(editsConfirmed(values, read));
  for (const key of Object.keys(read)) {
    const incomplete = {...read};
    delete incomplete[key];
    assert.equal(editsConfirmed(values, incomplete), false);
  }
  assert.equal(editsConfirmed(values, {...read, protected_device_ids: "ROOM1"}), false);
  assert.equal(editsConfirmed(values, {...read, safe_startup_volume: 30}), false);
  assert.equal(editsConfirmed(values, {...read, safe_startup_volume: false}), false);
});
