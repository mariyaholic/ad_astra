#!/usr/bin/env python3
"""Compose the Cygnus Live catalogue as MIDI, MusicXML, Opus, and AAC."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import struct
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path
from xml.sax.saxutils import escape

PPQ = 480
XML_DIVISIONS = 24
DRUM_CHANNEL = 9
BEND_CENTER = 8192
DEFAULT_TRACK_ID = "nocturnus-cygni"
LYDIAN = (1, 1.12246, 1.25992, 1.49831, 1.88775)
DORIAN = (1, 1.12246, 1.18921, 1.49831, 1.78180)
PHRYGIAN = (1, 1.05946, 1.18921, 1.49831, 1.58740)
PHRYGIAN_DOMINANT = (1, 1.05946, 1.25992, 1.49831, 1.58740)
HARMONIC_MINOR = (1, 1.12246, 1.18921, 1.49831, 1.88775)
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

# GM note, instrument name, staff position, and notehead for kit notation.
DRUMS = {
    35: ("Acoustic Bass Drum", "F", 4, "normal"),
    36: ("Bass Drum", "F", 4, "normal"),
    37: ("Side Stick", "C", 5, "x"),
    38: ("Acoustic Snare", "C", 5, "normal"),
    39: ("Hand Clap", "D", 5, "x"),
    40: ("Electric Snare", "C", 5, "normal"),
    41: ("Low Floor Tom", "A", 4, "normal"),
    42: ("Closed Hi-Hat", "G", 5, "x"),
    45: ("Low Tom", "B", 4, "normal"),
    46: ("Open Hi-Hat", "G", 5, "circle-x"),
    48: ("Hi-Mid Tom", "E", 5, "normal"),
    49: ("Crash Cymbal", "A", 5, "x"),
    51: ("Ride Cymbal", "F", 5, "x"),
    54: ("Tambourine", "E", 5, "x"),
    56: ("Cowbell", "D", 5, "triangle"),
    70: ("Maracas / Shaker", "F", 5, "x"),
    75: ("Claves", "D", 5, "x"),
}


@dataclass(frozen=True)
class Note:
    start_beat: float
    duration_beats: float
    pitch: int
    velocity: int
    staff: int = 1
    gate: float = 0.94
    tuplet: str | None = None


@dataclass(frozen=True)
class ControlChange:
    beat: float
    number: int
    value: int


@dataclass(frozen=True)
class PitchBend:
    beat: float
    value: int


@dataclass
class TrackSpec:
    name: str
    channel: int
    program: int  # Zero-indexed GM program
    pan: int = 64
    volume: int = 90
    reverb: int = 34
    chorus: int = 0
    clefs: tuple[tuple[str, int], ...] = (("G", 2),)
    is_drum: bool = False
    bend_range: int = 2
    notes: list[Note] = field(default_factory=list)
    controls: list[ControlChange] = field(default_factory=list)
    bends: list[PitchBend] = field(default_factory=list)

    def note(self, beat: float, length: float, pitch: int, velocity: int, *,
             staff: int = 1, gate: float = 0.94, tuplet: str | None = None) -> None:
        self.notes.append(Note(beat, length, pitch, velocity, staff, gate, tuplet))

    def chord(self, beat: float, length: float, pitches: tuple[int, ...], velocity: int,
              *, staff: int = 1, gate: float = 0.94) -> None:
        for pitch in pitches:
            self.note(beat, length, pitch, velocity, staff=staff, gate=gate)

    def phrase(self, start: float, notes: tuple[tuple[float, float, int, int], ...]) -> None:
        for offset, length, pitch, velocity in notes:
            self.note(start + offset, length, pitch, velocity)

    def control(self, number: int, start: float, *points: tuple[float, int]) -> None:
        self.controls.extend(ControlChange(start + offset, number, value) for offset, value in points)

    def expression(self, start: float, *points: tuple[float, int]) -> None:
        for (left, low), (right, high) in pairwise(points):
            steps = round((right - left) * 16)
            for step in range(steps):
                fraction = step / steps
                self.controls.append(ControlChange(start + left + (right - left) * fraction,
                                                   11, round(low + (high - low) * fraction)))
        offset, value = points[-1]
        self.controls.append(ControlChange(start + offset, 11, value))

    def glide(self, start: float, length: float, begin: int, end: int, steps: int = 16) -> None:
        for step in range(steps + 1):
            fraction = step / steps
            self.bends.append(PitchBend(start + length * fraction,
                                        round(begin + (end - begin) * fraction)))


TREBLE = (("G", 2),)
BASS = (("F", 4),)
GRAND = TREBLE + BASS


def kit(name: str, volume: int, reverb: int) -> TrackSpec:
    return TrackSpec(name, DRUM_CHANNEL, 0, volume=volume, reverb=reverb,
                     clefs=(("percussion", 3),), is_drum=True)


@dataclass(frozen=True)
class Score:
    id: str
    title: str
    genre: str
    mode: str
    bpm: int
    root_hz: float
    scale_ratios: tuple[float, ...]
    group: str
    fifths: int
    compose: Callable[[], tuple[TrackSpec, ...]]
    meter: tuple[int, int]
    bars: int
    sections: tuple[int, int, int]  # First bars of B, C, and the turnaround
    reverb_room: float
    reverb_damp: float
    reverb_level: float
    chorus_level: float
    gain: float
    target_lufs: int

    @property
    def base(self) -> str:
        return "cygnus-nocturne" if self.id == DEFAULT_TRACK_ID else self.id

    @property
    def bar_ticks(self) -> int:
        beats, beat_type = self.meter
        return beats * 4 * PPQ // beat_type

    @property
    def loop_ticks(self) -> int:
        return self.bars * self.bar_ticks

    @property
    def tempo_us(self) -> int:
        return round(60_000_000 / self.bpm)

    @property
    def loop_seconds(self) -> float:
        return self.loop_ticks * self.tempo_us / (PPQ * 1_000_000)

    @property
    def section_labels(self) -> dict[int, str]:
        return dict(zip((1, *self.sections), ("A", "B", "C", "Turnaround"), strict=True))

    def manifest_entry(self) -> dict:
        return {
            "id": self.id, "group": self.group, "title": self.title, "genre": self.genre,
            "mode": self.mode, "bpm": self.bpm, "root_hz": self.root_hz,
            "scale_ratios": self.scale_ratios, "base": self.base,
            "midi": f"{self.base}.mid", "musicxml": f"{self.base}.musicxml",
        }


def compose_tracks() -> tuple[TrackSpec, ...]:
    piano = TrackSpec("Concert Grand Piano", 0, 0, volume=102, reverb=42, clefs=GRAND)
    cello = TrackSpec("Solo Cello", 1, 42, pan=53, volume=81, reverb=51, clefs=BASS)
    # Bass, fifth, tenth and two color tones for each bar of the waltz.
    harmony = (
        (38, 45, 54, 61, 68), (35, 42, 50, 57, 61), (40, 47, 56, 62, 66), (33, 45, 49, 55, 59),
        (38, 45, 54, 61, 68), (42, 49, 57, 64, 66), (35, 47, 50, 57, 66), (33, 45, 49, 55, 64),
        (35, 42, 50, 57, 61), (40, 47, 56, 62, 66), (37, 44, 52, 59, 66), (42, 49, 57, 64, 71),
        (35, 42, 50, 57, 66), (44, 50, 59, 66, 69), (40, 47, 56, 62, 69), (33, 45, 49, 55, 64),
        (38, 45, 54, 61, 68), (40, 47, 56, 62, 69), (42, 49, 57, 64, 71), (35, 42, 50, 57, 66),
        (38, 45, 54, 61, 68), (40, 47, 56, 62, 66), (33, 45, 49, 55, 59), (33, 45, 52, 59, 61),
    )
    melody = (
        (69, 73, 76), (78, 76, 73), (71, 68, 66), (64, 66, 68),
        (69, 73, 80), (81, 78, 76), (73, 71, 66), (69, 67, 64),
        (66, 69, 73), (76, 78, 80), (83, 78, 76), (73, 76, 78),
        (81, 78, 73), (74, 71, 69), (68, 71, 76), (79, 76, 73),
        (81, 85, 88), (90, 88, 83), (85, 81, 76), (78, 76, 73),
        (74, 78, 80), (83, 80, 76), (74, 73, 71), (69, 66, 68),
    )
    cello_line = (47, 52, 56, 54, 57, 50, 52, 55, 54, 56, 57, 47, 50)
    for i, (bass, fifth, tenth, color, extension) in enumerate(harmony):
        t = 3 * i
        phrase_weight = (0, 3, 6, -2)[i % 4]
        touch = (50 if i < 8 else 55 if i < 16 else 62 if i < 20 else 48) + phrase_weight
        piano.note(t, 1, bass, touch - 9, staff=2)
        piano.note(t + 0.5, 0.5, fifth, touch - 15, staff=2)
        piano.note(t + 1, 0.5, tenth, touch - 12, staff=2)
        piano.note(t + 1.5, 0.5, color, touch - 16, staff=2)
        piano.chord(t + 2, 0.75, (fifth, tenth), touch - 15, staff=2)
        piano.control(64, t, (0.125, 127), (2.875, 0))

        first, second, third = melody[i]
        if i % 2 == 0:
            color_tone = extension - 12 if extension == third else extension
            piano.note(t + 2.5, 0.5, color_tone, touch - 19, staff=2)
        if i % 4 == 1:
            piano.phrase(t, ((0, 1.5, first, touch + 4), (1.5, 0.5, second, touch - 3),
                             (2, 1, third, touch - 6)))
        elif i % 4 == 3:
            piano.phrase(t, ((0, 0.75, first, touch), (1, 1, second, touch - 6),
                             (2.5, 0.5, third, touch - 11)))
        else:
            piano.phrase(t, ((0.5, 0.5, first, touch - 2), (1, 0.5, second, touch + 4),
                             (1.5, 1.5, third, touch + 1)))
        if 8 <= i <= 19:
            low, next_low = cello_line[i - 8:i - 6]
            cello.phrase(t, ((0.5, 1.5, low, touch - 5), (2, 1, next_low, touch - 7)))
            cello.expression(t, (0, 83), (1, 104), (2.75, 72))
        if i >= 16:
            piano.phrase(t, ((0.25, 0.25, 12 + second, touch - 17),
                             (0.5, 0.25, 12 + third, touch - 13),
                             (0.75, 0.25, 12 + first, touch - 20)))
    return piano, cello


def compose_sirius() -> tuple[TrackSpec, ...]:
    pizz = TrackSpec("Pizzicato Strings", 0, 45, pan=45, volume=94, reverb=48, clefs=BASS)
    arco = TrackSpec("Arco Strings", 1, 48, pan=50, volume=86, reverb=56, clefs=GRAND)
    horn = TrackSpec("French Horn", 2, 60, pan=55, volume=94, reverb=57)
    trumpet = TrackSpec("Trumpet", 3, 56, pan=76, volume=90, reverb=52)
    harp = TrackSpec("Orchestral Harp", 4, 46, pan=84, volume=81, reverb=60)
    timpani = TrackSpec("Timpani", 5, 47, pan=60, volume=95, reverb=66, clefs=BASS)
    bells = TrackSpec("Tubular Bells", 6, 14, pan=76, volume=78, reverb=73)
    drums = kit("Orchestral Percussion", 83, 44)
    # E Lydian's A# sets the opening color. B suspensions lead back to E.
    harmony = (
        (40, 59, 64, 68), (40, 61, 66, 70), (42, 57, 61, 69), (47, 59, 63, 66),
        (44, 56, 63, 71), (49, 57, 61, 68), (42, 58, 61, 69), (47, 59, 63, 66),
        (49, 56, 61, 64), (44, 56, 59, 66), (46, 58, 61, 68), (47, 59, 63, 66),
        (42, 58, 64, 69), (44, 56, 63, 71), (49, 57, 61, 68), (47, 57, 63, 66),
        (40, 59, 64, 68), (42, 58, 64, 69), (44, 59, 63, 71), (49, 57, 61, 68),
        (42, 58, 64, 69), (40, 59, 64, 68), (42, 58, 61, 69), (47, 57, 63, 66),
    )
    calls = (
        (64, 68, 71), (70, 71, 73), (73, 69, 66), (66, 63, 59),
        (68, 71, 75), (73, 76, 80), (78, 76, 70), (71, 66, 63),
        (64, 68, 73), (71, 68, 66), (70, 73, 76), (75, 73, 71),
        (69, 70, 76), (71, 75, 78), (76, 73, 69), (66, 71, 75),
        (76, 80, 83), (82, 83, 85), (87, 83, 80), (85, 88, 85),
        (82, 85, 88), (88, 83, 80), (78, 76, 70), (71, 66, 63),
    )
    lydian = (64, 66, 68, 70, 71, 73, 75)
    for i, (root, low, middle, high) in enumerate(harmony):
        t = 4 * i
        climax = 16 <= i <= 21
        force = 13 if climax else 5 if 8 <= i < 16 else 0
        for j, pitch in enumerate((root, low - 12, root + 12, middle - 12, root, high - 12, middle, low)):
            pizz.note(t + j * 0.5, 0.5, pitch, (76, 56, 67, 55, 70, 54, 63, 53)[j] + force,
                      gate=0.62)
        arco.phrase(t, ((0, 1.5, high, 64 + force), (1.5, 0.5, middle, 57 + force),
                        (2, 0.5, low, 63 + force), (2.5, 0.5, middle, 58 + force),
                        (3, 1, high + (12 if climax else 0), 66 + force)))
        if i >= 4:
            arco.chord(t + 0.5, 1, (low - 12, middle - 12), 57 + force, staff=2)
            arco.chord(t + 2, 2, (root, low - 24), 61 + force, staff=2)
        first, second, third = calls[i]
        horn.phrase(t, ((0, 1.5, first - (12 if i >= 16 else 0), 75 + force),
                        (1.5, 0.5, second - (12 if i >= 16 else 0), 66 + force),
                        (2, 1.5, third - (12 if i >= 16 else 0), 80 + force)))
        if climax or i in (3, 7, 12, 14, 15, 22, 23):
            trumpet.phrase(t, ((0.5, 0.5, first, 78 + force), (1, 0.25, first, 66 + force),
                               (1.25, 0.25, second, 72 + force), (1.5, 1.5, third, 84 + force),
                               (3.5, 0.5, second, 68 + force)))
        if i in (0, 5, 8, 12, 15, 16, 18, 20, 21, 23):
            gliss = tuple(pitch + octave for octave in (-12, 0, 12) for pitch in lydian)
            if i in (8, 18, 21):
                gliss = gliss[::-1]
            for j, pitch in enumerate(gliss):
                harp.note(t + 1 + j / 8, 0.125, pitch, 47 + j + force)
        if i in (0, 4, 8, 12, 16, 18, 20, 21):
            bells.note(t, 2, high, 63 + force)
            drums.note(t, 1, 49, 73 + force)
        if i % 4 == 3 or climax:
            for j in range(8):
                timpani.note(t + 2 + j / 4, 0.25, root, 49 + 4 * j + force)
                drums.note(t + 2 + j / 4, 0.25, 38, 43 + 4 * j + force)
        elif i % 2 == 0:
            timpani.note(t, 0.75, root, 75 + force)
            timpani.note(t + 2.5, 0.5, root + 7, 59 + force)
    return pizz, arco, horn, trumpet, harp, timpani, bells, drums


def compose_pleiades() -> tuple[TrackSpec, ...]:
    box = TrackSpec("Music Box", 0, 10, pan=55, volume=77, reverb=14)
    glass = TrackSpec("Crystal", 1, 98, pan=78, volume=63, reverb=20, chorus=9)
    flute = TrackSpec("Solo Flute", 2, 73, pan=57, volume=70, reverb=22)
    pizz = TrackSpec("Pizzicato Heartbeat", 3, 45, pan=49, volume=78, reverb=12, clefs=BASS)
    tremolo = TrackSpec("Tremolo Strings", 4, 44, volume=85, reverb=40)
    figures = (
        (78, 81, 83, 85, 87, 85), (81, 83, 88, 87, 85, 81),
        (85, 88, 90, 87, 85, 83), (87, 85, 83, 81, 80, 78),
        (90, 88, 87, 85, 81, 78), (78, 80, 81, 85, 83, 81),
    )
    for bar, pitches in zip((1, 3, 6, 8, 10, 14), figures, strict=True):
        t = (bar - 1) * 3.5
        for slot, pitch in enumerate(pitches):
            part = glass if (slot + bar) % 3 == 0 else box
            part.note(t + slot * 0.5, 0.25, pitch, (34, 27, 31, 35, 25, 19)[slot], gate=0.60)
    for bar, pitch in ((2, 42), (5, 49), (7, 47), (10, 45), (12, 42), (15, 42)):
        t = (bar - 1) * 3.5
        pizz.phrase(t, ((0.5, 0.25, pitch, 37), (1, 0.25, pitch, 24)))
    for bar, first, second, third in ((2, 76, 75, 73), (7, 81, 80, 76), (9, 83, 81, 80), (15, 75, 73, 66)):
        t = (bar - 1) * 3.5
        flute.phrase(t, ((1.25, 0.5, first, 39), (1.75, 0.75, second, 32), (2.5, 0.5, third, 23)))
        flute.expression(t, (1.25, 92), (2, 70), (2.75, 41))
    # Collapse from a single tremolo into a close F#–G#–A cluster and cut out.
    t = 10 * 3.5
    tremolo.note(t + 1, 2.5, 66, 68)
    tremolo.chord(t + 3.5, 2, (66, 68, 69, 75), 82)
    tremolo.expression(t, (0, 24), (1, 31), (2, 65), (3, 111), (3.75, 124), (5, 76), (5.5, 0))
    box.note(15 * 3.5 + 1.5, 0.25, 73, 18)
    return box, glass, flute, pizz, tremolo


def compose_betelgeuse() -> tuple[TrackSpec, ...]:
    bass = TrackSpec("Collapsing Contrabass", 0, 43, pan=53, volume=99, reverb=82,
                     clefs=BASS, bend_range=5)
    sub = TrackSpec("Seismic Synth Bass", 1, 38, volume=98, reverb=35, clefs=BASS, bend_range=12)
    strings = TrackSpec("Tremolo Cluster", 2, 44, pan=74, volume=83, reverb=103, chorus=20)
    horn = TrackSpec("Distant French Horn", 3, 60, pan=42, volume=83, reverb=101, clefs=BASS)
    timpani = TrackSpec("Muffled Timpani", 4, 47, pan=59, volume=99, reverb=82, clefs=BASS)
    echoes = TrackSpec("Alien Echoes", 5, 102, pan=86, volume=68, reverb=102, chorus=45,
                       bend_range=7)
    metal = kit("Metallic Percussion", 65, 98)
    # Irregular collapses leave exposed beats before the next attack.
    for bar, pitch, length, depth, weight in (
        (1, 36, 3.5, 4400, 55), (2, 37, 2.5, 4850, 49), (4, 31, 3.5, 2100, 59),
        (5, 36, 2.5, 2900, 65), (7, 30, 3.5, 2000, 69), (8, 37, 3.5, 1700, 72),
        (9, 36, 3.75, 820, 93), (10, 37, 3.5, 330, 97), (11, 36, 2.75, 550, 89),
        (12, 42, 3.75, 250, 93), (13, 36, 3, 1300, 78), (15, 31, 2.75, 3400, 51),
    ):
        t = (bar - 1) * 4
        bass.note(t, length, pitch, weight)
        bass.glide(t + 0.5, length - 0.75, BEND_CENTER, depth // 2 + 3800)
        bass.bends.append(PitchBend(t + length, BEND_CENTER))
        if bar >= 4 and bar != 15:
            sub.note(t + 0.25, length - 0.25, pitch - 5, weight - 5)
            sub.glide(t + 0.5, length - 0.75, BEND_CENTER, depth, steps=32)
            sub.bends.append(PitchBend(t + length, BEND_CENTER))
    for bar, pitches in (
        (2, (60, 61)), (5, (54, 61, 67)), (6, (60, 66, 67)), (8, (61, 66)),
        (9, (60, 61, 66, 67)), (10, (60, 61, 66, 67)), (11, (61, 67, 72)),
        (12, (60, 61, 66, 67)), (13, (54, 60, 61)), (15, (60, 61)),
    ):
        t = (bar - 1) * 4
        peak = 122 if 9 <= bar <= 12 else 81
        strings.chord(t + 0.75, 3, pitches, 72 if peak > 100 else 56)
        strings.expression(t, (0, 24), (0.75, 40), (1.5, 65), (2.5, peak), (3.75, 28))
    for bar, first, second in ((3, 48, 49), (6, 54, 53), (8, 49, 48), (10, 55, 49), (12, 54, 48), (16, 49, 48)):
        t = (bar - 1) * 4
        horn.phrase(t, ((0.5, 1.5, first, 52), (2.25, 1, second, 62 if bar >= 8 else 47)))
    for bar, pulses in (
        (1, (0, 0.75)), (3, (2.5, 3)), (5, (0.5, 1.25)), (6, (3,)),
        (7, (0, 1.5, 2)), (8, (2.25, 2.75, 3.5)), (9, (0, 0.75, 2.5)),
        (10, (0, 1.25, 1.75, 3.25)), (11, (0, 2.5, 3)), (12, (0, 0.75, 1.75, 3.5)),
        (13, (0.5, 1)), (16, (2.5, 3.25)),
    ):
        t = (bar - 1) * 4
        for j, offset in enumerate(pulses):
            timpani.note(t + offset, 0.5, 36 if j % 2 == 0 else 37,
                         (86 if 9 <= bar <= 12 else 63) - j * 8)
    for bar, pitch in ((3, 73), (6, 78), (8, 79), (10, 85), (12, 78), (14, 73), (16, 66)):
        t = (bar - 1) * 4
        echoes.note(t + 1, 2.5, pitch, 54 if 8 <= bar <= 12 else 36)
        echoes.glide(t + 1, 2, 9900, 5100)
        echoes.bends.append(PitchBend(t + 3.5, BEND_CENTER))
        metal.phrase(t, ((1.75, 0.5, 51, 39), (2.5, 0.25, 56, 29), (3.25, 0.5, 49, 33)))
    return bass, sub, strings, horn, timpani, echoes, metal


def compose_andromeda() -> tuple[TrackSpec, ...]:
    bass = TrackSpec("Rolling Analog Bass", 0, 39, volume=93, reverb=30, clefs=BASS)
    brass = TrackSpec("Analog Synth Brass", 1, 62, pan=58, volume=91, reverb=66, chorus=38,
                      bend_range=3)
    lead = TrackSpec("Saw Lead", 2, 81, pan=71, volume=84, reverb=52, chorus=19)
    choir = TrackSpec("Celestial Choir", 3, 52, pan=46, volume=84, reverb=74, chorus=18)
    drums = kit("Cinematic Percussion", 90, 58)
    harmony = (
        (43, 58, 62, 69), (43, 57, 62, 65), (48, 55, 64, 70), (48, 55, 62, 64),
        (46, 57, 62, 65), (53, 57, 64, 72), (48, 55, 64, 69), (50, 57, 60, 65),
        (43, 58, 62, 69), (48, 64, 67, 70), (46, 57, 62, 65), (50, 53, 60, 69),
        (43, 58, 65, 69), (48, 64, 67, 74), (46, 62, 65, 72), (53, 64, 67, 69),
        (48, 58, 64, 67), (50, 60, 65, 69), (46, 57, 62, 65), (50, 57, 60, 65),
    )
    replies = (
        (74, 77, 76), (77, 76, 74), (79, 81, 82), (81, 79, 76),
        (82, 81, 77), (74, 77, 81), (79, 84, 82), (81, 77, 74),
        (77, 81, 82), (84, 82, 79), (86, 84, 81), (84, 81, 77),
        (86, 89, 93), (88, 91, 94), (93, 89, 86), (88, 93, 91),
        (88, 86, 84), (81, 84, 86), (82, 81, 77), (77, 76, 74),
    )
    for i, (root, low, middle, high) in enumerate(harmony):
        t = i * 5
        peak = 12 <= i < 18
        lift = 13 if peak else 6 if i >= 8 else 0
        arp = (root, root + 12, low - 12, middle - 12, root + 12, high - 12,
               root, middle - 12, low - 12, root + 12)
        for j, pitch in enumerate(arp):
            bass.note(t + j * 0.5, 0.5, pitch, (73, 53, 60, 58, 62, 54, 71, 54, 63, 57)[j] + lift)
        if i % 2 == 0 or peak:
            brass.chord(t, 2.75, (root + 12, low, middle, high), 66 + lift)
            brass.glide(t, 0.5, 6290 if peak else 6870, BEND_CENTER, steps=12)
            brass.expression(t, (0, 57), (0.5, 75), (1, 97), (1.75, 116), (2.5, 87))
        else:
            brass.chord(t + 3, 1.75, (low, middle, high), 60 + lift)
            brass.glide(t + 3, 0.375, 6900, BEND_CENTER, steps=12)
            brass.expression(t, (3, 65), (3.5, 99), (4.5, 79))
        first, second, third = replies[i]
        if i in (0, 2, 4, 6):
            lead.phrase(t, ((2.5, 0.5, first, 67), (3, 1, second, 76), (4, 0.75, third, 64)))
        elif i >= 8:
            lead.phrase(t, ((0.5, 1.5, first, 72 + lift), (2, 0.5, second, 66 + lift),
                            (2.5, 2, third, 78 + lift), (4.5, 0.5, second, 63 + lift)))
        if i % 2 or peak:
            choir.chord(t + (0 if peak else 0.5), 3, (low, middle), 52 + lift)
            choir.phrase(t, ((1, 1.75, high, 58 + lift), (3, 1.5, high + 5, 52 + lift)))
        drums.phrase(t, ((0, 0.75, 35, 77 + lift), (3, 0.75, 41, 67 + lift)))
        if i % 2 or peak:
            drums.phrase(t, ((2.5, 0.5, 45, 63 + lift), (4.5, 0.5, 48, 68 + lift)))
        if i in (0, 8, 12, 16):
            drums.note(t, 2, 49, 72 + lift)
    return bass, brass, lead, choir, drums


def compose_neon() -> tuple[TrackSpec, ...]:
    bass = TrackSpec("Octave Synth Bass", 0, 38, volume=103, reverb=5, clefs=BASS)
    lead = TrackSpec("Neon Sawtooth", 1, 81, pan=63, volume=91, reverb=24, chorus=15)
    square = TrackSpec("Square-Wave Arpeggio", 2, 80, pan=79, volume=72, reverb=14, chorus=16)
    polysynth = TrackSpec("Polysynth Chords", 3, 90, pan=50, volume=84, reverb=16, chorus=24)
    drums = kit("Synthwave Drum Kit", 108, 10)
    tonic = (38, 57, 60, 62, 64)
    subdominant = (43, 59, 62, 66, 69)
    relative = (41, 57, 60, 64, 67)
    dominant = (45, 61, 64, 67, 71)
    lydian = (38, 57, 61, 66, 68)
    harmony = (
        tonic, tonic, subdominant, subdominant, relative, subdominant, tonic, dominant,
        relative, relative, subdominant, subdominant, dominant, dominant, tonic, dominant,
        lydian, subdominant, relative, dominant, lydian, subdominant, relative, dominant,
        lydian, subdominant, tonic, dominant, tonic, relative, subdominant, dominant,
    )
    hook = ((74, 77, 81, 79), (81, 84, 83, 81), (77, 76, 74, 72), (76, 79, 81, 73),
            (78, 80, 85, 81), (83, 86, 85, 83), (84, 81, 79, 76), (88, 85, 83, 81))
    for i, (root, low, middle, upper, top) in enumerate(harmony):
        t = 4 * i
        drop = 16 <= i < 28
        lift = 10 if drop else 0
        for beat in range(4):
            drums.note(t + beat, 0.5, 36, (110, 99, 104, 102)[beat])
        for beat in (1, 3):
            drums.note(t + beat, 0.25, 40 if drop else 38, 101 + lift)
            if drop:
                drums.note(t + beat + 0.25, 0.25, 38, 56)
        for slot in range(16):
            open_hat = slot in ((6, 14) if drop else (14,))
            drums.note(t + slot * 0.25, 0.25, 46 if open_hat else 42,
                       (54, 44, 72, 49)[slot % 4] + lift)
        if i % 8 == 7:
            for j, tom in enumerate((48, 45, 41, 45, 48, 41)):
                drums.note(t + 2.5 + j * 0.25, 0.25, tom, 76 + 4 * j)
        if i in (0, 8, 16, 24, 28):
            drums.note(t, 1, 49, 87 + lift)
        for j, octave in enumerate((0, 12, 0, 12, 0, 12, 7 if i % 4 == 3 else 0, 12)):
            bass.note(t + j * 0.5, 0.5, root + octave,
                      (92, 72, 86, 78, 91, 74, 85, 73)[j] + lift, gate=0.72)
        if i not in (8, 9, 14, 15, 31):
            pool = (low, middle, upper, top, low + 12, middle + 12, upper + 12, top + 12)
            order = (0, 2, 4, 3, 1, 3, 5, 4, 2, 4, 6, 5, 3, 5, 7, 6)
            if i % 4 == 3:
                order = order[:8] + order[8:][::-1]
            for j, index in enumerate(order):
                square.note(t + j * 0.25, 0.25, pool[index], (53, 59, 66, 50)[j % 4] + lift,
                            gate=0.65)
        for offset in ((0, 1.5, 2.5, 3.5) if drop else (0.5, 2.5)):
            polysynth.chord(t + offset, 0.5 if drop else 1, (low, middle, upper, top), 65 + lift)
        if i in (1, 3, 5, 7, 10, 12, 13, 15) or 16 <= i <= 30:
            first, second, third, fourth = hook[i % 4 + (4 if drop else 0)]
            if i in (12, 13):
                first, second, third, fourth = (pitch - 12 for pitch in (first, second, third, fourth))
            lead.phrase(t, ((0, 0.75, first, 81 + lift), (1, 0.5, second, 75 + lift),
                            (1.5, 1.25, third, 89 + lift), (3, 0.75, fourth, 74 + lift)))
        if i == 31:
            lead.phrase(t, ((0.5, 0.5, 76, 72), (1.5, 0.5, 73, 64), (3.5, 0.5, 69, 68)))
    return bass, lead, square, polysynth, drums


def compose_opus() -> tuple[TrackSpec, ...]:
    organ = TrackSpec("Church Organ", 0, 19, volume=99, reverb=94, clefs=GRAND)
    aahs = TrackSpec("Choir Aahs", 1, 52, pan=47, volume=86, reverb=99, chorus=17)
    oohs = TrackSpec("Voice Oohs", 2, 53, pan=78, volume=86, reverb=101, chorus=20, clefs=BASS)
    brass = TrackSpec("Brass Section", 3, 61, pan=54, volume=82, reverb=90, clefs=BASS)
    strings = TrackSpec("Low Strings", 4, 48, pan=72, volume=87, reverb=92, clefs=BASS)
    bells = TrackSpec("Cathedral Bells", 5, 14, pan=44, volume=88, reverb=109)
    timpani = TrackSpec("Timpani", 6, 47, volume=90, reverb=97, clefs=BASS)
    # Pedal, tenor, alto, and soprano for the chorale, with G# at the cadences.
    harmony = (
        (33, 52, 60, 69), (40, 52, 59, 68), (33, 57, 60, 72), (44, 56, 59, 74),
        (41, 53, 60, 69), (38, 57, 62, 77), (35, 53, 62, 71), (40, 56, 62, 76),
        (45, 57, 64, 72), (41, 57, 60, 77), (38, 53, 62, 74), (40, 56, 59, 68),
        (33, 52, 60, 81), (36, 55, 64, 79), (41, 57, 60, 77), (38, 57, 62, 81),
        (35, 53, 62, 83), (40, 56, 59, 80), (33, 57, 60, 76), (40, 56, 62, 71),
    )
    scale = (57, 59, 60, 62, 64, 65, 68, 69, 71, 72, 74, 76, 77, 80, 81, 83)
    entry = (7, 6, 9, 10, 7, 12, 8, 11, 9, 12, 10, 6, 14, 13, 12, 14, 15, 13, 11, 8)
    for i, (pedal, tenor, alto, soprano) in enumerate(harmony):
        t = 4 * i
        peak = 12 <= i < 18
        weight = 16 if peak else 7 if i >= 8 else 0
        organ.note(t, 2.5, pedal - 12, 75 + weight, staff=2)
        organ.note(t + 2.5, 1.5, pedal - 5, 61 + weight, staff=2)
        subject = (0, -1, -2, 0, 2, 1) if i % 4 < 2 else (0, 1, -1, -2, -3, -1)
        if i % 4 == 3 or i == 19:
            subject = (0, -1, -2, -3, -1, 0)
        if peak:
            rhythm = ((0, 0.75), (0.75, 0.25), (1, 0.25), (1.25, 0.25), (1.5, 0.5), (2, 0.5))
        else:
            rhythm = ((0, 1), (1, 0.5), (1.5, 0.5), (2, 0.5), (2.5, 0.5), (3, 1))
        for j, ((offset, length), interval) in enumerate(zip(rhythm, subject, strict=True)):
            degree = entry[i] + interval
            pitch = scale[degree % len(scale)] + (12 if degree >= len(scale) else 0)
            organ.note(t + offset, length, pitch, (79, 67, 70, 76, 81, 73)[j] + weight)
        for j, pitch in enumerate((tenor, alto, tenor + 2, tenor, alto - 2, tenor - 2)):
            organ.note(t + 1 + j * 0.5, 0.5, pitch, (57, 64, 59, 65, 62, 57)[j] + weight, staff=2)
        if peak:
            organ.chord(t + 2.75, 1.25, (alto, soprano), 88 + weight)
        if i >= 4:
            aahs.note(t + 0.5, 2.25, soprano, 63 + weight)
            aahs.note(t + 2.75, 1.25, soprano - 2, 55 + weight)
            aahs.note(t, 3.5, alto, 59 + weight)
            oohs.note(t, 3.5, tenor, 59 + weight)
            oohs.note(t, 3.5, pedal, 62 + weight)
        if i in (7, 11, 13, 15, 17, 19) or peak:
            brass.chord(t, 1.5, (pedal, tenor, alto - 12), 66 + weight)
            strings.chord(t, 3.5, (pedal + 12, alto - 24), 65 + weight)
        if i in (0, 4, 8, 12, 14, 16, 17, 19):
            bells.note(t, 3, pedal + 24, 68 + weight)
        if i % 4 == 3 or peak:
            timpani.phrase(t, ((0, 0.75, pedal + 12, 71 + weight),
                               (2.5, 0.5, pedal + 7, 69 + weight),
                               (3.5, 0.5, pedal + 12, 84 + weight)))
    return organ, aahs, oohs, brass, strings, bells, timpani


def compose_astra() -> tuple[TrackSpec, ...]:
    bass = TrackSpec("Syncopated Synth Bass", 0, 39, volume=99, reverb=8, clefs=BASS)
    matrix = TrackSpec("Bass + Lead Arpeggios", 1, 87, pan=46, volume=75, reverb=12, chorus=10)
    celesta = TrackSpec("Celesta Arpeggios", 2, 8, pan=84, volume=82, reverb=14)
    keys = TrackSpec("Electric Piano", 3, 4, pan=63, volume=86, reverb=16, chorus=19)
    lead = TrackSpec("Calliope Lead", 4, 82, pan=66, volume=88, reverb=27, chorus=12)
    drums = kit("Matrix Drum Kit", 104, 6)
    tonic = (43, 59, 62, 66, 73)
    second = (45, 57, 61, 64, 71)
    submediant = (40, 55, 59, 62, 66)
    mediant = (47, 59, 62, 66, 69)
    dominant = (38, 57, 62, 64, 73)
    harmony = (
        tonic, tonic, second, tonic, submediant, second, dominant, tonic,
        mediant, submediant, second, second, mediant, dominant, submediant, dominant,
        tonic, second, mediant, dominant, submediant, second, tonic, dominant,
        tonic, mediant, submediant, second, tonic, submediant, second, dominant,
    )
    themes = (
        (79, 83, 85, 90), (88, 85, 83, 81), (83, 86, 90, 93), (93, 90, 85, 81),
        (83, 86, 91, 95), (93, 90, 88, 85), (91, 90, 85, 83), (86, 83, 81, 78),
        (91, 95, 97, 102), (100, 98, 95, 90), (95, 98, 102, 100), (97, 95, 90, 88),
    )
    for i, (root, low, middle, high, color) in enumerate(harmony):
        t = 4 * i
        peak = 16 <= i < 28
        level = 9 if peak else 0
        kick_slots = ((0, 6, 10, 13) if i % 2 == 0 else (0, 3, 8, 11, 14))
        if i in (7, 15, 23, 31):
            kick_slots = (0, 7, 10)
        for j, slot in enumerate(kick_slots):
            drums.note(t + slot / 4, 0.25, 36, (105, 88, 99, 90, 94)[j])
        for slot in ((4, 7, 12, 15) if peak else (4, 12)):
            drums.note(t + slot / 4, 0.25, 39 if slot in (4, 12) and i >= 8 else 37,
                       (98 if slot in (4, 12) else 61) + level)
        for slot in range(16):
            if (slot + i) % 5 != 2:
                drums.note(t + slot / 4, 0.25, 42 if slot % 2 == 0 else 70,
                           (70 if (slot + i * 2) % 5 == 0 else 45) + level)
        bass_pattern = ((0, 0), (3, 12), (5, 0), (6, 7), (9, 0), (11, 12), (14, 7), (15, 12))
        if i % 2:
            bass_pattern = ((0, 0), (2, 0), (4, 12), (7, 7), (8, 0), (11, 12), (13, 7))
        for j, (slot, interval) in enumerate(bass_pattern):
            bass.note(t + slot / 4, 0.25, root + interval, (92, 65, 80, 72)[j % 4] + level, gate=0.74)
        pool = (low, middle, high, color, middle + 12)
        for slot in range(16):
            phase = (slot + i * 2) % 5
            if (slot + i) % 4 in (0, 1):
                matrix.note(t + slot / 4, 0.25, pool[phase], 70 + level - phase * 4, gate=0.56)
            elif i < 8 or peak or i % 2:
                pitch = pool[(slot * 2 + i) % 5] + 12
                celesta.note(t + slot / 4, 0.25, pitch, 57 + level + phase * 3, gate=0.70)
        for offset in ((0.75, 2, 3.25) if peak else (0.75, 2.75)):
            keys.chord(t + offset, 0.5, (low, middle, high, color), 69 + level)
        if peak:
            a, b, c, d = themes[i - 16]
            lead.phrase(t, ((0.25, 0.5, a, 81), (0.75, 0.25, b, 74),
                            (1.25, 0.75, c, 86), (2, 1.25, d, 92), (3.5, 0.5, c, 71)))
        elif i in (7, 11, 15, 29, 31):
            lead.phrase(t, ((1.5, 0.5, high + 12, 67), (2.25, 0.75, color + 12, 74)))
    return bass, matrix, celesta, keys, lead, drums


def compose_s1() -> tuple[TrackSpec, ...]:
    halo = TrackSpec("Veiled Halo", 0, 94, pan=49, volume=80, reverb=77, chorus=34)
    sweep = TrackSpec("Sweep Pad", 1, 95, pan=77, volume=83, reverb=83, chorus=38, bend_range=7)
    scifi = TrackSpec("Sci-Fi Tones", 2, 103, pan=88, volume=73, reverb=87, chorus=19, bend_range=5)
    bells = TrackSpec("Recursive Tubular Bells", 3, 14, pan=40, volume=91, reverb=68)
    bell_answer = TrackSpec("Tubular Bells, Canon Answer", 4, 14, pan=88, volume=79, reverb=78)
    sub = TrackSpec("Pitch-Bent Sub Bass", 5, 38, volume=104, reverb=23, clefs=BASS, bend_range=12)
    choir = TrackSpec("Dissonant Choir", 6, 52, volume=90, reverb=91, chorus=25)
    drums = kit("Mechanical Percussion", 88, 25)
    for i in range(16):
        t = 4 * i
        if i not in (1, 13):
            drums.note(t + (0.75 if i % 2 else 0), 0.25, 75, 41 + 3 * (i % 4))
        if i in (0, 4, 7, 9, 10, 11, 12, 14):
            drums.note(t, 0.5, 35, 91 if 10 <= i <= 12 else 52)
        if 10 <= i <= 12:
            drums.phrase(t, ((1.75, 0.5, 41, 76), (3, 0.25, 35, 82), (3.5, 0.25, 75, 60)))
    for bar, dyad in ((1, (61, 65)), (3, (62, 68)), (6, (61, 69)), (8, (59, 65)), (10, (62, 65)), (16, (61, 62))):
        halo.chord((bar - 1) * 4 + 0.75, 2.5, dyad, 42 if bar < 6 or bar == 16 else 52)
    for bar, pitch in ((2, 50), (5, 53), (8, 56), (10, 62), (13, 50)):
        t = (bar - 1) * 4
        sweep.note(t + 0.25, 3.5, pitch, 60 if bar in (10, 13) else 44)
        sweep.glide(t + 0.25, 3, 6010, 12220, steps=24)
        sweep.bends.append(PitchBend(t + 3.75, BEND_CENTER))
        sweep.expression(t, (0.25, 44), (1.75, 82), (3, 107), (3.75, 35))
    for bar, pitch in ((3, 74), (7, 77), (10, 85), (12, 86), (15, 68)):
        t = (bar - 1) * 4
        scifi.note(t + 1.5, 2, pitch, 47)
        scifi.glide(t + 1.5, 1.75, 10500, 5800)
        scifi.bends.append(PitchBend(t + 3.5, BEND_CENTER))
    subject = (61, 62, 65, 68, 69, 68, 65, 62)
    # The answer enters late and echoes the head of the subject an octave away.
    for i, count in enumerate((1, 2, 3, 4, 6, 8)):
        t = (4 + i) * 4
        spacing = 4 / count
        triplets = count in (3, 6)
        duration = spacing if triplets else min(spacing, 1)
        for j in range(count):
            tuplet = ("start", "continue", "stop")[j % 3] if triplets else None
            bells.note(t + j * spacing, duration, subject[j] + (12 if i >= 3 else 0),
                       60 + i * 5 + (j % 3) * 4, tuplet=tuplet)
        if count in (2, 3, 4):
            for j in range(count - 1):
                bell_answer.note(t + 1.5 + j, 0.5, subject[j] + 12, 48 + 4 * i)
        if count in (6, 8):
            for j in range(count - 2):
                bell_answer.note(t + 1 + j * 0.5, 0.5, subject[j] - 12, 61 + 3 * i)
    for i, (pitch, cluster) in enumerate(((37, (49, 50, 53, 56)), (38, (50, 53, 57, 61)), (37, (49, 50, 53, 59)))):
        t = (10 + i) * 4
        sub.note(t, 3.5, pitch, 105 - 3 * i)
        sub.glide(t + 0.25, 3, BEND_CENTER, 520 + i * 390, steps=32)
        sub.bends.append(PitchBend(t + 3.5, BEND_CENTER))
        choir.chord(t + 0.5, 3, cluster, 86 - i * 4)
        choir.expression(t, (0, 69), (0.5, 100), (1.5, 122), (3.25, 50), (3.5, 0))
        if i == 0:
            bells.chord(t, 2, (49, 61, 62), 96)
    return halo, sweep, scifi, bells, bell_answer, sub, choir, drums


CELESTIAL, FRONTIER = (group["group_id"] for group in GROUPS)
SCORES = [
    Score(DEFAULT_TRACK_ID, "Nocturnus Cygni", "Solo Piano", "D Lydian",
          66, 587.33, LYDIAN, CELESTIAL, 3, compose_tracks, (3, 4), 24, (9, 17, 21),
          reverb_room=0.64, reverb_damp=0.42, reverb_level=0.46, chorus_level=0.0,
          gain=0.62, target_lufs=-22),
    Score("sirius-light-of-heaven", "Sirius, Light of Heaven", "Symphonic Orchestra", "E Lydian",
          112, 659.25, LYDIAN, CELESTIAL, 5, compose_sirius, (4, 4), 24, (9, 17, 23),
          reverb_room=0.77, reverb_damp=0.37, reverb_level=0.53, chorus_level=0.0,
          gain=0.40, target_lufs=-20),
    Score("pleiades-seven-sisters", "Pleiades, the Seven Weeping Sisters", "Silent Suspense", "F# Dorian",
          62, 739.99, DORIAN, CELESTIAL, 4, compose_pleiades, (7, 8), 16, (6, 11, 13),
          reverb_room=0.49, reverb_damp=0.60, reverb_level=0.31, chorus_level=0.18,
          gain=0.43, target_lufs=-27),
    Score("betelgeuse-dying-ember", "Betelgeuse, Ember of the Hunter", "Cosmic Horror", "C Phrygian/Locrian",
          58, 523.25, PHRYGIAN, CELESTIAL, -4, compose_betelgeuse, (4, 4), 16, (5, 9, 13),
          reverb_room=0.97, reverb_damp=0.48, reverb_level=0.80, chorus_level=0.50,
          gain=0.32, target_lufs=-22),
    Score("andromeda-chained-void", "Andromeda, the Chained Princess", "Futuristic Sci-Fi", "G Dorian",
          92, 783.99, DORIAN, CELESTIAL, -1, compose_andromeda, (5, 4), 20, (9, 13, 19),
          reverb_room=0.84, reverb_damp=0.29, reverb_level=0.58, chorus_level=0.65,
          gain=0.42, target_lufs=-20),
    Score("neon-endless-dreamer", "Neon, the Endless Dreamer", "Cyberpunk", "D Dorian/Lydian",
          118, 587.33, LYDIAN, FRONTIER, 0, compose_neon, (4, 4), 32, (9, 17, 29),
          reverb_room=0.24, reverb_damp=0.59, reverb_level=0.20, chorus_level=0.34,
          gain=0.39, target_lufs=-18),
    Score("opus-vaulted-choir", "Opus, Sovereign of the Vaulted Choir", "Cathedral Organ", "A Harmonic Minor",
          84, 440.00, HARMONIC_MINOR, FRONTIER, 0, compose_opus, (4, 4), 20, (5, 13, 19),
          reverb_room=0.99, reverb_damp=0.28, reverb_level=0.84, chorus_level=0.35,
          gain=0.31, target_lufs=-21),
    Score("astra-zenith-throne", "Astra, Weaver of the Zenith Throne", "Cyber Matrix", "G Lydian",
          128, 783.99, LYDIAN, FRONTIER, 2, compose_astra, (4, 4), 32, (9, 17, 29),
          reverb_room=0.19, reverb_damp=0.52, reverb_level=0.16, chorus_level=0.24,
          gain=0.40, target_lufs=-18),
    Score("s1-veiled-deity", "S-1, the Veiled Recursive Deity", "Cyber Horror", "C# Phrygian Dominant",
          76, 554.37, PHRYGIAN_DOMINANT, FRONTIER, 3, compose_s1, (4, 4), 16, (5, 11, 14),
          reverb_room=0.87, reverb_damp=0.41, reverb_level=0.64, chorus_level=0.52,
          gain=0.38, target_lufs=-22),
]


def note_ticks(note: Note) -> tuple[int, int]:
    return (round(note.start_beat * PPQ),
            round((note.start_beat + note.duration_beats * note.gate) * PPQ))


def validate_score(score: Score, tracks: tuple[TrackSpec, ...]) -> None:
    first_b, first_c, turnaround = score.sections
    if not 1 < first_b < first_c < turnaround <= score.bars:
        raise ValueError(f"{score.id}: invalid section starts")
    channels = set()
    for spec in tracks:
        part = f"{score.id}/{spec.name}"
        if (not 0 <= spec.channel < 16 or spec.channel in channels or
                spec.is_drum != (spec.channel == DRUM_CHANNEL)):
            raise ValueError(f"{part}: invalid MIDI channel assignment")
        channels.add(spec.channel)
        pitch_ends: dict[int, int] = {}
        if not spec.notes:
            raise ValueError(f"{part}: empty instrument part")
        for note in sorted(spec.notes, key=lambda item: item.start_beat):
            start, end = note_ticks(note)
            if not 0 <= start < end <= score.loop_ticks or not 0 < note.gate <= 1:
                raise ValueError(f"{part}: invalid note timing at beat {note.start_beat}")
            if not 0 <= note.pitch <= 127 or not 1 <= note.velocity <= 127:
                raise ValueError(f"{part}: invalid MIDI note at beat {note.start_beat}")
            if spec.is_drum and note.pitch not in DRUMS:
                raise ValueError(f"{part}: unknown percussion pitch {note.pitch}")
            if not 1 <= note.staff <= len(spec.clefs):
                raise ValueError(f"{part}: invalid staff {note.staff}")
            if start < pitch_ends.get(note.pitch, 0):
                raise ValueError(f"{part}: overlapping pitch {note.pitch} at beat {note.start_beat}")
            pitch_ends[note.pitch] = end
            if round((note.start_beat + note.duration_beats) * PPQ) > score.loop_ticks:
                raise ValueError(f"{part}: notation crosses the loop boundary")
        for change in spec.controls:
            if not (0 <= change.beat * PPQ <= score.loop_ticks and
                    0 <= change.number <= 127 and 0 <= change.value <= 127):
                raise ValueError(f"{part}: invalid control change {change}")
        for bend in spec.bends:
            if not (0 <= bend.beat * PPQ <= score.loop_ticks and 0 <= bend.value <= 16383):
                raise ValueError(f"{part}: invalid pitch bend {bend}")


def _vlq(value: int) -> bytes:
    if not 0 <= value <= 0x0FFFFFFF:
        raise ValueError(f"MIDI variable-length value out of range: {value}")
    out = [value & 0x7F]
    value >>= 7
    while value:
        out.append((value & 0x7F) | 0x80)
        value >>= 7
    return bytes(reversed(out))


def _meta(meta_type: int, payload: bytes) -> bytes:
    return bytes([0xFF, meta_type]) + _vlq(len(payload)) + payload


def _encode_track(events: list[tuple[int, int, bytes]], end_tick: int) -> bytes:
    body = bytearray()
    last_tick = 0
    for tick, _, payload in sorted(events, key=lambda item: (item[0], item[1])):
        body.extend(_vlq(tick - last_tick))
        body.extend(payload)
        last_tick = tick
    body.extend(_vlq(end_tick - last_tick))
    body.extend(_meta(0x2F, b""))
    return b"MTrk" + struct.pack(">I", len(body)) + bytes(body)


def _bend_bytes(channel: int, value: int) -> bytes:
    return bytes([0xE0 | channel, value & 0x7F, value >> 7])


def write_midi(score: Score, tracks: tuple[TrackSpec, ...], path: Path, passes: int = 1) -> None:
    """Write a Type 1 MIDI file with an exact end tick on every track."""
    numerator, denominator = score.meter
    end_tick = score.loop_ticks * passes
    minor = score.mode.endswith("Harmonic Minor")
    conductor = [
        (0, 0, _meta(0x03, score.title.encode("utf-8"))),
        (0, 1, _meta(0x58, bytes([numerator, denominator.bit_length() - 1, 96 // denominator, 8]))),
        (0, 2, _meta(0x59, struct.pack("bb", score.fifths, minor))),
        (0, 3, _meta(0x51, score.tempo_us.to_bytes(3, "big"))),
        (end_tick, 99, _meta(0x06, b"loop_end")),
    ]
    for repeat in range(passes):
        base_tick = repeat * score.loop_ticks
        for bar, label in score.section_labels.items():
            conductor.append((base_tick + (bar - 1) * score.bar_ticks, 4, _meta(0x06, label.encode("ascii"))))
    chunks = [_encode_track(conductor, end_tick)]

    for spec in tracks:
        ch = spec.channel
        cc = 0xB0 | ch
        events = [
            (0, 0, _meta(0x03, spec.name.encode("utf-8"))),
            (0, 1, bytes([0xC0 | ch, spec.program])),
            (0, 2, bytes([cc, 7, spec.volume])),
            (0, 2, bytes([cc, 10, spec.pan])),
            (0, 2, bytes([cc, 91, spec.reverb])),
            (0, 2, bytes([cc, 93, spec.chorus])),
        ]
        if spec.bends:
            # RPN 0 sets bend sensitivity in semitones. Null RPN after setting it.
            for controller, value in ((101, 0), (100, 0), (6, spec.bend_range), (38, 0), (101, 127), (100, 127)):
                events.append((0, 3, bytes([cc, controller, value])))
        for repeat in range(passes):
            base_tick = repeat * score.loop_ticks
            if spec.bends:
                events.append((base_tick, 12, _bend_bytes(ch, BEND_CENTER)))
            for bend in spec.bends:
                events.append((base_tick + round(bend.beat * PPQ), 14, _bend_bytes(ch, bend.value)))
            for change in spec.controls:
                events.append((base_tick + round(change.beat * PPQ), 13, bytes([cc, change.number, change.value])))
            for note in spec.notes:
                start, end = note_ticks(note)
                events.append((base_tick + start, 20, bytes([0x90 | ch, note.pitch, note.velocity])))
                events.append((base_tick + end, 10, bytes([0x80 | ch, note.pitch, 0])))
        chunks.append(_encode_track(events, end_tick))

    header = b"MThd" + struct.pack(">IHHH", 6, 1, len(chunks), PPQ)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(header + b"".join(chunks))


NOTE_LENGTHS = (
    (96, "whole", False), (72, "half", True), (48, "half", False),
    (36, "quarter", True), (24, "quarter", False), (18, "eighth", True),
    (12, "eighth", False), (9, "16th", True), (6, "16th", False), (3, "32nd", False),
)
SHARP_PITCHES = (
    ("C", 0), ("C", 1), ("D", 0), ("D", 1), ("E", 0), ("F", 0),
    ("F", 1), ("G", 0), ("G", 1), ("A", 0), ("A", 1), ("B", 0),
)
FLAT_PITCHES = {1: ("D", -1), 3: ("E", -1), 6: ("G", -1), 8: ("A", -1), 10: ("B", -1)}

Chord = tuple[int, int, list[Note]]  # Start, end, and notes in MusicXML divisions.


def xml_voices(notes: list[Note], staff: int) -> list[list[Chord]]:
    """Group equal-length chords and give overlapping events separate voices on each staff."""
    chords: dict[tuple[int, int], list[Note]] = {}
    for note in notes:
        if note.staff == staff:
            start = round(note.start_beat * XML_DIVISIONS)
            end = round((note.start_beat + note.duration_beats) * XML_DIVISIONS)
            chords.setdefault((start, end), []).append(note)

    voices: list[list[Chord]] = []
    for (start, end), notes_at_start in sorted(chords.items()):
        for voice in voices:
            if voice[-1][1] <= start:
                break
        else:
            voice = []
            voices.append(voice)
        voice.append((start, end, sorted(notes_at_start, key=lambda note: note.pitch)))
    return voices


def xml_pitch(score: Score, pitch: int) -> str:
    pitch_class = pitch % 12
    step, alter = SHARP_PITCHES[pitch_class]
    if score.fifths < 0:
        step, alter = FLAT_PITCHES.get(pitch_class, (step, alter))
    elif score.mode == "C# Phrygian Dominant" and pitch_class == 5:
        step, alter = "E", 1
    accidental = f"<alter>{alter}</alter>" if alter else ""
    return f"<pitch><step>{step}</step>{accidental}<octave>{pitch // 12 - 1}</octave></pitch>"


def xml_duration(lines: list[str], score: Score, spec: TrackSpec, part_id: str, voice: int, staff: int,
                 start: int, end: int, notes: list[Note], note_start: int, note_end: int) -> None:
    """Write a rest or chord using ordinary durations, ties, and triplets."""
    cursor = start
    tuplet = notes[0].tuplet if notes else None
    lengths = NOTE_LENGTHS
    if tuplet:
        lengths = ((32, "half", False),) if notes[0].duration_beats > 1 else ((16, "quarter", False),)
    for duration, name, dotted in lengths:
        while end - cursor >= duration:
            ties = []
            if notes and cursor > note_start:
                ties.append("stop")
            if notes and cursor + duration < note_end:
                ties.append("start")

            for index, note in enumerate(notes or [None]):
                dynamics = f' dynamics="{note.velocity * 100 / 90:.1f}"' if note else ""
                lines.append(f"      <note{dynamics}>")
                if index:
                    lines.append("        <chord/>")
                if note is None:
                    lines.append("        <rest/>")
                elif spec.is_drum:
                    _, step, octave, notehead = DRUMS[note.pitch]
                    lines.append(f"        <unpitched><display-step>{step}</display-step>"
                                 f"<display-octave>{octave}</display-octave></unpitched>")
                else:
                    lines.append(f"        {xml_pitch(score, note.pitch)}")
                lines.append(f"        <duration>{duration}</duration>")
                lines.extend(f'        <tie type="{tie}"/>' for tie in ties)
                if note and spec.is_drum:
                    lines.append(f'        <instrument id="{part_id}-D{note.pitch}"/>')
                lines.extend([f"        <voice>{voice}</voice>", f"        <type>{name}</type>"])
                if dotted:
                    lines.append("        <dot/>")
                if tuplet:
                    lines.append("        <time-modification><actual-notes>3</actual-notes>"
                                 "<normal-notes>2</normal-notes></time-modification>")
                if note and spec.is_drum and notehead != "normal":
                    lines.append(f"        <notehead>{notehead}</notehead>")
                if len(spec.clefs) > 1:
                    lines.append(f"        <staff>{staff}</staff>")
                notations = [f'<tied type="{tie}"/>' for tie in ties]
                if tuplet in ("start", "stop"):
                    notations.append(f'<tuplet type="{tuplet}"/>')
                if notations:
                    lines.append(f"        <notations>{''.join(notations)}</notations>")
                lines.append("      </note>")
            cursor += duration
    if cursor != end:
        raise ValueError(f"{score.id}/{spec.name}: unnotatable duration at division {cursor}")


def xml_part_list(lines: list[str], tracks: tuple[TrackSpec, ...]) -> None:
    for number, spec in enumerate(tracks, 1):
        part_id = f"P{number}"
        name = escape(spec.name)
        instruments = [(f"{part_id}-I1", name, None)]
        if spec.is_drum:
            instruments = [(f"{part_id}-D{pitch}", escape(DRUMS[pitch][0]), pitch)
                           for pitch in sorted({note.pitch for note in spec.notes})]
        lines.extend([f'    <score-part id="{part_id}">', f"      <part-name>{name}</part-name>"])
        for instrument, label, _ in instruments:
            lines.append(f'      <score-instrument id="{instrument}">'
                         f"<instrument-name>{label}</instrument-name></score-instrument>")
        for instrument, _, pitch in instruments:
            lines.extend([
                f'      <midi-instrument id="{instrument}">',
                f"        <midi-channel>{spec.channel + 1}</midi-channel>",
                f"        <midi-program>{spec.program + 1}</midi-program>",
            ])
            if pitch is not None:
                lines.append(f"        <midi-unpitched>{pitch + 1}</midi-unpitched>")
            lines.extend([
                f"        <volume>{spec.volume * 100 / 127:.1f}</volume>",
                f"        <pan>{(spec.pan - 64) * 90 / 64:.1f}</pan>",
                "      </midi-instrument>",
            ])
        lines.append("    </score-part>")


def xml_attributes(lines: list[str], score: Score, spec: TrackSpec) -> None:
    numerator, denominator = score.meter
    lines.extend(["      <attributes>", f"        <divisions>{XML_DIVISIONS}</divisions>"])
    if not spec.is_drum:
        lines.append(f"        <key><fifths>{score.fifths}</fifths></key>")
    lines.append(f"        <time><beats>{numerator}</beats><beat-type>{denominator}</beat-type></time>")
    if len(spec.clefs) > 1:
        lines.append(f"        <staves>{len(spec.clefs)}</staves>")
    for staff, (sign, line) in enumerate(spec.clefs, 1):
        number = f' number="{staff}"' if len(spec.clefs) > 1 else ""
        staff_line = f"<line>{line}</line>" if not spec.is_drum else ""
        lines.append(f"        <clef{number}><sign>{sign}</sign>{staff_line}</clef>")
    lines.append("      </attributes>")


def xml_directions(lines: list[str], score: Score, bar: int, spec: TrackSpec,
                   bar_start: int, bar_length: int, first_part: bool) -> None:
    if first_part and bar == 1:
        lines.extend([
            '      <direction placement="above">',
            ("        <direction-type><metronome>"
             f"<beat-unit>quarter</beat-unit><per-minute>{score.bpm}</per-minute>"
             "</metronome></direction-type>"),
            f'        <sound tempo="{score.bpm}"/>',
            "      </direction>",
        ])
    label = score.section_labels.get(bar)
    if first_part and label:
        lines.append(f'      <direction placement="above"><direction-type><rehearsal>{label}'
                     "</rehearsal></direction-type></direction>")
    for change in spec.controls:
        offset = round(change.beat * XML_DIVISIONS) - bar_start
        if change.number == 64 and 0 <= offset < bar_length:
            pedal = "start" if change.value >= 64 else "stop"
            staff = 2 if len(spec.clefs) > 1 else 1
            lines.extend([
                '      <direction placement="below">',
                f'        <direction-type><pedal type="{pedal}" line="yes"/></direction-type>',
                f"        <offset>{offset}</offset><staff>{staff}</staff>",
                "      </direction>",
            ])


def write_musicxml(score: Score, tracks: tuple[TrackSpec, ...], path: Path) -> None:
    """Write an editable MusicXML score with grand staves and mapped drum notation."""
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
    xml_part_list(lines, tracks)
    lines.append("  </part-list>")
    bar_length = score.bar_ticks * XML_DIVISIONS // PPQ

    for number, spec in enumerate(tracks, 1):
        part_id = f"P{number}"
        staves = [xml_voices(spec.notes, staff) for staff in range(1, len(spec.clefs) + 1)]
        lines.append(f'  <part id="{part_id}">')
        for bar in range(1, score.bars + 1):
            bar_start = (bar - 1) * bar_length
            bar_end = bar_start + bar_length
            lines.append(f'    <measure number="{bar}">')
            if bar == 1:
                xml_attributes(lines, score, spec)
                lines.append('      <barline location="left"><repeat direction="forward"/></barline>')
            xml_directions(lines, score, bar, spec, bar_start, bar_length, first_part=number == 1)

            voices_written = 0
            voice_base = 1
            for staff, voices in enumerate(staves, 1):
                staff_written = False
                for index, voice in enumerate(voices, voice_base):
                    events = [(start, end, notes) for start, end, notes in voice
                              if start < bar_end and end > bar_start]
                    if not events:
                        continue
                    if voices_written:
                        lines.append(f"      <backup><duration>{bar_length}</duration></backup>")
                    voices_written += 1
                    staff_written = True
                    cursor = bar_start
                    for start, end, notes in events:
                        segment_start = max(start, bar_start)
                        segment_end = min(end, bar_end)
                        xml_duration(lines, score, spec, part_id, index, staff, cursor, segment_start, [], 0, 0)
                        xml_duration(lines, score, spec, part_id, index, staff, segment_start, segment_end,
                                     notes, start, end)
                        cursor = segment_end
                    xml_duration(lines, score, spec, part_id, index, staff, cursor, bar_end, [], 0, 0)
                if not staff_written:
                    if voices_written:
                        lines.append(f"      <backup><duration>{bar_length}</duration></backup>")
                    staff_tag = f"<staff>{staff}</staff>" if len(spec.clefs) > 1 else ""
                    lines.append(f'      <note><rest measure="yes"/><duration>{bar_length}</duration>'
                                 f"<voice>{voice_base}</voice>{staff_tag}</note>")
                    voices_written += 1
                voice_base += max(len(voices), 1)
            if bar == score.bars:
                lines.append('      <barline location="right"><repeat direction="backward"/></barline>')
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


def render_audio(score: Score, tracks: tuple[TrackSpec, ...], out_dir: Path, soundfont: Path) -> None:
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
                "-g", str(score.gain),
                "-R", "1",
                "-C", str(int(score.chorus_level > 0)),
                "-o", f"synth.reverb.room-size={score.reverb_room}",
                "-o", f"synth.reverb.damp={score.reverb_damp}",
                "-o", "synth.reverb.width=0.95",
                "-o", f"synth.reverb.level={score.reverb_level}",
                "-o", f"synth.chorus.level={score.chorus_level}",
                "-o", "synth.dynamic-sample-loading=1",
                str(soundfont),
                str(render_mid),
            ],
            check=True,
            env={**os.environ, "SDL_AUDIODRIVER": "dummy"},
        )

        # Use a sample-accurate second pass with the preceding 20 ms wrapped into its tail.
        # Leave spectral space for telemetry and apply the score's loudness target.
        frames = round(score.loop_seconds * 48000)
        seam = 960
        filter_chain = (
            f"atrim=start_sample={frames - seam}:end_sample={frames * 2},"
            "asetpts=PTS-STARTPTS,"
            "highpass=f=32,"
            "equalizer=f=1800:width_type=q:w=1.2:g=-2.5,"
            f"loudnorm=I={score.target_lufs}:TP=-2.0:LRA=9,"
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
        validate_score(score, tracks)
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
