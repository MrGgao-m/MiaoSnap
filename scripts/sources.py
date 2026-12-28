"""制作第三方源代码包，和安装程序放在同一个发布页。用法：python scripts/sources.py 输出文件.zip

安装程序里的 FFmpeg、x264、x265 等按 GPL、LGPL 许可，分发时要同时提供对应版本的源代码。
版本写在 third_party.py 的 SOURCES 里；构建方法和补丁来自 PyAV 自己的构建脚本。
上游已经删掉的源代码放在 kept_sources 里，校验值和构建脚本里记录的一致。下载过的文件会留在 build/sources，中断后可以接着来。
"""
from __future__ import annotations

import hashlib
import io
import platform
import sys
import tarfile
import time
import types
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from third_party import SOURCES  # noqa: E402

KEPT, CACHE = HERE / "kept_sources", HERE.parent / "build" / "sources"
RECIPE_SHA256 = "005fb9ca395f61159f79fe8ddb0d6483ba4ddbe3fba0bf9dcc7d1cc4e111cbb1"  # 会执行里面的组件清单，所以要核对
RECIPE = "https://github.com/PyAV-Org/pyav-ffmpeg/archive/refs/tags/{}.tar.gz"
# 构建工具，以及 Windows 版没有用到的
SKIP = {"nasm", "alsa-lib", "gmp", "unistring", "libtasn1", "nettle", "gnutls"}
EXTRA = [("libiconv", "https://repo.msys2.org/mingw/sources/mingw-w64-libiconv-{}.src.tar.zst"),
         ("geos", "https://download.osgeo.org/geos/geos-{}.tar.bz2")]
README = """妙截（MiaoSnap）安装程序所带第三方组件的源代码

安装程序里的 PyAV {av} 带有 FFmpeg、x264、x265 等底层库，这里是它们对应版本的源代码。

pyav-ffmpeg-{ffmpeg}.tar.gz   构建脚本、编译选项和补丁，见其中的 scripts 和 patches 文件夹
SHA256SUMS.txt               每个文件的校验值

其他文件是各组件的原始源代码，构建时先打上 patches 里的同名补丁。
libiconv 来自 MSYS2 的源码包，GEOS 随 Shapely {shapely} 提供。

Qt 和 PySide6 {pyside} 按 LGPL-3.0 使用，没有修改，源代码在：
https://download.qt.io/official_releases/qt/{qt}/{pyside}/submodules/
https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-{pyside}-src/

妙截自己的源代码：https://github.com/MrGgao-m/MiaoSnap
"""


def fetch(url: str) -> bytes:
    for left in (2, 1, 0):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "MiaoSnap-sources"})
            with urllib.request.urlopen(request, timeout=60) as resp:
                return resp.read()
        except OSError as e:
            if not left or getattr(e, "code", 0) == 404:
                raise RuntimeError(f"下载失败：{url}，{e}") from e
            time.sleep(2)
    raise AssertionError


def recipe_packages(recipe: bytes) -> list:
    """执行构建脚本里的组件清单，得到 Windows 版用到的组件。清单只是一些数据。"""
    with tarfile.open(fileobj=io.BytesIO(recipe)) as tar:
        member = next(m for m in tar.getmembers() if m.name.endswith("/scripts/pkg.py"))
        code = tar.extractfile(member).read().decode()
    module = types.ModuleType("pkg")
    sys.modules["pkg"] = module  # dataclass 要能找到所在的模块
    real, platform.system = platform.system, lambda: "Windows"
    try:
        exec(compile(code, "pkg.py", "exec"), module.__dict__)
    finally:
        platform.system = real
    found = {}
    for value in vars(module).values():
        for p in value if isinstance(value, list) else [value]:
            if isinstance(p, module.Package) and p.name not in SKIP:
                found[p.name] = p
    return list(found.values())


def main(out: Path) -> None:
    start = time.monotonic()

    def say(text: str) -> None:
        print(f"[{time.strftime('%H:%M:%S')}] {text}（{time.monotonic() - start:.1f}s）", flush=True)

    say("下载构建脚本")
    recipe = fetch(RECIPE.format(SOURCES["ffmpeg"]))
    if hashlib.sha256(recipe).hexdigest() != RECIPE_SHA256:
        raise RuntimeError("构建脚本的校验值不对，升级版本时要先看过内容再改 RECIPE_SHA256")
    files = {f"pyav-ffmpeg-{SOURCES['ffmpeg']}.tar.gz": recipe}
    jobs = [(p.name, p.source_url, p.sha256, p.source_filename) for p in recipe_packages(recipe)]
    jobs += [(name, url.format(SOURCES[name]), "", "") for name, url in EXTRA]

    def get(job):
        name, url, want, filename = job
        filename = filename or url.rsplit("/", 1)[-1]
        if name not in filename.lower():  # 如 v1.17.0.tar.gz，看不出是什么
            filename = f"{name}-{filename}"
        local = next((p for p in (KEPT / filename, CACHE / filename) if p.is_file()), None)
        data = local.read_bytes() if local else fetch(url)
        if want and hashlib.sha256(data).hexdigest() != want:
            raise RuntimeError(f"{name} 的校验值不对：{local or url}")
        if not local:
            CACHE.mkdir(parents=True, exist_ok=True)
            part = CACHE / f"{filename}.part"
            part.write_bytes(data)
            part.replace(CACHE / filename)
        say(f"  {filename}，{len(data) / 1e6:.1f} MB，{'校验通过' if want else '来源没有给校验值'}")
        return filename, data

    say(f"下载 {len(jobs)} 个组件")
    with ThreadPoolExecutor(6) as pool:
        files.update(pool.map(get, jobs))
    missing = [n for n in ("ffmpeg", "x264", "x265", "fribidi", "lame") if not any(n in f for f in files)]
    if missing:
        raise RuntimeError(f"缺少 {missing}")
    say("写入")
    pyside = SOURCES["pyside6-essentials"]
    with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as z:
        z.writestr("说明.txt", "\ufeff" + README.format(av=SOURCES["av"], ffmpeg=SOURCES["ffmpeg"], shapely=SOURCES["shapely"],
                                                       pyside=pyside, qt=pyside.rsplit(".", 1)[0]))
        z.writestr("SHA256SUMS.txt", "".join(f"{hashlib.sha256(d).hexdigest()}  {n}\n" for n, d in sorted(files.items())))
        for name, data in sorted(files.items()):
            z.writestr(name, data)
    say(f"完成：{out}，{len(files)} 个文件，{out.stat().st_size / 1e6:.0f} MB")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(Path(sys.argv[1]))
