import { createHash } from "node:crypto";
import { readFile, readdir, writeFile } from "node:fs/promises";
import { pathToFileURL } from "node:url";
import { gzipSync } from "node:zlib";

const dist = new URL("../web/dist/", import.meta.url);
const template = await readFile(new URL("../web/sw.js", import.meta.url), "utf8");
const fingerprint = createHash("sha256").update(template);
const files = (await readdir(dist, { recursive: true, withFileTypes: true }))
  .filter(
    (entry) =>
      entry.isFile() &&
      entry.name !== "sw.js" &&
      /\.(html|css|js|svg|webmanifest)$/.test(entry.name),
  )
  .map((entry) =>
    new URL(entry.name, pathToFileURL(entry.parentPath + "/")).pathname.slice(dist.pathname.length),
  )
  .sort();

let js = 0;
let css = 0;
for (const file of files) {
  const source = await readFile(new URL(file, dist));
  fingerprint.update(file).update(source);
  if (file.endsWith(".js")) js += gzipSync(source).byteLength;
  if (file.endsWith(".css")) css += gzipSync(source).byteLength;
}
const worker = template
  .replace("__VERSION__", fingerprint.digest("hex").slice(0, 16))
  .replace("__ASSETS__", JSON.stringify(files.map((file) => "/" + file)));

js += gzipSync(worker).byteLength;
console.log(`PWA gzip total: JS ${js} B / CSS ${css} B`);
if (js > 50_000 || css > 15_000) throw new Error("PWA exceeds the JS or CSS budget");
await writeFile(new URL("sw.js", dist), worker);
