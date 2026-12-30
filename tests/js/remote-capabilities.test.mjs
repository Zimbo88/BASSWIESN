import { test } from "node:test";
import assert from "node:assert/strict";
import { sourceAllows } from "../../basswiesn/app/static/js/remote-playback.mjs";

const current = {
  next: true, previous: true, shuffleSetting: "SHUFFLE_OFF", repeatSetting: "REPEAT_ONE",
  seekSupported: true, rateEnabled: true, favoriteEnabled: true,
};

test("advertisements and expired or suspended sessions override stale transport settings", () => {
  for (const key of ["NEXT_TRACK", "PREV_TRACK", "SHUFFLE_ON", "REPEAT_ALL"]) {
    assert.equal(sourceAllows(key, current), true);
    assert.equal(sourceAllows(key, null), false);
    for (const reason of ["isAdvertisement", "inactivityTimeoutExpired", "userAccountSuspended"]) {
      const stale = {...current, [reason]: true};
      assert.equal(sourceAllows(key, stale), false);
      assert.equal(sourceAllows("POWER", stale), true);
      assert.equal(sourceAllows("STOP", stale), true);
    }
  }
});

test("unknown or unchanged modes and preview-only provider feedback cannot enable writes", () => {
  for (const key of ["SEEK_TO_TIME", "THUMBS_UP", "RATE_UP", "RATING", "ADD_FAVORITE",
    "REMOVE_FAVORITE", "SHUFFLE_OFF", "REPEAT_ONE", "SHUFFLE_ANY", "REPEAT_NEW"]) {
    assert.equal(sourceAllows(key, current), false, key);
  }
  assert.equal(sourceAllows("SHUFFLE_ON", { shuffleSetting: "UNKNOWN" }), false);
  assert.equal(sourceAllows("REPEAT_OFF", { repeatSetting: true }), false);
});
