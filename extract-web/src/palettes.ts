/* Palette swaps (`cl2`) -- docs/formats/DATA_BIN.md. Oracle: tools/ae3tools/tm2.py.
 *
 * A PCK can hold spare palettes for a texture in the same package. Each names
 * the texture that it recolours in its `pictname` attribute. */

import { attrsOf, memberBytes, typeOf, unpackPck } from "./pck.ts";
import { inflateSz } from "./sz.ts";
import { type Vfi, type VfiEntry } from "./vfi.ts";

export interface PaletteSwap {
    name: string;
    /** Name of the texture that the palette is for. */
    baseName: string;
    /** Original TIM2 bytes of that texture; null when the package lacks it. */
    base: Uint8Array | null;
    /** Original CLT2 bytes; pass both to recolorTim2. */
    palette: Uint8Array;
}

/** Read the palette swaps in one `.pck` or `.pck.sz`. */
export async function readPaletteSwaps(vfi: Vfi, entry: VfiEntry): Promise<PaletteSwap[]> {
    const stored = await vfi.read(entry);
    const pck = /\.sz$/i.test(entry.path) ? await inflateSz(stored, entry.path) : stored;
    const members = unpackPck(pck, entry.path) ?? [];
    return members.filter(member => typeOf(member.attrs) === "cl2").map(member => {
        const baseName = attrsOf(member.attrs).pictname;
        if (typeof baseName !== "string")
            throw new Error(`${entry.path}: palette ${member.name} names no texture`);
        const base = members.find(candidate =>
            typeOf(candidate.attrs) === "tm2" && candidate.name === baseName);
        return {
            name: member.name,
            baseName,
            base: base ? memberBytes(pck, base) : null,
            palette: memberBytes(pck, member),
        };
    });
}
