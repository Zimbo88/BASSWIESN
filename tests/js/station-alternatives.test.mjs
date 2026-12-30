import assert from "node:assert/strict";
import test from "node:test";
import {
  otherStreams, stationAlternatives,
} from "../../basswiesn/app/static/js/station-alternatives.js";

const station = (name, path, extra = {}) => ({
  id: 912345, name, provider: "LOCAL_INTERNET_RADIO", is_direct_audio: true,
  stream_url: "https://radio.example/" + path, ...extra,
});

test("only explicit quality tags are ignored, never numbers, frequency or regions", () => {
  const catalogue = [
    station("Bayern 1", "one.mp3"),
    station(" BAYERN   1 (AAC 64 kbps)", "two.aac"),
    station("Bayern 3", "three.mp3"),
    station("Bayern 1 Nord", "four.mp3"),
    station("Bayern 1 64 AAC", "five.aac"),
    station("Bayern 1 – MP3 128 kbit/s", "six.mp3", { provider: "RADIO_BROWSER" }),
    station("Bayern 1 97.4", "seven.mp3"),
    station("Bayern 1 97.5", "eight.aac"),
  ];
  const before = structuredClone(catalogue);
  const { items } = stationAlternatives(catalogue);
  assert.deepEqual(otherStreams(items, 1), [
    { position: 2, name: "BAYERN 1", format: "AAC", kbps: 64 },
    { position: 6, name: "Bayern 1", format: "MP3", kbps: 128 },
  ]);
  assert.deepEqual(otherStreams(items, 7), []);
  assert.deepEqual(otherStreams(items, 999), []);
  assert.deepEqual(catalogue, before);
});

test("local names, independent address checks and redirect aliases", () => {
  const { items } = stationAlternatives([
    station("Ö 1", "Live.mp3", {
      stream_url_original: "https://RADIO.example:443/a.mp3",
      stream_url_resolved: "https://radio.example/b.mp3",
    }),
    station("Ö 1", "a.mp3"), station("Ö 1", "b.mp3"),
    station("O\u0308 1", "live.mp3"),
  ]);
  assert.deepEqual(items.map(item => item.position), [1, 4]);
  assert.deepEqual(otherStreams(items, 1), [{ position: 4, name: "Ö 1", format: "MP3", kbps: null }]);
  assert.doesNotMatch(JSON.stringify(items), /https|example|912345|Live/);
});

test("only direct, unambiguous streams and safe titles are eligible", () => {
  const hidden = [
    { provider: "SPOTIFY" }, { provider: "TUNEIN" }, { provider: "" },
    { is_direct_audio: false }, { is_hls: true }, { internal: true }, { lab_only: true },
    { purpose: "test" }, { stream_codec: "aac-ld" }, { stream_format: "aac" },
    { stream_mime: "text/html" }, { media: { is_hls: true } }, { media: { status: "blocked" } },
    { stream_url_resolved: "https://radio.example/live.mp3?key" },
    { stream_url_original: "https://user:pass@radio.example/live.mp3" },
    { media: { stream_url_original: "https://radio.example/private/mount" } },
  ].map(extra => station("Bayern 1", "a.mp3", extra));
  for (const name of ["<script>", "a\nb", "token secret", "https://evil", "user@email",
    "evil.example", "Radio\u202e", "Radio 62CFBB785477", "Radio 62-CF-BB-78-54-77",
    "Radio (AAC)", "Radio LD", "X".repeat(101)]) {
    hidden.push(station(name, "stream.mp3"));
  }
  for (const stream_url of [
    "file:///test.mp3", "https://127.0.0.1/x.mp3", "http://192.168.0.1/live.mp3",
    "http://host.local/a.mp3", "https://radio.example/tag#access", "https://[::1]/a.mp3",
    "http://host.internal/a.mp3", "https://hls.example/one.mp3", "https://user@radio.example/a.mp3",
    "https://open.spotify.com/stream.mp3", "https://box.fritz.box/live.mp3",
  ]) hidden.push(station("Radio", "x.mp3", { stream_url, stream_codec: "mp3" }));
  for (const path of ["x.m3u8", "LD/x.mp3", "x.mpd", "live.PLS", "session/mount.mp3",
    "aacld/live.mp3", "aac-eld/live.mp3", "hlsLive/stream.mp3",
    "stream/../x.mp3", "seg-3.ts", "chunk2.m4s", "%2Ffoo.mp3", "x.mp3?access=1", "key/token1"]) {
    hidden.push(station("Radio", path, { stream_codec: "mp3" }));
  }
  assert.deepEqual(stationAlternatives([null, {}, ...hidden]).items, []);
});

test("do not present arbitrary numbers inferred from a URL as a bitrate", () => {
  const { items } = stationAlternatives([
    station("Radio", "live", { stream_url: "https://radio128.example/96",
      stream_codec: "aac", media: { stream_bitrate: 96, stream_format: "unknown" } }),
    station("Radio", "mount-64k.aac"),
    station("Radio 128 kbps", "mount-320k.mp3"),
    station("Radio", "direct", { stream_mime: "audio/mpeg", stream_bitrate: 192 }),
  ]);
  assert.deepEqual(items.map(item => item.kbps), [null, 64, null, 192]);
});

test("bounds inspection and handles absent data", () => {
  assert.deepEqual(stationAlternatives(null), { items: [], truncated: false });
  const result = stationAlternatives([...Array(1000).fill(null), station("Radio", "x.mp3")]);
  assert.deepEqual(result, { items: [], truncated: true });
});
