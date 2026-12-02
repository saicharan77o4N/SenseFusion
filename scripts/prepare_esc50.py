"""Download a small, attributed subset of the official ESC-50 repository."""

import csv
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
from pathlib import Path
import re
import time
from urllib.request import Request, urlopen
import wave


CATEGORIES = ("crackling_fire", "siren", "helicopter", "engine", "coughing", "glass_breaking")
REPOSITORY = "https://github.com/karolpiczak/ESC-50"
REVISION = "33c8ce9eb2cf0b1c2f8bcf322eb349b6be34dbb6"
PROJECT_ROOT = Path(__file__).resolve().parent.parent
ROOT = PROJECT_ROOT / "data/audio/sources/esc50"


def fetch(url):
    """Read official GitHub content, retrying transient network failures."""
    for attempt in range(3):
        try:
            with urlopen(Request(url, headers={"User-Agent": "SenseFusion-ESC50-sample"}), timeout=45) as response:
                return response.read()
        except OSError:
            if attempt == 2:
                raise
            time.sleep(1 + attempt)


def main():
    revision = REVISION
    base = f"https://raw.githubusercontent.com/karolpiczak/ESC-50/{revision}"
    metadata = fetch(base + "/meta/esc50.csv").decode("utf-8-sig")
    license_text = fetch(base + "/LICENSE").decode("utf-8")
    attribution = {}
    for line in license_text.splitlines():
        match = re.match(r"- \[([^]]+)\.ogg\]:\s*(.*)", line)
        if match:
            attribution[match.group(1)] = match.group(2)
    selected = {category: [] for category in CATEGORIES}
    seen = {category: set() for category in CATEGORIES}
    for row in csv.DictReader(io.StringIO(metadata)):
        category = row["category"]
        if category not in selected or len(selected[category]) == 3 or row["src_file"] in seen[category]:
            continue
        key = row["filename"].rsplit("-", 1)[0]
        if key not in attribution:
            continue
        selected[category].append((row, attribution[key]))
        seen[category].add(row["src_file"])
    if any(len(rows) != 3 for rows in selected.values()):
        raise RuntimeError("Could not find three attributed, distinct source recordings per category")

    manifest = {"dataset": "ESC-50", "repository": REPOSITORY, "revision": revision,
                "metadata_url": base + "/meta/esc50.csv", "license_url": base + "/LICENSE",
                "dataset_license": "CC BY-NC 3.0; ESC-10 subset CC BY 3.0",
                "dataset_citation": "Karol J. Piczak, ESC: Dataset for Environmental Sound Classification, ACM Multimedia 2015, doi:10.1145/2733373.2806390",
                "selection": "First three metadata entries per category with distinct Freesound source IDs and listed attribution.",
                "samples": []}
    def download(item):
            category, row, credit = item
            filename = row["filename"]
            url = base + "/audio/" + filename
            data = fetch(url)
            # Decode every frame, not just the header, before saving the original bytes.
            with wave.open(io.BytesIO(data), "rb") as audio:
                rate, channels, count, width = audio.getframerate(), audio.getnchannels(), audio.getnframes(), audio.getsampwidth()
                if rate <= 0 or channels <= 0 or count <= 0 or len(audio.readframes(count)) != count * channels * width:
                    raise ValueError(f"Invalid or truncated WAV: {filename}")
            destination = ROOT / category / filename
            destination.parent.mkdir(parents=True, exist_ok=True)
            if destination.exists() and destination.read_bytes() != data:
                raise FileExistsError(f"Existing file differs from official source: {destination}")
            if not destination.exists():
                destination.write_bytes(data)
            source_match = re.search(r"\((https?://[^)]+)\) by (.+?) \[([^]]+)\]", credit)
            sample = {"path": destination.relative_to(PROJECT_ROOT).as_posix(), "filename": filename,
                "original_label": category, "target": int(row["target"]), "fold": int(row["fold"]),
                "esc10": row["esc10"] == "True", "source_id": row["src_file"], "take": row["take"],
                "source_url": url, "original_recording_url": source_match.group(1) if source_match else None,
                "creator": source_match.group(2) if source_match else None,
                "original_clip_license": source_match.group(3) if source_match else None,
                "original_attribution": credit, "duration_seconds": count / rate,
                "sample_rate_hz": rate, "channels": channels, "sha256": hashlib.sha256(data).hexdigest()}
            print(category, filename, count / rate, rate, channels, flush=True)
            return sample
    items = [(category, row, credit) for category, rows in selected.items() for row, credit in rows]
    with ThreadPoolExecutor(max_workers=6) as executor:
        manifest["samples"] = list(executor.map(download, items))
    ROOT.mkdir(parents=True, exist_ok=True)
    (ROOT / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Validated {len(manifest['samples'])} WAV files; revision {revision}")


if __name__ == "__main__":
    main()
