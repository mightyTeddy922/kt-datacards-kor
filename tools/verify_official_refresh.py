"""Verify deployed hashes, card coverage, and source stats embedded in TTS boxes."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path
from urllib.parse import unquote, urlsplit

from PIL import Image
from tools.render_korean_warcom_cards import _flatten_expected_cards

ROOT = Path(__file__).resolve().parents[1]


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def walk(value):
    yield value
    if isinstance(value, dict):
        for item in value.values():
            yield from walk(item)
    elif isinstance(value, list):
        for item in value:
            yield from walk(item)


def local_file(url):
    path = unquote(urlsplit(url).path)
    for directory in ("output", "config"):
        if f"/{directory}/" in path:
            return ROOT / directory / path.split(f"/{directory}/", 1)[1]
    raise ValueError(f"No local asset for {url}")


def normalize(text):
    replacements = {"’": "'", "‘": "'", "“": '"', "”": '"', "″": '"', "′": "'",
                    "‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-", "â": "a", "ô": "o"}
    text = str(text).translate(str.maketrans(replacements))
    text = re.sub(r"[\x07\x08]", "", text)
    text = re.sub(r"(?<!&)&(?!&)", "and", text)
    return " ".join(text.split())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--teams", required=True)
    parser.add_argument("--report")
    args = parser.parse_args()
    teams = [team.strip() for team in args.teams.split(",") if team.strip()]
    report = {"json_files": 0, "teams_hashed": 0, "asset_hashes": 0, "images": 0, "operatives": 0, "weapons": 0, "teams": {}}
    for path in (ROOT / "output").rglob("*.json"):
        read(path)
        report["json_files"] += 1
    summary = read(ROOT / "output/team-urls.json")
    for team, item in summary.items():
        metadata = read(ROOT / f"output/{team}/{team}-object-urls.json")
        assert item["box"] == metadata["box"], f"{team}: summary box mismatch"
        for obj in [metadata["box"]] + metadata["objects"]:
            if "url" in obj:
                keys = ["url"]
            elif "face_url" in obj:
                keys = ["face_url", "back_url"]
            else:
                keys = ["mesh_url", "icon_url" if "icon_url" in obj else "texture_url"]
            digest = hashlib.sha256()
            for key in keys:
                digest.update(local_file(obj[key]).read_bytes())
                digest.update(b"\0")
            assert digest.hexdigest() == obj["hash"], f"{team}: hash mismatch: {obj.get('name', 'box')}"
            report["asset_hashes"] += 1
        report["teams_hashed"] += 1

    manager = read(ROOT / "output/_generic-tts-objects/Kill Team Card Boxes.json")
    wrapped = read(ROOT / "output/_generic-tts-objects/Kill Team Card Boxes (saved object).json")
    assert wrapped["ObjectStates"][0] == manager, "Saved manager differs from bare manager"
    assert len(manager["ContainedObjects"]) == len(summary)

    for team in teams:
        base = ROOT / "output" / team
        manifest = read(ROOT / f"layers/integration/{team}/manifest.json")
        expected = {f"{entry['card_type']}/{entry['image_base']}-{side}.jpg"
                    for entry in _flatten_expected_cards(team, manifest) for side in ("front", "back")}
        actual = {path.relative_to(base / "cards").as_posix() for path in (base / "cards").rglob("*.jpg")}
        assert actual == expected, f"{team}: missing={sorted(expected-actual)}, obsolete={sorted(actual-expected)}"
        for path in (base / "cards").rglob("*.jpg"):
            with Image.open(path) as image:
                image.verify()
            report["images"] += 1

        data = read(base / "data" / f"{team}-team-data.json")
        box = read(base / "tts_objects" / f"{team.replace('-', ' ').title()}.json")
        assert box in manager["ContainedObjects"], f"{team}: stale manager box"
        metadata = read(base / f"{team}-object-urls.json")
        published = {url.split("?", 1)[0]: url for obj in metadata["objects"]
                     for key, url in obj.items() if key == "url" or key.endswith("_url")}
        notes = {}
        for value in walk(box):
            if isinstance(value, str) and value.startswith("https://") and "/output/" in value:
                assert local_file(value).exists(), f"{team}: missing embedded asset: {value}"
                if value.split("?", 1)[0] in published:
                    assert value == published[value.split("?", 1)[0]], f"{team}: embedded URL differs: {value}"
            if isinstance(value, dict) and str(value.get("GMNotes", "")).startswith("{"):
                note = json.loads(value["GMNotes"])
                if "stats" in note:
                    notes.setdefault(normalize(note["name"]), []).append(note)

        for operative in data["datacards"]:
            name = normalize(operative["name"])
            assert name in notes, f"{team}: no GMNotes for {name}"
            for note in notes[name]:
                expected_stats = {"APL": operative["apl"], "Wounds": operative["wounds"],
                                  "Move": int(re.search(r"\d+", str(operative["movement"]))[0]),
                                  "Save": int(re.search(r"\d+", str(operative["save"]))[0])}
                if operative.get("base_size") is not None:
                    expected_stats["Base"] = operative["base_size"]
                assert note["stats"] == expected_stats, f"{team}/{name}: stats mismatch"
                assert len(note["weapons"]) == len(operative.get("weapons", [])), f"{team}/{name}: weapon count mismatch"
                for source, embedded in zip(operative.get("weapons", []), note["weapons"]):
                    assert normalize(source["name"]) == normalize(embedded["plain_name"])
                    for source_key, target_key in (("attacks", "ATK"), ("hit", "HIT"), ("damage", "DMG"), ("special_rules", "WR")):
                        assert normalize(source.get(source_key, "")) == normalize(embedded["stats"][target_key]), f"{team}/{name}: weapon {target_key} mismatch"
                for source_key, target_key in (("passive_abilities", "abilities"), ("unique_actions", "actions")):
                    source = [(normalize(x["name"]), normalize(x["description"])) for x in operative.get(source_key, []) if x.get("name")]
                    embedded = [(normalize(x["name"]), normalize(x["text"])) for x in note.get(target_key, [])]
                    assert source == embedded, f"{team}/{name}: {target_key} mismatch"
            report["operatives"] += 1
            report["weapons"] += len(operative.get("weapons", []))
        report["teams"][team] = {"images": len(actual), "operatives": len(data["datacards"])}
    report["status"] = "PASS"
    if args.report:
        target = Path(args.report)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
