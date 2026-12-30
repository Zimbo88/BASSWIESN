import { test } from "node:test";
import assert from "node:assert/strict";
import { File } from "node:buffer";
import {
  bmxPreview, clock, inspectFile, mergeBookmarks, restoreOrder, savedEntries, serializeBookmarks,
} from "../../basswiesn/app/static/js/shelf-library.mjs";

const track = (name, sample = 0) => new File(["RIFF0000WAVE", new Uint8Array(24000).fill(sample)], name);

test("only selected local files can be resumed; identical names with different samples stay distinct", async () => {
  const a = await inspectFile(track("Show.wav"));
  const b = await inspectFile(track("Show.wav", 9));
  assert.notEqual(a.key,b.key);
  a.position = 7010;
  b.position = 30;
  assert.equal(clock(a.position), "01:56:50");
  b.favorite = true;
  b.rating = 3;
  const encoded = serializeBookmarks(mergeBookmarks([b,a], new Map()));
  assert.ok(!encoded.includes("Show"));
  const prior = savedEntries(encoded);
  const reopened = [await inspectFile(track("Show.wav")), await inspectFile(track("Show.wav",9))];
  assert.deepEqual(restoreOrder(reopened, prior).map(t => t.position), [30,7010]);
  assert.deepEqual(reopened.map(t => [t.favorite,t.rating]),[[true,3],[false,0]]);
  const different = await inspectFile(track("New.wav"));
  assert.deepEqual(restoreOrder([different], prior), [different]);
  assert.equal(different.position, 0);
  assert.equal(mergeBookmarks([different], prior).get(a.key).position, 7010);
});

test("reject playlists, renamed playlist files, invalid bookmarks and duplicate identities", async () => {
  const playlist = ["#EXTM3U\nhttps://example.invalid/track.mp3"];
  for (const name of ["episode.wav", "episode.mp3", "episode.m3u8"])
    await assert.rejects(inspectFile(new File(playlist, name)), /INVALID_AUDIO/);
  const key = "0".repeat(32);
  for (const record of [{}, [[key,-1,0,false]], [[key,null,0,true]], [[key,0,0,false],[key,1,1,false]],
    [["location",0,1,false]], [[key,2**32,0,false]], [[key,0,8,false]], [[key,0,1,"true"]]])
    assert.throws(() => savedEntries(JSON.stringify(record)), /INVALID_BOOKMARKS/);
});

test("project only documented BMX track fields, not file references, durations, links or playback claims", async () => {
  const a = await inspectFile(track("Chapter.wav"));
  a.url = "https://example.invalid/forbidden";
  a.position = 400;
  const b = await inspectFile(track("Episode.wav"));
  assert.deepEqual(bmxPreview([b,a],a), {tracks:[
    {name:"Episode.wav", isSelected:false, _embedded:{bmx_track:{name:"Episode.wav"}}},
    {name:"Chapter.wav", isSelected:true, _embedded:{bmx_track:{name:"Chapter.wav"}}},
  ]});
  assert.equal(bmxPreview([a],null).tracks[0].isSelected,false);
});
