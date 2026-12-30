import test from "node:test";
import assert from "node:assert/strict";
import {verifiedCount} from "../../basswiesn/app/static/js/radio-discovery.mjs";

const room = {device_id: "A", ip_address: "192.0.2.2"};
const verified = {...room, identity_verified: true};
const different = {device_id: "B", ip_address: "192.0.2.3", identity_verified: true};

test("a missing verification flag is not an identity confirmation", () => {
  assert.equal(verifiedCount([room], []), 0);
  assert.equal(verifiedCount([room], [verified]), 1);
  assert.equal(verifiedCount([{...room, identity_verified: false}], [verified]), 0);
  assert.equal(verifiedCount([verified], [room]), 0);
  assert.equal(verifiedCount([verified], []), 1);
});

test("no double counting, even when both scans claim a verified identity", () => {
  for (const conflict of [verified, {...verified, device_id: "B"}, {...verified, ip_address: "192.0.2.3"}]) {
    assert.equal(verifiedCount([verified, conflict], [verified]), 0);
    assert.equal(verifiedCount([verified], [verified, conflict]), 0);
    assert.equal(verifiedCount([verified], [conflict, verified]), 0);
  }
  assert.equal(verifiedCount([verified, different], [different, verified]), 2);
});
