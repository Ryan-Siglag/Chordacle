"""Identify a song from an audio file or microphone using Shazam (via shazamio).

Install: pip install -r requirements.txt
Usage:
  python concept/concept.py path/to/song.mp3
  python concept/concept.py --mic
"""

from __future__ import annotations

import argparse
import asyncio
import io
import sys
from pathlib import Path
from typing import Any

import aiohttp
from pydub import AudioSegment
from shazamio import SearchParams, Shazam

from chords import find_chord_link


class SongNotIdentifiedError(Exception):
    """Raised when Shazam returns no match for the audio sample."""


MAX_RETRIES = 3
DEFAULT_SEGMENT_SECONDS = 7


def _parse_recognition(raw: dict[str, Any]) -> dict[str, Any]:
    track = raw.get("track")
    if not track:
        raise SongNotIdentifiedError("No match found for this audio clip.")

    sections = track.get("sections") or []
    metadata = {}
    for section in sections:
        if section.get("type") == "SONG":
            for item in section.get("metadata") or []:
                metadata[item.get("title", "").lower()] = item.get("text")

    return {
        "title": track.get("title"),
        "artist": track.get("subtitle"),
        "album": metadata.get("album"),
        "release_date": metadata.get("released"),
        "genre": metadata.get("genre"),
        "label": metadata.get("label"),
        "isrc": track.get("isrc"),
        "shazam_url": track.get("url"),
        "apple_music_url": track.get("hub", {}).get("actions", [{}])[0].get("uri")
        if track.get("hub", {}).get("actions")
        else None,
        "raw": raw,
    }


async def _recognize(
    data: str | bytes,
    *,
    segment_seconds: int = DEFAULT_SEGMENT_SECONDS,
) -> dict[str, Any]:
    shazam = Shazam()
    options = SearchParams(segment_duration_seconds=segment_seconds)
    raw = await shazam.recognize(data, options=options)
    return _parse_recognition(raw)


async def identify_song(
    mp3_path: str | Path,
    *,
    segment_seconds: int = DEFAULT_SEGMENT_SECONDS,
) -> dict[str, Any]:
    """Identify a song from a local audio file."""
    path = Path(mp3_path)
    if not path.is_file():
        raise FileNotFoundError(f"Audio file not found: {path}")

    return await _recognize(str(path), segment_seconds=segment_seconds)


def record_microphone(
    seconds: int,
    *,
    sample_rate: int = 44100,
) -> bytes:
    """Record mono audio from the default microphone and return WAV bytes."""
    try:
        import sounddevice as sd
    except ImportError as exc:
        raise RuntimeError(
            "Microphone mode requires sounddevice. Install with: pip install sounddevice"
        ) from exc

    print(f"Recording {seconds}s from microphone...", flush=True)
    recording = sd.rec(
        int(seconds * sample_rate),
        samplerate=sample_rate,
        channels=1,
        dtype="int16",
    )
    sd.wait()

    audio = AudioSegment(
        recording.tobytes(),
        frame_rate=sample_rate,
        channels=1,
        sample_width=2,
    )
    buffer = io.BytesIO()
    audio.export(buffer, format="wav")
    return buffer.getvalue()


async def identify_from_microphone(
    *,
    segment_seconds: int = DEFAULT_SEGMENT_SECONDS,
    sample_rate: int = 44100,
) -> dict[str, Any]:
    """Record from the microphone and identify the captured audio."""
    audio_bytes = record_microphone(seconds=segment_seconds, sample_rate=sample_rate)
    print("Identifying...", flush=True)
    return await _recognize(audio_bytes, segment_seconds=segment_seconds)


async def identify_with_retries(
    *,
    mic: bool,
    source: Path | None,
    segment_seconds: int,
) -> dict[str, Any]:
    """Identify a song, retrying up to MAX_RETRIES times on no match."""
    last_error: SongNotIdentifiedError | None = None

    for attempt in range(MAX_RETRIES + 1):
        if attempt > 0:
            print(f"No match — retry {attempt}/{MAX_RETRIES}...", flush=True)
        try:
            if mic:
                return await identify_from_microphone(segment_seconds=segment_seconds)
            assert source is not None
            return await identify_song(source, segment_seconds=segment_seconds)
        except SongNotIdentifiedError as exc:
            last_error = exc

    raise last_error or SongNotIdentifiedError("No match found for this audio clip.")


async def enrich_with_chords(result: dict[str, Any]) -> dict[str, Any]:
    title = result.get("title")
    if not title:
        return result

    try:
        chords = await find_chord_link(title, result.get("artist"))
    except aiohttp.ClientError as exc:
        print(f"Warning: chord lookup failed ({exc})", file=sys.stderr)
        return result

    if chords:
        result.update(chords)
    return result


def format_result(result: dict[str, Any]) -> str:
    lines = [
        f"Title:  {result.get('title') or 'Unknown'}",
        f"Artist: {result.get('artist') or 'Unknown'}",
    ]
    if result.get("album"):
        lines.append(f"Album:  {result['album']}")
    if result.get("release_date"):
        lines.append(f"Released: {result['release_date']}")
    if result.get("genre"):
        lines.append(f"Genre:  {result['genre']}")
    if result.get("shazam_url"):
        lines.append(f"Shazam: {result['shazam_url']}")
    if result.get("chord_url"):
        lines.append(f"Chords: {result['chord_url']}")
        if result.get("chord_key"):
            lines.append(f"Key:    {result['chord_key']}")
    return "\n".join(lines)


async def _main_async(args: argparse.Namespace) -> int:
    try:
        result = await identify_with_retries(
            mic=args.mic,
            source=args.source,
            segment_seconds=args.seconds,
        )
    except FileNotFoundError as exc:
        print(exc, file=sys.stderr)
        return 1
    except RuntimeError as exc:
        print(exc, file=sys.stderr)
        return 1
    except SongNotIdentifiedError as exc:
        print(exc, file=sys.stderr)
        return 2

    print("Looking up guitar chords...", flush=True)
    result = await enrich_with_chords(result)

    if args.json:
        import json

        payload = {k: v for k, v in result.items() if k != "raw"}
        print(json.dumps(payload, indent=2))
    else:
        print(format_result(result))
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Identify a song from an audio file or microphone (Shazam-style)."
    )
    parser.add_argument(
        "source",
        nargs="?",
        type=Path,
        help="Path to an audio file (not used with --mic)",
    )
    parser.add_argument(
        "--mic",
        action="store_true",
        help="Record from the default microphone instead of using a file",
    )
    parser.add_argument(
        "--seconds",
        type=int,
        default=DEFAULT_SEGMENT_SECONDS,
        help=f"Seconds to record or analyze (default: {DEFAULT_SEGMENT_SECONDS})",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print result as JSON instead of plain text",
    )
    args = parser.parse_args()

    if args.mic and args.source:
        parser.error("Provide either a file path or --mic, not both.")
    if not args.mic and not args.source:
        parser.error("Provide an audio file path or --mic.")

    raise SystemExit(asyncio.run(_main_async(args)))


if __name__ == "__main__":
    main()
