import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import third_party  # noqa: E402

# 在 Windows 上实际打包出来的底层库
WINDOWS = """avcodec-63-2 avdevice-63-e avfilter-12-1 avformat-63-7 avutil-61-d libdav1d-2 libfreetype-8 libfribidi-0-e
libgcc_s_seh-1-5 libharfbuzz-0-7 libiconv-2-7 libopus-0-c libsharpyuv-4 libstdc++-6-5 libSvtAv1Enc-7 libunibreak-8-b libvmaf-0
libvpl-e libvpx-1-2 libwebp-9 libwebpmux-6 libwinpthread-1-2 libx264-165-c libx265-b libz-1-5 swresample-7-2 swscale-10-b
libscipy_openblas64_-4 msvcp140-a vcomp140-f geos-b geos_c-6 libcrypto-3 libssl-3 libffi-8 python313 python3 vcruntime140_1
ucrtbase api-ms-win-crt-heap-l1-1-0 opencv_videoio_ffmpeg510_64 cudnn64_9 libiomp5md""".split()


def make(folder, names):
    folder.mkdir()
    for n in names:
        (folder / f"{n}.dll").write_bytes(b"")
    return folder


def test_every_windows_library_is_known(tmp_path):
    known, unknown = third_party.native(make(tmp_path / "a", WINDOWS))
    assert unknown == []
    kinds = {name: kind for name, kind, _ in known}
    assert all(kinds[n].startswith("GPL-") for n in ("FFmpeg", "x264", "x265"))
    assert all("GPL-2.0" in kinds[n] for n in ("FFmpeg", "x264", "x265"))
    assert any("LAME" in n for n in kinds) and any("libass" in n for n in kinds)
    assert third_party.native(make(tmp_path / "b", ["mystery-1"]))[1] == ["mystery-1.dll"]


def test_report(tmp_path):
    text, unknown = third_party.report(make(tmp_path / "a", [*WINDOWS, "mystery-1"]))
    assert unknown == ["mystery-1.dll"] and "没有登记许可证" in text and "mystery-1.dll" in text
    names = {third_party.norm(line.split()[0]) for line in text.split("二、底层库")[0].splitlines() if re.match(r"[\w.-]+ \d", line)}
    for line in (third_party.HERE.parent / "requirements.txt").read_text("utf-8").splitlines():
        if "win32" not in line:
            assert third_party.norm(re.match(r"[\w.-]+", line)[0]) in names
    assert {"numpy", "opencv-python-headless", "shiboken6", "pyinstaller"} <= names and "pip" not in names
    assert "没有声明" not in text
    assert "CC BY 4.0" in text and third_party.RELEASES in text and "需要向来源确认" not in text
    assert "GNU GENERAL PUBLIC LICENSE" in text and "GNU LESSER GENERAL PUBLIC LICENSE" in text and "Apache License" in text
