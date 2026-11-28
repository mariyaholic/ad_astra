#!/usr/bin/env python3
"""Compose and render the MuseScore MIDI/MusicXML score for Cygnus Live Observatory.

Produces:
  - src/cygnus/publish/static/audio/cygnus-nocturne.mid      (SMF Type-1 MIDI)
  - src/cygnus/publish/static/audio/cygnus-nocturne.musicxml (MuseScore-editable MusicXML)
  - src/cygnus/publish/static/audio/cygnus-nocturne.ogg      (Opus seamless 64s loop)
  - src/cygnus/publish/static/audio/cygnus-nocturne.m4a      (AAC seamless 64s loop)
"""

from __future__ import annotations

import argparse
import math
import shutil
import struct
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from xml.sax.saxutils import escape

PPQ = 480
BPM = 60
BARS = 16
BEATS_PER_BAR = 4
LOOP_BEATS = BARS * BEATS_PER_BAR  # 64 beats = 64.000 s at 60 BPM
LOOP_SECONDS = LOOP_BEATS * (60.0 / BPM)

DEFAULT_SF = Path("/usr/share/sounds/sf3/MuseScore_General_Full.sf3")
FALLBACK_SFS = [
    Path("/usr/share/sounds/sf3/MuseScore_General.sf3"),
    Path("/usr/share/sounds/sf2/FluidR3_GM.sf2"),
    Path("/usr/share/sounds/sf2/TimGM6mb.sf2"),
]

NOTE_NAMES = [
    ("C", 0), ("C", 1), ("D", 0), ("D", 1), ("E", 0), ("F", 0),
    ("F", 1), ("G", 0), ("G", 1), ("A", 0), ("A", 1), ("B", 0),
]


@dataclass(frozen=True)
class Note:
    start_beat: float
    duration_beats: float
    pitch: int
    velocity: int


@dataclass(frozen=True)
class TrackSpec:
    part_id: str
    name: str
    channel: int
    program: int  # 0-indexed GM program
    pan: int
    volume: int
    reverb: int
    chorus: int
    clef: tuple[str, int]
    notes: list[Note]


def _vlq(value: int) -> bytes:
    out = [value & 0x7F]
    value >>= 7
    while value:
        out.append((value & 0x7F) | 0x80)
        value >>= 7
    out.reverse()
    return bytes(out)


def _meta(meta_type: int, payload: bytes) -> bytes:
    return bytes([0xFF, meta_type]) + _vlq(len(payload)) + payload


def _encode_track(events: list[tuple[int, int, bytes]]) -> bytes:
    events.sort(key=lambda item: (item[0], item[1]))
    body = bytearray()
    last_tick = 0
    for tick, _, payload in events:
        delta = max(0, tick - last_tick)
        body.extend(_vlq(delta))
        body.extend(payload)
        last_tick = tick
    body.extend(_vlq(0))
    body.extend(_meta(0x2F, b""))
    return b"MTrk" + struct.pack(">I", len(body)) + bytes(body)


