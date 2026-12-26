/* Nested containers other than PCK -- docs/formats/CONTAINERS.md. Oracle:
 * tools/ae3tools/containers.py. */

import { ascii, cstr, u16, u32 } from "./bytes.ts";
import { PACKFILE_HEADER_SIZE, packfileMemberBytes, parsePackfile } from "./packfile.ts";
import { inflateSz } from "./sz.ts";
import { type Vfi, type VfiEntry } from "./vfi.ts";

const RDI_MODEL = 0x8003;
const RDI_TEXTURE = 0x8004;
const RDI_LUA = 0x8008;

/* Written extension by member kind, where the member's magic justifies it. */
const KIND_TYPE: Readonly<Record<string, string>> = { pts: "i3d", anm: "i3m" };

export interface NestedAsset {
    /** Slot in a packfile or monkeybook; null in other containers. */
    slot: number | null;
    /** Position in the slot, or in the container when there are no slots. */
    index: number;
    /** Source name. Not unique. */
    name: string;
    /** "tm2", "i3d", "i3m", "ipc", "xml", "luc" or a raw member kind. */
    type: string;
    bytes: Uint8Array;
}

type FlatAsset = Omit<NestedAsset, "slot" | "index">;

function fail(path: string, offset: number, detail: string): never {
    throw new Error(`${path} at 0x${offset.toString(16)}: ${detail}`);
}

function cutsceneAssets(data: Uint8Array, path: string): FlatAsset[] {
    const out: FlatAsset[] = [];
    let offset = 0;
    while (offset + 8 <= data.length) {
        const tag = u16(data, offset);
        let start = 0;
        let end = offset + u16(data, offset + 2);
        let asset: Omit<FlatAsset, "bytes"> | null = null;
        if (tag === RDI_MODEL || tag === RDI_TEXTURE) {
            if (offset + 0x2c > data.length) fail(path, offset, "truncated asset chunk");
            start = offset + 0x2c + u32(data, offset + 0x24);
            end = start + u32(data, offset + 0x28);
            asset = {
                name: cstr(data.subarray(offset + 4, offset + 0x24)),
                type: tag === RDI_MODEL ? "i3d" : "tm2",
            };
        } else if (tag === RDI_LUA) {
            if (offset + 12 > data.length) fail(path, offset, "truncated Lua chunk");
            start = offset + 12;
            end = start + u32(data, offset + 8);
            asset = { name: "script", type: "luc" };
        }
        if (end <= offset || end > data.length)
            fail(path, offset, `bad chunk 0x${tag.toString(16)}`);
        if (asset) out.push({ ...asset, bytes: data.subarray(start, end) });
        offset = end;
    }
    return out;
}

function effectAssets(data: Uint8Array, path: string, textures: boolean): FlatAsset[] {
    const out: FlatAsset[] = [];
    let offset = 0;
    const string = (): string => {
        const end = data.indexOf(0, offset);
        if (end < 0) fail(path, offset, "unterminated string");
        const value = ascii(data.subarray(offset, end));
        offset = end + 1;
        return value;
    };
    if (!textures && string() !== "B") fail(path, 0, "not an effect file");
    for (;;) {
        const record = offset;
        const first = string();
        if (first === "") return out;
        const second = string();
        const [name, sizeText] = textures ? [first, second] : [second, first];
        if (textures) offset = (offset + 15) & ~15;
        const size = Number(sizeText);
        const end = offset + size;
        if (!/^\d+$/.test(sizeText) || end > data.length)
            fail(path, record, `bad size "${sizeText}" for ${name}`);
        out.push({ name, type: textures ? "tm2" : "xml", bytes: data.subarray(offset, end) });
        offset = textures ? end : end + 1;
    }
}

async function* slotAssets(vfi: Vfi, entry: VfiEntry,
                           selected?: Iterable<number>): AsyncGenerator<NestedAsset> {
    const base = vfi.byteOffset(entry);
    const header = await vfi.src.read(base, PACKFILE_HEADER_SIZE);
    if (header.length < PACKFILE_HEADER_SIZE) fail(entry.path, 0, "truncated header");
    const slotCount = u32(header, 0x10);
    const stride = u32(header, 0x18) || u32(header, 0x14);
    if (PACKFILE_HEADER_SIZE + slotCount * stride !== entry.size)
        fail(entry.path, 0x10, `size ${entry.size} does not match ${slotCount} slots of ${stride}`);

    for (const slot of selected ?? Array(slotCount).keys()) {
        if (!Number.isInteger(slot) || slot < 0 || slot >= slotCount)
            throw new Error(`${entry.path}: no slot ${slot}`);
        /* mpack_book.dat is 190 MB, so read each slot as a one-slot packfile. */
        const single = new Uint8Array(PACKFILE_HEADER_SIZE + stride);
        single.set(header);
        new DataView(single.buffer).setUint32(0x10, 1, true);
        const stored = await vfi.src.read(base + PACKFILE_HEADER_SIZE + slot * stride, stride);
        if (stored.length !== stride) fail(entry.path, slot * stride, "short read");
        single.set(stored, PACKFILE_HEADER_SIZE);
        const pack = await parsePackfile(single, `${entry.path}[${slot}]`);
        for (const member of pack.slots[0]!.members)
            yield {
                slot,
                index: member.index,
                name: member.name,
                type: KIND_TYPE[member.kind] ?? member.kind,
                bytes: packfileMemberBytes(pack, member),
            };
    }
}

function containerKind(path: string): string {
    return /\.(rdi|eft|eff|bin|dat)(?:\.sz)?$/i.exec(path)?.[1]!.toLowerCase() ?? "";
}

/** Find every container that readNestedAssets can open. Most `.bin` files are
 *  not packfiles, so those are told apart by their magic. */
export async function locateNestedContainers(vfi: Vfi): Promise<VfiEntry[]> {
    const out: VfiEntry[] = [];
    for (const entry of vfi.entries) {
        const kind = containerKind(entry.path);
        if (kind === "bin" || kind === "dat") {
            const magic = cstr(await vfi.src.read(vfi.byteOffset(entry),
                                                  Math.min(0x10, entry.size)));
            if (magic === "packfile" || magic === "monkeybook") out.push(entry);
        } else if (kind) {
            out.push(entry);
        }
    }
    return out;
}

/**
 * Read the assets in one container. Slotted containers are read one slot at a
 * time; `slots` limits them to the given slot numbers, and is ignored for
 * containers without slots.
 */
export async function* readNestedAssets(vfi: Vfi, entry: VfiEntry,
                                        slots?: Iterable<number>): AsyncGenerator<NestedAsset> {
    const kind = containerKind(entry.path);
    if (kind === "bin" || kind === "dat") {
        yield* slotAssets(vfi, entry, slots);
        return;
    }
    if (!kind) throw new Error(`${entry.path}: not a nested container`);
    const stored = await vfi.read(entry);
    const data = /\.sz$/i.test(entry.path) ? await inflateSz(stored, entry.path) : stored;
    const assets = kind === "rdi" ? cutsceneAssets(data, entry.path)
        : effectAssets(data, entry.path, kind === "eft");
    for (const [index, asset] of assets.entries())
        yield { slot: null, index, ...asset };
}
