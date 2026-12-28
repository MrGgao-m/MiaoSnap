"""生成第三方许可说明。用法：python scripts/third_party.py 打包好的文件夹 输出文件

组件和版本从当前虚拟环境里读，底层库从打包好的文件夹里找，所以要在打包之后运行。
"""
from __future__ import annotations

import re
import sys
from importlib import metadata
from pathlib import Path

HERE = Path(__file__).resolve().parent
BUILD_ONLY = {"pip", "pyinstaller-hooks-contrib", "altgraph", "pefile", "pywin32-ctypes", "macholib"}
# 源代码包里准备的版本，Windows 安装程序里的组件必须和它一致。升级组件时要一起改，再重新运行 sources.py
SOURCES = {
    "av": "19.1.0",
    "ffmpeg": "9.1-2",  # pyav-ffmpeg 的版本，见 PyAV 对应版本的 scripts/ffmpeg-latest.json
    "libiconv": "1.19.1-1",  # MSYS2 的包版本
    "shapely": "2.2.0",
    "geos": "3.14.1",  # Shapely 带的
    "pyside6-essentials": "6.12.1",
}
PINNED = [f"{name}=={SOURCES[name]}" for name in ("av", "shapely", "pyside6-essentials")]
RELEASES = "https://github.com/MrGgao-m/MiaoSnap/releases"
# 包里没写清楚，或者需要另外说明的
NOTES = {
    "pyside6-essentials": ("LGPL-3.0-only（本程序按 LGPL 使用）", "Qt 界面库。以独立文件放在 _internal/PySide6 里，可以换成你自己编译的版本"),
    "shiboken6": ("LGPL-3.0-only（本程序按 LGPL 使用）", "PySide6 的一部分"),
    "av": ("BSD-3-Clause", "PyAV 本身是 BSD，但它带的 FFmpeg 包含 GPL 组件，见下面的底层库"),
    "pyinstaller": ("GPL-2.0-or-later，带打包例外", "只有启动器会进入程序，例外条款允许用于任何许可证的程序"),
}
# 文件名开头 -> (名称, 许可证, 源代码)
NATIVE = [
    (r"(lib)?(avcodec|avdevice|avfilter|avformat|avutil|swresample|swscale|postproc)[-.]", "FFmpeg", "GPL-3.0-or-later（PyAV 的构建启用了 version3，并包含 GPL-2.0-or-later 的 x264、x265）", "https://ffmpeg.org"),
    (r"(lib)?x264[-.]", "x264", "GPL-2.0-or-later", "https://www.videolan.org/developers/x264.html"),
    (r"(lib)?x265[-.]", "x265", "GPL-2.0-or-later", "https://bitbucket.org/multicoreware/x265_git"),
    (r"opencv_videoio_ffmpeg", "FFmpeg（OpenCV 自带）", "LGPL-2.1-or-later", "https://github.com/opencv/opencv_3rdparty"),
    (r"libdav1d[-.]", "dav1d", "BSD-2-Clause", "https://code.videolan.org/videolan/dav1d"),
    (r"libSvtAv1Enc[-.]", "SVT-AV1", "BSD-3-Clause-Clear", "https://gitlab.com/AOMediaCodec/SVT-AV1"),
    (r"lib(vpx)[-.]", "libvpx", "BSD-3-Clause", "https://chromium.googlesource.com/webm/libvpx"),
    (r"lib(webp|webpmux|webpdemux|sharpyuv)[-.]", "libwebp", "BSD-3-Clause", "https://chromium.googlesource.com/webm/libwebp"),
    (r"libopus[-.]", "Opus", "BSD-3-Clause", "https://opus-codec.org"),
    (r"libvmaf[-.]", "VMAF", "BSD-2-Clause-Patent", "https://github.com/Netflix/vmaf"),
    (r"libvpl[-.]", "Intel VPL", "MIT", "https://github.com/intel/libvpl"),
    (r"libfreetype[-.]", "FreeType", "FTL 或 GPL-2.0-only", "https://freetype.org"),
    (r"libfribidi[-.]", "FriBidi", "LGPL-2.1-or-later", "https://github.com/fribidi/fribidi"),
    (r"libharfbuzz[-.]", "HarfBuzz", "MIT", "https://github.com/harfbuzz/harfbuzz"),
    (r"libunibreak[-.]", "libunibreak", "Zlib", "https://github.com/adah1972/libunibreak"),
    (r"libiconv[-.]", "libiconv", "LGPL-2.1-or-later", "https://www.gnu.org/software/libiconv"),
    (r"libz(-1)?[-.]", "zlib", "Zlib", "https://zlib.net"),
    (r"lib(gcc_s|stdc\+\+|gfortran|gomp|quadmath)", "GCC 运行库", "GPL-3.0-or-later，带运行库例外", "https://gcc.gnu.org"),
    (r"libwinpthread[-.]", "winpthreads", "MIT 和 BSD-3-Clause", "https://www.mingw-w64.org"),
    (r"lib(scipy_)?openblas", "OpenBLAS", "BSD-3-Clause", "https://github.com/OpenMathLib/OpenBLAS"),
    (r"(lib)?geos(_c)?[-.]", "GEOS", "LGPL-2.1-or-later", "https://libgeos.org"),
    (r"libiomp5", "Intel OpenMP 运行库", "Intel 的再分发许可，以 Intel 的条款为准", "https://www.intel.com"),
    (r"cudnn", "NVIDIA cuDNN 接口", "NVIDIA 的专有许可，允许随程序分发；本程序不使用显卡", "https://developer.nvidia.com/cudnn"),
    (r"lib(crypto|ssl)[-.]", "OpenSSL", "Apache-2.0", "https://www.openssl.org"),
    (r"libffi[-.]", "libffi", "MIT", "https://sourceware.org/libffi"),
    (r"(msvcp|vcruntime|vcomp|concrt|ucrtbase|api-ms-win)", "Microsoft Visual C++ 运行库", "Microsoft 的可再分发条款", "https://learn.microsoft.com/cpp"),
    (r"python3", "Python", "PSF-2.0", "https://www.python.org"),
]
# 静态编进 FFmpeg 的，没有单独的文件
INSIDE_FFMPEG = [("LAME（bwlame 4.1.0，已编入 FFmpeg）", "LGPL-2.1-or-later", RELEASES),
                 ("libass（已编入 FFmpeg）", "ISC", "https://github.com/libass/libass")]