def compose_tracks() -> list[TrackSpec]:
    """Compose a 16-bar D Lydian nocturne (64s at 60 BPM) for MuseScore General."""
    # Four 4-bar harmonic plates: Dmaj9(#11) -> Bm9 -> Gmaj7(#11) -> A6/9sus4
    string_notes: list[Note] = [
        # Bars 1-4: Dmaj9(#11)
        Note(0.0, 16.0, 38, 52),   # D2
        Note(0.0, 15.8, 45, 46),   # A2
        Note(2.0, 13.8, 52, 42),   # E3
        # Bars 5-8: Bm9
        Note(16.0, 16.0, 35, 52),  # B1
        Note(16.0, 15.8, 42, 46),  # F#2
        Note(18.0, 13.8, 50, 42),  # D3
        # Bars 9-12: Gmaj7(#11)
        Note(32.0, 16.0, 31, 50),  # G1
        Note(32.0, 15.8, 43, 46),  # G2
        Note(34.0, 13.8, 50, 42),  # D3
        # Bars 13-16: A6/9sus4
        Note(48.0, 16.0, 33, 50),  # A1
        Note(48.0, 15.8, 45, 45),  # A2
        Note(50.0, 13.8, 52, 40),  # E3
    ]

    warm_pad_notes: list[Note] = [
        # Bars 1-4: D2/F#3/A3/E4
        Note(0.0, 16.0, 54, 46),   # F#3
        Note(0.0, 16.0, 57, 44),   # A3
        Note(4.0, 12.0, 64, 40),   # E4
        # Bars 5-8: Bm9
        Note(16.0, 16.0, 54, 46),  # F#3
        Note(16.0, 16.0, 59, 44),  # B3
        Note(20.0, 12.0, 61, 40),  # C#4
        # Bars 9-12: Gmaj7(#11)
        Note(32.0, 16.0, 55, 46),  # G3
        Note(32.0, 16.0, 59, 44),  # B3
        Note(36.0, 12.0, 66, 40),  # F#4
        # Bars 13-16: A6/9sus4
        Note(48.0, 16.0, 57, 46),  # A3
        Note(48.0, 16.0, 59, 42),  # B3
        Note(52.0, 12.0, 64, 40),  # E4
    ]

    bowed_glass_notes: list[Note] = [
        # High crystalline sustained overtones (Lydian #11 color)
        Note(1.0, 14.0, 66, 36),   # F#4
        Note(5.0, 10.5, 68, 30),   # G#4 (#11)
        Note(8.0, 7.5, 73, 32),    # C#5
        Note(17.0, 14.0, 69, 36),  # A4
        Note(21.0, 10.5, 73, 32),  # C#5
        Note(25.0, 6.5, 78, 28),   # F#5
        Note(33.0, 14.0, 71, 36),  # B4
        Note(37.0, 10.5, 73, 32),  # C#5 (#11 over G)
        Note(41.0, 6.5, 76, 30),   # E5
        Note(49.0, 14.0, 69, 34),  # A4
        Note(53.0, 10.5, 73, 32),  # C#5
        Note(57.0, 6.5, 74, 28),   # D5 (anticipating Dmaj9)
    ]

    harp_notes: list[Note] = [
        # Sparse plucked constellation figures
        Note(0.5, 3.5, 62, 46),    # D4
        Note(2.0, 3.5, 69, 48),    # A4
        Note(3.5, 4.0, 76, 44),    # E5
        Note(8.0, 3.5, 66, 46),    # F#4
        Note(9.5, 3.5, 73, 44),    # C#5
        Note(11.5, 4.0, 78, 42),   # F#5
        Note(16.5, 3.5, 59, 46),   # B3
        Note(18.0, 3.5, 66, 48),   # F#4
        Note(19.5, 4.0, 73, 44),   # C#5
        Note(24.0, 3.5, 69, 46),   # A4
        Note(26.0, 4.0, 74, 42),   # D5
        Note(28.5, 3.5, 78, 40),   # F#5
        Note(32.5, 3.5, 55, 46),   # G3
        Note(34.0, 3.5, 62, 48),   # D4
        Note(35.5, 4.0, 71, 44),   # B4
        Note(40.0, 3.5, 66, 46),   # F#4
        Note(42.0, 3.5, 73, 44),   # C#5
        Note(44.5, 3.5, 76, 40),   # E5
        Note(48.5, 3.5, 57, 46),   # A3
        Note(50.0, 3.5, 64, 46),   # E4
        Note(52.0, 4.0, 71, 44),   # B4
        Note(56.0, 3.5, 66, 44),   # F#4
        Note(58.5, 3.5, 73, 42),   # C#5
        Note(61.0, 3.0, 74, 40),   # D5
    ]

    celesta_notes: list[Note] = [
        # High star-like chimes spaced thinly across bars
        Note(6.0, 2.5, 81, 36),    # A5
        Note(7.5, 3.0, 85, 32),    # C#6
        Note(13.0, 2.5, 80, 30),   # G#5
        Note(14.5, 2.5, 78, 34),   # F#5
        Note(22.0, 2.5, 85, 34),   # C#6
        Note(23.5, 3.0, 83, 32),   # B5
        Note(29.0, 2.5, 81, 34),   # A5
        Note(38.0, 2.5, 85, 36),   # C#6
        Note(39.5, 3.0, 86, 32),   # D6
        Note(45.0, 2.5, 83, 30),   # B5
        Note(54.0, 2.5, 88, 34),   # E6
        Note(55.5, 3.0, 85, 32),   # C#6
        Note(60.0, 3.5, 81, 32),   # A5
    ]

    return [
        TrackSpec("P1", "String Ensemble", 0, 48, 48, 86, 108, 28, ("F", 4), string_notes),
        TrackSpec("P2", "Warm Pad", 1, 89, 54, 78, 112, 42, ("G", 2), warm_pad_notes),
        TrackSpec("P3", "Bowed Glass", 2, 92, 78, 66, 118, 56, ("G", 2), bowed_glass_notes),
        TrackSpec("P4", "Orchestral Harp", 3, 46, 38, 76, 98, 18, ("G", 2), harp_notes),
        TrackSpec("P5", "Celesta", 4, 8, 88, 64, 116, 22, ("G", 2), celesta_notes),
    ]


