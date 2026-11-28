#!/usr/bin/env python3
"""Compose the Cygnus Live catalogue as MIDI, MusicXML, Opus, and AAC."""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import struct
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from xml.sax.saxutils import escape

PPQ = 480
BARS = 16
DEFAULT_TRACK_ID = "nocturnus-cygni"
LYDIAN = (1, 1.12246, 1.25992, 1.49831, 1.88775)
DORIAN_AEOLIAN = (1, 1.12246, 1.18921, 1.49831, 1.78180)
PHRYGIAN = (1, 1.05946, 1.18921, 1.49831, 1.58740)
PHRYGIAN_DOMINANT = (1, 1.05946, 1.25992, 1.49831, 1.58740)
GROUPS = [
    {"group_id": "celestial_lore", "label": "Celestial Lore"},
    {"group_id": "frontier_deities", "label": "Frontier Deities"},
]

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


@dataclass(frozen=True)
class Score:
    id: str
    title: str
    mode: str
    bpm: int
    root_hz: float
    scale_ratios: tuple[float, ...]
    group: str
    fifths: int
    compose: Callable[[], list[TrackSpec]]
    meters: tuple[int, ...] = (4,) * BARS
    beat_type: int = 4

    @property
    def base(self) -> str:
        return "cygnus-nocturne" if self.id == DEFAULT_TRACK_ID else self.id

    @property
    def loop_beats(self) -> int:
        return sum(self.meters) * 4 // self.beat_type

    @property
    def tempo_us(self) -> int:
        return round(60_000_000 / self.bpm)

    @property
    def loop_seconds(self) -> float:
        return self.loop_beats * self.tempo_us / 1_000_000

    def manifest_entry(self) -> dict:
        return {
            "id": self.id, "group": self.group, "title": self.title, "mode": self.mode,
            "bpm": self.bpm, "root_hz": self.root_hz, "scale_ratios": self.scale_ratios,
            "base": self.base, "midi": f"{self.base}.mid", "musicxml": f"{self.base}.musicxml",
        }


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


def chord(notes: list[Note], start: float, length: float, pitches: tuple[int, ...], velocity: int) -> None:
    notes.extend(Note(start, length, pitch, velocity) for pitch in pitches)


def figure(notes: list[Note], start: float, spacing: float, length: float,
           pitches: tuple[int, ...], velocities: tuple[int, ...]) -> None:
    notes.extend(Note(start + index * spacing, length, pitch, velocity)
                 for index, (pitch, velocity) in enumerate(zip(pitches, velocities, strict=True)))


def orchestra(*parts: tuple[str, int, int, int, list[Note]]) -> list[TrackSpec]:
    return [
        TrackSpec(f"P{i + 1}", name, i, program, pan, volume, 106, 24,
                  ("F", 4) if min(note.pitch for note in notes) < 48 else ("G", 2), notes)
        for i, (name, program, pan, volume, notes) in enumerate(parts)
    ]


def compose_sirius() -> list[TrackSpec]:
    harp, bells, strings, celesta = [], [], [], []
    tides = [
        (40, (59, 63, 66, 70, 71, 76), (52, 56, 59, 66)),
        (47, (54, 59, 63, 68, 70, 75), (54, 59, 63, 68)),
        (44, (56, 59, 63, 66, 71, 80), (52, 56, 59, 63)),
        (42, (58, 61, 64, 68, 70, 78), (54, 58, 61, 68)),
    ]
    for phrase, (bass, tide, harmony) in enumerate(tides):
        beat = 18 * phrase
        chord(strings, beat, 9, (bass, *harmony[:2]), 47)
        chord(strings, beat + 9, 9, (bass, *harmony[2:]), 43)
        for bar in (0, 9):
            figure(harp, beat + bar + 0.5, 0.5, 1, tide, (44, 49, 55, 61, 54, 46))
        figure(harp, beat + 13, 0.75, 1.25, tide[::-1], (56, 53, 48, 43, 39, 34))
        figure(celesta, beat + 5, 1.25, 1.5, tide[-3:], (41, 46, 36))
        bells.extend([Note(beat + 4, 2.5, bass + 24, 43),
                      Note(beat + 12, 3.0, tide[-2], 36)])
    return orchestra(("Rising Tide Harp", 46, 42, 86, harp), ("Temple Bells", 14, 83, 65, bells),
                     ("Radiant Strings", 48, 61, 78, strings), ("Dawn Celesta", 8, 88, 65, celesta))


