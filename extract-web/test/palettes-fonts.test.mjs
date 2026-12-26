/* Palette swaps and bitmap fonts, from synthetic data. */

import assert from "node:assert/strict";
import { deflateSync } from "node:zlib";
import test from "node:test";
import {
    BytesSource, Vfi, decodeFontPage, inspectClt2, inspectFont,
    readPaletteSwaps, recolorTim2,
} from "../src/index.ts";
import { buildPck, buildSz, buildVfi } from "./fixtures.mjs";

const u16 = value => [value & 0xff, value >> 8];
const u32 = value => [...u16(value & 0xffff), ...u16(value >>> 16)];
const text = value => [...new TextEncoder().encode(value)];

/** A 2x1 four-bit picture using colors 0 and 1, or its palette alone. */
function buildPicture(magic, colors, { image = true, format = 0 } = {}) {
    const clut = colors.flat();
    const pixels = image ? [0x10, 0, 0, 0] : [];
    return Uint8Array.from([
        ...text(magic), 4, format, ...u16(1), ...new Array(format ? 0x78 : 8).fill(0),
        ...u32(0x30 + pixels.length + clut.length), ...u32(clut.length), ...u32(pixels.length),
        ...u16(0x30), ...u16(colors.length), 0, 1, 3, 4, ...u16(2), ...u16(1),
        ...new Array(0x18).fill(0), ...pixels, ...clut,
    ]);
}

const BASE = buildPicture("TIM2", [[1, 2, 3, 0x80], [4, 5, 6, 0x80]]);
const COLORS = [[10, 20, 30, 0x80], [40, 50, 60, 0x40]];
const EXPECTED = [10, 20, 30, 255, 40, 50, 60, 127];

test("palettes: a CLT2 replaces the texture's colors, with either header size", () => {
    for (const format of [0, 1]) {
        const palette = buildPicture("CLT2", COLORS, { image: false, format });
        const image = recolorTim2(BASE, palette);
        assert.deepEqual([...image.rgba], EXPECTED);
        assert.equal(image.width, 2);
        assert.deepEqual(inspectClt2(palette), { colorCount: 2, clutType: 3 });
    }
});

test("palettes: bad magic and too few colors fail", () => {
    assert.throws(() => recolorTim2(BASE, BASE), /not a CLT2 palette/);
    const short = buildPicture("CLT2", COLORS.slice(0, 1), { image: false });
    assert.throws(() => recolorTim2(BASE, short), /palette index 1 exceeds 1/);
});

test("palettes: swaps are paired by pictname, and a missing texture is reported", async () => {
    const palette = buildPicture("CLT2", COLORS, { image: false });
    const pck = buildPck([
        { name: "face", attrs: "tm2", data: BASE },
        { name: "face_red", attrs: "cl2 pictname=face", data: palette },
        { name: "hat_red", attrs: "cl2 pictname=hat", data: palette },
    ]);
    const vfi = await Vfi.open(new BytesSource(buildVfi([
        { path: "a/character.pck.sz", data: await buildSz(pck) },
    ])));
    const [face, hat] = await readPaletteSwaps(vfi, vfi.entries[0]);
    assert.equal(face.name, "face_red");
    assert.deepEqual([...recolorTim2(face.base, face.palette).rgba], EXPECTED);
    assert.equal(hat.baseName, "hat");
    assert.equal(hat.base, null);
});

test("fonts: pages are inverted one-bit pixels, lowest bit first", async () => {
    const page = bits => Uint8Array.from([...u32(bits.length),
        ...deflateSync(Uint8Array.from(bits)).subarray(2)]);
    const pages = [page([0b11111110]), page([0b01111111])];
    const header = [...text("round"), ...new Array(27).fill(0),
                    ...text("jis"), ...new Array(29).fill(0),
                    ...u32(8), ...u32(1), ...u32(2)];
    const table = [...u32(0), ...u32(pages[0].length),
                   ...u32(pages[0].length), ...u32(pages[1].length)];
    const font = Uint8Array.from([
        ...header, ...new Array(0x80 - header.length).fill(0), ...table, ...pages[0], ...pages[1],
    ]);
    assert.deepEqual(inspectFont(font), {
        name: "round", charset: "jis", width: 8, height: 1, pageCount: 2,
    });
    const ink = async index => [...await decodeFontPage(font, index)]
        .filter((_, i) => i % 4 === 3).map(Boolean).indexOf(true);
    assert.deepEqual([await ink(0), await ink(1)], [0, 7]);
    await assert.rejects(decodeFontPage(font, 2), /no page 2/);
});
