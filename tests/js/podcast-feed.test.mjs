import assert from "node:assert/strict";
import test from "node:test";
import {
  boundedFeed, episodeAddress, episodeDuration, MAX_FEED_BYTES, publicationDay,
} from "../../basswiesn/app/static/js/podcast-feed.js";

test("admit only consistent MIME and explicit direct audio suffixes", () => {
  assert.deepEqual(episodeAddress("https://Audio.example:443/Track1.MP3", "Audio/MPEG"), {
    address: "https://audio.example/Track1.MP3", host: "audio.example", format: "MP3",
  });
  assert.equal(episodeAddress("http://audio.example:8010/a.aac", "audio/x-aac").format, "AAC");
  for (const [file, type] of [
    ["a.aac", "audio/mpeg"], ["a.mp3", "MP3"], ["a.mp3", "audio/wav"], ["a.mp3", null],
    ["a.mp3", "application/octet-stream"], ["a.mp3", "text/html"], ["a", "audio/aac"],
    ["a.m4a", "audio/aac"], ["a.pls", "audio/mp3"], ["a.m3u8", "audio/mpeg"],
  ]) assert.equal(episodeAddress("https://media.example/" + file, type), null);
});

test("preview does not promote private or ambiguous destinations", () => {
  for (const url of [
    null, "blob:test.mp3", "ftp://public.example/song.mp3", "https://fritz.box/test.mp3",
    "https://home.fritz.box/song.mp3", "http://localhost/song.mp3", "http://127.1/song.mp3",
    "https://10.1.1.1/song.mp3", "https://[::1]/song.mp3", "https://device.local/song.mp3",
    "https://user:secret@audio.example/test.mp3", "https://audio.example/mix.mp3?token=secret",
    "https://audio.example/foo%2fbar.mp3", "https://audio.example/session/full.mp3",
    "https://audio.example/hls/audio.mp3", "https://audio.example/test.mp3#start",
    "https://audio.example/../song.mp3", "https://audio.example/stream.m3u8/x.mp3",
    "https://audio.example/" + "a/".repeat(513) + "b.mp3",
  ]) assert.equal(episodeAddress(url, "audio/mpeg"), null);
});

test("declared duration normalizes unambiguously, missing durations stay unknown", () => {
  for (const [raw, expected] of [["9","00:00:09"],["9:02","00:09:02"],["75:27","01:15:27"],
    ["1:45:59","01:45:59"],["359999","99:59:59"]]) {
    assert.equal(episodeDuration(raw), expected);
  }
  for (const raw of ["", "0", "00:00", "1.5", "23:60", "1:60:15", "01:5", "360000", "-1", "1 day"]) {
    assert.equal(episodeDuration(raw), "");
  }
});

test("do not infer the newest episode or change the publisher's date", () => {
  assert.equal(publicationDay("Thu, 29 Feb 2024 00:01:20 +0200"), "2024-02-29");
  assert.equal(publicationDay("7 Sep 2024 12:45 GMT"), "2024-09-07");
  for (const raw of ["", "29 Feb 2025 12:45 GMT", "0 Sep 2024 01:00 UTC", "31 Apr 2024 09:10:11 +0100",
    "Sat, 7 May 2024 12:30 GMT", "7 Sep 2024 24:30 GMT", "7 Sep 2024 09:00", "tomorrow"]) {
    assert.equal(publicationDay(raw), "");
  }
});

test("accept XML declaration, comments and CDATA without interpreting markup", () => {
  const feed = '<rss version="2.0"><channel><!-- <a> --><title><![CDATA[<img/>]]></title></channel></rss>';
  assert.equal(boundedFeed('\ufeff<?xml version="1.0" encoding="UTF-8"?>' + feed), feed);
  const full = "<rss>" + "x".repeat(MAX_FEED_BYTES - 11) + "</rss>";
  assert.equal(boundedFeed(full), full);
});

test("reject declarations, active namespaces and resource-exhausting feeds before parsing", () => {
  for (const raw of [
    "", null, '<!DOCTYPE rss SYSTEM "https://blocked.example"><rss/>',
    '<!DOCTYPE rss [<!ENTITY x "value">]><rss>&x;</rss>', '<!ENTITY x "value"><rss/>',
    '<?xml-stylesheet href="https://blocked.example" type="text/xsl"?><rss/>',
    '<rss xmlns="http://www.w3.org/1999/xhtml"/>',
    '<rss><i:img title=">" xmlns:i="http://www.w3.org/1999/xhtml"/></rss>',
    '<rss xmlns:s="http://www.w3.org/2000/svg"/>',
    '<rss xmlns:h="http://www.w3.org/1999/x&#104;tml"/>',
    '<rss><!-- unclosed</rss>', '<rss><![CDATA[unclosed</rss>',
    "<rss>".repeat(17) + "</rss>".repeat(17), "<rss>" + "<item/>".repeat(8191) + "</rss>",
    '<rss title="' + "x".repeat(4096) + '"/>',
    "<rss>" + "ü".repeat(MAX_FEED_BYTES / 2) + "</rss>",
  ]) assert.throws(() => boundedFeed(raw), /^Error: Unsupported podcast feed$/);
});