OWN = ("PySide6", "shiboken6", "ctranslate2", "onnxruntime", "cv2")  # 这些文件夹里的库属于上面已列出的组件


def norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def closure(names: list[str]) -> list[metadata.Distribution]:
    """requirements.txt 里的组件，加上它们依赖的组件。"""
    found: dict[str, metadata.Distribution] = {}
    todo = list(names)
    while todo:
        name = norm(todo.pop())
        if name in found or name in BUILD_ONLY:
            continue
        try:
            dist = metadata.distribution(name)
        except metadata.PackageNotFoundError:
            continue  # 别的系统才需要的
        found[name] = dist
        todo += [re.match(r"[\w.-]+", r)[0] for r in dist.requires or [] if "extra ==" not in r]
    return [found[k] for k in sorted(found)]


def license_of(dist: metadata.Distribution) -> str:
    m = dist.metadata
    text = (m.get("License-Expression") or m.get("License") or "").strip().splitlines()
    if text and len(text[0]) <= 80:
        return text[0]
    kinds = [c.split("::")[-1].strip() for c in m.get_all("Classifier") or [] if c.startswith("License ::")]
    return "、".join(dict.fromkeys(kinds)) or "没有声明"


def home_of(dist: metadata.Distribution) -> str:
    links = dict(part.split(", ", 1) for part in dist.metadata.get_all("Project-URL") or [] if ", " in part)
    ranked = [v for want in ("source", "repository", "github", "home") for k, v in links.items() if want in k.lower()]
    return next(iter(ranked), dist.metadata.get("Home-page") or f"https://pypi.org/project/{dist.metadata['Name']}")


def texts_of(dist: metadata.Distribution) -> list[tuple[str, str]]:
    out = []
    for f in dist.files or []:
        if re.search(r"(licen[cs]e|copying|notice)", f.name, re.I) and f.suffix.lower() in ("", ".txt", ".md", ".rst") \
                and "Commercial" not in f.name:
            path = Path(str(f.locate()))
            if path.is_file():
                out.append((f.name, path.read_text("utf-8", errors="replace").strip()))
    return out


