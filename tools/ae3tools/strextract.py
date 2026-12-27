#!/usr/bin/env python3
"""Extract FMVs and cutscene audio from Ape Escape 3's `.str` container.

  DATA.BIN  ──VFI──>  debug/*/movie/*.str       "str\\0" container, 22 movies
                        ├─ MPEG-2 elementary video  (chunked, tag "Mpeg2Video")
                        └─ PS-ADPCM audio           (untagged, in the chunk gaps)

  DATA.BIN  ──VFI──>  debug/*/demo/*.str        the same container, 23 real-time cutscenes
                        ├─ motion data for the game's own renderer (tag "motstream")
                        └─ PS-ADPCM audio

A cutscene has no video, so it yields a .wav, plus an .srt when it has subtitles. Its
motion chunks are skipped; `ae3 extract` gets its models and textures from the .rdi.

The `.str` files are NOT MPEG program streams -- there is no 0x000001BA pack header and no
PES layer anywhere in them. Video is a *raw MPEG-2 elementary stream* sliced into tagged
chunks (fed straight to the PS2's IPU), and audio is raw SPU2 ADPCM living in the untagged
space between them. So both halves are recovered by walking the chunk table, and ffmpeg
takes the resulting .m2v directly.

LAYOUT
  0x000  file header (see HDR below), rest of the 0x800 sector zero-padded
  0x800  audio preload -- hdr.preload bytes, untagged
         then, repeating: GroupOfDataInfo chunk, its Mpeg2Video chunks, an audio gap

CHUNK (uniform for every tag)
  +0x00  char[16]  tag, NUL-padded ("Mpeg2Video", "motstream", "GroupOfDataInfo")
  +0x10  u32       index   -- video: field index of the chunk's first frame
  +0x14  u32       payload size in bytes
  +0x18  u32[2]    zero
  +0x20  payload, then padding to a 16-byte boundary

GroupOfDataInfo payload is u32[4] = (fields_in_group, video_chunks_in_group, ?, 0). The
third word does not match this group's video *or* audio byte count and is left unnamed --
nothing here needs it. See docs/formats/FMV.md for how the rest was cross-checked.

AUDIO. Each gap is zero padding followed by `hdr.audio_blk` (0x4000) bytes of ADPCM, with
the audio end-aligned against the next chunk. The gaps vary in length; the audio payload
does not. The last group carries no audio. This is not a guess: hdr.audio_total equals
preload + (groups-1) * audio_blk exactly, and every byte before each audio payload is zero.
Channels are interleaved in hdr.interleave (0x400) byte blocks; ADPCM predictor state is
per-channel and must persist across blocks.

FIVE LANGUAGES. PAL streams with speech hold five audio tracks, in the order of LANGUAGES.
The preload region then starts with zero padding of two interleave groups per track, and
every gap holds one audio_blk per track. hdr.audio_total still counts one track. Each track
is written as NAME_uk.wav, NAME_de.wav and so on, and an .mkv gets all of them.

FIELDS, NOT FRAMES. hdr.fields (251) counts *fields* at hdr.field_rate (5994 = 59.94Hz),
i.e. 125.5 frames at 29.97 -- it is not a frame count. Two independent checks agree:
the GroupOfDataInfo counts sum to exactly 251, and the MPEG-2 sequence header says
frame_rate_code=4 (29.97) with field_order=tt.

Provenance: format derived by structural analysis of the container (tags are self-describing)
and verified empirically -- the walk consumes every byte, the per-group chunk counts match
the chunks actually found, and ffmpeg decodes the result with zero errors. See docs/formats/FMV.md.

LEGAL: this is Sony's video. Personal study only. Output stays local,
never under assets/. Do NOT redistribute any extracted asset with the recreation.

Usage:
  tools/strextract.py --list
  ae3 strextract --data DATA.BIN --glob 'new_scene01' --out extracted/fmv
  ae3 strextract --data DATA.BIN --all --out extracted/fmv --mkv
"""
import argparse
import math
import os
import re
import struct
import subprocess
import sys

try:
    from .sbt2srt import convert_bytes
except ImportError:
    from sbt2srt import convert_bytes

SECTOR = 2048
TAGS = (b"Mpeg2Video", b"motstream", b"GroupOfDataInfo")
STREAM_PATH = re.compile(r"debug/([a-z]+)\d*/(movie|demo)/[^/]+\.str")
# Audio track order of a five-language stream, and the ISO 639-2 code of each directory.
LANGUAGES = ("uk", "de", "es", "fr", "it")
ISO_LANGUAGE = {"us": "eng", "uk": "eng", "jp": "jpn", "kr": "kor",
                "de": "deu", "es": "spa", "fr": "fra", "it": "ita"}

