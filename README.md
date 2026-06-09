# Chordacle

Shazam for guitar chords

## Running the concept

The prototype lives in the `concept/` folder, where the Python dependencies are defined.

```bash
cd concept
python -m venv .venv

# Windows
.venv\Scripts\activate

# macOS / Linux
source .venv/bin/activate

pip install -r requirements.txt
```

Identify a song from an audio file:

```bash
python concept.py path/to/song.mp3
```

Or record from your microphone:

```bash
python concept.py --mic
```

Optional flags:

- `--seconds N` — length of audio to analyze (default: 7)
- `--json` — print the result as JSON
