import assert from "node:assert/strict";
import { File } from "node:buffer";
import { test } from "node:test";
import {
  attachFiles, collectionName, nextEntry, readCollections, serializeCollections,
} from "../../basswiesn/app/static/js/shelf-collections.mjs";
import { inspectFile } from "../../basswiesn/app/static/js/shelf-library.mjs";

const chapter = (name, sample = 0) => inspectFile(new File(["RIFF0000WAVE",new Uint8Array(500).fill(sample)],name));

test("resuming a named book keeps gaps, never replays automatically and cannot attach unrelated files", async () => {
  const a = await chapter("private.wav"), b = await chapter("private-next.wav");
  Object.assign(a,{position:341,duration:456,rating:5,favorite:true,url:"blob:private"});
  const raw = serializeCollections([
    {kind:"book",name:"One",current:a.key,entries:[a,b]},
    {kind:"podcast",name:"Two",current:null,entries:[{...a,position:23}]},
  ]);
  assert.doesNotMatch(raw,/private|blob|wav/);
  const [book,podcast] = readCollections(raw);
  assert.equal(attachFiles(book.entries,[b,await chapter("private.wav",1),await chapter("renamed.wav")]),1);
  assert.equal(nextEntry(book.entries, book.current).file,undefined);
  assert.equal(attachFiles(book.entries,[a]),1);
  assert.equal(nextEntry(book.entries,book.current).file,a.file);
  assert.equal(serializeCollections([book,podcast]),raw);
  assert.equal(podcast.entries[0].position,23);
  assert.equal(podcast.entries[0].file,undefined);
  book.entries[0].done = true;
  assert.equal(nextEntry(book.entries,book.current).file,b.file);
  assert.equal(nextEntry(book.entries,b.key).file,b.file);
  book.entries[1].done = true;
  assert.equal(nextEntry(book.entries,b.key),undefined);
});

test("reject invalid names, inconsistent progress, duplicate identities and oversized libraries", () => {
  const key = "a".repeat(32);
  const item = [key,30,100,false,5,true];
  const library = (rows=[item]) => [["Book","book",key,rows]];
  const rows = Array.from({length:101},(_,i) => [i.toString(16).padStart(32,"0"),0,0,false,0,false]);
  assert.equal(collectionName("  Böok  "),"Böok");
  assert.deepEqual(readCollections(null),[]);
  for (const bad of [false,"","abc\u202e","x".repeat(61)]) assert.throws(() => collectionName(bad));
  for (const bad of [
    {}, library([]), library([item,item]), [...library(),["book","podcast",null,[]]],
    [["test","station",null,[]]], library([[key,120,100,false,0,false]]),
    library([[key,2,100,true,0,false]]), library([[key,0,100,true,0,"yes"]]),
    library([[...item,"url"]]), [["a","book",null,rows]],
    Array.from({length:26},(_,i) => [String(i),"book",null,[]]),
    Array.from({length:6},(_,i) => [String(i),"book",null,rows.slice(0,100)]),
  ]) assert.throws(() => readCollections(JSON.stringify(bad)),/INVALID_COLLECTIONS/);
});