# PS/PS2 SPU ADPCM predictor coefficients, scaled by 1/64.
ADPCM_COEF = ((0, 0), (60, 0), (115, -52), (98, -55), (122, -60))


class Hdr:
    """The 0x38-byte `.str` header. Names for words we have evidence for; rest stays raw."""

    def __init__(self, d: bytes):
        if len(d) < SECTOR:
            raise ValueError(f"truncated str header sector: {len(d)} bytes")
        if d[:4] != b"str\0":
            raise ValueError("not a str container (bad magic)")
        if any(d[0x38:SECTOR]):
            raise ValueError("nonzero padding in str header sector at 0x38")
        w = struct.unpack_from("<14I", d, 0)
        self.fields = w[2]          # +0x08 total FIELDS (not frames) -- == sum of group counts
        self.field_rate = w[3]      # +0x0c 5994 = 59.94Hz field rate -> 29.97 fps
        self.groups = w[4]          # +0x10 GroupOfDataInfo count
        self.rate = w[8]            # +0x20 audio sample rate (48000)
        self.channels = w[9]        # +0x24 audio channels (2)
        self.interleave = w[10]     # +0x28 per-channel interleave block (0x400)
        self.audio_blk = w[11]      # +0x2c audio bytes per group gap (0x4000)
        self.preload = w[12]        # +0x30 audio preload before the first group (0x10000)
        self.audio_total = w[13]    # +0x34 total audio bytes == preload + (groups-1)*audio_blk
        if not all((self.fields, self.field_rate, self.groups, self.rate, self.channels,
                    self.interleave, self.audio_blk, self.preload, self.audio_total)):
            raise ValueError("zero value in required str header field")
        channel_group = self.interleave * self.channels
        if self.interleave % 16 or self.audio_blk % channel_group or self.preload % channel_group:
            raise ValueError("invalid channel/interleave arithmetic in str header")
        expected_audio = self.preload + (self.groups - 1) * self.audio_blk
        if self.audio_total != expected_audio:
            raise ValueError(
                f"declared audio total {self.audio_total} != preload/group total "
                f"{expected_audio}")
        if SECTOR + self.preload > len(d):
            raise ValueError(
                f"audio preload ends at 0x{SECTOR + self.preload:x}, past EOF 0x{len(d):x}")

    @property
    def fps(self):
        return self.field_rate / 200.0   # fields/100 -> frames/sec

    @property
    def duration(self):
        return self.fields / (self.field_rate / 100.0)


