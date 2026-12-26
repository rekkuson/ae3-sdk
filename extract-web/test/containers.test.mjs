/* Nested containers, compressed direct textures and cutscene streams, from
 * synthetic data. */

import assert from "node:assert/strict";
import { deflateSync } from "node:zlib";
import test from "node:test";
import {
    BytesSource, Vfi, demuxCutscene, demuxFmv, inspectCutscene, locateCutscenes,
    locateNestedContainers, parseFmvSubtitles, readImageTexture, readNestedAssets,
    scanImageTextures, sniff,
} from "../src/index.ts";
import { buildFmv, buildFmvSubtitles, buildSz, buildVfi } from "./fixtures.mjs";

const enc = new TextEncoder();
const join = (...parts) => Uint8Array.from(parts.flatMap(part =>
    typeof part === "string" ? [...enc.encode(part)] : [...part]));
const u16 = value => [value & 0xff, value >> 8];
const u32 = value => [...u16(value & 0xffff), ...u16(value >>> 16)];
const field = (text, size) => join(text, new Uint8Array(size - text.length));

async function openFiles(files) {
    return Vfi.open(new BytesSource(buildVfi(
        Object.entries(files).map(([path, data]) => ({ path, data })))));
}

async function assets(vfi, path, slots) {
    const out = [];
    for await (const asset of readNestedAssets(vfi, vfi.find(path), slots))
        out.push([asset.slot, asset.index, asset.name, asset.type,
                  new TextDecoder().decode(asset.bytes)]);
    return out;
}

/** Compressed monkeybook: member headers aligned to 16 bytes. */
function buildMonkeybook(slots) {
    const expanded = slots.map(members => {
        let slot = new Uint8Array();
        for (const [kind, name, data] of members) {
            slot = join(slot, field(kind, 4), u32(data.length), new Uint8Array(8),
                        field(name, 0x20), data);
            slot = join(slot, new Uint8Array(-slot.length & 15));
        }
        return join(slot, "end\0", new Uint8Array(12));
    });
    const size = Math.max(...expanded.map(slot => slot.length));
    const streams = expanded.map(slot => {
        const padded = join(slot, new Uint8Array(size - slot.length));
        return join(u32(size), deflateSync(padded).subarray(2));
    });
    const stride = (Math.max(...streams.map(stream => stream.length)) + 31) & ~15;
    return join(field("monkeybook", 16), u32(slots.length), u32(size), u32(stride),
                new Uint8Array(0x24), ...streams.map(stream =>
                    join(stream, new Uint8Array(stride - 16 - stream.length),
                         u32(stream.length), new Uint8Array(12))));
}

const BOOK = buildMonkeybook([
    [["pts", "body", "odd"], ["tm2", "skin", "texture"]],
    [["anm", "wave", "tracks"], ["xml", "opt", "<x/>"]],
]);

test("monkeybook: aligned members, renamed kinds and single-slot reads", async () => {
    const vfi = await openFiles({ "etc/book.dat": BOOK });
    assert.equal(sniff(BOOK), "monkeybook");
    assert.deepEqual(await assets(vfi, "etc/book.dat"), [
        [0, 0, "body", "i3d", "odd"],
        [0, 1, "skin", "tm2", "texture"],
        [1, 0, "wave", "i3m", "tracks"],
        [1, 1, "opt", "xml", "<x/>"],
    ]);
    assert.deepEqual((await assets(vfi, "etc/book.dat", [1])).map(row => row[2]),
                     ["wave", "opt"]);
    await assert.rejects(assets(vfi, "etc/book.dat", [2]), /no slot 2/);
});

test("cutscene: assets are returned and scene chunks are stepped over", async () => {
    const asset = (tag, name, pad, data) => join(
        u16(tag), u16(0), field(name, 0x20), u32(pad), u32(data.length),
        new Uint8Array(pad), data);
    const rdi = join(
        u16(0x8008), u16(15), u32(0), u32(3), "lua",
        asset(0x8004, "face", 8, "tex"),
        u16(0x0007), u16(12), new Uint8Array(8),
        asset(0x8003, "prop", 0, "model"),
        new Uint8Array(6));
    const vfi = await openFiles({
        "demo/s1.rdi": rdi, "demo/bad.rdi": join(u16(0x0007), u16(200), new Uint8Array(8)),
    });
    assert.deepEqual(await assets(vfi, "demo/s1.rdi"), [
        [null, 0, "script", "luc", "lua"],
        [null, 1, "face", "tm2", "tex"],
        [null, 2, "prop", "i3d", "model"],
    ]);
    await assert.rejects(assets(vfi, "demo/bad.rdi"), /bad chunk 0x7/);
});

test("effects: decimal sizes, texture alignment and XML terminators", async () => {
    const vfi = await openFiles({
        "a/area.eft.sz": await buildSz(join("fx\0", "4\0", new Uint8Array(11), "TIM2", "\0")),
        "a/area.eff.sz": await buildSz(join("B\0", "4\0one\0<a/>\0", "4\0two\0<b/>\0", "\0")),
        "a/bad.eff": join("B\0", "99\0one\0<a/>\0"),
    });
    assert.deepEqual(await assets(vfi, "a/area.eft.sz"), [[null, 0, "fx", "tm2", "TIM2"]]);
    assert.deepEqual(await assets(vfi, "a/area.eff.sz"), [
        [null, 0, "one", "xml", "<a/>"], [null, 1, "two", "xml", "<b/>"],
    ]);
    await assert.rejects(assets(vfi, "a/bad.eff"), /bad size "99" for one/);
});