def compose_pleiades() -> list[TrackSpec]:
    celesta, harp, pad = [], [], []
    sisters = [
        ((78, 81, 83, 85, 88, 92, 90), (42, 57, 61, 64)),
        ((76, 81, 83, 87, 90, 93, 88), (47, 54, 63, 69)),
        ((81, 83, 85, 88, 90, 95, 93), (51, 57, 61, 66)),
        ((80, 83, 85, 88, 90, 92, 78), (49, 56, 59, 64)),
    ]
    for phrase, (stars, harmony) in enumerate(sisters):
        beat = 16 * phrase
        chord(pad, beat, 16, harmony, 40)
        for offset, pitches in ((1, stars), (9, (*stars[:6][::-1], stars[-1]))):
            # Six clear attacks and Merope's quiet, shorter seventh.
            figure(celesta, beat + offset, 0.5, 1.5, pitches[:6], (45, 47, 51, 53, 48, 41))
            celesta.append(Note(beat + offset + 3, 0.5, pitches[-1], 19))
            figure(harp, beat + offset + 0.25, 0.5, 1.25,
                   tuple(pitch - 12 for pitch in pitches), (36, 39, 40, 38, 34, 31, 15))
    return orchestra(("Seven Sisters Celesta", 8, 83, 80, celesta),
                     ("Seven Sisters Harp", 46, 39, 70, harp), ("Warm Pad", 89, 64, 81, pad))


def compose_betelgeuse() -> list[TrackSpec]:
    bass, horn, strings, pad = [], [], [], []
    embers = [
        (24, (48, 55, 58), (55, 56, 55)),
        (25, (49, 56, 60), (53, 55, 49)),
        (32, (48, 51, 56), (60, 58, 56)),
        (31, (43, 49, 58), (55, 49, 48)),
    ]
    for phrase, (pedal, harmony, calls) in enumerate(embers):
        beat = 14 * phrase
        bass.extend([Note(beat, 7, pedal, 56), Note(beat + 7, 7, pedal, 49)])
        chord(strings, beat, 14, harmony, 45)
        chord(pad, beat + 2, 11, (harmony[0] - 12, harmony[1]), 34)
        for offset, length, pitch, velocity in zip((1, 5, 9), (4, 3, 5), calls, (43, 56, 38), strict=True):
            horn.append(Note(beat + offset, length, pitch, velocity))
    return orchestra(("Volcanic Contrabass", 43, 57, 91, bass), ("Hunter's Horn", 60, 76, 77, horn),
                     ("Slow Strings", 49, 43, 81, strings), ("Ember Pad", 89, 63, 72, pad))


def compose_andromeda() -> list[TrackSpec]:
    glass, choir, harp, horn = [], [], [], []
    arms = [
        ((43, 55, 58, 62), (62, 67, 70, 74, 79), 50),
        ((48, 55, 60, 64), (64, 67, 72, 76, 79), 55),
        ((46, 53, 58, 65), (65, 70, 74, 77, 82), 53),
        ((50, 57, 60, 65), (65, 69, 72, 74, 77), 50),
    ]
    for phrase, (harmony, spiral, distant) in enumerate(arms):
        beat = 16 * phrase
        chord(choir, beat, 16, harmony[:3], 43)
        choir.append(Note(beat + 6, 9, harmony[-1], 39))
        figure(glass, beat + 1, 2.75, 3.75, spiral, (33, 38, 43, 37, 32))
        figure(harp, beat + 2, 2.25, 2.5, tuple(pitch - 12 for pitch in spiral[::-1]),
               (42, 40, 45, 38, 35))
        horn.append(Note(beat + (10 - phrase), 5.5, distant, 36 + 3 * phrase))
    return orchestra(("Spiral Bowed Glass", 92, 88, 75, glass), ("Coastal Choir", 52, 61, 82, choir),
                     ("Chain Harp", 46, 34, 75, harp), ("Distant Horn", 60, 72, 64, horn))