def decode_adpcm(data: bytes) -> bytes:
    """PS-ADPCM -> signed 16-bit PCM. 16-byte frames, 28 samples each."""
    if len(data) % 16:
        raise ValueError(f"ADPCM length {len(data)} is not a whole number of frames")
    out = bytearray(len(data) // 16 * 28 * 2)
    write = 0
    s1 = s2 = 0
    for p in range(0, len(data), 16):
        hdr = data[p]
        shift, filt = hdr & 0x0F, (hdr >> 4) & 0x0F
        if shift > 12:      # SPU treats an out-of-range shift as 9
            shift = 9
        if filt > 4:        # unused filters behave as 0 rather than indexing off the table
            filt = 0
        f0, f1 = ADPCM_COEF[filt]
        for i in range(14):
            b = data[p + 2 + i]
            for nib in (b & 0x0F, b >> 4):          # low nibble first
                sample = nib << 12
                if sample & 0x8000:                  # sign-extend the 4-bit sample
                    sample -= 0x10000
                sample >>= shift
                sample += (s1 * f0 + s2 * f1) >> 6
                sample = max(-32768, min(32767, sample))
                struct.pack_into("<h", out, write, sample)
                write += 2
                s2, s1 = s1, sample
    return bytes(out)


def wav(pcm_per_ch, rate):
    """Interleave per-channel PCM and wrap in a RIFF header."""
    if not pcm_per_ch or any(len(pcm) != len(pcm_per_ch[0]) for pcm in pcm_per_ch):
        raise ValueError("PCM channels have unequal lengths")
    ch = len(pcm_per_ch)
    samples = len(pcm_per_ch[0]) // 2
    body = bytearray(samples * ch * 2)
    write = 0
    for i in range(samples):
        for pcm in pcm_per_ch:
            body[write:write + 2] = pcm[i * 2:i * 2 + 2]
            write += 2
    byte_rate = rate * ch * 2
    return (b"RIFF" + struct.pack("<I", 36 + len(body)) + b"WAVEfmt " +
            struct.pack("<IHHIIHH", 16, 1, ch, rate, byte_rate, ch * 2, 16) +
            b"data" + struct.pack("<I", len(body)) + bytes(body))


def _chunk(d, off, expected_tag):
    if off + 32 > len(d):
        raise ValueError(f"truncated {expected_tag.decode()} header at 0x{off:x}")
    tag = d[off:off + 16].rstrip(b"\0")
    if tag != expected_tag:
        raise ValueError(
            f"expected {expected_tag.decode()} at 0x{off:x}, found {tag!r}")
    _index, size, reserved0, reserved1 = struct.unpack_from("<4I", d, off + 16)
    if reserved0 or reserved1:
        raise ValueError(f"nonzero chunk reserved word at 0x{off + 0x18:x}")
    payload = off + 32
    padded_end = payload + ((size + 15) & ~15)
    if payload + size > len(d) or padded_end > len(d):
        raise ValueError(
            f"truncated {expected_tag.decode()} payload at 0x{payload:x}: "
            f"{size} bytes exceed EOF 0x{len(d):x}")
    if any(d[payload + size:padded_end]):
        raise ValueError(f"nonzero chunk padding at 0x{payload + size:x}")
    return d[payload:payload + size], padded_end


def _first_group(d, h):
    """Return (offset of the first group, audio track count)."""
    one = SECTOR + h.preload
    five = SECTOR + len(LANGUAGES) * (h.preload + 2 * h.interleave * h.channels)
    for offset, tracks in ((one, 1), (five, len(LANGUAGES))):
        if d[offset:offset + 16] == b"GroupOfDataInfo\0":
            return offset, tracks
    raise ValueError(f"no GroupOfDataInfo at 0x{one:x} or 0x{five:x}")


def demux(d: bytes, tag: bytes = b"Mpeg2Video"):
    """Walk and fully validate the chunk table. Returns (hdr, video, tracks, groups).

    `tracks` holds the ADPCM of each audio track: one, or one per entry of LANGUAGES.
    `tag` is the chunk type that accompanies the audio: b"motstream" for a cutscene, whose
    "video" is then the concatenated motion data.
    """
    h = Hdr(d)
    video_parts = []
    off, track_count = _first_group(d, h)
    preload = off - track_count * h.preload
    audio_parts = [[d[preload + i * h.preload:preload + (i + 1) * h.preload]]
                   for i in range(track_count)]
    gap_audio = track_count * h.audio_blk
    groups = []
    video_chunks = 0

    for group_index in range(h.groups):
        payload, off = _chunk(d, off, b"GroupOfDataInfo")
        if len(payload) != 16:
            raise ValueError(
                f"group {group_index} payload is {len(payload)} bytes instead of 16")
        group = struct.unpack("<4I", payload)
        if group[3] != 0:
            raise ValueError(f"group {group_index} reserved word is 0x{group[3]:08x}")
        groups.append(group)

        for _ in range(group[1]):
            payload, off = _chunk(d, off, tag)
            video_parts.append(payload)
            video_chunks += 1

        if group_index < h.groups - 1:
            next_group = d.find(b"GroupOfDataInfo\0", off)
            if next_group < 0:
                raise ValueError(
                    f"group {group_index} has no following group after 0x{off:x}")
            gap_size = next_group - off
            if gap_size < gap_audio:
                raise ValueError(
                    f"audio gap at 0x{off:x} is {gap_size} bytes, "
                    f"smaller than {gap_audio}")
            padding_end = next_group - gap_audio
            if any(d[off:padding_end]):
                raise ValueError(f"nonzero leading audio-gap padding at 0x{off:x}")
            for i, parts in enumerate(audio_parts):
                start = padding_end + i * h.audio_blk
                parts.append(d[start:start + h.audio_blk])
            off = next_group

    if any(d[off:]):
        raise ValueError(f"nonzero trailing data starts at 0x{off:x}")
    if len(groups) != h.groups:
        raise ValueError(f"walked {len(groups)} groups, header declares {h.groups}")
    fields = sum(group[0] for group in groups)
    if fields != h.fields:
        raise ValueError(f"group fields {fields} != header {h.fields}")
    declared_chunks = sum(group[1] for group in groups)
    if video_chunks != declared_chunks:
        raise ValueError(f"walked {video_chunks} video chunks, groups declare {declared_chunks}")

    tracks = [b"".join(parts) for parts in audio_parts]
    if len(tracks[0]) != h.audio_total:
        raise ValueError(f"walked {len(tracks[0])} audio bytes, header declares {h.audio_total}")
    return h, b"".join(video_parts), tracks, groups


def is_pal(video):
    """Whether an MPEG-2 stream is 25 fps. The .str header says 59.94 Hz even then."""
    return video[:4] == b"\0\0\1\xb3" and video[7] & 0x0F == 3


def _display_aspect(m2v, sample_aspect):
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height", "-of", "csv=p=0", m2v],
        capture_output=True, text=True, check=True)
    try:
        width, height = (int(value) for value in result.stdout.strip().split(",")[:2])
    except (TypeError, ValueError) as error:
        raise RuntimeError(f"ffprobe returned invalid dimensions: {result.stdout!r}") from error
    across, down = sample_aspect
    divisor = math.gcd(width * across, height * down)
    return width * across // divisor, height * down // divisor


