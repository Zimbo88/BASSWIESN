import test from "node:test";
import assert from "node:assert/strict";
import {checkedTopology} from "../../basswiesn/app/static/js/room-favorites.mjs";

const ref = {id: 8, revision: "a".repeat(64)};
const group = {...ref, master_device_id: "A", member_device_ids: ["B", "C"]};
const rooms = roles => roles.map((role, i) => ({device_id: "ABC"[i], role}));
const revision = "f".repeat(64);
const read = (state, roles, observed_revision = revision) => ({
  ...ref, topology: {state, rooms: rooms(roles), observed_revision},
});

test("only complete separate or coherent partial reports carry a rejoin revision", () => {
  for (const response of [
    read("SEPARATE", ["STANDALONE", "STANDALONE", "STANDALONE"]),
    read("PARTIAL", ["COORDINATOR", "STANDALONE", "MEMBER"]),
  ]) {
    assert.equal(checkedTopology(group, response)?.observed_revision, revision);
    assert.equal(checkedTopology(group, {...response, id: 2}), null);
    assert.equal(checkedTopology(group, {...response, revision: "c".repeat(64)}), null);
    assert.equal(checkedTopology({...group, member_device_ids: ["C", "B"]}, response), null);
  }
});

test("an incomplete or contradictory report cannot offer a preview or claim success", () => {
  for (const response of [
    read("PARTIAL", ["COORDINATOR", "MEMBER"]),
    read("PARTIAL", ["COORDINATOR", "MEMBER", "UNKNOWN"]),
    read("PARTIAL", ["COORDINATOR", "MEMBER", "MEMBER"]),
    read("PARTIAL", ["COORDINATOR", "MEMBER", "STANDALONE"], null),
    read("SEPARATE", ["STANDALONE", "STANDALONE", "FOREIGN"]),
    read("SEPARATE", ["STANDALONE", "STANDALONE", "STANDALONE"], "bad"),
    read("MATCHED", ["COORDINATOR", "MEMBER", "STANDALONE"], null),
    read("CONFLICT", ["COORDINATOR", "MEMBER", "FOREIGN"]),
  ]) assert.equal(checkedTopology(group, response), null);
});

test("the complete group is a read-only result, not a second start", () => {
  const result = read("MATCHED", ["COORDINATOR", "MEMBER", "MEMBER"], null);
  assert.equal(checkedTopology(group, result)?.state, "MATCHED");
  assert.equal(checkedTopology(group, result)?.observed_revision, null);
});
