// Link the shipped module graph without evaluating it. Syntax alone cannot
// catch a renamed export; running app.js would require a DOM and side effects.
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { posix } from "node:path";
import { test } from "node:test";
import { SourceTextModule } from "node:vm";

function sources(root, prefix = "", files = new Map()) {
  for (const entry of readdirSync(root, {withFileTypes: true})) {
    const name = prefix + entry.name;
    const url = new URL(entry.name + (entry.isDirectory() ? "/" : ""), root);
    if (entry.isDirectory()) sources(url, name + "/", files);
    else if (entry.isFile() && /\.m?js$/.test(name)) files.set(name, readFileSync(url, "utf8"));
  }
  return files;
}

async function link(files) {
  const modules = new Map();
  function dependency(specifier, parent) {
    const name = posix.join(posix.dirname(parent.identifier), specifier);
    assert.ok(/^\.{1,2}\//.test(specifier) && modules.has(name),
      parent.identifier + ": missing local module " + specifier);
    return modules.get(name);
  }
  for (const [identifier, code] of files) {
    modules.set(identifier, new SourceTextModule(code, {identifier}));
  }
  for (const [name, module] of modules) {
    if (module.status === "unlinked") await module.link(dependency);
    // Link() handles static imports and re-exports only. Also check literal
    // lazy URLs. Computed locale and panel names have their own LAB suites.
    for (const [, path] of files.get(name).matchAll(/\bimport\s*\(\s*["']([^"']+)["']\s*\)/g)) {
      dependency(path, module);
    }
    assert.equal(module.status, "linked");
  }
}

test("browser modules resolve without running any UI or radio operations", async () => {
  const files = sources(new URL("../basswiesn/app/static/", import.meta.url));
  assert.ok(files.has("app.js") && files.has("remote.js"));
  await link(files);
});

test("reject a missing named export and a missing lazy file", async () => {
  const files = new Map([
    ["app.js", 'import { show } from "./js/view.mjs";'],
    ["js/view.mjs", 'export const draw = 1; throw new Error("never execute");'],
  ]);
  await assert.rejects(link(files), /show/);
  files.set("app.js", 'import("./js/old.mjs")');
  await assert.rejects(link(files), /missing local module/);
  files.set("app.js", 'import { draw } from "./js/view.mjs";');
  await link(files);
});
