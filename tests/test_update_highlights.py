from blackbyrd3d.utils.updates import highlights, parse_release

BODY = """### New
- **Fillet edges.** Rounds the picked edges.
- **Section view.** Cuts the model open.
### Faster
- **Booleans.** Twice as fast.
### Fixed
- **Crash on orbit.** The grid no longer crashes.

**Full changelog:** https://example.com"""


def test_new_comes_first():
    assert highlights(BODY) == ["Fillet edges", "Section view", "Booleans",
                                "Crash on orbit"]


def test_fixes_only_when_nothing_else():
    assert highlights("### Fixed\n- **Crash on orbit.** Gone.") == \
        ["Crash on orbit"]


def test_no_or_odd_description_gives_nothing():
    assert highlights(None) == []
    assert highlights("Just some text.\n- **Bold** without a section") == []


def test_release_carries_its_highlights():
    rel = parse_release({"tag_name": "v9.9.9", "body": BODY}, "Windows")
    assert rel["highlights"][0] == "Fillet edges"
