/* `$1r` text tables -- docs/formats/SHOP_GALLERY.md §3. The shop's text files
 * and the FMV subtitle .bin files share this container. A name resolves to a
 * run of typed segments; type 1 is text, and the others (colour changes, for
 * example) carry inline values that plain text does not need. */

import { cstr, u32 } from "./bytes.ts";

export const TEXT_TABLE_MAGIC = 0x72312487;
const TEXT_SEGMENT = 1;
const NAME_SIZE = 0x20;
const NAME_STRIDE = 0x28;
const UTF8 = new TextDecoder("utf-8", { fatal: true });

/** Parse a text table into name -> plain text, with styling removed. */
export function parseTextTable(data: Uint8Array,
                               path = "text table"): Map<string, string> {
    const requireRange = (offset: number, length: number, label: string): void => {
        if (offset + length > data.length)
            throw new Error(`${path}: ${label} exceeds the file`);
    };
    requireRange(0, 0x28, "header");
    if (u32(data, 0) !== TEXT_TABLE_MAGIC)
        throw new Error(`${path}: not a text table`);
    const count = u32(data, 4);
    const names = u32(data, 0x08);
    const index = u32(data, 0x10);
    const segments = u32(data, 0x18);
    const text = u32(data, 0x20);
    requireRange(names, count * NAME_STRIDE, "name table");

    const out = new Map<string, string>();
    for (let i = 0; i < count; i++) {
        const record = names + i * NAME_STRIDE;
        const name = cstr(data.subarray(record, record + NAME_SIZE));
        const run = index + u32(data, record + 0x24);
        requireRange(run, 8, `${name} index`);
        const segmentCount = u32(data, run);
        const first = segments + u32(data, run + 4);
        requireRange(first, segmentCount * 8, `${name} segments`);
        let value = "";
        for (let j = 0; j < segmentCount; j++) {
            const segment = first + j * 8;
            if (u32(data, segment) !== TEXT_SEGMENT) continue;
            const start = text + u32(data, segment + 4);
            const end = data.indexOf(0, start);
            if (end < 0) throw new Error(`${path}: ${name} is not NUL-terminated`);
            value += UTF8.decode(data.subarray(start, end));
        }
        out.set(name, value);
    }
    return out;
}
