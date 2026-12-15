// node --test scripts/test-zip-index.mjs: utils/zipIndex.js reads the zips people upload: the
// app's own export (streamed: data descriptors, bundle.json stored first), zips packed again by
// macOS, Windows or a Drive download (extra fields, __MACOSX, one folder at the top, a comment),
// and ZIP64 archives. ZIPS="a.zip b.zip" also reads real zips and checks them against Python's
// zipfile (python3 -I, for the names).
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { deflateRawSync } from "node:zlib";
import { readStoredText, readZipIndex } from "../src/utils/zipIndex.js";

// ---------- a small zip writer, with every option the readers meet ----------

const u16 = (n) => [n & 0xff, (n >> 8) & 0xff];
const u32 = (n) => [n & 0xff, (n >>> 8) & 0xff, (n >>> 16) & 0xff, (n >>> 24) & 0xff];
const u64 = (n) => [...u32(n % 2 ** 32), ...u32(Math.floor(n / 2 ** 32))];
const text = (s) => [...new TextEncoder().encode(s)];
const TIMESTAMP = [...u16(0x5455), ...u16(5), 1, ...u32(1765000000)]; // "UT", as Info-ZIP and macOS add
const UNIX = [...u16(0x7875), ...u16(11), 1, 4, ...u32(501), 4, ...u32(20)]; // "ux"

// files: [{ name, data, deflate, utf8Flag }]; options: descriptor, zip64, extra, comment, prefix
function makeZip(files, { descriptor = false, zip64 = false, extra = [], comment = "", prefix = [] } = {}) {
  const out = [...prefix];
  const central = [];
  for (const { name, data, deflate = false, utf8Flag = true } of files) {
    const raw = typeof data === "string" ? text(data) : data;
    const packed = deflate ? [...deflateRawSync(Buffer.from(raw))] : raw;
    const nameBytes = text(name);
    const flags = (descriptor ? 0x08 : 0) | (utf8Flag ? 0x800 : 0);
    const method = deflate ? 8 : 0;
    const crc = 0x12345678; // not checked by the reader
    const offset = out.length;
    const local64 = zip64 ? [...u16(1), ...u16(16), ...u64(raw.length), ...u64(packed.length)] : [];
    const localExtra = [...local64, ...extra];
    const sizes = descriptor ? [0, 0, 0] : [crc, zip64 ? 0xffffffff : packed.length, zip64 ? 0xffffffff : raw.length];
    out.push(...u32(0x04034b50), ...u16(zip64 ? 45 : 20), ...u16(flags), ...u16(method), ...u32(0), ...u32(sizes[0]), ...u32(sizes[1]), ...u32(sizes[2]),
      ...u16(nameBytes.length), ...u16(localExtra.length), ...nameBytes, ...localExtra, ...packed);
    if (descriptor) out.push(...u32(0x08074b50), ...u32(crc), ...(zip64 ? [...u64(packed.length), ...u64(raw.length)] : [...u32(packed.length), ...u32(raw.length)]));
    const central64 = zip64 ? [...u16(1), ...u16(24), ...u64(raw.length), ...u64(packed.length), ...u64(offset)] : [];
    const centralExtra = [...central64, ...extra];
    central.push(...u32(0x02014b50), ...u16(0x031e), ...u16(zip64 ? 45 : 20), ...u16(flags), ...u16(method), ...u32(0), ...u32(crc),
      ...u32(zip64 ? 0xffffffff : packed.length), ...u32(zip64 ? 0xffffffff : raw.length), ...u16(nameBytes.length), ...u16(centralExtra.length), ...u16(0),
      ...u16(0), ...u16(0), ...u32(0o100644 << 16), ...u32(zip64 ? 0xffffffff : offset), ...nameBytes, ...centralExtra);
  }
  const dirOffset = out.length;
  out.push(...central);
  const commentBytes = text(comment);
  if (zip64) {
    const end64 = out.length;
    out.push(...u32(0x06064b50), ...u64(44), ...u16(45), ...u16(45), ...u32(0), ...u32(0), ...u64(files.length), ...u64(files.length), ...u64(central.length), ...u64(dirOffset));
    out.push(...u32(0x07064b50), ...u32(0), ...u64(end64), ...u32(1));
    out.push(...u32(0x06054b50), ...u16(0), ...u16(0), ...u16(0xffff), ...u16(0xffff), ...u32(0xffffffff), ...u32(0xffffffff), ...u16(commentBytes.length), ...commentBytes);
  } else {
    out.push(...u32(0x06054b50), ...u16(0), ...u16(0), ...u16(files.length), ...u16(files.length), ...u32(central.length), ...u32(dirOffset), ...u16(commentBytes.length), ...commentBytes);
  }
  return new Blob([new Uint8Array(out)]);
}

