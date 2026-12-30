import assert from "node:assert/strict";
import test from "node:test";
import { radioHint } from "../../basswiesn/app/static/js/radio-health.mjs";
import { createHealthReader } from "../../basswiesn/app/static/js/health-reader.mjs";

test("known causes are distinct and never interpolate arbitrary server text", () => {
  const causes = ["NONE", "NO_DATA", "STALE", "NETWORK", "PROVIDER", "STREAM", "PLAYBACK", "METADATA", "REPORTING"];
  for (const language of [0, 1]) {
    const t = (...labels) => labels[language];
    const hints = new Set(causes.map(cause => radioHint({cause}, t)));
    assert.equal(hints.size, causes.length);
    for (const cause of ["__proto__", "toString", "<img>", "MISSED"]) {
      assert.equal(radioHint({cause}, t), radioHint(null, t));
      assert.ok(!hints.has(radioHint({cause}, t)));
    }
  }
});

test("only an unambiguous exact target can supply the radio summary", async () => {
  const target = {device_id:"A", status:"OK", cause:"NONE"};
  const other = {device_id:"B", status:"ERROR", cause:"NETWORK"};
  for (const radios of [[target, other], [target, target], [other], null]) {
    const commits = [];
    await createHealthReader({selectedDeviceId: () => "A", commit: x => commits.push(x),
      getJson: async url => url === "/api/health/center/latest" ? {radios} : {device_id:"A"},
    }).load("A");
    const {summary} = commits.at(-1);
    if (radios?.[0] === target && radios[1] === other) assert.deepEqual(summary, target);
    else assert.equal(summary.state, "ERROR");
  }
});