def _read_exact(stream, offset, size, label):
    stream.seek(offset)
    data = stream.read(size)
    if len(data) != size:
        raise ValueError(
            f"{label}: read {len(data)} bytes at 0x{offset:x}, expected {size}")
    return data


def _is_cutscene(path):
    return STREAM_PATH.fullmatch(path).group(2) == "demo"


def _subtitle_stem(path):
    """VFI path, without extension or language, of a .str's .bin/.sbt pairs."""
    directory, name = os.path.split(path[:-4])
    if _is_cutscene(path):
        return f"{directory}/{name}"
    match = re.fullmatch(r"new_(scene\d\d)", name)
    return f"{directory}/{match.group(1)}" if match else None


def _write_subtitles(stream_path, entries, stream, outdir):
    """Write an .srt per caption language. Returns [(path, ISO 639-2 code)]."""
    stem = _subtitle_stem(stream_path)
    if stem is None:
        return []
    disc_language = STREAM_PATH.fullmatch(stream_path).group(1)
    pairs = [(stem, disc_language)] + [(f"{stem}_{code}", code) for code in LANGUAGES]
    subtitle_dir = os.path.join(outdir, "subs")
    written = []
    for base, language in pairs:
        key = os.path.basename(base)
        paths = [base + extension for extension in (".bin", ".sbt")]
        present = [path in entries for path in paths]
        if not any(present):
            continue
        if not all(present):
            raise ValueError(f"{stream_path}: incomplete subtitle pair for {key}")
        bin_data = _read_exact(stream, *entries[paths[0]], paths[0])
        sbt_data = _read_exact(stream, *entries[paths[1]], paths[1])
        rendered, _times, _total = convert_bytes(bin_data, sbt_data)
        os.makedirs(subtitle_dir, exist_ok=True)
        path = os.path.join(subtitle_dir, key + ".srt")
        with open(path, "w", encoding="utf-8", newline="\n") as output:
            output.write(rendered)
        written.append((path, ISO_LANGUAGE.get(language, "und")))
    return written


