/* Shop gallery pictures -- docs/formats/SHOP_GALLERY.md.
 *
 * etc/shop/itemdata.bin is a packfile with one TIM2 per slot. Slots carry no
 * item identity of their own: items.bin assigns them in record order, and
 * itemtext.bin names the items. Oracle: tools/ae3tools/gallery.py. */

import { cstr, u32 } from "./bytes.ts";
import { packfileMemberBytes, parsePackfile } from "./packfile.ts";
import { inflateSz } from "./sz.ts";
import { parseTextTable } from "./text-table.ts";
import { inspectTim2, type Tim2PictureInfo } from "./tim2.ts";
import { type Vfi, type VfiEntry } from "./vfi.ts";

const ARCHIVE = /(?:^|\/)etc\/shop\/itemdata\.bin$/i;
const ITEM_STRIDE = 0x30;
const HINT_PAGES = 4;

export type GalleryCategory = "enemy" | "setup" | "doubt" | "secret" | "hint";

const CATEGORIES: Record<string, GalleryCategory> = {
    PLOTZKB: "enemy", PLOTSET: "setup", PLOTDUT: "doubt",
    PLOTSRT: "secret", HINTHINT: "hint",
};

export interface GallerySlot {
    slot: number;
    /** Shop item key, such as `enemy_1`. */
    item: string;
    category: GalleryCategory;
    /** Zero-based page; always 0 except for multi-page hints. */
    page: number;
}

export interface GalleryPicture extends GallerySlot {
    /** Source TIM2 name. Not unique: hints can share a picture. */
    name: string;
    title: string | null;
    caption: string | null;
    pictures: Tim2PictureInfo[];
    /** Original TIM2 bytes; pass to decodeTim2 for pixels. */
    bytes: Uint8Array;
}

/**
 * Assign archive slots to shop items. Photos take one slot. Hints always
 * reserve four and use as many as they have pages; the rest are filler and
 * are left out of the result.
 */
export function gallerySlots(items: Uint8Array, slotCount: number,
                             path = "items.bin"): GallerySlot[] {
    if (items.length % ITEM_STRIDE !== 0)
        throw new Error(`${path}: size ${items.length} is not a whole number of items`);
    const out: GallerySlot[] = [];
    let slot = 0;
    for (let offset = 0; offset < items.length; offset += ITEM_STRIDE) {
        const kind = cstr(items.subarray(offset + 0x10, offset + 0x18));
        const category = CATEGORIES[kind];
        if (!category) continue;
        const item = cstr(items.subarray(offset, offset + 0x10));
        const reserved = category === "hint" ? HINT_PAGES : 1;
        const pages = category === "hint" ? u32(items, offset + 0x28) : 1;
        if (pages > reserved)
            throw new Error(`${path}: ${item} has ${pages} pages, expected at most ${reserved}`);
        for (let page = 0; page < pages; page++)
            out.push({ slot: slot + page, item, category, page });
        slot += reserved;
    }
    if (slot !== slotCount)
        throw new Error(`${path}: items describe ${slot} pictures, archive has ${slotCount}`);
    return out;
}

/** Find the gallery archive for each language on the disc. */
export function locateShopGalleries(vfi: Vfi): VfiEntry[] {
    return vfi.entries.filter(entry => ARCHIVE.test(entry.path));
}

async function readSibling(vfi: Vfi, archive: VfiEntry,
                           name: string): Promise<Uint8Array> {
    const path = archive.path.slice(0, archive.path.lastIndexOf("/") + 1) + name;
    const entry = vfi.entries.find(candidate =>
        candidate.path.toLowerCase() === path.toLowerCase());
    if (!entry) throw new Error(`${archive.path}: ${name} is missing`);
    return inflateSz(await vfi.read(entry), entry.path);
}

/** Read every picture the shop gallery can show, in item order. */
export async function readShopGallery(vfi: Vfi,
                                      archive: VfiEntry): Promise<GalleryPicture[]> {
    const pack = await parsePackfile(await vfi.read(archive), archive.path);
    const slots = gallerySlots(await readSibling(vfi, archive, "items.bin.sz"),
                               pack.slotCount);
    const text = parseTextTable(await readSibling(vfi, archive, "itemtext.bin.sz"),
                                "itemtext.bin");
    return slots.map(info => {
        const members = pack.slots[info.slot]!.members;
        const member = members[0];
        if (members.length !== 1 || member!.kind !== "tm2")
            throw new Error(`${archive.path}: slot ${info.slot} is not a single TIM2`);
        const bytes = packfileMemberBytes(pack, member!);
        const captionKey = `${info.item}_text${info.page ? `_${info.page}` : ""}`;
        return {
            ...info,
            name: member!.name,
            title: text.get(info.item) || null,
            caption: text.get(captionKey) || null,
            pictures: inspectTim2(bytes, `${archive.path}#${info.slot}:${member!.name}`),
            bytes,
        };
    });
}
