import importlib.util
from pathlib import Path

import pytest

from pipeline.steps import track_warcom, tts_impl
from tools.render_korean_warcom_cards import _render_team_from_pairs


def test_warcom_filter_resolves_canonical_team_alias(monkeypatch, tmp_path):
    url = "https://assets.warhammer-community.com/eng_02-12_kill_team_team_rules_murderwing-example.pdf"

    async def catalog(*args, **kwargs):
        return [url]

    def download(url, destination):
        destination.write_bytes(b"%PDF-test")
        return True

    monkeypatch.setattr(track_warcom.scraper, "extract_pdf_urls_from_page", catalog)
    monkeypatch.setattr(track_warcom.scraper, "download_pdf", download)
    monkeypatch.setattr(track_warcom.paths, "staging_dir", lambda _: tmp_path)
    result = track_warcom._scrape(["murderwings"], force=False)
    assert result == [tmp_path / url.rsplit("/", 1)[-1]]


def test_localized_page_mismatch_fails_before_writing(monkeypatch, tmp_path):
    monkeypatch.setattr("tools.render_korean_warcom_cards.paths.team_output", lambda _: tmp_path)
    with pytest.raises(ValueError, match="count mismatch"):
        _render_team_from_pairs("team", {}, [Path("one.pdf"), Path("two.pdf")], [Path("one.pdf")])
    assert list(tmp_path.iterdir()) == []


def test_changed_front_preserves_committed_back_version(monkeypatch, tmp_path):
    front, back = tmp_path / "front.jpg", tmp_path / "back.jpg"
    front.write_bytes(b"updated official front")
    back.write_bytes(b"unchanged official back")
    monkeypatch.setattr(tts_impl, "_git_unchanged_from_head", lambda _: False)
    monkeypatch.setattr(tts_impl, "_same_as_head", lambda p: p == back)
    monkeypatch.setattr(tts_impl, "_head_published", lambda _: ("123", "2026-12-02T00:00:00+00:00"))
    previous = {"hash": "old", "face_url": "front?v=122", "back_url": "back?v=123"}
    result = tts_impl._reuse_or_new_pair(previous, front, back, "front", "back", "face_url", "back_url", {})
    assert result["back_url"] == "back?v=123"
    assert result["face_url"] != "front?v=122"
    assert result["hash"] == tts_impl._sha256_of_files([front, back])
    assert tts_impl._reuse_or_new_pair(result, front, back, "front", "back", "face_url", "back_url", {}) == result


def test_unchanged_embedded_asset_ignores_checkout_time(monkeypatch, tmp_path):
    asset = tmp_path / "dice.jpg"
    asset.write_bytes(b"unchanged dice texture")
    monkeypatch.setattr(tts_impl, "_same_as_head", lambda _: True)
    monkeypatch.setattr(tts_impl, "_head_published", lambda _: ("123", None))
    assert tts_impl._stable_asset_url(asset, "dice.jpg") == "dice.jpg?v=123"
    monkeypatch.setattr(tts_impl, "_same_as_head", lambda _: False)
    assert tts_impl._stable_asset_url(asset, "dice.jpg") == f"dice.jpg?v={int(asset.stat().st_mtime)}"


@pytest.mark.parametrize("ref,expected", [("main", "main"), ("refs/heads/main", "main"),
                                         ("feature", "feature"), ("refs/heads/feature", "feature")])
def test_url_check_recognizes_full_branch_refs(ref, expected):
    directory = Path(__file__).resolve().parents[1] / ".github/skills/kt-datacards/tools"
    import sys
    sys.path.insert(0, str(directory))
    spec = importlib.util.spec_from_file_location("url_check", directory / "check_urls_main_branch.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.URL_RE.search(f"https://raw.githubusercontent.com/owner/repo/{ref}/output/a.jpg").group(1) == expected
