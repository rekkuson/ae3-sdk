/* Shop gallery: synthetic archive, item table and text table. No game data. */

import assert from "node:assert/strict";
import test from "node:test";
import {
    BytesSource, Vfi, decodeTim2, gallerySlots, locateShopGalleries,
    parseTextTable, readShopGallery,
} from "../src/index.ts";
import { buildSz, buildVfi } from "./fixtures.mjs";

const enc = new TextEncoder();
const SHOP = "debug/us/etc/shop/";

/** 1x1 RGBA32 TIM2 whose red channel identifies it. */
function buildTim2(red) {
    const out = new Uint8Array(0x44);
    const view = new DataView(out.buffer);
    out.set(enc.encode("TIM2"));
    out[4] = 4;
    out[6] = 1;
    view.setUint32(0x10, 0x34, true);
    view.setUint32(0x18, 4, true);
    view.setUint16(0x1c, 0x30, true);
    out[0x21] = 1;
    out[0x23] = 3;
    view.setUint16(0x24, 1, true);
    view.setUint16(0x26, 1, true);
    out.set([red, 0, 0, 0x80], 0x40);
    return out;
}

function buildArchive(names) {
    const size = 0x30 + 0x44 + 4;
    const out = new Uint8Array(0x40 + names.length * size);
    const view = new DataView(out.buffer);
    out.set(enc.encode("packfile"));
    view.setUint32(0x10, names.length, true);
    view.setUint32(0x14, size, true);
    names.forEach((name, slot) => {
        const offset = 0x40 + slot * size;
        out.set(enc.encode("tm2"), offset);
        view.setUint32(offset + 4, 0x44, true);
        out.set(enc.encode(name), offset + 0x10);
        out.set(buildTim2(slot + 1), offset + 0x30);
        out.set(enc.encode("end"), offset + 0x74);
    });
    return out;
}

function buildItems(items) {
    const out = new Uint8Array(items.length * 0x30);
    const view = new DataView(out.buffer);
    items.forEach(([item, kind, pages = 0], i) => {
        out.set(enc.encode(item), i * 0x30);
        out.set(enc.encode(kind), i * 0x30 + 0x10);
        view.setUint32(i * 0x30 + 0x28, pages, true);
    });
    return out;
}

/** entries: [name, [[type, string | number], ...]] */
function buildText(entries) {
    const segmentCount = entries.reduce((sum, [, run]) => sum + run.length, 0);
    const index = 0x30 + entries.length * 0x28;
    const segments = index + entries.length * 8;
    const text = segments + segmentCount * 8;
    const pool = [];
    const out = new Uint8Array(text + 0x200);
    const view = new DataView(out.buffer);
    [0x72312487, entries.length, 0x30, 0, index, 0, segments, 0, text]
        .forEach((word, i) => view.setUint32(i * 4, word, true));
    let segment = 0;
    entries.forEach(([name, run], i) => {
        const record = 0x30 + i * 0x28;
        out.set(enc.encode(name), record);
        view.setUint32(record + 0x20, 1, true);
        view.setUint32(record + 0x24, i * 8, true);
        view.setUint32(index + i * 8, run.length, true);
        view.setUint32(index + i * 8 + 4, segment * 8, true);
        for (const [type, value] of run) {
            const at = segments + segment++ * 8;
            view.setUint32(at, type, true);
            view.setUint32(at + 4, type === 1 ? pool.length : value, true);
            if (type === 1) pool.push(...enc.encode(value), 0);
        }
    });
    out.set(pool, text);
    return out.subarray(0, text + pool.length);
}

const ITEMS = buildItems([
    ["enemy_1", "PLOTZKB"],
    ["movie_1", "MOV"],                         // has no gallery picture
    ["hint_1", "HINTHINT", 2],
    ["", ""],
]);
const TEXT = buildText([
    ["enemy_1", [[1, "Robot"]]],
    ["hint_1", [[1, "Hint"]]],
    ["hint_1_text", [[1, "Get the "], [4, 0xffff00], [1, "café"], [4, 0xffffff]]],
    ["hint_1_text_1", [[1, "Page two"]]],
]);

async function openShop(files) {
    return Vfi.open(new BytesSource(buildVfi(
        Object.entries(files).map(([name, data]) => ({ path: SHOP + name, data })))));
}

test("gallery: slots join to items, hint pages, titles and source pixels", async () => {
    const vfi = await openShop({
        "itemdata.bin": buildArchive(["pic_a", "map001", "map002", "filler", "filler"]),
        "items.bin.sz": await buildSz(ITEMS),
        "itemtext.bin.sz": await buildSz(TEXT),
    });
    const [archive, ...others] = locateShopGalleries(vfi);
    assert.equal(archive.path, `${SHOP}itemdata.bin`);
    assert.equal(others.length, 0);

    const gallery = await readShopGallery(vfi, archive);
    assert.deepEqual(
        gallery.map(({ slot, item, category, page, name, title, caption }) =>
            [slot, item, category, page, name, title, caption]),
        [
            [0, "enemy_1", "enemy", 0, "pic_a", "Robot", null],
            [1, "hint_1", "hint", 0, "map001", "Hint", "Get the café"],
            [2, "hint_1", "hint", 1, "map002", "Hint", "Page two"],
        ]);
    assert.deepEqual(gallery.map(p => decodeTim2(p.bytes).rgba[0]), [1, 2, 3]);
    assert.equal(gallery[0].pictures[0].width, 1);
});

test("gallery: a table that does not fit the archive is rejected", async () => {
    assert.throws(() => gallerySlots(ITEMS, 6), /describe 5 pictures, archive has 6/);
    assert.throws(() => gallerySlots(ITEMS.subarray(1), 5), /whole number of items/);
    assert.throws(() => gallerySlots(buildItems([["hint_1", "HINTHINT", 5]]), 4),
                  /5 pages/);
    const vfi = await openShop({ "itemdata.bin": buildArchive(["pic_a"]) });
    await assert.rejects(readShopGallery(vfi, locateShopGalleries(vfi)[0]),
                         /items\.bin\.sz is missing/);
});

test("text table: bad magic and truncated data are rejected", () => {
    assert.throws(() => parseTextTable(new Uint8Array(0x30)), /not a text table/);
    assert.throws(() => parseTextTable(TEXT.subarray(0, 0x60)), /exceeds the file/);
    assert.throws(() => parseTextTable(TEXT.subarray(0, -1)), /not NUL-terminated/);
});
