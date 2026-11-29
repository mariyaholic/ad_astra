"""Build Ava Crescentia (XO) voice briefings for Cygnus Live Observatory.

Uses Kokoro-82M neural TTS (Apache-2.0, local CPU via kokoro-onnx), matching
Uika's skills/pc98-retro/kit/vo.py pronunciation and FFmpeg -14 LUFS mastering
rules. Generates lightweight .ogg and .m4a clips plus a 10 fps lip-sync
envelope manifest under src/cygnus/publish/static/audio/xo/.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import tempfile
import wave
from pathlib import Path

import numpy as np
import soundfile as sf

REPO_ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = REPO_ROOT / "src" / "cygnus" / "publish" / "static" / "audio" / "xo"
DEFAULT_VOICE = "bf_emma:0.65+af_heart:0.35"
DEFAULT_SPEED = 1.02

SAY_RULES: list[tuple[str, str]] = [
    (r"\bICRS\b", "I C R S"),
    (r"\bUTC\b", "U T C"),
    (r"\bBJD\b", "B J D"),
    (r"\bTESS\b", "Tess"),
    (r"\bXO\b", "X O"),
    (r"\bSHA-256\b", "S H A 256"),
    (r"\b3D\b", "three D"),
    (r"\b2D\b", "two D"),
    (r"\bT0\b", "T zero"),
    (r"\bT1\b", "T one"),
    (r"\bT2\b", "T two"),
    (r"\bT3\b", "T three"),
    (r"\bT4\b", "T four"),
    (r"\bppm\b", "parts per million"),
    (r"\bTmag\b", "T magnitude"),
    (r"\bEQ\b", "E Q"),
    (r"\bKo-fi\b", "Ko-fee"),
]

XO_SCRIPTS: list[dict[str, str]] = [
    {
        "id": "welcome",
        "title": "Welcome to Cygnus Observatory",
        "text": (
            "Welcome to Cygnus Observatory, Captain. Ava Crescentia reporting as Executive Officer. "
            "Track active workers on the bus, inspect transit photometry in Transitus Lucis, "
            "tune the soundtrack in Organon Sonorum, or enter the 3D Cupola to survey the sky. "
            "Select any question mark for panel controls, and if you wish to support the live sweep, "
            "you can back the observatory on Ko-fi. Your orders, captain?"
        ),
    },
    {
        "id": "astrolabe",
        "title": "Astrolabe",
        "text": (
            "The Astrolabe plots recorded targets and active workers with verified sky coordinates. "
            "Switch between 2D radar and 3D globe views, scroll to zoom, filter by tier, or select any target to inspect its record."
        ),
    },
    {
        "id": "audio",
        "title": "Organon Sonorum",
        "text": (
            "Organon Sonorum runs the observatory soundtrack and equalizer presets. "
            "Pick any theme from the menu, keep Radio active to chain cohesive themes without repeating paths until exhausted, "
            "choose an EQ preset from the dropdown, or press M to mute."
        ),
    },
    {
        "id": "inspector",
        "title": "Target inspector",
        "text": (
            "Transitus Lucis displays the selected target's transit depth, event time, coordinates, and disposition. "
            "Use the arrows to step through targets, or select Unpin to follow the latest incoming frames."
        ),
    },
    {
        "id": "punchcard",
        "title": "Batch punch card",
        "text": (
            "Tabula Stellarum records every completed batch as a column of screening outcomes. "
            "Select a column heading to hold that batch, or select any cell to inspect its target."
        ),
    },
    {
        "id": "bus",
        "title": "Worker bus",
        "text": (
            "Ductus Sidereus shows each active worker lane, its current target, and its pipeline stage. "
            "Select a lane to filter the sky map, or clear the lane filter to restore all targets."
        ),
    },
    {
        "id": "counters",
        "title": "Processed statistics",
        "text": (
            "Sweep telemetry tracks screening totals, findings per hour, and twenty-four-hour, seven-day, and project rollups. "
            "Select any cadence readout or the trend strip to open the zoomable linear history chart."
        ),
    },
    {
        "id": "cupola",
        "title": "3D Cupola",
        "text": (
            "You are on the 3D Cupola observation deck. Drag the sky or use arrow keys to slew, scroll to zoom, "
            "filter recorded markers by tier, and select any target to zoom in and open its briefer."
        ),
    },
]


def spoken_text(text: str) -> str:
    out = text
    for pattern, replacement in SAY_RULES:
        out = re.sub(pattern, replacement, out)
    return out


def blend_voice(kokoro, voice_spec: str) -> np.ndarray:
    parts = []
    for chunk in voice_spec.split("+"):
        name, _, weight = chunk.partition(":")
        parts.append((name.strip(), float(weight or 1.0)))
    total = sum(w for _, w in parts)
    return sum(kokoro.get_voice_style(name) * (w / total) for name, w in parts)


def extract_envelope(wav_path: Path, fps: int = 10) -> tuple[float, list[float]]:
    with wave.open(str(wav_path), "rb") as wf:
        sr = wf.getframerate()
        n_frames = wf.getnframes()
        raw = wf.readframes(n_frames)
    samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    duration_s = round(n_frames / float(sr), 2)
    step = max(1, int(sr / fps))
    peaks = []
    for i in range(0, len(samples), step):
        chunk = samples[i : i + step]
        rms = float(np.sqrt(np.mean(chunk * chunk))) if len(chunk) else 0.0
        peaks.append(rms)
    hi = max(peaks) if peaks else 1.0
    scale = hi if hi > 1e-4 else 1.0
    envelope = [round(min(1.0, p / scale), 2) for p in peaks]
    return duration_s, envelope


def render_clip(kokoro, voice_vec: np.ndarray, entry: dict[str, str], out_dir: Path, speed: float) -> dict:
    clip_id = entry["id"]
    text = spoken_text(entry["text"])
    samples, sr = kokoro.create(text, voice=voice_vec, speed=speed, lang="en-us")
    with tempfile.TemporaryDirectory() as tmp:
        raw_wav = Path(tmp) / f"{clip_id}_raw.wav"
        norm_wav = Path(tmp) / f"{clip_id}_norm.wav"
        sf.write(raw_wav, samples, sr)
        af = (
            "silenceremove=start_periods=1:start_threshold=-48dB,"
            "areverse,silenceremove=start_periods=1:start_threshold=-48dB,areverse,"
            "loudnorm=I=-14:TP=-2:LRA=6"
        )
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", str(raw_wav), "-af", af, "-ac", "1", "-ar", "44100", str(norm_wav)],
            check=True,
        )
        duration_s, envelope = extract_envelope(norm_wav, fps=10)
        ogg_path = out_dir / f"ava-{clip_id}.ogg"
        m4a_path = out_dir / f"ava-{clip_id}.m4a"
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", str(norm_wav), "-c:a", "libvorbis", "-q:a", "3", str(ogg_path)],
            check=True,
        )
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", str(norm_wav), "-c:a", "aac", "-b:a", "64k", "-movflags", "+faststart", str(m4a_path)],
            check=True,
        )
    return {
        "id": clip_id,
        "title": entry["title"],
        "base": f"ava-{clip_id}",
        "duration_s": duration_s,
        "envelope": envelope,
        "text": entry["text"],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Render Ava Crescentia XO voice clips with Kokoro-82M.")
    parser.add_argument("--kokoro-dir", default=os.environ.get("KOKORO_DIR", "/tmp/kokoro"))
    parser.add_argument("--out-dir", default=str(OUT_DIR))
    parser.add_argument("--voice", default=DEFAULT_VOICE)
    parser.add_argument("--speed", type=float, default=DEFAULT_SPEED)
    args = parser.parse_args()

    from kokoro_onnx import Kokoro

    kokoro_dir = Path(args.kokoro_dir)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    kokoro = Kokoro(str(kokoro_dir / "kokoro-v1.0.onnx"), str(kokoro_dir / "voices-v1.0.bin"))
    voice_vec = blend_voice(kokoro, args.voice)

    clips = []
    for entry in XO_SCRIPTS:
        meta = render_clip(kokoro, voice_vec, entry, out_dir, args.speed)
        clips.append(meta)
        print(f"Rendered ava-{meta['id']} ({meta['duration_s']}s, {len(meta['envelope'])} env frames)")

    manifest = {
        "schema": "cygnus.xo_voice/1",
        "officer": "Ava Crescentia",
        "engine": "kokoro-82m",
        "voice": args.voice,
        "fps": 10,
        "clips": clips,
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {out_dir / 'manifest.json'} ({len(clips)} clips)")


if __name__ == "__main__":
    main()