def compose_neon() -> list[TrackSpec]:
    glass, crystal, celesta = [], [], []
    dreams = [
        ((42, 57, 61, 64, 68), (69, 73, 80), (85, 88, 92)),
        ((38, 54, 57, 61, 64), (68, 74, 81), (80, 85, 90)),
        ((42, 52, 57, 61, 68), (73, 76, 81), (92, 88, 85)),
        ((38, 54, 57, 61, 64), (68, 73, 78), (90, 85, 80)),
    ]
    for phrase, (harmony, harmonics, lights) in enumerate(dreams):
        beat = 16 * phrase
        chord(crystal, beat, 16, harmony[:3], 41)
        chord(crystal, beat + 4, 11.5, harmony[3:], 37)
        figure(glass, beat + 0.5, 3, 9, harmonics, (41, 37, 32))
        figure(celesta, beat + 7.5, 1.75, 2.5, lights, (37, 42, 31))
    return orchestra(("Glass Harmonics", 92, 82, 79, glass),
                     ("Crystal Pad", 98, 58, 82, crystal), ("Dream Celesta", 8, 41, 68, celesta))


def compose_opus() -> list[TrackSpec]:
    organ, choir, strings, bells = [], [], [], []
    verses = [
        ((33, 52, 57, 60), (64, 67, 69, 67)),
        ((41, 48, 57, 60), (65, 64, 60, 62)),
        ((36, 55, 60, 64), (67, 72, 71, 67)),
        ((43, 50, 55, 59), (62, 65, 64, 59)),
    ]
    for phrase, (pedals, chant) in enumerate(verses):
        beat = 15 * phrase
        chord(organ, beat, 8, pedals, 45)
        chord(organ, beat + 8, 7, (pedals[0], pedals[2], chant[-1]), 43)
        chord(strings, beat, 15, (pedals[0] + 12, pedals[1] - 12), 44)
        figure(choir, beat + 1, 3, 3, chant, (45, 49, 54, 44))
        choir.append(Note(beat + 5, 9, pedals[-1] - 12, 36))
        bells.extend([Note(beat, 4, pedals[0] + 24, 45), Note(beat + 12, 3, chant[-1] + 12, 32)])
    return orchestra(("Vaulted Church Organ", 19, 61, 80, organ), ("Liturgical Choir", 52, 76, 85, choir),
                     ("Deep Strings", 48, 44, 77, strings), ("Processional Bells", 14, 85, 62, bells))


def compose_astra() -> list[TrackSpec]:
    voices, celesta, left, right, viola = [], [], [], [], []
    threads = [
        ((55, 59, 62, 66), (79, 81, 83, 85, 86)),
        ((57, 61, 64, 67), (81, 83, 85, 88, 90)),
        ((52, 55, 59, 66), (83, 86, 88, 90, 93)),
        ((54, 57, 61, 69), (81, 85, 86, 90, 85)),
    ]
    for phrase, (harmony, motif) in enumerate(threads):
        beat = 18 * phrase
        chord(voices, beat, 9, harmony[1:], 41)
        chord(voices, beat + 9, 9, (harmony[0], *harmony[2:]), 38)
        figure(viola, beat, 4.5, 4.5, harmony, (47, 43, 46, 41))
        for bar, harp in enumerate((left, right, left, right)):
            start = beat + bar * 4.5
            figure(celesta, start + (0.5 if bar % 2 else 1), 0.5, 1, motif, (41, 44, 49, 46, 38))
            figure(harp, start, 0.75, 1.5, (*harmony[:3], harmony[3] + 12), (44, 47, 41, 37))
    return orchestra(("Zenith Voices", 53, 64, 82, voices), ("Five-Note Celesta", 8, 73, 70, celesta),
                     ("Left Harp", 46, 27, 76, left), ("Right Harp", 46, 102, 76, right),
                     ("Viola", 41, 57, 75, viola))


