"""scripts/trim-site-packages.sh: what both package scripts leave out of the bundled Python.

Runs the shell function on a fake site-packages: what Talkies loads stays, test suites, headers,
the unused ONNX Runtime C library and the command-line-only packages go.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/trim-site-packages.sh"

KEPT = [
    "talkies/__init__.py",
    "numpy/__init__.py",
    "numpy/testing/__init__.py",  # a module, not a test suite: other packages import it
    "onnxruntime/__init__.py",
    "onnxruntime/capi/onnxruntime_pybind11_state.so",  # the runtime Python loads
    "onnxruntime/capi/libonnxruntime_providers_shared.so",
    "sherpa_onnx/lib/libonnxruntime.dylib",  # sherpa-onnx's own runtime
    "sherpa_onnx/lib/libonnxruntime.so",
    "mlx/lib/libmlx.dylib",
    "mlx/lib/mlx.metallib",
    "tqdm/rich.py",  # an optional module inside a kept package
    "huggingface_hub/__init__.py",
]
REMOVED = [
    "numpy/_core/tests/test_umath.py",
    "numpy/_core/include/numpy/ndarrayobject.h",
    "numpy/_core/lib/libnpymath.a",
    "numpy/__init__.pyi",
    "numpy/random/c_distributions.pxd",
    "mlx/include/mlx/array.h",
    "mlx/share/cmake/MLXConfig.cmake",
    "onnxruntime/capi/libonnxruntime.1.28.0.dylib",
    "onnxruntime/capi/libonnxruntime.so.1.32.0",
    "onnxruntime/transformers/__init__.py",
    "onnxruntime/quantization/__init__.py",
    "onnxruntime/tools/__init__.py",
    "rich/__init__.py",
    "rich-15.0.0.dist-info/METADATA",
    "pygments/__init__.py",
    "typer/__init__.py",
    "click/__init__.py",
    "markdown_it/__init__.py",
    "markdown_it_py-4.3.0.dist-info/METADATA",
    "setuptools/__init__.py",
    "_distutils_hack/__init__.py",
    "distutils-precedence.pth",
]


def _trim(packages: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            "bash",
            "-c",
            'set -euo pipefail; source "$1"; trim_site_packages "$2"',
            "-",
            SCRIPT,
            packages,
        ],
        capture_output=True,
        text=True,
    )


@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
def test_trimming_keeps_what_talkies_loads_and_drops_the_rest(tmp_path) -> None:
    packages = tmp_path / "site-packages"
    for name in KEPT + REMOVED:
        path = packages / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("")

    result = _trim(packages)

    assert result.returncode == 0, result.stderr
    assert [name for name in KEPT if not (packages / name).exists()] == []
    assert [name for name in REMOVED if (packages / name).exists()] == []
    assert not (packages / "mlx/include").exists()
    assert not (packages / "numpy/_core/tests").exists()


@pytest.mark.skipif(shutil.which("cc") is None, reason="needs a C compiler")
def test_the_gpl_encoders_are_replaced_and_ffmpeg_still_loads(tmp_path) -> None:
    """A pretend PyAV: a libavcodec that needs x264 and x265, which then answer "no encoder"."""

    mac = sys.platform == "darwin"
    libs = tmp_path / ("av/.dylibs" if mac else "av.libs")
    libs.mkdir(parents=True)

    def compile_(stem: str, major: str, source: str, *needs: Path) -> Path:
        path = libs / (f"lib{stem}.{major}.dylib" if mac else f"lib{stem}-0a1b.so.{major}")
        (tmp_path / f"{stem}.c").write_text(source)
        shape = (
            ["-dynamiclib", "-install_name", f"@loader_path/{path.name}"]
            if mac
            else ["-shared", "-fPIC", f"-Wl,-soname,{path.name}", "-Wl,-rpath,$ORIGIN"]
        )
        command = ["cc", *shape, "-o", path, tmp_path / f"{stem}.c", *needs]
        subprocess.run(command, check=True, capture_output=True)
        return path

    x264 = compile_(
        "x264", "165", "const int x264_levels[2] = {9, 0}; int x264_encoder_open_165() {return 7;}"
    )
    x265 = compile_("x265", "217", "int x265_api_get_217() {return 7;} int unused() {return 1;}")
    codec = compile_(
        "avcodec",
        "62",
        "extern const int x264_levels[]; int x264_encoder_open_165(); int x265_api_get_217();"
        "int both() {return x264_encoder_open_165() + x265_api_get_217() + x264_levels[0];}",
        x264,
        x265,
    )
    asked = 'set -euo pipefail; source "$1"; stub_gpl_encoders "$2"'
    result = subprocess.run(
        ["bash", "-c", asked, "-", SCRIPT, tmp_path], capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr
    assert "Left out x264" in result.stdout and "Left out x265" in result.stdout
    assert b"unused" not in x265.read_bytes()  # the encoder itself is gone
    # In a process of its own: the libraries are loaded for good.
    ask = "import ctypes, sys; print(ctypes.CDLL(sys.argv[1]).both())"
    loaded = subprocess.run([sys.executable, "-c", ask, codec], capture_output=True, text=True)
    assert loaded.stdout.strip() == "0", loaded.stderr


@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
def test_a_pyav_without_the_gpl_encoders_is_left_as_it_is(tmp_path) -> None:
    asked = 'set -euo pipefail; source "$1"; stub_gpl_encoders "$2"'
    result = subprocess.run(
        ["bash", "-c", asked, "-", SCRIPT, tmp_path], capture_output=True, text=True
    )
    assert (result.returncode, result.stdout) == (0, "")


@pytest.mark.skipif(shutil.which("perl") is None, reason="needs perl")
def test_a_package_does_not_name_the_machine_it_was_built_on(tmp_path) -> None:
    home = "/Users/someone/.local/share/uv/python/cpython-3.12.16-macos-aarch64-none"
    library = tmp_path / "python/lib/python3.12"
    (library / "site-packages/talkies_local-0.1.0.dist-info").mkdir(parents=True)
    built = library / "_sysconfigdata__darwin_darwin.py"
    built.write_text(f'x = {{"BINDIR": "{home}/bin", "LDFLAGS": "-L{home}/lib -L/opt/lib"}}\n')
    note = library / "site-packages/talkies_local-0.1.0.dist-info/direct_url.json"
    note.write_text(f'{{"url": "file://{home}/talkies.whl"}}')
    (library / "clean.py").write_text("x = 1\n")

    def bash(asked: str) -> subprocess.CompletedProcess[str]:
        command = ["bash", "-c", f'set -euo pipefail; source "$1"; {asked}', "-", SCRIPT, tmp_path]
        return subprocess.run(command, capture_output=True, text=True)

    look = 'names_build_machine "$2" /nowhere /Users/someone'
    before = bash(look)
    assert before.returncode == 0 and set(before.stdout.split()) == {str(built), str(note)}
    many = [tmp_path / f"more/{number}.txt" for number in range(400)]
    many[0].parent.mkdir()
    for path in many:
        path.write_text(home)
    several = bash(look)
    assert several.returncode == 0 and len(several.stdout.split()) == 5
    shutil.rmtree(many[0].parent)
    assert bash('forget_build_machine "$2/python" /opt/talkies/python').returncode == 0
    after = (
        '{"BINDIR": "/opt/talkies/python/bin", "LDFLAGS": "-L/opt/talkies/python/lib -L/opt/lib"}'
    )
    assert built.read_text() == f"x = {after}\n"
    assert not note.exists()
    gone = bash(look)
    assert gone.returncode != 0 and gone.stdout == ""


@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
def test_trimming_refuses_a_folder_without_talkies(tmp_path) -> None:
    (tmp_path / "rich").mkdir()

    result = _trim(tmp_path)

    assert result.returncode != 0
    assert (tmp_path / "rich").exists()
