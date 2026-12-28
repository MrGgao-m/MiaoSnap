"""安装、测试、打包。用法：python scripts/tasks.py setup|models|test|build
每一步都会打印并写入 logs/ 下的日志，带耗时。"""
from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from datetime import datetime
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parent.parent
VENV = ROOT / ".venv"
PY = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
MODEL_URL = "https://argos-net.com/v1/translate-{}-1_9.argosmodel"
INDEXES = [("清华镜像", "https://pypi.tuna.tsinghua.edu.cn/simple"),
           ("官方源", "https://pypi.org/simple")]
LOG = ROOT / "logs" / f"tasks_{datetime.now():%Y%m%d_%H%M%S}.log"


def say(text: str) -> None:
    line = f"[{datetime.now():%H:%M:%S}] {text}"
    print(line, flush=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def step(name: str, fn) -> None:
    say(f"开始 {name}")
    start = time.perf_counter()
    try:
        fn()
    except Exception as e:
        say(f"失败 {name}，耗时 {time.perf_counter() - start:.1f}s：{e}")
        sys.exit(1)
    say(f"完成 {name}，耗时 {time.perf_counter() - start:.1f}s")


def run(*cmd) -> None:
    proc = subprocess.Popen([str(c) for c in cmd], cwd=ROOT, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
    with LOG.open("a", encoding="utf-8") as f:
        for line in proc.stdout:
            print(line, end="", flush=True)
            f.write(line)
            f.flush()
    if proc.wait():
        raise RuntimeError(f"命令返回 {proc.returncode}")


def pip_install(*args) -> None:
    """直接输出到控制台以显示下载进度，详细记录写到单独的日志。先用国内镜像，失败再用官方源。"""
    pip_log = LOG.with_name(LOG.stem + "_pip.log")
    say(f"pip 详细日志：{pip_log}")
    for name, index in INDEXES:
        say(f"使用{name} {index}")
        cmd = [PY, "-m", "pip", "install", "--disable-pip-version-check", "--timeout", "30",
               "--retries", "5", "--log", pip_log, "-i", index, *args]
        if subprocess.call([str(c) for c in cmd], cwd=ROOT) == 0:
            return
        say(f"{name}安装失败")
    raise RuntimeError("所有下载源都失败了")


def new_pip() -> None:
    """断点续传要 pip 25.1 以上，Python 3.12 及更早的版本自带的不够新。"""
    text = subprocess.run([str(PY), "-m", "pip", "--version"], capture_output=True, text=True).stdout
    found = re.search(r"pip (\d+)\.(\d+)", text)
    if found and (int(found[1]), int(found[2])) >= (25, 1):
        return
    say(f"当前 {text.split(' from ')[0].strip() or 'pip 版本未知'}，需要更新")
    pip_install("--upgrade", "pip>=25.1")


def unpack_model(data: bytes, dest: Path) -> None:
    """只取翻译需要的文件，忽略包内其他内容。"""
    found = set()
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for info in z.infolist():
            parts = PurePosixPath(info.filename).parts
            if info.is_dir() or ".." in parts or len(parts) not in (2, 3):
                continue
            rel = Path(*parts[1:])
            if rel.name != "sentencepiece.model" and rel.parts[0] != "model":
                continue
            target = dest / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(z.read(info))
            found.add(rel.as_posix())
    missing = {"sentencepiece.model", "model/model.bin"} - found
    if missing:
        raise RuntimeError(f"模型包缺少 {missing}")


def get_model(pair: str) -> None:
    dest = ROOT / "models" / pair
    if (dest / "model" / "model.bin").exists() and (dest / "sentencepiece.model").exists():
        say(f"模型 {pair} 已存在，跳过")
        return
    local = ROOT / "models" / f"{pair}.argosmodel"  # 可以手工下载后放到这里
    if local.exists():
        data = local.read_bytes()
    else:
        with urllib.request.urlopen(MODEL_URL.format(pair), timeout=60) as resp:
            data = resp.read()
    unpack_model(data, dest)


def models() -> None:
    for pair in ("en_zh", "zh_en"):
        step(f"准备翻译模型 {pair}", lambda: get_model(pair))


def setup() -> None:
    if not PY.exists():
        step("创建虚拟环境", lambda: run(sys.executable, "-m", "venv", VENV))
    step("检查 pip", new_pip)
    step("安装依赖", lambda: pip_install("--resume-retries", "10", "-r", "requirements.txt"))
    models()


def test() -> None:
    step("安装测试依赖", lambda: pip_install("pytest"))
    step("运行测试", lambda: run(PY, "-m", "pytest", "-q"))


def app_version() -> str:
    text = (ROOT / "miaosnap" / "__init__.py").read_text("utf-8")
    return re.search(r'__version__ = "([\d.]+)"', text)[1]


GUIDE = """妙截 {version} 使用说明

程序在任务栏右侧的托盘里，没有主窗口。
按 F1 截图。其他快捷键和设置：右键托盘图标 → 设置。

升级：先从托盘退出，再运行新的安装程序，设置会保留。
卸载：Windows 设置 → 应用 → 已安装的应用 → 妙截。
出问题时，把 %APPDATA%\\MiaoSnap\\logs\\miaosnap.log 发给维护的人。
用到的第三方组件和许可证见同一文件夹里的“第三方许可.txt”。
"""

VERSION_INFO = """VSVersionInfo(
  ffi=FixedFileInfo(filevers={numbers}, prodvers={numbers}, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0),
  kids=[StringFileInfo([StringTable('080404b0', [
    StringStruct('FileDescription', '{title}'), StringStruct('ProductName', '妙截 MiaoSnap'),
    StringStruct('FileVersion', '{version}'), StringStruct('ProductVersion', '{version}')])]),
    VarFileInfo([VarStruct('Translation', [0x804, 1200])])])
"""


# 打包工具会带上、但程序用不到的库：NVIDIA 显卡接口（专有许可），OpenCV 读写视频用的 FFmpeg（录制用的是 PyAV）
UNUSED = ("ctranslate2/cudnn*.dll", "cv2/opencv_videoio_ffmpeg*.dll")


def drop_unused(out: Path) -> None:
    for pattern in UNUSED:
        for p in (out / "_internal").glob(pattern):
            say(f"  去掉用不到的 {p.name}，{p.stat().st_size / 1e6:.0f} MB")
            p.unlink()


def build() -> None:
    if not PY.exists():
        setup()
    version, work, dist = app_version(), ROOT / "build", ROOT / "dist"
    tail = ".exe" if os.name == "nt" else ""
    out = dist / "MiaoSnap"
    exe, stub = out / f"MiaoSnap{tail}", work / "stub" / f"setup{tail}"
    package, draft = work / "package.zip", work / f"installer{tail}"
    final = dist / f"妙截-安装-{version}{tail}"
    work.mkdir(exist_ok=True)
    dist.mkdir(exist_ok=True)
    pins = []
    if os.name == "nt":  # 安装程序里的组件要和源代码包的版本一致
        if sys.version_info < (3, 12):
            raise RuntimeError("打包需要 Python 3.12 或更高版本（只是使用的话 3.10 就可以）")
        sys.path.insert(0, str(ROOT / "scripts"))
        from third_party import PINNED
        pins = PINNED
    step("安装依赖", lambda: pip_install("-r", "requirements.txt", "pyinstaller", *pins))
    models()

    def prepare() -> None:
        numbers = tuple([*map(int, version.split(".")), 0, 0, 0][:4])
        for name, title in (("app", "妙截 截图工具"), ("setup", "妙截 安装程序")):
            (work / f"{name}_version.txt").write_text(
                VERSION_INFO.format(numbers=numbers, version=version, title=title), "utf-8")
        run(PY, "scripts/make_icon.py", work / "app.ico")

    def pyinstaller(entry: str, name: str, where: Path, info: str, *more) -> None:
        args = ["--noconfirm", "--clean", "--windowed", "--name", name, "--paths", ".", "--specpath", work,
                "--workpath", work / name, "--distpath", where, "--icon", work / "app.ico", *more]
        if os.name == "nt":
            args += ["--version-file", work / f"{info}_version.txt"]
        for skip in ("tkinter", "pytest", "matplotlib", "IPython"):
            args += ["--exclude-module", skip]
        run(PY, "-m", "PyInstaller", *args, entry)

    def pack() -> None:
        try:
            exe.unlink(missing_ok=True)
        except PermissionError:
            raise RuntimeError("上次打包的妙截 正在运行，请先从托盘退出") from None
        more = []
        for name in ("rapidocr", "ctranslate2", "av", "soundcard"):
            more += ["--collect-all", name]
        if os.name == "nt":
            more += ["--hidden-import", "mss.windows", "--collect-submodules", "comtypes"]
        pyinstaller("scripts/entry.py", "MiaoSnap", dist, "app", *more)

    def finish() -> None:
        for pair in ("en_zh", "zh_en"):
            shutil.copytree(ROOT / "models" / pair, out / "models" / pair, dirs_exist_ok=True)
        (out / "使用说明.txt").write_text(GUIDE.format(version=version), "utf-8-sig")
        shutil.copyfile(ROOT / "LICENSE", out / "LICENSE.txt")
        drop_unused(out)
        run(PY, "scripts/third_party.py", out, out / "第三方许可.txt")

    def compress() -> None:
        files = sorted(p for p in out.rglob("*") if p.is_file())
        with zipfile.ZipFile(package, "w", zipfile.ZIP_DEFLATED, compresslevel=5) as z:
            for i, p in enumerate(files, 1):
                z.write(p, Path("MiaoSnap") / p.relative_to(out))
                if i % 200 == 0:
                    say(f"  已压缩 {i}/{len(files)} 个文件")

    def make_setup() -> None:
        """安装程序本身很小，把压缩包接在它后面，合成一个文件。"""
        skips = []
        for name in ("numpy", "cv2", "av", "rapidocr", "onnxruntime", "ctranslate2", "PIL"):
            skips += ["--exclude-module", name]
        pyinstaller("scripts/setup_entry.py", "setup", work / "stub", "setup", "--onefile", *skips)
        shutil.copyfile(stub, draft)
        with draft.open("ab") as f, package.open("rb") as z:
            shutil.copyfileobj(z, f, 1 << 20)
        shutil.copymode(stub, draft)

    def check() -> None:
        """真正安装到一个临时文件夹，再用空的设置运行装好的程序，把主要功能都试一遍。"""
        report = LOG.with_name(LOG.stem + "_selftest.log")
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME", "PYTHONUTF8")}
        with tempfile.TemporaryDirectory(dir=work, ignore_cleanup_errors=True) as temp:
            target = Path(temp) / "MiaoSnap"
            env.update(MIAOSNAP_HOME=str(Path(temp) / "home"), TEMP=temp, TMP=temp, TMPDIR=temp)
            (Path(temp) / "home").mkdir()

            def call(what: str, *cmd) -> None:
                start = time.perf_counter()
                try:
                    code = subprocess.run([str(c) for c in cmd], cwd=temp, timeout=600, env=env).returncode
                except subprocess.TimeoutExpired:
                    code = "超时"
                say(f"  {what}：返回 {code}，耗时 {time.perf_counter() - start:.1f}s")
                if code != 0:
                    for path in (Path(temp) / "MiaoSnap-install.log", report):
                        for line in path.read_text("utf-8").splitlines() if path.exists() else []:
                            say("    " + line)
                    raise RuntimeError(f"{what}没通过，请把这个日志发给维护的人：{LOG}")

            call("试装", draft, "--silent", "--dir", target, "--no-shortcuts")
            call("自检", target / exe.name, "--selftest", report)
            if os.name == "nt":
                mine = target / "我自己的文件.txt"
                mine.write_text("卸载时不能删", "utf-8")
                call("试卸载", target / exe.name, "--uninstall", "--yes", "--no-shortcuts")
                end = time.monotonic() + 60
                while [p for p in target.iterdir() if p != mine] and time.monotonic() < end:
                    time.sleep(0.5)
                left = [p.name for p in target.iterdir()]
                if left != [mine.name]:
                    raise RuntimeError(f"试卸载后文件夹里应该只剩用户自己的文件，实际是 {left}，请把这个日志发给维护的人：{LOG}")
                say("  试卸载：程序文件已删除，用户自己的文件还在")
        text = report.read_text("utf-8")
        for line in text.splitlines():
            say("  " + line)
        if "自检结束" not in text:
            raise RuntimeError(f"自检没有跑完，请把这个日志发给维护的人：{LOG}")

    def publish() -> None:
        os.replace(draft, final)
        package.unlink()
        say(f"  {final.name}，{final.stat().st_size / 1e6:.0f} MB")

    step("准备图标和版本信息", prepare)
    step("打包程序", pack)
    step("复制模型和说明", finish)
    step("压缩", compress)
    step("制作安装程序", make_setup)
    step("试装和自检", check)
    step("生成最终文件", publish)
    say(f"打包成功。只需要把这一个文件发给同事：{final}")


if __name__ == "__main__":
    tasks = {"setup": setup, "models": models, "test": test, "build": build}
    if len(sys.argv) != 2 or sys.argv[1] not in tasks:
        sys.exit(__doc__)
    if sys.version_info < (3, 10) or sys.maxsize < 2**32:
        sys.exit(f"需要 64 位 Python 3.10 或更高版本，当前是 {sys.version}")
    LOG.parent.mkdir(exist_ok=True)
    print(f"日志文件：{LOG}", flush=True)
    tasks[sys.argv[1]]()
