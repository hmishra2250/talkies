"""Write the licences of everything a Talkies package carries besides Talkies: each Python
package's own statement and texts, and the libraries inside the wheels, which only their file
names tell of. Both package scripts put the result in the package; the release has it as a file.

    python -I scripts/licences.py SITE_PACKAGES OUTPUT
    python -I scripts/licences.py --add OUTPUT NAME FOLDER    what was put in later, with its texts
"""

from __future__ import annotations

import re
import sys
from email.parser import HeaderParser
from pathlib import Path

# Shared libraries inside the wheels (av, ctranslate2, numpy): a file's name, without "lib" and
# its version, to what it is. One that isn't listed is reported as unknown.
LIBRARIES = {
    r"av(codec|device|filter|format|util)|sw(resample|scale)": (
        "FFmpeg, LGPL-3.0-or-later as built for PyAV (https://ffmpeg.org, "
        "https://github.com/PyAV-Org/pyav-ffmpeg has the source and the build)"
    ),
    r"x26[45]": "an empty stand-in made by scripts/trim-site-packages.sh; no x264 or x265 code",
    r"SvtAv1Enc": "SVT-AV1, BSD-3-Clause-Clear (https://gitlab.com/AOMediaCodec/SVT-AV1)",
    r"dav1d": "dav1d, BSD-2-Clause (https://code.videolan.org/videolan/dav1d)",
    r"opus": "Opus, BSD-3-Clause (https://opus-codec.org)",
    r"vpx": "libvpx, BSD-3-Clause (https://chromium.googlesource.com/webm/libvpx)",
    r"vmaf": "VMAF, BSD-2-Clause-Patent (https://github.com/Netflix/vmaf)",
    r"vpl": "Intel VPL, MIT (https://github.com/intel/libvpl)",
    r"webp(mux)?|sharpyuv": "WebP, BSD-3-Clause (https://chromium.googlesource.com/webm/libwebp)",
    r"asound": "ALSA library, LGPL-2.1-or-later (https://github.com/alsa-project/alsa-lib)",
    r"drm": "libdrm, MIT (https://gitlab.freedesktop.org/mesa/drm)",
    r"xcb.*|Xau": "XCB and libXau, MIT/X11 (https://gitlab.freedesktop.org/xorg/lib)",
    r"gnutls": "GnuTLS, LGPL-2.1-or-later (https://gnutls.org)",
    r"nettle|hogweed": "Nettle, LGPL-3.0-or-later (https://www.lysator.liu.se/~nisse/nettle)",
    r"gmp": "GMP, LGPL-3.0-or-later (https://gmplib.org)",
    r"unistring": "libunistring, LGPL-3.0-or-later (https://www.gnu.org/software/libunistring)",
    r"gomp|gfortran|quadmath|gcc_s|stdc\+\+": (
        "GCC runtime libraries, GPL-3.0 with the GCC Runtime Library Exception (https://gcc.gnu.org)"
    ),
    r"i?omp5?": "LLVM OpenMP, Apache-2.0 with LLVM exceptions (https://openmp.llvm.org)",
    r"scipy_openblas.*|openblas.*": "OpenBLAS, BSD-3-Clause (https://www.openblas.net)",
    r"ctranslate2": "CTranslate2, MIT (https://github.com/OpenNMT/CTranslate2)",
    r"onnxruntime.*": "ONNX Runtime, MIT (https://github.com/microsoft/onnxruntime)",
    r"sherpa-onnx.*": "sherpa-onnx, Apache-2.0 (https://github.com/k2-fsa/sherpa-onnx)",
    r"mlx|jaccl": "MLX, MIT (https://github.com/ml-explore/mlx)",
}
TEXTS = re.compile(r"(licen[cs]e|copying|notice|authors)", re.IGNORECASE)


def library(name: str) -> str:
    """What the shared library file ``name`` is, or "" when it isn't known."""

    stem = re.split(r"\.(?:so|dylib)|\.\d", name.removeprefix("lib"))[0]
    stem = re.sub(r"-[0-9a-f]{8}(-[0-9a-f]+)*$", "", stem)  # auditwheel's hash
    return next((what for known, what in LIBRARIES.items() if re.fullmatch(known, stem)), "")


def _text(title: str, path: Path) -> list[str]:
    text = path.read_text("utf-8", errors="replace").strip()
    return ["", "=" * 78, title, "=" * 78, "", text]


def add(output: Path, name: str, folder: Path) -> None:
    """Add what isn't a Python package: every licence in ``folder``, and there must be one."""

    found = sorted(path for path in folder.rglob("*") if path.is_file())
    if not found:
        raise SystemExit(f"No licences in {folder}")
    with output.open("a", encoding="utf-8") as file:
        for path in found:
            file.write("\n".join(_text(f"{name}: {path.relative_to(folder)}", path)) + "\n")


def write(packages: Path, output: Path) -> list[str]:
    """Returns the shared libraries it couldn't name."""

    out = [
        "What this Talkies package carries besides Talkies itself (MIT), and its licences.",
        "",
        "Python: PSF-2.0 (https://www.python.org), as built by python-build-standalone",
        "(https://github.com/astral-sh/python-build-standalone).",
        "The speech models are not in the package; each is downloaded from its publisher.",
        "",
        "LIBRARIES INSIDE THE PYTHON PACKAGES",
        "",
    ]
    unknown = []
    folders = [f for f in packages.rglob("*") if f.is_file() and not f.is_symlink()]
    for path in sorted(folders):
        if not re.match(r"lib.+(\.dylib$|\.so(\.|$))", path.name):
            continue
        what = library(path.name)
        if not what:
            unknown.append(str(path.relative_to(packages)))
        out.append(f"{path.relative_to(packages)}: {what or 'see its package below'}")
    out += ["", "PYTHON PACKAGES", ""]
    texts = []
    for info in sorted(packages.glob("*.dist-info"), key=lambda p: p.name.lower()):
        about = HeaderParser().parsestr((info / "METADATA").read_text("utf-8", errors="replace"))
        name, version = about.get("Name", info.name), about.get("Version", "")
        if name == "talkies-local":
            continue
        licence = about.get("License-Expression") or (about.get("License") or "").split("\n")[0]
        if not licence.strip():
            classed = [c for c in about.get_all("Classifier", []) if c.startswith("License ::")]
            licence = ", ".join(c.rsplit("::", 1)[1].strip() for c in classed) or "not stated"
        links = about.get_all("Project-URL", [])
        page = about.get("Home-page") or (links[0].split(",", 1)[-1].strip() if links else "")
        out.append(f"{name} {version}: {licence.strip()}" + (f" ({page})" if page else ""))
        for path in sorted(info.rglob("*")):
            if path.is_file() and TEXTS.search(path.name) and path.suffix not in {".py", ".pyc"}:
                title = f"{name} {version}: {path.relative_to(info)}"
                texts += _text(title, path)
    out += ["", "FONTS", ""]
    for path in sorted((packages / "talkies/web/fonts").glob("*-OFL.txt")):
        family = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", path.name.removesuffix("-OFL.txt"))
        out.append(f"{family}: OFL-1.1")
        texts += _text(family, path)
    output.write_text("\n".join([*out, *texts]) + "\n", encoding="utf-8")
    return unknown


if __name__ == "__main__":
    if sys.argv[1] == "--add":
        sys.exit(add(Path(sys.argv[2]), sys.argv[3], Path(sys.argv[4])))
    unknown = write(Path(sys.argv[1]), Path(sys.argv[2]))
    if unknown:
        print("Libraries scripts/licences.py doesn't know:", *unknown, sep="\n  ", file=sys.stderr)
