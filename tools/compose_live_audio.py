#!/usr/bin/env python3
"""Compose the Cygnus Live catalogue as MIDI, MusicXML, Opus, and AAC."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import math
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
WHOLE_TONE_DORIAN = (1, 1.12246, 1.25992, 1.41421, 1.78180)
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


def _mode_key_pc(mode: str) -> int:
    token = mode.split()[0]
    table = {
        "C": 0, "C#": 1, "Db": 1, "D": 2, "D#": 3, "Eb": 3, "E": 4, "F": 5,
        "F#": 6, "Gb": 6, "G": 7, "G#": 8, "Ab": 8, "A": 9, "A#": 10, "Bb": 10, "B": 11,
    }
    return table.get(token, 2)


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
    rubato: float = 0.08
    energy: float = 0.55
    experiment_program: int = 92

    @property
    def base(self) -> str:
        return "cygnus-nocturne" if self.id == DEFAULT_TRACK_ID else self.id

    @property
    def cut_base(self) -> str:
        return f"{self.base}-cut"

    @property
    def key_pc(self) -> int:
        return _mode_key_pc(self.mode)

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

    def tempo_segments(self) -> list[tuple[int, int]]:
        """Generate expressive rubato tempo segments (tick, tempo_us) across one loop."""
        step = PPQ // 2
        depth = max(0.0, min(0.18, self.rubato))
        if depth <= 0.0001:
            return [(0, self.tempo_us)]
        first_b, first_c, turnaround = self.sections
        segments: list[tuple[int, int]] = []
        tick = 0
        while tick < self.loop_ticks:
            bar_pos = tick / self.bar_ticks
            bar_idx = int(bar_pos) + 1
            phrase_phase = (bar_pos % 4.0) / 4.0
            # Phrase-level rubato: lean slightly forward mid-phrase, breathe out at phrase ends.
            phrase_wave = math.sin(2.0 * math.pi * phrase_phase) * 0.68
            # Asymmetric golden-ratio swell so consecutive phrases stay organic.
            swell = math.sin(2.0 * math.pi * (bar_pos / max(4.0, self.bars / 2.618))) * 0.32
            # Section-level cadence ritardando entering B, C, and turnaround.
            rit = 0.0
            for boundary in (first_b, first_c, turnaround, self.bars + 1):
                dist = (boundary - 1) - bar_pos
                if 0.0 <= dist <= 1.25:
                    rit = max(rit, (1.0 - dist / 1.25) ** 2)
            # Snap cleanly to a tempo on beat 1 of bar 1 so loop seam stays lock-tight.
            if tick == 0:
                factor = 1.0
            else:
                factor = 1.0 + depth * (phrase_wave + swell) - depth * 1.45 * rit
                factor = max(1.0 - depth * 1.6, min(1.0 + depth * 1.15, factor))
            tempo = max(250_000, min(1_800_000, round(self.tempo_us / factor)))
            if not segments or segments[-1][1] != tempo:
                segments.append((tick, tempo))
            tick += step
        return segments

    def tick_to_seconds(self, target_tick: int) -> float:
        clamped = max(0, min(self.loop_ticks, target_tick))
        segments = self.tempo_segments()
        elapsed = 0.0
        for index, (start_tick, tempo) in enumerate(segments):
            if start_tick >= clamped:
                break
            next_tick = segments[index + 1][0] if index + 1 < len(segments) else self.loop_ticks
            span = min(clamped, next_tick) - start_tick
            if span > 0:
                elapsed += span * tempo / (PPQ * 1_000_000)
        return elapsed

    @property
    def loop_seconds(self) -> float:
        return self.tick_to_seconds(self.loop_ticks)

    def cut_window_ticks(self) -> tuple[int, int]:
        """Select a clean, phrase-locked section slice for remix/cut-in versions."""
        first_b, first_c, turnaround = self.sections
        start_bar = first_b
        end_bar = turnaround
        if end_bar - start_bar > 12:
            start_bar = first_c
            end_bar = min(self.bars + 1, first_c + 8)
        elif end_bar - start_bar < 6:
            start_bar = 1
            end_bar = min(self.bars + 1, max(7, first_c))
        return ((start_bar - 1) * self.bar_ticks, (end_bar - 1) * self.bar_ticks)

    def cut_points_seconds(self) -> list[float]:
        bars = sorted({1, *self.sections, *(bar for bar in range(1, self.bars + 1, 4))})
        return [round(self.tick_to_seconds((bar - 1) * self.bar_ticks), 3) for bar in bars]

    @property
    def section_labels(self) -> dict[int, str]:
        return dict(zip((1, *self.sections), ("A", "B", "C", "Turnaround"), strict=True))

    def manifest_entry(self) -> dict:
        cut_start, cut_end = self.cut_window_ticks()
        cut_duration = self.tick_to_seconds(cut_end) - self.tick_to_seconds(cut_start)
        return {
            "id": self.id, "group": self.group, "title": self.title, "genre": self.genre,
            "mode": self.mode, "bpm": self.bpm, "root_hz": self.root_hz,
            "scale_ratios": list(self.scale_ratios), "key_pc": self.key_pc,
            "energy": round(self.energy, 2), "rubato": round(self.rubato, 3),
            "duration_s": round(self.loop_seconds, 3),
            "cut_duration_s": round(cut_duration, 3),
            "cut_points_s": self.cut_points_seconds(),
            "base": self.base, "cut_base": self.cut_base,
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


def compose_vega() -> tuple[TrackSpec, ...]:
    harp = TrackSpec("Concert Harp", 0, 46, pan=49, volume=94, reverb=58, clefs=GRAND)
    piano = TrackSpec("Felt Piano", 1, 0, pan=76, volume=84, reverb=44, clefs=GRAND)
    # A Lydian in 6/8. The harp lifts through D# while the piano answers in longer notes.
    voicings = (
        (45, 52, 61, 68, 75), (47, 54, 63, 69, 78), (44, 52, 59, 66, 76), (42, 49, 57, 64, 73),
        (45, 52, 61, 68, 75), (49, 56, 64, 71, 76), (47, 54, 61, 69, 75), (40, 47, 56, 63, 71),
        (42, 49, 57, 64, 73), (44, 51, 59, 66, 75), (49, 56, 64, 71, 78), (47, 54, 63, 69, 76),
        (45, 52, 61, 68, 78), (51, 57, 66, 73, 78), (47, 54, 61, 69, 75), (40, 47, 56, 64, 75),
        (45, 52, 61, 68, 75), (47, 54, 63, 69, 78), (44, 52, 59, 66, 76), (42, 49, 57, 64, 73),
        (45, 52, 61, 68, 76), (51, 57, 66, 73, 78), (47, 54, 63, 69, 73), (40, 47, 56, 63, 71),
    )
    melody = (
        (76, 75, 73), (78, 75, 71), (76, 71, 68), (69, 73, 76),
        (80, 75, 76), (83, 80, 76), (78, 75, 73), (71, 68, 66),
        (69, 73, 78), (75, 71, 68), (76, 78, 80), (81, 78, 75),
        (73, 76, 81), (78, 75, 73), (71, 73, 75), (76, 80, 83),
        (88, 87, 85), (90, 87, 83), (88, 83, 80), (81, 85, 88),
        (85, 83, 80), (78, 75, 73), (71, 75, 73), (71, 68, 63),
    )
    for bar, ((bass, fifth, middle, color, top), (first, second, third)) in enumerate(
        zip(voicings, melody, strict=True)
    ):
        beat = 3 * bar
        touch = 48 if bar < 8 else 53 if bar < 16 else 61 if bar < 20 else 45
        figure = (bass, fifth, middle, top, color, fifth + 12)
        if 8 <= bar < 16:
            figure = (bass, fifth, top, color, middle, top)
        for slot, pitch in enumerate(figure):
            harp.note(beat + slot * 0.5, 0.5, pitch, touch + (3, -7, -4, 1, -5, -9)[slot],
                      staff=2 if slot < 2 else 1)
        if bar % 4 == 3:
            piano.phrase(beat, ((0, 1, first, touch), (1.5, 0.5, second, touch - 7),
                                (2, 0.75, third, touch - 11)))
        else:
            piano.phrase(beat, ((0.5, 0.5, first, touch + 4), (1, 0.5, second, touch - 3),
                                (1.5, 1.5, third, touch + 1)))
        if 8 <= bar < 20:
            piano.chord(beat, 2, (bass + 12, fifth + 12), touch - 13, staff=2)
        piano.control(64, beat, (0, 127), (2.875, 0))
    return harp, piano


def compose_cassiopeia() -> tuple[TrackSpec, ...]:
    violin = TrackSpec("First Violin", 0, 40, pan=42, volume=94, reverb=30)
    second = TrackSpec("Second Violin", 1, 40, pan=77, volume=77, reverb=33)
    cello = TrackSpec("Violoncello", 2, 42, pan=54, volume=87, reverb=35, clefs=BASS)
    keys = TrackSpec("Harpsichord Continuo", 3, 6, pan=83, volume=74, reverb=23, clefs=GRAND)
    # The opening alternates rising and falling thirds. The sequence keeps G# over B minor.
    harmony = (
        (47, 59, 62, 66), (45, 57, 61, 64), (52, 56, 59, 64), (42, 57, 61, 66),
        (47, 59, 62, 68), (50, 57, 62, 66), (52, 56, 59, 64), (42, 57, 61, 66),
        (50, 62, 66, 69), (49, 61, 64, 68), (47, 59, 62, 66), (45, 61, 64, 69),
        (52, 59, 64, 68), (52, 59, 62, 68), (49, 57, 61, 64), (42, 57, 61, 66),
        (47, 59, 62, 66), (45, 57, 61, 64), (52, 56, 59, 64), (42, 57, 61, 66),
        (47, 59, 62, 68), (52, 56, 59, 64), (42, 57, 61, 66), (42, 54, 57, 61),
    )
    themes = (
        (71, 74, 73, 76, 74, 78), (76, 73, 74, 71, 73, 69),
        (68, 71, 69, 73, 71, 76), (78, 76, 74, 73, 71, 69),
        (71, 74, 76, 78, 80, 81), (81, 78, 76, 74, 76, 78),
        (76, 73, 71, 68, 69, 71), (73, 76, 74, 73, 71, 69),
        (74, 76, 78, 81, 78, 74), (73, 74, 76, 80, 76, 73),
        (71, 73, 74, 78, 74, 71), (69, 71, 73, 76, 73, 69),
        (68, 71, 76, 78, 80, 83), (81, 80, 78, 76, 74, 71),
        (73, 76, 73, 71, 69, 68), (69, 73, 78, 76, 74, 73),
    )
    for bar, (bass, low, middle, high) in enumerate(harmony):
        beat = 3 * bar
        accent = 7 if 16 <= bar < 22 else 0
        if bar == 23:
            violin.phrase(beat, ((0, 0.5, 73, 68), (0.5, 0.25, 74, 58), (0.75, 0.25, 73, 60),
                                 (1, 1.75, 69, 65)))
        else:
            theme = themes[bar % len(themes)]
            for slot, pitch in enumerate(theme):
                if 16 <= bar < 20 and slot >= 4:
                    pitch += 12
                violin.note(beat + slot * 0.5, 0.5, pitch, (72, 57, 64, 60, 67, 56)[slot] + accent,
                            gate=0.83)
        second.phrase(beat, ((0, 1, middle + 12, 51 + accent), (1, 0.5, high, 56 + accent),
                             (1.5, 1, low + 12, 55), (2.5, 0.5, middle, 49)))
        cello.note(beat, 1, bass, 69 + accent, gate=0.82)
        cello.note(beat + 1, 1, high - 12, 59, gate=0.8)
        cello.note(beat + 2, 1, middle - 12, 62, gate=0.85)
        keys.note(beat, 0.5, bass, 57, staff=2)
        for slot, pitch in enumerate((low, middle, high, middle, low)):
            keys.note(beat + 0.5 + slot * 0.5, 0.5, pitch + 12, 55 - slot * 2, gate=0.72)
    return violin, second, cello, keys


def compose_orion() -> tuple[TrackSpec, ...]:
    halo = TrackSpec("Warm Nebula Pad", 0, 89, pan=42, volume=89, reverb=89, chorus=42, clefs=GRAND)
    choir = TrackSpec("Distant Choir", 1, 52, pan=82, volume=75, reverb=93)
    brass = TrackSpec("Synthetic Brass", 2, 62, pan=69, volume=84, reverb=69)
    pulse = TrackSpec("Sub Pulse", 3, 38, volume=88, reverb=24, clefs=BASS)
    stars = TrackSpec("Crystal Overtones", 4, 98, pan=84, volume=61, reverb=94)
    # E and B hold the two modes together as G# and A# give way to F natural and G.
    clouds = (
        (40, 59, 64, 68, 70), (40, 59, 66, 70, 75), (37, 56, 64, 71, 78), (42, 57, 61, 68, 76),
        (40, 59, 64, 68, 75), (40, 61, 66, 70, 76), (47, 59, 63, 66, 73), (40, 59, 64, 65, 71),
        (40, 55, 59, 65, 72), (41, 57, 60, 64, 71), (43, 55, 62, 65, 71), (40, 57, 59, 65, 67),
        (36, 55, 60, 64, 71), (41, 57, 60, 65, 74), (40, 55, 62, 65, 71), (40, 59, 64, 66, 70),
        (40, 59, 64, 68, 75), (42, 58, 64, 68, 73), (40, 59, 66, 70, 76), (47, 59, 63, 66, 71),
    )
    calls = {
        2: (71, 70, 68), 4: (68, 71, 75), 5: (70, 73, 76), 7: (71, 65, 64),
        8: (65, 67, 71), 10: (74, 71, 67), 12: (72, 71, 67), 14: (67, 65, 64),
        15: (66, 70, 71), 16: (76, 80, 82), 17: (85, 82, 80), 18: (83, 82, 78),
    }
    for bar, (root, low, middle, high, light) in enumerate(clouds):
        beat = 4 * bar
        glow = 13 if 15 <= bar < 19 else 0
        halo.note(beat, 4, root, 60 + glow, staff=2)
        halo.chord(beat, 4, (low, middle, high), 52 + glow)
        halo.expression(beat, (0, 40), (1.5, 92 + glow), (3, 83 + glow), (3.875, 40))
        choir.chord(beat + 0.5, 3.5, (middle + 12, light), 44 + glow)
        choir.expression(beat, (0, 35), (2.5, 98), (3.875, 28))
        if 4 <= bar < 19:
            for offset, pitch, weight in ((0, root, 69), (1.5, root + 12, 51), (2.75, root, 60)):
                pulse.note(beat + offset, 0.5, pitch, weight + glow, gate=0.73)
        if bar in calls:
            first, second, third = calls[bar]
            brass.phrase(beat, ((0.5, 0.75, first, 63 + glow), (1.5, 0.5, second, 51 + glow),
                                 (2.25, 1.5, third, 65 + glow)))
        if bar % 2 == 0 or bar == 19:
            stars.phrase(beat, ((1.75, 0.5, light + 12, 54), (3.25, 0.5, high + 12, 42)))
    return halo, choir, brass, pulse, stars


def compose_sol() -> tuple[TrackSpec, ...]:
    bass = TrackSpec("Analog Octave Bass", 0, 39, volume=94, reverb=15, clefs=BASS)
    pad = TrackSpec("Stereo Synth Strings", 1, 50, pan=50, volume=76, reverb=52, chorus=44)
    lead = TrackSpec("Saw Lead", 2, 81, pan=73, volume=82, reverb=42, bend_range=2)
    keys = TrackSpec("Electric Piano", 3, 4, pan=82, volume=72, reverb=45, chorus=31)
    drums = kit("Electronic Percussion", 96, 24)
    harmony = (
        (42, 58, 61, 65), (44, 60, 63, 66), (46, 61, 65, 68), (49, 60, 65, 68),
        (39, 54, 58, 61), (42, 58, 60, 65), (44, 56, 60, 66), (49, 60, 65, 68),
    )
    hook = (
        (78, 77, 73, 72), (72, 75, 78, 80), (77, 80, 82, 85), (84, 80, 77, 73),
        (75, 77, 78, 82), (84, 82, 78, 77), (80, 78, 75, 72), (77, 80, 84, 85),
    )
    for bar in range(32):
        beat = 4 * bar
        root, low, middle, high = harmony[bar % len(harmony)]
        breakdown = 8 <= bar < 12
        peak = 16 <= bar < 28
        level = 9 if peak else 0
        pad.chord(beat, 3.75, (low, middle, high), 55 + level)
        pad.expression(beat, (0, 55), (1, 99), (2.75, 85), (3.75, 43))
        keys.phrase(beat, ((0.75, 0.5, middle + 12, 58 + level), (1.5, 0.25, high + 12, 50),
                           (2.5, 0.5, low + 12, 57 + level), (3.25, 0.5, high + 12, 48)))
        bass_pattern = (root, root + 12, root, root, root + 12, root, root + 12, root)
        bass_step = 1 if breakdown else 0.5
        for slot, pitch in enumerate(bass_pattern[:4] if breakdown else bass_pattern):
            bass.note(beat + slot * bass_step, bass_step, pitch, 77 + level - (slot % 2) * 13, gate=0.68)
        if bar >= 4 and not breakdown:
            first, second, third, fourth = hook[bar % len(hook)]
            lift = 12 if peak and bar % 4 in (1, 2) else 0
            lead.phrase(beat, ((0.5, 0.75, first + lift, 75 + level), (1.25, 0.5, second + lift, 64),
                               (2, 1, third + lift, 74 + level), (3.25, 0.5, fourth + lift, 62)))
            lead.glide(beat + 0.5, 0.1875, 5400, BEND_CENTER, steps=8)
        kicks = (0, 2, 2.75) if peak else (0, 2)
        for offset in kicks:
            drums.note(beat + offset, 0.25, 36, 91 + level)
        if not breakdown:
            for offset in (1, 3):
                drums.note(beat + offset, 0.25, 40, 87 + level)
            for slot in range(8):
                drums.note(beat + slot * 0.5, 0.25, 46 if slot == 7 else 42,
                           60 + level - (slot % 2) * 13)
        if bar in (0, 12, 16, 24):
            drums.note(beat, 1, 49, 80)
    return bass, pad, lead, keys, drums


def compose_terra() -> tuple[TrackSpec, ...]:
    glass = TrackSpec("Crystal", 0, 98, pan=69, volume=73, reverb=64, chorus=18)
    vibes = TrackSpec("Vibraphone", 1, 11, pan=46, volume=76, reverb=52)
    cello = TrackSpec("Pizzicato Cello", 2, 45, pan=58, volume=82, reverb=27, clefs=BASS)
    veil = TrackSpec("Bowed Glass Pad", 3, 92, pan=81, volume=65, reverb=69)
    # Unanswered high notes and irregular bass pulses leave the 5/4 meter exposed.
    fragments = (
        (0, 84, 87, 93), (2, 86, 89, 91), (4, 87, 93, 86), (6, 82, 89, 84),
        (8, 84, 93, 91), (9, 94, 93, 87), (10, 89, 86, 84), (11, 87, 93, 98),
        (12, 91, 84, 87), (14, 86, 81, 84),
    )
    for bar, first, second, third in fragments:
        beat = 5 * bar
        touch = 10 if 8 <= bar <= 11 else 0
        glass.phrase(beat, ((0.5, 0.5, first, 44 + touch), (2.75, 0.75, third, 38 + touch)))
        vibes.phrase(beat, ((1.75, 0.25, second, 37 + touch), (4, 0.5, first - 12, 28 + touch)))
    for bar, pitch in ((0, 36), (1, 43), (3, 39), (5, 36), (7, 38), (8, 36),
                       (9, 45), (10, 41), (11, 36), (13, 39), (15, 43)):
        beat = 5 * bar
        cello.note(beat, 0.5, pitch, 49 if 8 <= bar <= 11 else 39, gate=0.65)
        cello.note(beat + 3.5, 0.25, pitch + 12, 29, gate=0.58)
    for bar, pitches in ((3, (60, 67)), (6, (63, 69)), (8, (60, 63)), (9, (65, 69)),
                         (10, (63, 69, 74)), (11, (60, 62, 63)), (13, (62, 70))):
        beat = 5 * bar
        veil.chord(beat + 0.75, 3.75, pitches, 52)
        veil.expression(beat, (0, 20), (1.5, 49), (3, 105 if 8 <= bar <= 11 else 73), (4.5, 15))
    return glass, vibes, cello, veil


def compose_flash() -> tuple[TrackSpec, ...]:
    arp = TrackSpec("Square Arpeggiator", 0, 80, pan=49, volume=80, reverb=26, chorus=13)
    echo = TrackSpec("Pulse Echo", 1, 81, pan=86, volume=65, reverb=37)
    bass = TrackSpec("Clocked Synth Bass", 2, 38, volume=94, reverb=13, clefs=BASS)
    lead = TrackSpec("Glass Lead", 3, 98, pan=65, volume=78, reverb=43)
    drums = kit("Motor Percussion", 89, 19)
    harmony = (
        (45, 69, 73, 76, 75), (47, 71, 75, 78, 81), (49, 73, 76, 80, 83), (44, 68, 71, 75, 76),
        (42, 66, 69, 73, 76), (45, 69, 73, 75, 80), (47, 71, 75, 78, 81), (40, 64, 68, 71, 75),
    )
    rising = (1, 2, 4, 3, 2, 1, 4, 2)
    falling = (4, 2, 3, 1, 2, 4, 1, 3)
    for bar in range(32):
        beat = 4 * bar
        tones = harmony[bar % len(harmony)]
        root, low, middle, high, color = tones
        pattern = falling if 8 <= bar < 16 else rising
        peak = 16 <= bar < 28
        drive = 9 if peak else 0
        for slot, index in enumerate(pattern + pattern):
            pitch = tones[index] + (12 if peak and slot >= 8 else 0)
            accent = 13 if slot % 8 in (0, 3, 6) else 0
            arp.note(beat + slot * 0.25, 0.25, pitch, 58 + drive + accent, gate=0.60)
            if bar >= 4 and slot % 4 == 1:
                echo.note(beat + (slot + 1) * 0.25, 0.25, pitch - 12, 46 + drive, gate=0.53)
        for offset, pitch in ((0, root), (0.75, root), (1.5, root + 12), (2, root), (3.25, root + 12)):
            bass.note(beat + offset, 0.5, pitch, 77 + drive, gate=0.62)
        if 8 <= bar < 28:
            lead.phrase(beat, ((0.25, 1, color + 12, 61 + drive), (1.5, 0.5, high + 12, 55 + drive),
                               (2.5, 0.5, middle + 12, 63 + drive), (3.5, 0.5, low + 12, 54)))
        for offset in (0, 1.5, 2.75):
            drums.note(beat + offset, 0.25, 36, 84 + drive)
        for offset in (1, 3):
            drums.note(beat + offset, 0.25, 39, 73 + drive)
        for slot in range(8):
            drums.note(beat + slot * 0.5 + 0.25, 0.25, 46 if slot == 7 else 42, 50 + slot % 3 * 7)
        if bar % 8 == 7:
            drums.note(beat + 3.75, 0.25, 40, 73 + drive)
    return arp, echo, bass, lead, drums


def compose_altair() -> tuple[TrackSpec, ...]:
    marimba = TrackSpec("Marimba Polyrhythm", 0, 12, pan=44, volume=89, reverb=34)
    koto = TrackSpec("Koto Counterpoint", 1, 107, pan=84, volume=81, reverb=42)
    bass = TrackSpec("Syncopated Synth Bass", 2, 39, volume=92, reverb=16, clefs=BASS)
    crystal = TrackSpec("Crystal Harmonics", 3, 98, pan=72, volume=67, reverb=54, chorus=26, bend_range=4)
    drums = kit("Polymetric Percussion", 88, 22)
    # 11/8 meter (5.5 quarter-note beats per bar): 3+3+3+2 eighth-note pulse in B Lydian.
    harmony = (
        (47, 59, 63, 66, 72), (49, 61, 65, 68, 73), (51, 63, 66, 70, 75), (44, 59, 63, 68, 72),
        (47, 61, 66, 70, 75), (53, 65, 68, 72, 77), (51, 63, 66, 71, 75), (42, 58, 63, 66, 70),
    )
    for bar in range(20):
        beat = bar * 5.5
        root, low, mid, high, top = harmony[bar % len(harmony)]
        peak = 12 <= bar < 18
        lift = 10 if peak else 0
        # 11 eighth-note slots grouped 3+3+3+2
        cell = (low, high, mid, top, high, mid, top, low + 12, high, mid, top)
        for slot, pitch in enumerate(cell):
            accent = 12 if slot in (0, 3, 6, 9) else 0
            marimba.note(beat + slot * 0.5, 0.5, pitch, 58 + accent + lift, gate=0.72)
            if slot in (0, 4, 7, 10) and (bar >= 4 or peak):
                koto.note(beat + slot * 0.5, 0.5, pitch + (12 if peak and slot == 10 else 0),
                          56 + lift, gate=0.62)
        for offset, pitch in ((0.0, root), (1.5, root + 7), (3.0, root), (4.5, root + 12)):
            bass.note(beat + offset, 0.75 if offset < 4.5 else 0.5, pitch, 76 + lift, gate=0.74)
        if bar % 2 == 0 or peak:
            crystal.chord(beat + 0.5, 4.0, (mid + 12, top + 12), 48 + lift)
            crystal.glide(beat + 0.5, 1.5, BEND_CENTER - 900, BEND_CENTER + 450, steps=12)
            crystal.bends.append(PitchBend(beat + 4.5, BEND_CENTER))
            crystal.expression(beat, (0.5, 38), (2.5, 96 + lift), (4.5, 34))
        for offset in (0.0, 1.5, 3.0, 4.5):
            drums.note(beat + offset, 0.25, 36 if offset in (0.0, 3.0) else 37, 78 + lift)
        for slot in range(11):
            drums.note(beat + slot * 0.5, 0.25, 46 if slot == 10 else 70 if slot % 3 == 1 else 42,
                       48 + (10 if slot in (0, 3, 6, 9) else 0) + lift)
    return marimba, koto, bass, crystal, drums


def compose_lyra() -> tuple[TrackSpec, ...]:
    celesta = TrackSpec("Rubato Celesta", 0, 8, pan=52, volume=86, reverb=58, clefs=GRAND)
    vibes = TrackSpec("Bowed Vibraphone", 1, 11, pan=74, volume=79, reverb=62)
    glass = TrackSpec("Whole-Tone Glass", 2, 92, pan=38, volume=74, reverb=74, chorus=28, bend_range=4)
    fretless = TrackSpec("Fretless Bass", 3, 35, pan=62, volume=84, reverb=32, clefs=BASS, bend_range=3)
    # 7/4 rubato meditation shifting between E Dorian and Whole-Tone color.
    chords = (
        (40, 59, 64, 67, 73), (42, 61, 66, 69, 75), (43, 62, 67, 71, 76), (45, 64, 69, 73, 78),
        (40, 58, 64, 68, 74), (44, 62, 68, 72, 78), (42, 60, 66, 70, 76), (47, 61, 66, 71, 75),
    )
    for bar in range(16):
        beat = bar * 7
        root, low, mid, high, color = chords[bar % len(chords)]
        peak = 8 <= bar < 13
        wt = 4 <= (bar % 8) <= 6
        lift = 10 if peak else 0
        celesta.note(beat, 2.0, low, 56 + lift, staff=2)
        celesta.phrase(beat, (
            (0.5, 1.0, high, 60 + lift), (1.75, 0.75, color, 54 + lift),
            (3.0, 1.5, mid + 12, 64 + lift), (5.0, 1.5, color if wt else high + 12, 58 + lift),
        ))
        vibes.phrase(beat, (
            (1.0, 1.5, mid, 52 + lift), (3.5, 1.0, high, 58 + lift), (5.5, 1.25, low + 12, 48 + lift),
        ))
        fretless.note(beat, 3.0, root, 68 + lift)
        fretless.note(beat + 3.5, 2.5, root + (6 if wt else 7), 62 + lift)
        fretless.glide(beat + 3.5, 0.5, BEND_CENTER - 1200, BEND_CENTER, steps=10)
        glass.chord(beat + 0.5, 6.0, (mid, high, color), 48 + lift)
        glass.glide(beat + 2.0, 3.0, BEND_CENTER, BEND_CENTER + (1100 if wt else -700), steps=16)
        glass.bends.append(PitchBend(beat + 6.5, BEND_CENTER))
        glass.expression(beat, (0.5, 32), (3.5, 98 + lift), (6.5, 28))
    return celesta, vibes, glass, fretless


def compose_draco() -> tuple[TrackSpec, ...]:
    contra = TrackSpec("Polar Contrabass", 0, 43, pan=48, volume=96, reverb=68, clefs=BASS, bend_range=5)
    horn = TrackSpec("Nocturne Horn", 1, 60, pan=40, volume=86, reverb=78, clefs=BASS)
    halo = TrackSpec("Octatonic Halo", 2, 94, pan=78, volume=78, reverb=84, chorus=36, bend_range=5)
    echoes = TrackSpec("Polar Echoes", 3, 102, pan=86, volume=64, reverb=88, chorus=42, bend_range=6)
    timpani = TrackSpec("Deep Timpani", 4, 47, pan=58, volume=92, reverb=74, clefs=BASS)
    # 6/4 G Phrygian / Octatonic slow drift.
    chords = (
        (43, 55, 56, 62, 65), (44, 56, 58, 63, 67), (41, 53, 56, 61, 64), (38, 50, 56, 59, 65),
        (43, 55, 58, 61, 67), (46, 58, 61, 64, 70), (44, 56, 62, 65, 68), (43, 55, 56, 62, 64),
    )
    for bar in range(16):
        beat = bar * 6
        root, low, mid, high, top = chords[bar % len(chords)]
        peak = 8 <= bar < 14
        lift = 12 if peak else 0
        contra.note(beat, 4.5, root, 72 + lift)
        contra.glide(beat + 1.5, 2.5, BEND_CENTER, BEND_CENTER - (1400 if peak else 700), steps=14)
        contra.bends.append(PitchBend(beat + 4.5, BEND_CENTER))
        contra.note(beat + 4.75, 1.0, root + 1, 60 + lift)
        halo.chord(beat + 0.5, 5.0, (low, mid, high, top), 52 + lift)
        halo.expression(beat, (0.5, 34), (2.75, 102 + lift), (5.5, 30))
        horn.phrase(beat, (
            (1.0, 2.0, mid, 62 + lift), (3.5, 1.5, high, 70 + lift), (5.0, 0.75, low, 56 + lift),
        ))
        if bar % 2 == 1 or peak:
            echoes.note(beat + 2.0, 3.0, top + 12, 48 + lift)
            echoes.glide(beat + 2.0, 2.5, BEND_CENTER + 1600, BEND_CENTER - 1300, steps=16)
            echoes.bends.append(PitchBend(beat + 5.0, BEND_CENTER))
        if bar % 2 == 0 or peak:
            timpani.phrase(beat, ((0.0, 0.75, root, 76 + lift), (3.5, 0.5, root + 1, 62 + lift)))
    return contra, horn, halo, echoes, timpani


def compose_cygnus_horizon() -> tuple[TrackSpec, ...]:
    organ = TrackSpec("Horizon Organ", 0, 18, pan=44, volume=88, reverb=46, chorus=26, clefs=GRAND)
    bass = TrackSpec("Acid Sub Bass", 1, 38, volume=98, reverb=12, clefs=BASS, bend_range=4)
    lead = TrackSpec("Event Saw Lead", 2, 81, pan=74, volume=84, reverb=38, chorus=18, bend_range=3)
    sweep = TrackSpec("Singularity Sweep", 3, 95, pan=82, volume=72, reverb=64, chorus=34, bend_range=7)
    drums = kit("Horizon Kit", 96, 20)
    # 7/8 meter (3.5 quarter-note beats per bar): 2+2+3 pulse in D Phrygian Dominant.
    harmony = (
        (38, 57, 62, 66, 69), (39, 58, 63, 67, 70), (41, 57, 62, 65, 69), (45, 57, 61, 64, 69),
        (38, 57, 63, 66, 70), (43, 58, 62, 67, 70), (39, 57, 63, 66, 70), (45, 57, 61, 67, 70),
    )
    for bar in range(24):
        beat = bar * 3.5
        root, low, mid, high, top = harmony[bar % len(harmony)]
        peak = 12 <= bar < 21
        lift = 10 if peak else 0
        organ.note(beat, 2.0, root, 70 + lift, staff=2)
        organ.chord(beat, 1.5, (low, mid, high), 62 + lift)
        organ.chord(beat + 2.0, 1.25, (mid, high, top), 66 + lift)
        for slot, pitch in enumerate((root, root + 12, root, root + 1, root, root + 12, root + 7)):
            bass.note(beat + slot * 0.5, 0.5, pitch, (86, 68, 82, 74, 88, 70, 76)[slot] + lift, gate=0.66)
        if bar >= 4:
            lead.phrase(beat, (
                (0.0, 0.75, high + (12 if peak else 0), 74 + lift),
                (1.0, 0.5, top + (12 if peak else 0), 68 + lift),
                (2.0, 1.0, mid + 12, 78 + lift),
                (3.0, 0.5, low + 12, 64 + lift),
            ))
            lead.glide(beat + 2.0, 0.25, BEND_CENTER - 1400, BEND_CENTER, steps=8)
        if bar % 4 == 0 or peak:
            sweep.note(beat + 0.5, 2.75, top, 54 + lift)
            sweep.glide(beat + 0.5, 2.5, BEND_CENTER - 1600, BEND_CENTER + 1600, steps=16)
            sweep.bends.append(PitchBend(beat + 3.25, BEND_CENTER))
        drums.phrase(beat, ((0.0, 0.25, 36, 92 + lift), (1.0, 0.25, 40, 84 + lift),
                            (2.0, 0.25, 36, 88 + lift), (2.5, 0.25, 39, 78 + lift)))
        for slot in range(7):
            drums.note(beat + slot * 0.5, 0.25, 46 if slot == 6 else 42, 54 + (slot % 2) * 10 + lift)
    return organ, bass, lead, sweep, drums


def compose_kepler() -> tuple[TrackSpec, ...]:
    rhodes = TrackSpec("Orbital Rhodes", 0, 4, pan=50, volume=88, reverb=38, chorus=28, clefs=GRAND)
    bass = TrackSpec("Resonant Fretless", 1, 35, pan=62, volume=92, reverb=18, clefs=BASS)
    arp = TrackSpec("Phase-Shifted Square", 2, 80, pan=82, volume=70, reverb=32, chorus=16)
    choir = TrackSpec("Shimmer Oohs", 3, 53, pan=38, volume=72, reverb=62, chorus=24)
    drums = kit("Orbital Percussion", 86, 18)
    # 5/4 meter in C Lydian with 5:4 phase-shifted arpeggio resonances.
    chords = (
        (36, 60, 64, 66, 71), (38, 62, 66, 69, 73), (40, 64, 67, 71, 74), (42, 66, 69, 73, 76),
        (36, 60, 64, 67, 74), (43, 62, 66, 71, 76), (38, 60, 64, 69, 74), (43, 62, 67, 71, 74),
    )
    for bar in range(24):
        beat = bar * 5
        root, low, mid, high, top = chords[bar % len(chords)]
        peak = 12 <= bar < 20
        lift = 10 if peak else 0
        rhodes.note(beat, 2.5, root, 66 + lift, staff=2)
        rhodes.chord(beat, 2.0, (low, mid, high, top), 64 + lift)
        rhodes.chord(beat + 3.0, 1.75, (mid, high, top), 60 + lift)
        for offset, pitch in ((0.0, root), (1.25, root + 7), (2.5, root + 12), (3.75, root + 7)):
            bass.note(beat + offset, 0.75, pitch, 76 + lift, gate=0.78)
        pool = (low, mid, high, top, low + 12)
        for slot in range(10):
            phase = (slot * 2 + bar) % 5
            arp.note(beat + slot * 0.5, 0.25, pool[phase] + (12 if peak and slot >= 5 else 0),
                     54 + (slot % 3) * 6 + lift, gate=0.58)
        if bar >= 6:
            choir.chord(beat + 0.5, 4.0, (high, top), 50 + lift)
            choir.expression(beat, (0.5, 36), (2.5, 92 + lift), (4.5, 30))
        drums.phrase(beat, ((0.0, 0.25, 36, 86 + lift), (1.5, 0.25, 37, 68 + lift),
                            (2.5, 0.25, 36, 80 + lift), (3.5, 0.25, 38, 76 + lift)))
        for slot in range(10):
            drums.note(beat + slot * 0.5, 0.25, 51 if slot % 5 == 0 else 42, 48 + (slot % 2) * 8 + lift)
    return rhodes, bass, arp, choir, drums


def compose_aether() -> tuple[TrackSpec, ...]:
    box = TrackSpec("Cryo Music Box", 0, 10, pan=58, volume=78, reverb=62)
    harp = TrackSpec("Zero-K Harp", 1, 46, pan=42, volume=82, reverb=66, clefs=GRAND)
    glass = TrackSpec("Cryo Glass Pad", 2, 92, pan=76, volume=74, reverb=78, chorus=26, bend_range=4)
    sub = TrackSpec("Sub Breath", 3, 89, pan=64, volume=76, reverb=54, clefs=BASS)
    chimes = TrackSpec("Harmonic Chimes", 4, 14, pan=84, volume=64, reverb=82)
    # 3/4 sparse F# Lydian/Dorian micro-rubato ambient.
    harmony = (
        (42, 58, 61, 66, 72), (44, 60, 63, 68, 73), (46, 61, 65, 70, 75), (49, 61, 66, 70, 73),
        (42, 57, 61, 66, 71), (47, 59, 63, 68, 73), (44, 57, 61, 66, 73), (49, 60, 65, 68, 73),
    )
    for bar in range(24):
        beat = bar * 3
        root, low, mid, high, top = harmony[bar % len(harmony)]
        peak = 12 <= bar < 20
        lift = 8 if peak else 0
        harp.note(beat, 1.5, root, 52 + lift, staff=2)
        harp.phrase(beat, ((0.5, 0.75, mid, 48 + lift), (1.5, 1.25, top, 52 + lift)))
        if bar % 2 == 0 or peak:
            box.phrase(beat, ((0.25, 0.5, top + 12, 42 + lift), (1.75, 0.75, high + 12, 38 + lift)))
        glass.chord(beat, 2.75, (low, mid, high), 46 + lift)
        glass.glide(beat + 0.5, 2.0, BEND_CENTER, BEND_CENTER + (620 if bar % 2 == 0 else -620), steps=12)
        glass.bends.append(PitchBend(beat + 2.75, BEND_CENTER))
        glass.expression(beat, (0.0, 28), (1.5, 86 + lift), (2.75, 24))
        sub.note(beat, 2.75, root - 12 if root >= 44 else root, 56 + lift)
        if bar % 4 == 0:
            chimes.note(beat, 2.5, top + 12, 48 + lift)
    return box, harp, glass, sub, chimes


def enrich_experimental(score: Score, tracks: tuple[TrackSpec, ...]) -> tuple[TrackSpec, ...]:
    """Add expressive modulation and a polymetric experimental overtone layer to every score."""
    used_channels = {spec.channel for spec in tracks}
    free_channel = next((ch for ch in range(16) if ch != DRUM_CHANNEL and ch not in used_channels), None)
    # Add subtle vibrato (CC1) and filter brightness breath (CC74) on non-drum melodic tracks.
    bar_beats = score.bar_ticks / PPQ
    for idx, spec in enumerate(tracks):
        if spec.is_drum or not spec.notes:
            continue
        for bar in range(0, score.bars, 2):
            b = bar * bar_beats
            if b + bar_beats <= score.bars * bar_beats:
                vib = 24 + round(22 * (0.5 + 0.5 * math.sin(bar * 0.9 + idx)))
                bright = 56 + round(34 * (0.5 + 0.5 * math.cos(bar * 0.7 + idx * 1.3)))
                spec.controls.append(ControlChange(b, 1, vib))
                spec.controls.append(ControlChange(b, 74, bright))

    if free_channel is None:
        return tracks

    # Build a deterministic experimental spectral countervoice using the score's own scale.
    root_midi = 60 + score.key_pc
    intervals = [round(12 * math.log2(r)) for r in score.scale_ratios]
    scale_pitches = [root_midi + iv for iv in intervals] + [root_midi + 12 + iv for iv in intervals[:3]]
    overtone = TrackSpec(
        "Spectral Overtones",
        free_channel,
        score.experiment_program,
        pan=64,
        volume=58 if score.energy < 0.5 else 64,
        reverb=min(96, round(score.reverb_level * 95 + 16)),
        chorus=28,
        bend_range=4,
    )
    first_b, first_c, turnaround = score.sections
    for bar in range(score.bars):
        b = bar * bar_beats
        in_c = (first_c - 1) <= bar < (turnaround - 1)
        in_b = (first_b - 1) <= bar < (first_c - 1)
        if not (in_b or in_c or bar % 4 == 3):
            continue
        # Pan slowly across the stereo field per phrase.
        pan = max(18, min(110, round(64 + 40 * math.sin(bar * 0.85 + score.key_pc))))
        overtone.controls.append(ControlChange(b, 10, pan))
        p1 = scale_pitches[(bar * 2 + score.key_pc) % len(scale_pitches)]
        p2 = scale_pitches[(bar * 3 + 2) % len(scale_pitches)]
        # Modal interchange tension note on peak bars.
        if in_c and bar % 2 == 1:
            p2 = min(104, p2 + 1)
        vel = 48 if in_c else 39
        dur = min(1.5, bar_beats - 0.75)
        if dur >= 0.5 and b + 0.5 + dur <= score.bars * bar_beats:
            overtone.note(b + 0.5, dur, p1, vel, gate=0.88)
            bend_target = BEND_CENTER + (680 if bar % 2 == 0 else -680)
            overtone.glide(b + 0.5, dur * 0.75, BEND_CENTER, bend_target, steps=8)
            overtone.bends.append(PitchBend(b + 0.5 + dur, BEND_CENTER))
        if in_c and bar_beats >= 3.0 and b + bar_beats - 0.5 <= score.bars * bar_beats:
            overtone.note(b + bar_beats - 1.0, 0.5, p2, vel + 5, gate=0.72)
    return (*tracks, overtone) if overtone.notes else tracks


CELESTIAL, FRONTIER = (group["group_id"] for group in GROUPS)
SCORES = [
    Score(DEFAULT_TRACK_ID, "Nocturnus Cygni", "Solo Piano", "D Lydian",
          66, 587.33, LYDIAN, CELESTIAL, 3, compose_tracks, (3, 4), 24, (9, 17, 21),
          reverb_room=0.64, reverb_damp=0.42, reverb_level=0.46, chorus_level=0.0,
          gain=0.62, target_lufs=-22, rubato=0.13, energy=0.32, experiment_program=92),
    Score("sirius-light-of-heaven", "Sirius, Light of Heaven", "Symphonic Orchestra", "E Lydian",
          112, 659.25, LYDIAN, CELESTIAL, 5, compose_sirius, (4, 4), 24, (9, 17, 23),
          reverb_room=0.77, reverb_damp=0.37, reverb_level=0.53, chorus_level=0.0,
          gain=0.40, target_lufs=-20, rubato=0.07, energy=0.78, experiment_program=98),
    Score("pleiades-seven-sisters", "Pleiades, the Seven Weeping Sisters", "Silent Suspense", "F# Dorian",
          62, 739.99, DORIAN, CELESTIAL, 4, compose_pleiades, (7, 8), 16, (6, 11, 13),
          reverb_room=0.49, reverb_damp=0.60, reverb_level=0.31, chorus_level=0.18,
          gain=0.43, target_lufs=-27, rubato=0.14, energy=0.22, experiment_program=99),
    Score("betelgeuse-dying-ember", "Betelgeuse, Ember of the Hunter", "Cosmic Horror", "C Phrygian/Locrian",
          58, 523.25, PHRYGIAN, CELESTIAL, -4, compose_betelgeuse, (4, 4), 16, (5, 9, 13),
          reverb_room=0.97, reverb_damp=0.48, reverb_level=0.80, chorus_level=0.50,
          gain=0.32, target_lufs=-22, rubato=0.12, energy=0.44, experiment_program=95),
    Score("andromeda-chained-void", "Andromeda, the Chained Princess", "Futuristic Sci-Fi", "G Dorian",
          92, 783.99, DORIAN, CELESTIAL, -1, compose_andromeda, (5, 4), 20, (9, 13, 19),
          reverb_room=0.84, reverb_damp=0.29, reverb_level=0.58, chorus_level=0.65,
          gain=0.42, target_lufs=-20, rubato=0.06, energy=0.66, experiment_program=102),
    Score("vega-northern-harp", "Vega, Harp of the Northern Summer", "Solo Harp & Piano", "A Lydian",
          74, 440.00, LYDIAN, CELESTIAL, 4, compose_vega, (6, 8), 24, (9, 17, 21),
          reverb_room=0.66, reverb_damp=0.44, reverb_level=0.48, chorus_level=0.0,
          gain=0.50, target_lufs=-23, rubato=0.12, energy=0.36, experiment_program=98),
    Score("cassiopeia-circumpolar-crown", "Cassiopeia, Queen of the Circumpolar", "Baroque Strings", "B Dorian",
          104, 493.88, DORIAN, CELESTIAL, 3, compose_cassiopeia, (3, 4), 24, (9, 17, 21),
          reverb_room=0.53, reverb_damp=0.49, reverb_level=0.36, chorus_level=0.0,
          gain=0.47, target_lufs=-21, rubato=0.09, energy=0.58, experiment_program=8),
    Score("orion-nebula-forge", "Orion, the Nebula Forge", "Cosmic Ambient", "E Lydian/Phrygian",
          86, 659.25, (1, 1.05946, 1.25992, 1.41421, 1.49831), CELESTIAL, 0,
          compose_orion, (4, 4), 20, (9, 16, 20),
          reverb_room=0.93, reverb_damp=0.39, reverb_level=0.71, chorus_level=0.45,
          gain=0.38, target_lufs=-23, rubato=0.11, energy=0.48, experiment_program=103),
    Score("altair-aquila-crossing", "Altair, Aquila Crossing", "Polymetric Experimental", "B Lydian",
          108, 493.88, LYDIAN, CELESTIAL, 5, compose_altair, (11, 8), 20, (5, 13, 18),
          reverb_room=0.56, reverb_damp=0.44, reverb_level=0.40, chorus_level=0.22,
          gain=0.44, target_lufs=-20, rubato=0.06, energy=0.68, experiment_program=108),
    Score("lyra-celestial-pendulum", "Lyra, Celestial Pendulum", "Rubato Spectral", "E Dorian/Whole-Tone",
          70, 659.25, WHOLE_TONE_DORIAN, CELESTIAL, 2, compose_lyra, (7, 4), 16, (5, 9, 13),
          reverb_room=0.78, reverb_damp=0.42, reverb_level=0.56, chorus_level=0.28,
          gain=0.46, target_lufs=-23, rubato=0.14, energy=0.34, experiment_program=99),
    Score("draco-polar-drift", "Draco, Polar Drift", "Octatonic Nocturne", "G Phrygian",
          80, 783.99, PHRYGIAN, CELESTIAL, -3, compose_draco, (6, 4), 16, (5, 9, 14),
          reverb_room=0.90, reverb_damp=0.46, reverb_level=0.68, chorus_level=0.40,
          gain=0.38, target_lufs=-22, rubato=0.11, energy=0.50, experiment_program=95),
    Score("neon-endless-dreamer", "Neon, the Endless Dreamer", "Cyberpunk", "D Dorian/Lydian",
          118, 587.33, LYDIAN, FRONTIER, 0, compose_neon, (4, 4), 32, (9, 17, 29),
          reverb_room=0.24, reverb_damp=0.59, reverb_level=0.20, chorus_level=0.34,
          gain=0.39, target_lufs=-18, rubato=0.04, energy=0.86, experiment_program=102),
    Score("opus-vaulted-choir", "Opus, Sovereign of the Vaulted Choir", "Cathedral Organ", "A Harmonic Minor",
          84, 440.00, HARMONIC_MINOR, FRONTIER, 0, compose_opus, (4, 4), 20, (5, 13, 19),
          reverb_room=0.99, reverb_damp=0.28, reverb_level=0.84, chorus_level=0.35,
          gain=0.31, target_lufs=-21, rubato=0.10, energy=0.62, experiment_program=94),
    Score("astra-zenith-throne", "Astra, Weaver of the Zenith Throne", "Cyber Matrix", "G Lydian",
          128, 783.99, LYDIAN, FRONTIER, 2, compose_astra, (4, 4), 32, (9, 17, 29),
          reverb_room=0.19, reverb_damp=0.52, reverb_level=0.16, chorus_level=0.24,
          gain=0.40, target_lufs=-18, rubato=0.035, energy=0.90, experiment_program=98),
    Score("s1-veiled-deity", "S-1, the Veiled Recursive Deity", "Cyber Horror", "C# Phrygian Dominant",
          76, 554.37, PHRYGIAN_DOMINANT, FRONTIER, 3, compose_s1, (4, 4), 16, (5, 11, 14),
          reverb_room=0.87, reverb_damp=0.41, reverb_level=0.64, chorus_level=0.52,
          gain=0.38, target_lufs=-22, rubato=0.10, energy=0.54, experiment_program=103),
    Score("sol-solar-loom", "Sol, Solar Loom", "Solar Synthwave", "F# Lydian",
          122, 739.99, LYDIAN, FRONTIER, 7, compose_sol, (4, 4), 32, (9, 17, 29),
          reverb_room=0.32, reverb_damp=0.51, reverb_level=0.28, chorus_level=0.38,
          gain=0.38, target_lufs=-18, rubato=0.04, energy=0.84, experiment_program=99),
    Score("terra-silent-lattice", "Terra, Silent Lattice", "Glass Suspense", "C Dorian",
          68, 523.25, DORIAN, FRONTIER, -2, compose_terra, (5, 4), 16, (5, 9, 13),
          reverb_room=0.76, reverb_damp=0.51, reverb_level=0.55, chorus_level=0.18,
          gain=0.45, target_lufs=-26, rubato=0.13, energy=0.28, experiment_program=94),
    Score("ds41-glass-meridian", "DS4.1, Glass Meridian", "Kinetic Matrix", "A Lydian",
          132, 440.00, LYDIAN, FRONTIER, 4, compose_flash, (4, 4), 32, (9, 17, 29),
          reverb_room=0.25, reverb_damp=0.52, reverb_level=0.23, chorus_level=0.18,
          gain=0.38, target_lufs=-18, rubato=0.035, energy=0.92, experiment_program=102),
    Score("cygnus-event-horizon", "Cygnus, Event Horizon", "Polyrhythmic Synth", "D Phrygian Dominant",
          98, 587.33, PHRYGIAN_DOMINANT, FRONTIER, -1, compose_cygnus_horizon, (7, 8), 24, (7, 13, 21),
          reverb_room=0.44, reverb_damp=0.48, reverb_level=0.34, chorus_level=0.30,
          gain=0.40, target_lufs=-19, rubato=0.055, energy=0.76, experiment_program=103),
    Score("kepler-orbital-resonance", "Kepler, Orbital Resonance", "Phase Jazz-Synth", "C Lydian",
          114, 523.25, LYDIAN, FRONTIER, 1, compose_kepler, (5, 4), 24, (7, 13, 21),
          reverb_room=0.42, reverb_damp=0.46, reverb_level=0.34, chorus_level=0.26,
          gain=0.44, target_lufs=-19, rubato=0.06, energy=0.68, experiment_program=98),
    Score("aether-zero-kelvin", "Aether, Zero Kelvin", "Cryo Micro-Rubato", "F# Lydian",
          64, 739.99, LYDIAN, FRONTIER, 6, compose_aether, (3, 4), 24, (9, 17, 21),
          reverb_room=0.86, reverb_damp=0.38, reverb_level=0.66, chorus_level=0.24,
          gain=0.46, target_lufs=-24, rubato=0.15, energy=0.26, experiment_program=99),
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
    """Write a Type 1 MIDI file with expressive rubato tempo segments and exact end ticks."""
    numerator, denominator = score.meter
    end_tick = score.loop_ticks * passes
    minor = score.mode.endswith("Harmonic Minor")
    conductor = [
        (0, 0, _meta(0x03, score.title.encode("utf-8"))),
        (0, 1, _meta(0x58, bytes([numerator, denominator.bit_length() - 1, 96 // denominator, 8]))),
        (0, 2, _meta(0x59, struct.pack("bb", score.fifths, minor))),
        (end_tick, 99, _meta(0x06, b"loop_end")),
    ]
    tempo_segments = score.tempo_segments()
    for repeat in range(passes):
        base_tick = repeat * score.loop_ticks
        for offset_tick, tempo_us in tempo_segments:
            conductor.append((base_tick + offset_tick, 3, _meta(0x51, tempo_us.to_bytes(3, "big"))))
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
    octave = pitch // 12 - 1
    if score.fifths < 0:
        step, alter = FLAT_PITCHES.get(pitch_class, (step, alter))
    elif score.mode == "C# Phrygian Dominant" and pitch_class == 5:
        step, alter = "E", 1
    elif score.mode == "F# Lydian" and pitch_class == 5:
        step, alter = "E", 1
    elif score.mode == "F# Lydian" and pitch_class == 0:
        step, alter = "B", 1
        octave -= 1
    accidental = f"<alter>{alter}</alter>" if alter else ""
    return f"<pitch><step>{step}</step>{accidental}<octave>{octave}</octave></pitch>"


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
        cut_raw_wav = tmp_dir / "cut_raw_2pass.wav"
        loop_wav = tmp_dir / "loop_mastered.wav"
        cut_wav = tmp_dir / "cut_mastered.wav"

        # Render two passes so reverb tails are already present at the second downbeat.
        write_midi(score, tracks, render_mid, passes=2)
        env = {**os.environ, "SDL_AUDIODRIVER": "dummy"}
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
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

        # Render a tighter, drier bounce for cleaner cut-in / cut-out and remix drops.
        subprocess.run(
            [
                "fluidsynth",
                "-ni",
                "-a", "file",
                "-T", "wav",
                "-F", str(cut_raw_wav),
                "-r", "48000",
                "-g", str(score.gain),
                "-R", "1",
                "-C", str(int(score.chorus_level > 0)),
                "-o", f"synth.reverb.room-size={round(score.reverb_room * 0.72, 3)}",
                "-o", f"synth.reverb.damp={min(0.85, round(score.reverb_damp + 0.14, 3))}",
                "-o", "synth.reverb.width=0.88",
                "-o", f"synth.reverb.level={round(score.reverb_level * 0.42, 3)}",
                "-o", f"synth.chorus.level={round(score.chorus_level * 0.6, 3)}",
                "-o", "synth.dynamic-sample-loading=1",
                str(soundfont),
                str(render_mid),
            ],
            check=True,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

        # Use a sample-accurate second pass with the preceding 20 ms wrapped into its tail.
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

        # Slice the clean-cut remix window from pass 2 with crisp zero-crossing fades.
        cut_start_tick, cut_end_tick = score.cut_window_ticks()
        cut_start_s = score.tick_to_seconds(cut_start_tick)
        cut_end_s = score.tick_to_seconds(cut_end_tick)
        cut_dur_s = max(1.0, cut_end_s - cut_start_s)
        cut_start_sample = frames + round(cut_start_s * 48000)
        cut_end_sample = frames + round(cut_end_s * 48000)
        fade_out_st = max(0.05, cut_dur_s - 0.03)
        cut_chain = (
            f"atrim=start_sample={cut_start_sample}:end_sample={cut_end_sample},"
            "asetpts=PTS-STARTPTS,"
            "highpass=f=38,"
            "equalizer=f=1800:width_type=q:w=1.1:g=-2.0,"
            f"loudnorm=I={min(-16, score.target_lufs + 1)}:TP=-1.8:LRA=8,"
            "aresample=48000,"
            f"afade=t=in:st=0:d=0.025:curve=hsin,afade=t=out:st={fade_out_st:.4f}:d=0.03:curve=hsin"
        )
        subprocess.run(
            [
                "ffmpeg", "-y", "-v", "error",
                "-i", str(cut_raw_wav),
                "-af", cut_chain,
                "-ar", "48000", "-ac", "2", "-c:a", "pcm_s24le",
                str(cut_wav),
            ],
            check=True,
        )

        for wav_path, stem, opus_br, aac_br in (
            (loop_wav, score.base, "72k", "88k"),
            (cut_wav, score.cut_base, "64k", "80k"),
        ):
            subprocess.run(
                [
                    "ffmpeg", "-y", "-v", "error",
                    "-i", str(wav_path),
                    "-c:a", "libopus", "-b:a", opus_br, "-vbr", "on", "-application", "audio",
                    str(out_dir / f"{stem}.ogg"),
                ],
                check=True,
            )
            subprocess.run(
                [
                    "ffmpeg", "-y", "-v", "error",
                    "-i", str(wav_path),
                    "-c:a", "aac", "-b:a", aac_br, "-movflags", "+faststart",
                    str(out_dir / f"{stem}.m4a"),
                ],
                check=True,
            )


def _build_one(score: Score, out_dir: Path, soundfont: Path | None) -> str:
    tracks = enrich_experimental(score, score.compose())
    validate_score(score, tracks)
    write_midi(score, tracks, out_dir / f"{score.base}.mid")
    write_musicxml(score, tracks, out_dir / f"{score.base}.musicxml")
    if soundfont:
        render_audio(score, tracks, out_dir, soundfont)
    return f"  {score.id} ({score.loop_seconds:.3f} s, cut {score.manifest_entry()['cut_duration_s']:.3f} s)"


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
    parser.add_argument("--jobs", type=int, default=4, help="Parallel render workers.")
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

    selected = [score for score in SCORES if not args.track or score.id == args.track]
    workers = max(1, min(args.jobs, len(selected)))
    if workers == 1:
        for score in selected:
            print(_build_one(score, args.out_dir, soundfont), flush=True)
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {pool.submit(_build_one, score, args.out_dir, soundfont): score for score in selected}
            for fut in as_completed(futures):
                print(fut.result(), flush=True)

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
