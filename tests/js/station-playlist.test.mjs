import assert from "node:assert/strict";
import { File } from "node:buffer";
import test from "node:test";
import { compareStationList, readStationList, saveStation } from "../../basswiesn/app/static/js/station-playlist.js";

const read = (text, name = "stations.m3u") => readStationList(new File([text], name));

test("the normal station form describes saving in all UI languages", async () => {
  const context = globalThis.window;
  try {
    globalThis.window = {};
    for (const name of ["translations", "language-extension", "locale-301"]) {
      await import("../../basswiesn/app/static/js/" + name + ".js");
    }
    assert.deepEqual(Object.keys(saveStation).sort(), [...window.BasswiesnI18n.languages].sort());
    assert.ok(Object.values(saveStation).every(text=>text.trim().length > 0));
  } finally {
    if (context === undefined) delete globalThis.window;
    else globalThis.window = context;
  }
});

test("catalogue comparison distinguishes variants, original links and repeated addresses", async () => {
  const entries = await read("#EXTINF:-1,Bär FM\nhttps://RADIO.example:443/a.mp3\n"
    + "#EXTINF:-1,Other title\nhttps://radio.example/a.mp3\n#EXTINF:-1,BÄR FM\nhttps://radio.example/A.mp3\n"
    + "http://radio.example/a.mp3\nhttps://radio.example:8800/a.mp3\nhttps://radio.example/live.aac");
  const saved = [
    {name:"Ba\u0308r  FM",stream_url_original:"https://radio.example/a.mp3",stream_url:"https://radio.example/live.aac"},
    {name:"Private",stream_url:"https://radio.example/live.aac?token=SECRET"},
    {name:"ignore",stream_url:"no URL"},
    {name:"hidden",stream_url:"http://radio.example/a.mp3",internal:true},
  ];
  const result = compareStationList(entries,saved);
  assert.deepEqual(result.map(x=>x.saved), ["same","address","name",null,null,null]);
  assert.deepEqual(result.map(x=>x.sameAs), [null,1,null,null,null,null]);
  assert.deepEqual(result.map(x=>x.format), ["MP3","MP3","MP3","MP3","MP3","AAC"]);
  assert.doesNotMatch(JSON.stringify(result), /PRIVATE|SECRET|example/i);
});

test("UTF-8 M3U: use titles once, ignore logo and comments, fall back to host", async () => {
  const result = await read('\ufeff#EXTM3U\r\n#EXTINF:-1 tvg-logo="https://logos.example/p",Bär & Co.\r\n'
    + 'http://radio.example:8000/first.mp3\r\n# second\r\nhttps://other.example/live\r\n', "radio.M3U");
  assert.deepEqual(result, [
    { name: "Bär & Co.", host: "radio.example:8000", stream: "http://radio.example:8000/first.mp3" },
    { name: "other.example", host: "other.example", stream: "https://other.example/live" },
  ]);
});

test("PLS: join titles by numeric index, never reuse the previous title", async () => {
  const result = await read("[playlist]\nFile10=https://last.example/live\nTitle2=Zwei\n"
    + "file2=https://radio.example/stream\nLength2=-1\nNumberOfEntries=2\nVersion=2", "RADIO.PLS");
  assert.deepEqual(result.map(entry => entry.name), ["Zwei", "last.example"]);
});

test("reject ambiguous, malformed or nested lists without echoing raw input", async () => {
  for (const raw of ["", "#EXTINF:-1,Orphan", "#EXTINF:-1,One\n#EXTINF:-1,Two\nhttps://a.example/live",
    "#EXT-X-STREAM-INF:BANDWIDTH=12000\nhttps://radio.example/live", "<script>bad()</script>",
    "#EXTINF:8.5,\nhttps://radio.example/0001.aac",
    "#EXTINF:-1,<img src=x>\nhttps://a.example/ok", "#EXTINF:-1,Token ABC\nhttps://a.example/ok"]) {
    await assert.rejects(read(raw), /^Error: Unsupported station list$/);
  }
  for (const extra of ["File1=https://b.example/", "Title2=No file", "NumberOfEntries=2", "Length1=8"]) {
    await assert.rejects(read("[playlist]\nFile1=https://a.example/\n" + extra, "radio.pls"));
  }
  await assert.rejects(read("https://a.example/", "partial.m3u8"));
  await assert.rejects(read(new Uint8Array([0xff, 0xff])));
});

test("never expose credentials, unsafe locations, HLS or media segments", async () => {
  for (const raw of ["javascript:alert(1)", "file:///etc/hosts", "http://127.1/live", "http://2130706433",
    "http://[::1]", "http://radio.local", "http://radio.internal", "https://a.example:0/live",
    "https://me:SECRET@a.example/", "https://a.example/path?key=SECRET", "https://a.example/#SECRET",
    "https://a.example/password/abc", "https://a.example/%74oken", "https://a.example/stream.m3u8",
    "https://a.example/part.TS", "https://a.example/chunk.m4s", "https://a.example/hls/audio",
    "https://a.example/segment12.aac", "https://a.example/seg-0035", "https://a.example/part_12.mp4",
    "https://a.example/list.pls", "https://a.example/live.js", "https://a.example/\u202etest"]) {
    await assert.rejects(read(raw), /^Error: Unsupported station list$/);
    await assert.rejects(read("[playlist]\nFile1=" + raw, "radio.pls"), /^Error: Unsupported station list$/);
  }
});

test("bound files before reading, and cap lines, line length and entries", async () => {
  let opened = false;
  await assert.rejects(readStationList({ name: "big.m3u", size: 65537, arrayBuffer() { opened = true; } }));
  assert.equal(opened, false);
  await assert.rejects(read("\n".repeat(1000) + "https://radio.example/live"));
  await assert.rejects(read("#".repeat(2049) + "\nhttps://radio.example/live"));
  const lines = "https://radio.example/live\n";
  assert.equal((await read(lines.repeat(100))).length, 100);
  await assert.rejects(read(lines.repeat(101)));
});