def write_midi(tracks: list[TrackSpec], path: Path, passes: int = 1) -> None:
    """Write a Standard MIDI File (Type 1) with optional loop repetition for tail-wrapped rendering."""
    tempo_us = int(round(60_000_000 / BPM))
    conductor_events: list[tuple[int, int, bytes]] = [
        (0, 0, _meta(0x03, b"Nocturnus Cygni")),
        (0, 1, _meta(0x58, bytes([4, 2, 24, 8]))),  # 4/4 time
        (0, 2, _meta(0x59, bytes([2, 0]))),          # D major / Lydian key sig
        (0, 3, _meta(0x51, tempo_us.to_bytes(3, "big"))),
    ]
    total_ticks = int(round(LOOP_BEATS * passes * PPQ))
    conductor_events.append((total_ticks, 99, _meta(0x01, b"loop_end")))
    chunks = [_encode_track(conductor_events)]

    for spec in tracks:
        ch = spec.channel
        ev: list[tuple[int, int, bytes]] = [
            (0, 0, _meta(0x03, spec.name.encode("ascii"))),
            (0, 1, bytes([0xC0 | ch, spec.program])),
            (0, 2, bytes([0xB0 | ch, 7, spec.volume])),   # channel volume
            (0, 3, bytes([0xB0 | ch, 10, spec.pan])),     # stereo pan
            (0, 4, bytes([0xB0 | ch, 91, spec.reverb])),  # reverb send
            (0, 5, bytes([0xB0 | ch, 93, spec.chorus])),  # chorus send
        ]
        # Gentle slow expression swell (CC11) across each 4-bar harmonic plate
        for p in range(passes):
            base_beat = p * LOOP_BEATS
            for step in range(LOOP_BEATS * 2):
                beat = base_beat + step * 0.5
                phase = (step * 0.5) / 16.0  # 1 cycle per 4-bar plate
                expr = int(round(92 + 24 * math.sin(math.pi * (phase % 1.0))))
                tick = int(round(beat * PPQ))
                ev.append((tick, 6, bytes([0xB0 | ch, 11, max(48, min(124, expr))])))

            for note in spec.notes:
                start_tick = int(round((base_beat + note.start_beat) * PPQ))
                end_tick = int(round((base_beat + note.start_beat + note.duration_beats) * PPQ))
                ev.append((start_tick, 20, bytes([0x90 | ch, note.pitch, note.velocity])))
                ev.append((end_tick, 10, bytes([0x80 | ch, note.pitch, 0])))
        chunks.append(_encode_track(ev))

    header = b"MThd" + struct.pack(">IHHH", 6, 1, len(chunks), PPQ)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(header + b"".join(chunks))