test("containers: ordinary .bin files are not mistaken for packfiles", async () => {
    const vfi = await openFiles({
        "etc/book.dat": BOOK, "etc/text.bin": join("something else"), "etc/a.tm2": join("x"),
    });
    assert.deepEqual((await locateNestedContainers(vfi)).map(entry => entry.path),
                     ["etc/book.dat"]);
});

test("images: a compressed direct TIM2 is scanned and re-read", async () => {
    const tim2 = new Uint8Array(0x44);
    tim2.set(join("TIM2", [4, 0, 1, 0]));
    tim2.set(join(u32(0x34), u32(0), u32(4), u16(0x30), u16(0), [0, 1, 0, 3], u16(1), u16(1)),
             0x10);
    const vfi = await openFiles({ "etc/clear_bg.tm2.sz": await buildSz(tim2) });
    const { textures, issues } = await scanImageTextures(vfi);
    assert.equal(issues.length, 0);
    assert.equal(textures[0].fileName, "clear_bg.tm2");
    assert.equal(textures[0].byteLength, tim2.length);
    assert.deepEqual(await readImageTexture(vfi, textures[0]), tim2);
});

/** Turn a synthetic movie into a cutscene, in place. */
function toCutscene(stream) {
    const tag = enc.encode("Mpeg2Video");
    for (let i = 0; i + 16 <= stream.length; i += 16)
        if (tag.every((byte, j) => stream[i + j] === byte))
            stream.set(field("motstream", 16), i);
    return stream;
}

test("cutscene stream: motion chunks replace video and audio is unchanged", async () => {
    const movie = buildFmv().bytes;
    const stream = toCutscene(movie.slice());
    assert.deepEqual(demuxCutscene(stream).wav, demuxFmv(movie).wav);
    assert.throws(() => demuxCutscene(movie), /expected motstream/);

    const vfi = await openFiles({
        "demo/s1.str": stream, "demo/s1.bin": join("b"), "demo/s1.sbt": join("s"),
        "movie/m.str": movie,
    });
    const [scene, ...others] = locateCutscenes(vfi);
    assert.equal(others.length, 0);
    assert.equal(scene.name, "s1");
    assert.deepEqual(scene.subtitles.map(pair => pair.sbt.path), ["demo/s1.sbt"]);
    assert.equal((await inspectCutscene(vfi, scene.stream)).audioTracks, 1);
});

test("cutscene stream: PAL has five audio tracks and a caption pair for each", async () => {
    const movie = buildFmv({ lanes: 5 }).bytes;
    const stream = toCutscene(movie.slice());
    const vfi = await openFiles({
        "debug/uk/demo/s1.str": stream,
        "debug/uk/demo/s1_de.bin": join("b"), "debug/uk/demo/s1_de.sbt": join("s"),
        "debug/uk/demo/s1_uk.bin": join("b"), "debug/uk/demo/s1_uk.sbt": join("s"),
    });
    const [scene] = locateCutscenes(vfi);
    assert.deepEqual(scene.subtitles.map(pair => [pair.id, pair.label]),
                     [["s1_uk", "English (UK)"], ["s1_de", "German"]]);
    assert.equal((await inspectCutscene(vfi, scene.stream)).audioTracks, 5);
    for (const track of [0, 4])
        assert.deepEqual(demuxCutscene(stream, "s1", track).wav,
                         demuxFmv(movie, "s1", track).wav);
    assert.throws(() => demuxCutscene(stream, "s1", 5), /outside 0..4/);
});

test("cutscene stream: the last group can have audio without motion", () => {
    const { bytes } = buildFmv();
    const withChunk = toCutscene(bytes.slice());
    const last = Buffer.from(bytes).lastIndexOf("GroupOfDataInfo");
    bytes.set([0, 0, 0, 0], last + 0x24);          /* no chunks in the group ... */
    bytes.fill(0, last + 0x30);                    /* ... so nothing follows it */
    assert.throws(() => demuxFmv(bytes), /group has no video chunks/);
    assert.deepEqual(demuxCutscene(toCutscene(bytes.slice())).wav, demuxCutscene(withChunk).wav);
});

test("cutscene subtitles: a timed cue without a string is left out", () => {
    const { bin, sbt } = buildFmvSubtitles();
    const cues = parseFmvSubtitles(bin, sbt);
    const extra = new Uint8Array(sbt.length + 16);
    extra.set(sbt.subarray(0, 0x20));
    extra.set(sbt.subarray(0x20), 0x30);
    const view = new DataView(extra.buffer);
    view.setUint32(4, 3, true);
    view.setUint32(0x20, 0xffffffff, true);
    view.setFloat32(0x28, 1, true);
    view.setFloat32(0x2c, 1.25, true);
    assert.deepEqual(parseFmvSubtitles(bin, extra), cues);
    view.setUint32(0x20, 7, true);
    assert.throws(() => parseFmvSubtitles(bin, extra), /cue 1 has index 7/);
});