def compose_s1() -> list[TrackSpec]:
    halo, choir, bells, bass = [], [], [], []
    invocations = [
        (25, (49, 53, 56, 59), (73, 74, 77)),
        (26, (50, 54, 57, 61), (74, 77, 80)),
        (33, (49, 53, 57, 59), (80, 81, 85)),
        (32, (44, 47, 50, 56), (80, 74, 73)),
    ]
    for phrase, (pedal, harmony, call) in enumerate(invocations):
        beat = 14 * phrase
        bass.extend([Note(beat, 7, pedal, 49), Note(beat + 8, 6, pedal, 43)])
        chord(halo, beat, 14, harmony[1:], 41)
        chord(choir, beat + 2, 10, (harmony[0], harmony[2]), 35)
        for offset, interval, octave, velocities in (
            (0.5, 2, -12, (48, 42, 45)),
            (5.5, 1, 0, (40, 35, 37)),
            (8, 0.5, 12, (32, 28, 29)),
            (9.25, 0.25, 24, (22, 20, 18)),
        ):
            figure(bells, beat + offset, interval, 2, tuple(pitch + octave for pitch in call), velocities)
    return orchestra(("Veiled Halo", 94, 74, 82, halo), ("Hidden Choir", 52, 56, 74, choir),
                     ("Recursive Tubular Bells", 14, 86, 74, bells), ("Contrabass", 43, 48, 89, bass))


CELESTIAL, FRONTIER = (group["group_id"] for group in GROUPS)
SCORES = [
    Score(DEFAULT_TRACK_ID, "Nocturnus Cygni · Deneb, Watcher on the Cross",
          "D Lydian", 60, 587.33, LYDIAN, CELESTIAL, 2, compose_tracks),
    Score("sirius-light-of-heaven", "Sirius, Light of Heaven",
          "E Lydian", 74, 659.25, LYDIAN, CELESTIAL, 5, compose_sirius, (4, 5) * 8),
    Score("pleiades-seven-sisters", "Pleiades, the Seven Weeping Sisters",
          "F# Dorian", 68, 739.99, DORIAN_AEOLIAN, CELESTIAL, 4, compose_pleiades),
    Score("betelgeuse-dying-ember", "Betelgeuse, Ember of the Hunter",
          "C Phrygian", 54, 523.25, PHRYGIAN, CELESTIAL, -4, compose_betelgeuse, (4, 3) * 8),
    Score("andromeda-chained-void", "Andromeda, the Chained Princess",
          "G Dorian", 62, 783.99, DORIAN_AEOLIAN, CELESTIAL, -1, compose_andromeda),
    Score("neon-endless-dreamer", "Neon, the Endless Dreamer",
          "D Lydian", 66, 587.33, LYDIAN, FRONTIER, 3, compose_neon),
    Score("opus-vaulted-choir", "Opus, Sovereign of the Vaulted Choir",
          "A Aeolian", 58, 440.00, DORIAN_AEOLIAN, FRONTIER, 0, compose_opus, (4, 4, 4, 3) * 4),
    Score("astra-zenith-throne", "Astra, Weaver of the Zenith Throne",
          "G Lydian", 72, 783.99, LYDIAN, FRONTIER, 2, compose_astra, (9,) * BARS, 8),
    Score("s1-veiled-deity", "S-1, the Veiled Recursive Deity",
          "C# Phrygian Dominant", 56, 554.37, PHRYGIAN_DOMINANT, FRONTIER, 3, compose_s1, (4, 3) * 8),
]