def _midi_to_xml_pitch(midi_note: int) -> tuple[str, int, int]:
    step, alter = NOTE_NAMES[midi_note % 12]
    octave = (midi_note // 12) - 1
    return step, alter, octave


def _note_type(divisions: int, dur_divs: int) -> tuple[str, bool]:
    beats = dur_divs / divisions
    if beats >= 3.75:
        return ("whole", False)
    if beats >= 2.75:
        return ("half", True)
    if beats >= 1.75:
        return ("half", False)
    if beats >= 1.25:
        return ("quarter", True)
    if beats >= 0.75:
        return ("quarter", False)
    return ("eighth", False)


def write_musicxml(tracks: list[TrackSpec], path: Path) -> None:
    """Write a clean MusicXML 4.0 score openable directly in MuseScore."""
    divisions = 2  # eighth-note grid (8 divisions per 4/4 measure)
    bar_divs = BEATS_PER_BAR * divisions

    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<!DOCTYPE score-partwise PUBLIC "-//Recordare//DTD MusicXML 4.0 Partwise//EN" '
        '"http://www.musicxml.org/dtds/partwise.dtd">',
        '<score-partwise version="4.0">',
        "  <work><work-title>Nocturnus Cygni</work-title></work>",
        "  <identification>",
        '    <creator type="composer">Project Cygnus Observatory</creator>',
        "    <encoding><software>tools/compose_live_audio.py</software></encoding>",
        "  </identification>",
        "  <part-list>",
    ]
    for spec in tracks:
        lines.extend([
            f'    <score-part id="{spec.part_id}">',
            f"      <part-name>{escape(spec.name)}</part-name>",
            f'      <midi-instrument id="{spec.part_id}-I1">',
            f"        <midi-channel>{spec.channel + 1}</midi-channel>",
            f"        <midi-program>{spec.program + 1}</midi-program>",
            f"        <volume>{round(spec.volume * 100 / 127, 1)}</volume>",
            f"        <pan>{round((spec.pan - 64) * 90 / 64, 1)}</pan>",
            "      </midi-instrument>",
            "    </score-part>",
        ])
    lines.append("  </part-list>")

    for spec in tracks:
        lines.append(f'  <part id="{spec.part_id}">')
        for bar_idx in range(BARS):
            bar_start = bar_idx * BEATS_PER_BAR
            bar_end = bar_start + BEATS_PER_BAR
            lines.append(f'    <measure number="{bar_idx + 1}">')
            if bar_idx == 0:
                clef_sign, clef_line = spec.clef
                lines.extend([
                    "      <attributes>",
                    f"        <divisions>{divisions}</divisions>",
                    "        <key><fifths>2</fifths></key>",
                    "        <time><beats>4</beats><beat-type>4</beat-type></time>",
                    f"        <clef><sign>{clef_sign}</sign><line>{clef_line}</line></clef>",
                    "      </attributes>",
                    '      <direction placement="above">',
                    "        <direction-type><metronome>"
                    f"<beat-unit>quarter</beat-unit><per-minute>{BPM}</per-minute>"
                    "</metronome></direction-type>",
                    f'        <sound tempo="{BPM}"/>',
                    "      </direction>",
                ])

            # Collect note segments overlapping this measure, grouped by start division
            slices: dict[int, list[tuple[int, int, bool, bool]]] = {}
            for note in spec.notes:
                n_start = note.start_beat
                n_end = note.start_beat + note.duration_beats
                if n_end <= bar_start or n_start >= bar_end:
                    continue
                seg_start = max(n_start, bar_start)
                seg_end = min(n_end, bar_end)
                div_start = int(round((seg_start - bar_start) * divisions))
                div_dur = max(1, int(round((seg_end - seg_start) * divisions)))
                if div_start + div_dur > bar_divs:
                    div_dur = max(1, bar_divs - div_start)
                tie_start = n_end > bar_end
                tie_stop = n_start < bar_start
                slices.setdefault(div_start, []).append((note.pitch, div_dur, tie_start, tie_stop))

            if not slices:
                lines.extend([
                    "      <note>",
                    "        <rest/>",
                    f"        <duration>{bar_divs}</duration>",
                    "        <type>whole</type>",
                    "      </note>",
                ])
            else:
                cursor = 0
                for div_start in sorted(slices):
                    if div_start > cursor:
                        gap = div_start - cursor
                        rtype, rdot = _note_type(divisions, gap)
                        lines.append("      <note>")
                        lines.append("        <rest/>")
                        lines.append(f"        <duration>{gap}</duration>")
                        lines.append(f"        <type>{rtype}</type>")
                        if rdot:
                            lines.append("        <dot/>")
                        lines.append("      </note>")
                        cursor = div_start

                    chord_notes = sorted(slices[div_start], key=lambda item: item[0])
                    min_dur = min(item[1] for item in chord_notes)
                    for idx, (pitch, div_dur, tie_start, tie_stop) in enumerate(chord_notes):
                        step, alter, octave = _midi_to_xml_pitch(pitch)
                        ntype, ndot = _note_type(divisions, div_dur)
                        lines.append("      <note>")
                        if idx > 0:
                            lines.append("        <chord/>")
                        lines.append("        <pitch>")
                        lines.append(f"          <step>{step}</step>")
                        if alter:
                            lines.append(f"          <alter>{alter}</alter>")
                        lines.append(f"          <octave>{octave}</octave>")
                        lines.append("        </pitch>")
                        lines.append(f"        <duration>{div_dur}</duration>")
                        if tie_stop:
                            lines.append('        <tie type="stop"/>')
                        if tie_start:
                            lines.append('        <tie type="start"/>')
                        lines.append(f"        <type>{ntype}</type>")
                        if ndot:
                            lines.append("        <dot/>")
                        lines.append("      </note>")
                    cursor = min(bar_divs, div_start + min_dur)

                if cursor < bar_divs:
                    gap = bar_divs - cursor
                    rtype, rdot = _note_type(divisions, gap)
                    lines.append("      <note>")
                    lines.append("        <rest/>")
                    lines.append(f"        <duration>{gap}</duration>")
                    lines.append(f"        <type>{rtype}</type>")
                    if rdot:
                        lines.append("        <dot/>")
                    lines.append("      </note>")

            lines.append("    </measure>")
        lines.append("  </part>")

    lines.append("</score-partwise>")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def pick_soundfont(explicit: Path | None) -> Path:
    if explicit is not None:
        if not explicit.exists():
            raise FileNotFoundError(f"SoundFont not found: {explicit}")
        return explicit
    for candidate in [DEFAULT_SF, *FALLBACK_SFS]:
        if candidate.exists():
            return candidate
    raise FileNotFoundError("No MuseScore or General MIDI SoundFont found.")


