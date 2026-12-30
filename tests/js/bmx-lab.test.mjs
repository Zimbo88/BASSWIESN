import { test } from "node:test";
import assert from "node:assert/strict";
import { inspectBmx } from "../../basswiesn/app/static/js/bmx-lab.mjs";

test("stream alternatives are not tracks, no URL or metadata passes into the report", () => {
  const hidden = "https://example.invalid/private";
  const report = inspectBmx(JSON.stringify({
    tracks:[
      {isSelected:true, _embedded:{bmx_track:{name:hidden, audio:{
        streamUrl:hidden, streams:[{}, {streamUrl:hidden}, {streamUrl:hidden}],
      }}}},
      {isSelected:true, _links:{bmx_track:{href:hidden}}},
      {name:hidden, _links:{bmx_track:{href:" "}}},
    ],
    restrictions:{inactivityTimeout:0}, _links:{next:{href:hidden}}, error:{},
  }));
  assert.equal(report.selected,2);
  assert.equal(report.missing,1);
  assert.equal(report.error,true);
  assert.equal(report.timeout,0);
  assert.deepEqual(report.pages,["next"]);
  assert.deepEqual(report.tracks.map(row => row.streamFields),[3,0,0]);
  assert.ok(!JSON.stringify(report).includes(hidden));
});

test("reject ambiguous, oversized or non-list captures", () => {
  for (const bad of ['{"tracks":[],"tr\\u0061cks":[]}', '{"tracks":[{"isSelected":false,"isSelected":true}]}',
    '{"tracks":[],"message_type":[]}', '{"streamType":"liveRadio","audio":{}}',
    '{"tracks":[{"isSelected":"false"}]}', '{"tracks":[{"_embedded":{"bmx_track":[]}}]}',
    '{"tracks":[{"_links":{"bmx_track":{"href":[]}}}]}', '{"tracks":[null]}',
    '{"tracks":[],"restrictions":{"inactivityTimeout":-1}}', " ".repeat(256*1024)+'{"tracks":[]}',
    JSON.stringify({tracks:Array(501).fill({})})]) assert.throws(() => inspectBmx(bad));
});

test("descriptor signatures require exact field number, cardinality and type", () => {
  const list = {name:"tracks", number:5, type:"TYPE_MESSAGE", type_name:".BMX.TrackList.Track", label:"LABEL_REPEATED"};
  const schema = {
    name:"BMXTrackList.proto", package:"BMX",
    message_type:[{name:"TrackList", field:[list], nested_type:[
      {name:"TrackListLinks",field:[]},
      {name:"Track",field:[],nested_type:[{name:"TrackLinks",field:[]},{name:"TrackEmbedded",field:[]}]},
    ]}],
  };
  const diff = () => inspectBmx(JSON.stringify(schema)).differences;
  assert.equal(diff().length,11);
  for (const change of [{number:4}, {type_name:".BMX.Audio"}, {label:"LABEL_OPTIONAL"}]) {
    schema.message_type[0].field = [{...list,...change}];
    assert.equal(diff().length,12);
    assert.ok(diff().includes("TrackList.tracks #5"));
  }
  schema.message_type[0].field = [list,{...list,name:"other"}];
  assert.throws(diff);
});