def write_midi(score: Score, tracks: list[TrackSpec], path: Path, passes: int = 1) -> None:
    """Write a Standard MIDI File (Type 1) with optional loop repetition for tail-wrapped rendering."""
    default = score.id == DEFAULT_TRACK_ID
    title = "Nocturnus Cygni" if default else score.title
    conductor_events: list[tuple[int, int, bytes]] = [
        (0, 0, _meta(0x03, title.encode("utf-8"))),
        (0, 2, _meta(0x59, struct.pack("bb", score.fifths, int(score.mode.endswith("Aeolian"))))),
        (0, 3, _meta(0x51, score.tempo_us.to_bytes(3, "big"))),
    ]
    tick = 0
    prior_meter = None
    phrase_ticks = []
    for bar, numerator in enumerate(score.meters * passes):
        if numerator != prior_meter:
            denominator = score.beat_type.bit_length() - 1
            conductor_events.append((tick, 1, _meta(0x58, bytes([numerator, denominator, 24, 8]))))
            prior_meter = numerator
        if bar % 4 == 0:
            phrase_ticks.append(tick)
        tick += numerator * 4 * PPQ // score.beat_type
    total_ticks = tick
    phrase_ticks.append(total_ticks)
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
        # Shared slow expression across each four-bar phrase.
        for start, end in pairwise(phrase_ticks):
            for tick in range(start, end, PPQ // 2):
                phase = (tick - start) / (end - start)
                expr = round(92 + 24 * math.sin(math.pi * phase))
                ev.append((tick, 6, bytes([0xB0 | ch, 11, expr])))
        for p in range(passes):
            base_beat = p * score.loop_beats
            for note in spec.notes:
                start_tick = round((base_beat + note.start_beat) * PPQ)
                end_tick = round((base_beat + note.start_beat + note.duration_beats) * PPQ)
                ev.append((start_tick, 20, bytes([0x90 | ch, note.pitch, note.velocity])))
                ev.append((end_tick, 10, bytes([0x80 | ch, note.pitch, 0])))
        chunks.append(_encode_track(ev))

    header = b"MThd" + struct.pack(">IHHH", 6, 1, len(chunks), PPQ)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(header + b"".join(chunks))


XML_DIVISIONS = 4
NOTE_LENGTHS = [
    (24, "whole", True), (16, "whole", False), (12, "half", True), (8, "half", False),
    (6, "quarter", True), (4, "quarter", False), (3, "eighth", True), (2, "eighth", False),
    (1, "16th", False),
]
FLAT_PITCHES = {1: ("D", -1), 3: ("E", -1), 6: ("G", -1), 8: ("A", -1), 10: ("B", -1)}


def xml_voices(notes: list[Note]) -> list[list[tuple[int, int, list[Note]]]]:
    """Group equal-length chords and give overlapping events separate voices."""
    chords: dict[tuple[int, int], list[Note]] = {}
    for note in notes:
        # The original nocturne uses eighth-note notation with slight MIDI releases.
        start = round(note.start_beat * XML_DIVISIONS)
        end = round((note.start_beat + note.duration_beats) * XML_DIVISIONS)
        chords.setdefault((start, end), []).append(note)

    voices: list[list[tuple[int, int, list[Note]]]] = []
    for (start, end), notes_at_start in sorted(chords.items()):
        for voice in voices:
            if voice[-1][1] <= start:
                break
        else:
            voice = []
            voices.append(voice)
        voice.append((start, end, sorted(notes_at_start, key=lambda note: note.pitch)))
    return voices


def xml_duration(lines: list[str], score: Score, voice: int, start: int, end: int,
                 notes: list[Note], note_start: int, note_end: int) -> None:
    """Write a rest or chord using ordinary durations and visible ties."""
    cursor = start
    for duration, name, dotted in NOTE_LENGTHS:
        while end - cursor >= duration:
            ties = []
            if notes:
                if cursor > note_start:
                    ties.append("stop")
                if cursor + duration < note_end:
                    ties.append("start")
            for index, note in enumerate(notes or [None]):
                dynamics = f' dynamics="{note.velocity * 100 / 90:.1f}"' if note else ""
                lines.append(f"      <note{dynamics}>")
                if index:
                    lines.append("        <chord/>")
                if note:
                    pitch_class = note.pitch % 12
                    step, alter = NOTE_NAMES[pitch_class]
                    if score.fifths < 0:
                        step, alter = FLAT_PITCHES.get(pitch_class, (step, alter))
                    elif score.mode == "C# Phrygian Dominant" and pitch_class == 5:
                        step, alter = "E", 1
                    accidental = f"<alter>{alter}</alter>" if alter else ""
                    lines.append(f"        <pitch><step>{step}</step>{accidental}"
                                 f"<octave>{note.pitch // 12 - 1}</octave></pitch>")
                else:
                    lines.append("        <rest/>")
                lines.append(f"        <duration>{duration}</duration>")
                lines.extend(f'        <tie type="{tie}"/>' for tie in ties)
                lines.extend([f"        <voice>{voice}</voice>", f"        <type>{name}</type>"])
                if dotted:
                    lines.append("        <dot/>")
                if ties:
                    tied = "".join(f'<tied type="{tie}"/>' for tie in ties)
                    lines.append(f"        <notations>{tied}</notations>")
                lines.append("      </note>")
            cursor += duration


def write_musicxml(score: Score, tracks: list[TrackSpec], path: Path) -> None:
    """Write a MusicXML 4.0 score with one editable part per MIDI instrument."""
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        ('<!DOCTYPE score-partwise PUBLIC "-//Recordare//DTD MusicXML 4.0 Partwise//EN" '
         '"http://www.musicxml.org/dtds/partwise.dtd">'),
        '<score-partwise version="4.0">',
        f"  <work><work-title>{escape(score.title)}</work-title></work>",
        "  <identification>",
        '    <creator type="composer">Project Cygnus Observatory</creator>',
        "    <encoding><software>tools/compose_live_audio.py</software></encoding>",
        "  </identification>",
        "  <part-list>",
    ]
    for spec in tracks:
        instrument = f"{spec.part_id}-I1"
        name = escape(spec.name)
        lines.extend([
            f'    <score-part id="{spec.part_id}">',
            f"      <part-name>{name}</part-name>",
            f'      <score-instrument id="{instrument}"><instrument-name>{name}</instrument-name></score-instrument>',
            f'      <midi-instrument id="{instrument}">',
            f"        <midi-channel>{spec.channel + 1}</midi-channel>",
            f"        <midi-program>{spec.program + 1}</midi-program>",
            f"        <volume>{spec.volume * 100 / 127:.1f}</volume>",
            f"        <pan>{(spec.pan - 64) * 90 / 64:.1f}</pan>",
            "      </midi-instrument>",
            "    </score-part>",
        ])
    lines.append("  </part-list>")

    for spec in tracks:
        voices = xml_voices(spec.notes)
        lines.append(f'  <part id="{spec.part_id}">')
        bar_start = 0
        for bar, numerator in enumerate(score.meters):
            bar_length = numerator * 4 * XML_DIVISIONS // score.beat_type
            bar_end = bar_start + bar_length
            lines.append(f'    <measure number="{bar + 1}">')
            if bar == 0 or numerator != score.meters[bar - 1]:
                lines.append("      <attributes>")
                if bar == 0:
                    lines.extend([
                        f"        <divisions>{XML_DIVISIONS}</divisions>",
                        f"        <key><fifths>{score.fifths}</fifths></key>",
                    ])
                lines.append(f"        <time><beats>{numerator}</beats><beat-type>{score.beat_type}</beat-type></time>")
                if bar == 0:
                    sign, line = spec.clef
                    lines.append(f"        <clef><sign>{sign}</sign><line>{line}</line></clef>")
                lines.append("      </attributes>")
            if bar == 0 and spec is tracks[0]:
                lines.extend([
                    '      <direction placement="above">',
                    ("        <direction-type><metronome>"
                     f"<beat-unit>quarter</beat-unit><per-minute>{score.bpm}</per-minute>"
                     "</metronome></direction-type>"),
                    f'        <sound tempo="{score.bpm}"/>',
                    "      </direction>",
                ])

            voices_written = 0
            for index, voice in enumerate(voices, 1):
                events = [(start, end, notes) for start, end, notes in voice
                          if start < bar_end and end > bar_start]
                if not events:
                    continue
                if voices_written:
                    lines.append(f"      <backup><duration>{bar_length}</duration></backup>")
                voices_written += 1
                cursor = bar_start
                for start, end, notes in events:
                    segment_start = max(start, bar_start)
                    segment_end = min(end, bar_end)
                    xml_duration(lines, score, index, cursor, segment_start, [], 0, 0)
                    xml_duration(lines, score, index, segment_start, segment_end, notes, start, end)
                    cursor = segment_end
                xml_duration(lines, score, index, cursor, bar_end, [], 0, 0)

            if not voices_written:
                lines.append(f'      <note><rest measure="yes"/><duration>{bar_length}</duration>'
                             '<voice>1</voice></note>')
            lines.append("    </measure>")
            bar_start = bar_end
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


