"""Guards on the AppImage build script.

The bug these exist for: pip caches wheels it builds from a local directory
under name+version. The version in pyproject.toml only moves at release time,
so every build between releases silently reused the wheel from the first one
and shipped stale code — twice in a row, with the source on disk correct and
the bundle a day behind.
"""

from pathlib import Path

SCRIPT = (Path(__file__).resolve().parent.parent
          / "packaging" / "appimage" / "build-appimage.sh")


def _text():
    return SCRIPT.read_text()


def test_the_script_exists():
    assert SCRIPT.is_file()


def test_drops_its_own_cached_wheel_before_building():
    """Otherwise pip serves a wheel built from an older checkout."""
    text = _text()
    assert "blackbyrd3d-*.whl" in text or "pip cache remove" in text, (
        "build-appimage.sh must clear the cached blackbyrd3d wheel, or a "
        "rebuild at the same version reuses the previous build's code")


def test_the_entrypoint_keeps_the_working_directory_off_sys_path():
    """`python -m pkg` puts the CWD first on sys.path. Launch the AppImage
    from a directory that happens to contain a blackbyrd3d/ folder — a
    checkout, say — and it silently runs that code instead of the bundle."""
    text = _text()
    assert "-P -m blackbyrd3d" in text or "PYTHONSAFEPATH" in text, (
        "the AppImage entrypoint must not put the launch directory on "
        "sys.path ahead of the bundled package")


def test_clears_the_cache_before_the_build_runs_not_after():
    text = _text()
    purge = text.find("blackbyrd3d-*.whl")
    build = text.find("build app ")
    assert purge != -1 and build != -1
    assert purge < build, "clearing the wheel cache after the build is useless"


def test_clears_setuptools_staging_before_building():
    """setuptools copies the packages it is told to build into build/lib and
    never takes anything out again, but the wheel is zipped from whatever is
    in there, so a renamed or deleted package keeps riding along in every
    wheel."""
    text = _text()
    purge = text.find('rm -rf "$ROOT/build"')
    build = text.find("build app ")
    assert purge != -1, (
        "build-appimage.sh must clear setuptools' build/ staging directory, "
        "or a renamed or deleted package keeps riding along in the wheel")
    assert purge < build, "clearing the staging directory after the build "\
        "is useless"


def test_refuses_to_ship_a_package_it_did_not_mean_to():
    """The staging purge stops the known cause; this catches the next one.

    A wheel that installs a second top-level package puts a name on the
    user's sys.path that we never intended to own."""
    text = _text()
    assert "top-level" in text and "blackbyrd3d" in text, (
        "the script must verify the built wheel installs only blackbyrd3d")


def test_hands_python_appimage_the_base_image_as_a_file_name():
    """Given the URL, python-appimage reads the release folder into the
    Python version and AppRun calls usr/bin/python3.12/python3.12, which
    fails on every machine (0.18.0)."""
    text = _text()
    assert '--base-image "$BASE_FILE"' in text
    assert '--base-image "$BASE_IMAGE"' not in text


def test_starts_the_bundle_through_apprun():
    text = _text()
    assert '"$PROBE/squashfs-root/AppRun" --version' in text