def _decode_track(audio, h):
    """Interleaved ADPCM -> per-channel PCM. State is per channel, so each channel's
    blocks are decoded as one continuous stream."""
    channels = h.channels
    block = h.interleave
    channel_group = block * channels
    if len(audio) % channel_group:
        raise ValueError(
            f"audio length {len(audio)} is not divisible by "
            f"{channels} channels x {block}-byte interleave")
    streams = [bytearray(len(audio) // channels) for _ in range(channels)]
    write_offsets = [0] * channels
    for offset in range(0, len(audio), channel_group):
        for channel in range(channels):
            start = offset + channel * block
            write = write_offsets[channel]
            streams[channel][write:write + block] = audio[start:start + block]
            write_offsets[channel] += block
    return [decode_adpcm(bytes(stream)) for stream in streams]


def extract(name, blob, outdir, mkv=False, subtitles=(), quiet=False, cutscene=False):
    try:
        h, video, tracks, _groups = demux(blob, b"motstream" if cutscene else b"Mpeg2Video")
    except ValueError as error:
        raise ValueError(f"{name}: {error}") from error

    os.makedirs(outdir, exist_ok=True)
    m2v = os.path.join(outdir, name + ".m2v")
    if not cutscene:
        with open(m2v, "wb") as stream:
            stream.write(video)

    wavs = []       # (path, ISO 639-2 code or None)
    for index, audio in enumerate(tracks):
        language = LANGUAGES[index] if len(tracks) > 1 else None
        pcm = _decode_track(audio, h)
        wav_path = os.path.join(outdir, name + (f"_{language}" if language else "") + ".wav")
        with open(wav_path, "wb") as stream:
            stream.write(wav(pcm, h.rate))
        wavs.append((wav_path, ISO_LANGUAGE.get(language)))

    pal = not cutscene and is_pal(video)
    audio_seconds = len(pcm[0]) / 2 / h.rate
    if not quiet:
        languages = f" x{len(tracks)} languages" if len(tracks) > 1 else ""
        print(f"  {name}: {h.fields} fields / {25 if pal else h.fps:.2f}fps = "
              f"{h.duration:.2f}s | "
              f"{'motion' if cutscene else 'video'} {len(video):,}B | "
              f"audio {len(tracks[0]):,}B -> "
              f"{audio_seconds:.2f}s {h.rate}Hz x{h.channels}{languages}")

    if not mkv or cutscene:
        return

    aspect_width, aspect_height = _display_aspect(m2v, (4, 3) if pal else (7, 6))
    output_path = os.path.join(outdir, name + ".mkv")
    command = [
        "ffmpeg", "-y", "-v", "error", "-fflags", "+genpts",
        "-r", "25" if pal else f"{h.field_rate}/200", "-i", m2v,
    ]
    for path, _language in [*wavs, *subtitles]:
        command.extend(["-i", path])
    command.extend(["-map", "0:v"])
    for index, (_path, language) in enumerate(wavs):
        command.extend(["-map", f"{1 + index}:a"])
        if language:
            command.extend([f"-metadata:s:a:{index}", f"language={language}"])
    command.extend([
        "-c:v", "copy", "-c:a", "flac",
        "-aspect", f"{aspect_width}:{aspect_height}",
        "-fps_mode", "passthrough", "-shortest",
    ])
    for index, (_path, language) in enumerate(subtitles):
        command.extend([
            "-map", f"{1 + len(wavs) + index}:s",
            f"-metadata:s:s:{index}", f"language={language}",
        ])
    if subtitles:
        command.extend(["-c:s", "srt", "-disposition:s:0", "default"])
    command.append(output_path)
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(f"{name}: ffmpeg failed: {result.stderr.strip()}")
    if not quiet:
        print(f"      -> {os.path.basename(output_path)} "
              f"({os.path.getsize(output_path):,}B)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True, metavar="DATA_BIN",
                    help="path to DATA.BIN (on the game disc)")
    ap.add_argument("--manifest", default="extracted/databin/MANIFEST.tsv")
    ap.add_argument("--out", default="extracted/fmv")
    ap.add_argument("--glob", help="substring match on the movie or cutscene name")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--mkv", action="store_true",
                    help="also mux a lossless MPEG-2/FLAC/SubRip .mkv via ffmpeg")
    a = ap.parse_args()

    entries = {}
    movies = []
    with open(a.manifest, encoding="utf-8") as manifest:
        for line in manifest:
            parts = line.rstrip("\n").split("\t")
            if len(parts) < 4 or not parts[2].isdigit() or not parts[3].isdigit():
                continue
            path = parts[0]
            entries[path] = (int(parts[2]), int(parts[3]))
            if STREAM_PATH.fullmatch(path):
                movies.append((path, *entries[path]))

    if a.list:
        for path, off, sz in movies:
            n = os.path.basename(path)[:-4]
            kind = "cutscene" if _is_cutscene(path) else "movie"
            print(f"  {n:22} {kind:8} @{off:>13,}  {sz:>12,} B")
        print(f"  {len(movies)} streams, {sum(s for _,_,s in movies):,} B total")
        return

    todo = movies if a.all else [m for m in movies if a.glob and a.glob in os.path.basename(m[0])]
    if not todo:
        print("nothing selected (use --all, --glob, or --list)", file=sys.stderr)
        sys.exit(1)

    with open(a.data, "rb") as stream:
        for path, offset, size in todo:
            cutscene = _is_cutscene(path)
            blob = _read_exact(stream, offset, size, path)
            subtitles = (_write_subtitles(path, entries, stream, a.out)
                         if a.mkv or cutscene else ())
            extract(os.path.basename(path)[:-4], blob, a.out, mkv=a.mkv,
                    subtitles=subtitles, cutscene=cutscene)


if __name__ == "__main__":
    main()