def render_audio(score: Score, tracks: list[TrackSpec], out_dir: Path, soundfont: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="cygnus_audio_") as tmp:
        tmp_dir = Path(tmp)
        render_mid = tmp_dir / "render_2pass.mid"
        raw_wav = tmp_dir / "raw_2pass.wav"
        loop_wav = tmp_dir / "loop_mastered.wav"

        # Render two passes so reverb tails are already present at the second downbeat.
        write_midi(score, tracks, render_mid, passes=2)
        subprocess.run(
            [
                "fluidsynth",
                "-ni",
                "-a", "file",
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
                "-o", "synth.dynamic-sample-loading=1",
                str(soundfont),
                str(render_mid),
            ],
            check=True,
            env={**os.environ, "SDL_AUDIODRIVER": "dummy"},
        )

        # Use a sample-accurate second pass with the preceding 20 ms wrapped into its tail.
        # Leave spectral space for telemetry and match the Nocturnus loudness target.
        frames = round(score.loop_seconds * 48000)
        seam = 960
        filter_chain = (
            f"atrim=start_sample={frames - seam}:end_sample={frames * 2},"
            "asetpts=PTS-STARTPTS,"
            "highpass=f=32,"
            "equalizer=f=1800:width_type=q:w=1.2:g=-2.5,"
            "loudnorm=I=-22:TP=-2.0:LRA=9,"
            "aresample=48000,"
            "asplit=3[headsrc][b1src][b2src];"
            f"[headsrc]atrim=end_sample={seam},asetpts=PTS-STARTPTS,afade=t=in:st=0:d=0.02[head];"
            f"[b1src]atrim=start_sample={seam}:end_sample={frames},asetpts=PTS-STARTPTS[b1];"
            f"[b2src]atrim=start_sample={frames}:end_sample={frames + seam},asetpts=PTS-STARTPTS,"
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

        ogg_out = out_dir / f"{score.base}.ogg"
        m4a_out = out_dir / f"{score.base}.m4a"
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
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--track", choices=[score.id for score in SCORES], help="Compose one track.")
    selection.add_argument("--all", action="store_true", help="Compose the full catalogue (default).")
    parser.add_argument("--skip-render", action="store_true", help="Write scores and manifest only.")
    args = parser.parse_args()

    soundfont = None
    if not args.skip_render and not all(shutil.which(tool) for tool in ("fluidsynth", "ffmpeg")):
        print("FluidSynth and FFmpeg are required for rendering. Writing scores and manifest only.", flush=True)
    elif not args.skip_render:
        try:
            soundfont = pick_soundfont(args.soundfont)
            print(f"Rendering with {soundfont}", flush=True)
        except FileNotFoundError as exc:
            if args.soundfont is not None:
                parser.error(str(exc))
            print(f"{exc} Writing scores and manifest only.", flush=True)

    for score in SCORES:
        if args.track and args.track != score.id:
            continue
        tracks = score.compose()
        write_midi(score, tracks, args.out_dir / f"{score.base}.mid")
        write_musicxml(score, tracks, args.out_dir / f"{score.base}.musicxml")
        if soundfont:
            render_audio(score, tracks, args.out_dir, soundfont)
        print(f"  {score.id} ({score.loop_seconds:.3f} s)", flush=True)

    # A single-track run updates the same catalogue without rebuilding other scores.
    manifest = {
        "schema": "cygnus.live_audio/1",
        "default_track": DEFAULT_TRACK_ID,
        "groups": GROUPS,
        "tracks": [score.manifest_entry() for score in SCORES],
    }
    (args.out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )


if __name__ == "__main__":
    main()