const MANIFEST = JSON.stringify({ format: "roomreset-scan", version: 1, scan_id: "a".repeat(32), mode: "AR", name: "Küche – 厨房 🛋️" });
const SCAN = [
  { name: "bundle.json", data: MANIFEST },
  { name: "status.json", data: '{"status": "ok"}', deflate: true },
  { name: "frames/frame_00000.jpg", data: [0xff, 0xd8, 0xff, 1, 2, 3] },
];
const names = (entries) => entries.map((e) => e.name);
const manifestOf = async (file, entries) => JSON.parse(await readStoredText(file, entries.find((e) => e.name === "bundle.json")));

test("the app's export: streamed, with data descriptors, bundle.json stored first", async () => {
  const file = makeZip(SCAN, { descriptor: true });
  const entries = await readZipIndex(file);
  assert.deepEqual(names(entries), ["bundle.json", "status.json", "frames/frame_00000.jpg"]);
  assert.equal((await manifestOf(file, entries)).name, "Küche – 厨房 🛋️");
});

test("packed again: extra fields, a comment, Unicode names, macOS's extras", async () => {
  const files = [...SCAN.map((f) => ({ ...f, name: `Küche 2026-12-08/${f.name}` })), { name: "__MACOSX/Küche 2026-12-08/._status.json", data: "x" }];
  const file = makeZip(files, { extra: [...TIMESTAMP, ...UNIX], comment: "packed on a Mac ".repeat(50) });
  const entries = await readZipIndex(file);
  assert.equal(entries.length, 4);
  assert.equal(entries[0].name, "Küche 2026-12-08/bundle.json");
  assert.equal((await manifestOf(file, entries.map((e) => ({ ...e, name: e.name.split("/").at(-1) })))).mode, "AR");
});

test("a comment that holds the end record's signature does not mislead it", async () => {
  const file = makeZip(SCAN, { comment: `PK\x05\x06${"\0".repeat(40)} this is not the end record` });
  assert.deepEqual(names(await readZipIndex(file)), names(SCAN));
});

test("Windows: names without the UTF-8 flag (ASCII)", async () => {
  const file = makeZip(SCAN.map((f) => ({ ...f, utf8Flag: false })));
  assert.deepEqual(names(await readZipIndex(file)), names(SCAN));
});

test("ZIP64: refused here (the server reads it), never misread", async () => {
  await assert.rejects(readZipIndex(makeZip(SCAN, { zip64: true, descriptor: true })));
});

test("not a zip, an empty zip, a cut-off zip", async () => {
  assert.equal(await readZipIndex(new Blob(["just some text, longer than twenty-two bytes"])), null);
  assert.deepEqual(await readZipIndex(makeZip([])), []);
  const whole = new Uint8Array(await makeZip(SCAN).arrayBuffer());
  await assert.rejects(readZipIndex(new Blob([whole.slice(0, whole.length - 30)])));
});

test("a packed (deflated) bundle.json is not read as text", async () => {
  const file = makeZip([{ name: "bundle.json", data: MANIFEST, deflate: true }]);
  assert.equal(await readStoredText(file, (await readZipIndex(file))[0]), null);
});

test("real zips (ZIPS=…) read as Python's zipfile reads them", { skip: !process.env.ZIPS }, async () => {
  const read = 'import json,sys,zipfile; print(json.dumps([i.filename for i in zipfile.ZipFile(sys.argv[1]).infolist()]))';
  for (const path of process.env.ZIPS.split(/\s+/).filter(Boolean)) {
    const file = new Blob([readFileSync(path)]);
    const entries = await readZipIndex(file);
    assert.deepEqual(names(entries), JSON.parse(execFileSync("python3", ["-I", "-c", read, path], { encoding: "utf8" })), path);
    const manifest = entries.find((e) => e.name === "bundle.json");
    if (manifest) assert.equal(JSON.parse(await readStoredText(file, manifest)).format, "roomreset-scan", path);
  }
});