def native(folder: Path) -> tuple[list[tuple[str, str, str]], list[str]]:
    """打包文件夹里的底层库，返回 (已登记的, 没登记的文件名)。"""
    known, unknown = {}, set()
    for f in folder.rglob("*"):
        if not re.search(r"\.(dll|so)(\.[\d.]+)?$", f.name, re.I):
            continue
        hit = next((n for n in NATIVE if re.match(n[0], f.name, re.I)), None)
        if hit:
            known[hit[1]] = hit[1:]
        elif not any(part in OWN for part in f.relative_to(folder).parts[:-1]):
            unknown.add(f.name)
    if "FFmpeg" in known:
        known.update({row[0]: row for row in INSIDE_FFMPEG})
    return [known[k] for k in sorted(known, key=str.lower)], sorted(unknown)


def report(folder: Path) -> tuple[str, list[str]]:
    wanted = [re.match(r"[\w.-]+", line)[0] for line in (HERE.parent / "requirements.txt").read_text("utf-8").splitlines()
              if re.match(r"\w", line)]
    dists = closure([*wanted, "pyinstaller", "setuptools"])  # setuptools 有一部分会被打进去
    libs, unknown = native(folder)
    out = ["妙截（MiaoSnap）第三方许可说明", "",
           "本程序使用了下列第三方组件，版权归各自的作者所有。各组件的许可证原文附在后面。",
           "其中 FFmpeg、x264、x265 按 GPL 许可。它们和其他 GPL、LGPL 底层库对应版本的源代码、补丁和构建脚本，",
           f"在妙截的发布页和安装程序放在一起，文件名以 MiaoSnap-third-party-sources 开头：{RELEASES}",
           "把安装程序再分发给别人时，请同时提供这个源代码包。", "", "=" * 70, "一、程序组件", ""]
    for d in dists:
        name = d.metadata["Name"]
        kind, note = NOTES.get(norm(name), (license_of(d), ""))
        out += [f"{name} {d.version}", f"    许可证：{kind}", f"    网址：{home_of(d)}"] + ([f"    说明：{note}"] if note else []) + [""]
    out += ["=" * 70, "二、底层库", ""]
    for name, kind, url in libs:
        out += [name, f"    许可证：{kind}", f"    网址：{url}", ""]
    if unknown:
        out += ["以下文件没有登记许可证，需要人工确认：", *(f"    {n}" for n in unknown), ""]
    out += ["=" * 70, "三、模型", "", "文字识别模型：随 rapidocr 提供，见后面 rapidocr 的 MODEL_LICENSES。", "",
            "离线翻译模型 en_zh、zh_en 1.9",
            "    作者：OPUS-MT 项目（Helsinki-NLP），https://github.com/Helsinki-NLP/Opus-MT",
            "    许可证：CC BY 4.0，https://creativecommons.org/licenses/by/4.0/",
            "    改动：由 Argos Translate 转换成 CTranslate2 格式并打包，本程序只取用其中的模型和分词文件",
            "    来源说明：https://community.libretranslate.com/t/model-licenses-for-argos-translate/2442", "", "=" * 70, "四、许可证原文", ""]
    for d in dists:
        for title, text in texts_of(d):
            out += ["-" * 70, f"{d.metadata['Name']} {d.version}：{title}", "-" * 70, text, ""]
    python = next((p for p in (Path(sys.base_prefix) / "LICENSE.txt", Path(sys.base_prefix) / "LICENSE") if p.is_file()), None)
    extra = ([("Python", python)] if python else []) + [(p.stem, p) for p in sorted((HERE / "licenses").glob("*.txt"))]
    for title, path in extra:
        out += ["-" * 70, title, "-" * 70, path.read_text("utf-8", errors="replace").strip(), ""]
    return "\n".join(out), unknown


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    text, unknown = report(Path(sys.argv[1]))
    Path(sys.argv[2]).write_text(text, "utf-8-sig")
    print(f"第三方许可说明已生成，{len(text) // 1000} 千字")
    if unknown:
        print("提醒：这些底层库还没有登记许可证：" + "、".join(unknown))
