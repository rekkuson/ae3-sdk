/* Bitmap fonts (`.apefnt`) -- docs/formats/CONTAINERS.md §5. Oracle:
 * tools/ae3tools/font.py. Glyph metrics are not decoded. */

import { cstr, u32 } from "./bytes.ts";
import { inflateSz } from "./sz.ts";

const PAGE_TABLE = 0x80;

export interface FontInfo {
    name: string;
    /** Character set, as named in the header. */
    charset: string;
    /** Size of each page in pixels. */
    width: number;
    height: number;
    pageCount: number;
}

export function inspectFont(data: Uint8Array, path = "font"): FontInfo {
    if (data.length < PAGE_TABLE) throw new Error(`${path}: truncated font header`);
    const info = {
        name: cstr(data.subarray(0, 0x20)),
        charset: cstr(data.subarray(0x20, 0x30)),
        width: u32(data, 0x40),
        height: u32(data, 0x44),
        pageCount: u32(data, 0x48),
    };
    if (!info.width || !info.height || PAGE_TABLE + info.pageCount * 8 > data.length)
        throw new Error(`${path}: invalid font header`);
    return info;
}

/** Decode one page to RGBA pixels, as white ink on transparent. */
export async function decodeFontPage(data: Uint8Array, page: number,
                                     path = "font"): Promise<Uint8ClampedArray> {
    const { width, height, pageCount } = inspectFont(data, path);
    if (!Number.isInteger(page) || page < 0 || page >= pageCount)
        throw new Error(`${path}: no page ${page}`);
    const start = PAGE_TABLE + pageCount * 8 + u32(data, PAGE_TABLE + page * 8);
    const end = start + u32(data, PAGE_TABLE + page * 8 + 4);
    if (end > data.length) throw new Error(`${path}: page ${page} is out of range`);
    const bits = await inflateSz(data.subarray(start, end), `${path}[${page}]`);
    if (bits.length * 8 !== width * height)
        throw new Error(`${path}: page ${page} is ${bits.length} bytes, expected ${width}x${height} bits`);
    const rgba = new Uint8ClampedArray(width * height * 4).fill(255);
    for (let pixel = 0; pixel < width * height; pixel++)
        if (bits[pixel >> 3]! >> (pixel & 7) & 1) rgba[pixel * 4 + 3] = 0;
    return rgba;
}
