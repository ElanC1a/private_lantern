// The names in a zip, read from its directory at the end of the file, without unpacking anything:
// enough to tell a scan's zip from any other before it is uploaded (api/scans.js checkBundle).
// Reads two small slices of the file, however big it is.

const LOCAL = 0x04034b50; // "PK\3\4": a file entry; every zip starts with one (or is empty)
const EMPTY = 0x06054b50; // "PK\5\6": the end of the directory
const ENTRY = 0x02014b50; // "PK\1\2": one name in the directory

// [{ name, method, size (packed), offset (of its file entry) }], or null when the file is not a
// zip. Throws when it starts like a zip but its directory cannot be read (cut off, or a zip64
// archive of more than 4 GB): the server says what is wrong with it then.
export async function readZipIndex(file) {
  if (file.size < 22) return null;
  const head = new DataView(await file.slice(0, 4).arrayBuffer()).getUint32(0, true);
  if (head !== LOCAL && head !== EMPTY) return null;

  const tailStart = Math.max(0, file.size - 22 - 0xffff); // the end record, after a comment of up to 64 KB
  const tail = new DataView(await file.slice(tailStart).arrayBuffer());
  // The end record is the last "PK\5\6" whose comment reaches exactly to the end of the file; the
  // comment itself may hold those bytes (Python's zipfile checks the same).
  let end = tail.byteLength - 22;
  while (end >= 0 && (tail.getUint32(end, true) !== EMPTY || end + 22 + tail.getUint16(end + 20, true) !== tail.byteLength)) end--;
  if (end < 0) throw new Error("The zip has no directory: it may be cut off.");
  const count = tail.getUint16(end + 10, true);
  const size = tail.getUint32(end + 12, true);
  const offset = tail.getUint32(end + 16, true);
  if (count === 0xffff || offset === 0xffffffff || offset + size > file.size) throw new Error("The zip's directory is not where it says.");

  const dir = new DataView(await file.slice(offset, offset + size).arrayBuffer());
  const decoder = new TextDecoder();
  const entries = [];
  for (let at = 0; entries.length < count; ) {
    if (at + 46 > dir.byteLength || dir.getUint32(at, true) !== ENTRY) throw new Error("The zip's directory is damaged.");
    const nameLength = dir.getUint16(at + 28, true);
    entries.push({
      name: decoder.decode(new Uint8Array(dir.buffer, at + 46, nameLength)),
      method: dir.getUint16(at + 10, true),
      size: dir.getUint32(at + 20, true),
      offset: dir.getUint32(at + 42, true),
    });
    at += 46 + nameLength + dir.getUint16(at + 30, true) + dir.getUint16(at + 32, true);
  }
  return entries;
}

// The text of a small file that is stored, not packed (the export stores bundle.json so), or null.
export async function readStoredText(file, entry, maxBytes = 64 * 1024) {
  if (entry.method !== 0 || entry.size > maxBytes) return null;
  const header = new DataView(await file.slice(entry.offset, entry.offset + 30).arrayBuffer());
  if (header.byteLength < 30 || header.getUint32(0, true) !== LOCAL) return null;
  const start = entry.offset + 30 + header.getUint16(26, true) + header.getUint16(28, true);
  return new TextDecoder().decode(await file.slice(start, start + entry.size).arrayBuffer());
}