def render_audio(tracks: list[TrackSpec], out_dir: Path, soundfont: Path) -> None:
    if not shutil.which("fluidsynth") or not shutil.which("ffmpeg"):
        raise RuntimeError("Both fluidsynth and ffmpeg are required to render audio.")

    with tempfile.TemporaryDirectory(prefix="cygnus_audio_") as tmp:
        tmp_dir = Path(tmp)
        render_mid = tmp_dir / "render_2pass.mid"
        raw_wav = tmp_dir / "raw_2pass.wav"
        loop_wav = tmp_dir / "loop_mastered.wav"

        # Render 2 passes so reverb tails from bar 16 ring naturally into pass 2 bar 1
        write_midi(tracks, render_mid, passes=2)
        subprocess.run(
            [
                "fluidsynth",
                "-ni",
                "-T", "wav",
                "-F", str(raw_wav),
                "-r", "48000",
                "-g", "0.52",
                "-R", "1",
                "-C", "1",
                "-o", "synth.reverb.room-size=0.88",
                "-o", "synth.reverb.damp=0.25",
                "-o", "synth.reverb.width=0.95",
                "-o", "synth.reverb.level=0.72",
                str(soundfont),
                str(render_mid),
            ],
            check=True,
        )

        # Extract exact pass 2 (t = 64s..128s), carve midrange slightly for telemetry SFX,
        # normalize to -22 LUFS / -2 dBTP, and wrap a tiny 20ms crossfade at the loop seam.
        filter_chain = (
            f"atrim=start={LOOP_SECONDS - 0.02:.3f}:end={LOOP_SECONDS * 2:.3f},"
            "asetpts=PTS-STARTPTS,"
            "highpass=f=32,"
            "equalizer=f=1800:width_type=q:w=1.2:g=-2.5,"
            "loudnorm=I=-22:TP=-2.0:LRA=9,"
            "asplit=3[headsrc][b1src][b2src];"
            "[headsrc]atrim=start=0:end=0.02,asetpts=PTS-STARTPTS,afade=t=in:st=0:d=0.02[head];"
            f"[b1src]atrim=start=0.02:end={LOOP_SECONDS:.3f},asetpts=PTS-STARTPTS[b1];"
            f"[b2src]atrim=start={LOOP_SECONDS:.3f}:end={LOOP_SECONDS + 0.02:.3f},asetpts=PTS-STARTPTS,"
            "afade=t=out:st=0:d=0.02[b2];"
            "[b2][head]amix=inputs=2:duration=first:normalize=0[seam];"
            "[b1][seam]concat=n=2:v=0:a=1"
        )
        subprocess.run(
            [
                "ffmpeg", "-y", "-v", "error",
                "-i", str(raw_wav),
                "-filter_complex", filter_chain,
                "-ar", "48000", "-ac", "2", "-c:a", "pcm_s24le",
                str(loop_wav),
            ],
            check=True,
        )

        ogg_out = out_dir / "cygnus-nocturne.ogg"
        m4a_out = out_dir / "cygnus-nocturne.m4a"
        subprocess.run(
            [
                "ffmpeg", "-y", "-v", "error",
                "-i", str(loop_wav),
                "-c:a", "libopus", "-b:a", "80k", "-vbr", "on", "-application", "audio",
                str(ogg_out),
            ],
            check=True,
        )
        subprocess.run(
            [
                "ffmpeg", "-y", "-v", "error",
                "-i", str(loop_wav),
                "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart",
                str(m4a_out),
            ],
            check=True,
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path("src/cygnus/publish/static/audio"),
        help="Output directory for MIDI, MusicXML, OGG/Opus, and M4A/AAC files.",
    )
    parser.add_argument("--soundfont", type=Path, default=None, help="Path to SF3/SF2 SoundFont.")
    parser.add_argument("--skip-render", action="store_true", help="Write only MIDI and MusicXML.")
    args = parser.parse_args()

    tracks = compose_tracks()
    write_midi(tracks, args.out_dir / "cygnus-nocturne.mid", passes=1)
    write_musicxml(tracks, args.out_dir / "cygnus-nocturne.musicxml")
    if not args.skip_render:
        sf = pick_soundfont(args.soundfont)
        render_audio(tracks, args.out_dir, sf)
        print(f"Rendered using SoundFont: {sf}")
    for name in ("cygnus-nocturne.mid", "cygnus-nocturne.musicxml", "cygnus-nocturne.ogg", "cygnus-nocturne.m4a"):
        p = args.out_dir / name
        if p.exists():
            print(f"  {p} ({p.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
