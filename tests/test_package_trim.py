"""scripts/trim-site-packages.sh: what both package scripts leave out of the bundled Python.

Runs the shell function on a fake site-packages: what Talkies loads stays, test suites, headers,
the unused ONNX Runtime C library and the command-line-only packages go.
"""

from __future__ import annotations

import shutil
import subprocess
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


@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
def test_trimming_refuses_a_folder_without_talkies(tmp_path) -> None:
    (tmp_path / "rich").mkdir()

    result = _trim(tmp_path)

    assert result.returncode != 0
    assert (tmp_path / "rich").exists()
