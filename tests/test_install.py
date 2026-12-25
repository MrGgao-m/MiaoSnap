import zipfile

import pytest
from test_ui import wait

from miaosnap import install as ins
from miaosnap.install import EXE, MARK, PARTS, InstallError, check_target, install, removal_script, target_in
from miaosnap.setup_window import SetupWindow, silent

pytestmark = pytest.mark.usefixtures("app")


def package(path, version="1", extra=(), junk=b"\x7fstub" * 1000):
    """和真的一样，压缩包接在一段程序后面。"""
    plain = path.with_suffix(".tmp")
    with zipfile.ZipFile(plain, "w", zipfile.ZIP_DEFLATED) as z:
        for name in (EXE, "_internal/a.dll", "models/en_zh/model.bin", "使用说明.txt", "第三方许可.txt", "LICENSE.txt", *extra):
            z.writestr(f"MiaoSnap/{name}", f"{name} {version}" * 50)
    path.write_bytes(junk + plain.read_bytes())
    return path


def test_install_and_upgrade_keeps_user_files(tmp_path):
    target = tmp_path / "中文 目录" / "MiaoSnap"
    seen = []
    install(package(tmp_path / "a", "1", ["_internal/old.dll"]), target, lambda n, t: seen.append(n / t))
    assert seen[-1] == 1 and sorted(seen) == seen and (target / MARK).exists()
    (target / "我的截图.png").write_text("x")
    install(package(tmp_path / "b", "2"), target)
    assert (target / EXE).read_text().startswith(f"{EXE} 2") and not (target / "_internal/old.dll").exists()
    assert (target / "我的截图.png").exists() and not (target / ".new").exists() and not (target / ".old").exists()


def test_failed_upgrade_keeps_old_version(tmp_path, monkeypatch):
    target = tmp_path / "MiaoSnap"
    install(package(tmp_path / "a", "1"), target)
    broken = bytearray(package(tmp_path / "b", "2").read_bytes())
    at = broken.index(b"PK\x03\x04", 5000) + 60
    broken[at:at + 8] = b"\0" * 8
    (tmp_path / "b").write_bytes(broken)
    with pytest.raises(InstallError, match="损坏"):
        install(tmp_path / "b", target)
    assert (target / EXE).read_text().startswith(f"{EXE} 1") and not (target / ".new").exists()

    real = ins.Path.rename

    def flaky(self, to):
        if self.name == "models" and self.parent.name == "MiaoSnap" and to.parent.name == ".old":  # 旧文件一直被占用
            raise PermissionError(13, "占用", str(self))
        return real(self, to)

    monkeypatch.setattr(ins, "PATIENCE", 0.3)
    monkeypatch.setattr(ins.Path, "rename", flaky)
    with pytest.raises(InstallError, match="占用"):
        install(package(tmp_path / "c", "3"), target)
    for part in PARTS:
        assert (target / part).exists()
    assert (target / EXE).read_text().startswith(f"{EXE} 1") and (target / "_internal/a.dll").read_text().startswith("_internal/a.dll 1")


def test_refuses_bad_targets(tmp_path):
    other = tmp_path / "MiaoSnap"
    other.mkdir()
    (other / "资料.docx").write_text("x")
    with pytest.raises(InstallError, match="其他文件"):
        install(package(tmp_path / "a"), other)
    assert [p.name for p in other.iterdir()] == ["资料.docx"]
    with pytest.raises(InstallError, match="完整"):
        check_target(ins.Path("abc"))
    with pytest.raises(InstallError, match="空间"):
        check_target(tmp_path / "x", 10**18)
    assert target_in(str(tmp_path)) == tmp_path / "MiaoSnap" and target_in(str(other)) == other


@pytest.mark.parametrize("name", ["../evil", "other/x"])
def test_refuses_strange_package(tmp_path, name):
    with pytest.raises(InstallError, match="损坏"):
        install(package(tmp_path / "a", extra=[name]), tmp_path / "MiaoSnap")
    assert not (tmp_path / "MiaoSnap").exists()


def test_removal_script_only_touches_our_files(tmp_path):
    text = removal_script(tmp_path / "100%" / "MiaoSnap")
    folder = str(tmp_path / "100%%" / "MiaoSnap")
    recursive = [line for line in text.splitlines() if "rd /s" in line]
    assert len(recursive) == 2 and all(line.split('"')[1].endswith(("_internal", "models")) for line in recursive)
    assert f'rd "{folder}"' in text


def test_window(tmp_path, monkeypatch):
    monkeypatch.setattr("miaosnap.setup_window.default_dir", lambda: tmp_path / "MiaoSnap")
    w = SetupWindow(package(tmp_path / "a"))
    w.show()
    w.edit.setText("abc")
    w.start()
    assert "完整" in w.message.text() and not w.busy
    w.edit.setText(str(tmp_path / "软件"))
    w.start()
    assert w.busy and not w.close()
    wait(lambda: w.done)
    assert (tmp_path / "软件" / "MiaoSnap" / EXE).exists() and w.go.text() == "立即运行" and w.close()


def test_silent(tmp_path, monkeypatch):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    p = package(tmp_path / "a")
    assert silent(p, ["--silent", "--dir", str(tmp_path / "MiaoSnap"), "--no-shortcuts"]) == 0
    assert silent(p, ["--silent", "--dir", "abc"]) == 1
    assert "失败" in (tmp_path / "MiaoSnap-install.log").read_text("utf-8")


def test_still_open(isolated_home):
    from PySide6.QtCore import QLockFile

    from miaosnap.config import home_dir
    assert not home_dir().exists() and not ins.still_open()  # 从没运行过
    lock = QLockFile(str(home_dir() / "app.lock"))
    assert lock.tryLock(100) and ins.still_open()
    lock.unlock()
    assert not ins.still_open()


@pytest.mark.parametrize("args, cleaned", [(["--yes"], True), (["--yes", "--no-shortcuts"], False)])
def test_uninstall(tmp_path, monkeypatch, args, cleaned):
    calls = []
    monkeypatch.setattr(ins.sys, "frozen", True, raising=False)
    monkeypatch.setattr(ins.sys, "executable", str(tmp_path / EXE))
    monkeypatch.setattr(ins, "unregister", lambda: calls.append("links"))
    monkeypatch.setattr(ins.subprocess, "Popen", lambda cmd, **kw: calls.append(ins.Path(cmd[-1])))
    assert ins.uninstall(args) == 1 and calls == []  # 不是装的，不能删
    (tmp_path / MARK).write_text("1")
    assert ins.uninstall(args) == 0 and ("links" in calls) == cleaned
    data = calls[-1].read_bytes()
    calls[-1].unlink()
    assert b"\r\r" not in data and data.count(b"\n") == data.count(b"\r\n") and str(tmp_path).encode() in data


def test_uninstall_from_settings(monkeypatch):
    from PySide6.QtWidgets import QMessageBox, QPushButton

    from miaosnap import app as app_module, settings
    from miaosnap.config import Config

    def button(d):
        return next((b for b in d.findChildren(QPushButton) if b.text() == "卸载"), None)

    assert button(settings.SettingsDialog(Config())) is None  # 源码运行时没有
    monkeypatch.setattr(settings, "installed", lambda: True)
    answers = [QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes]
    monkeypatch.setattr(QMessageBox, "question", lambda *a: answers.pop(0))
    c, calls = app_module.Controller(Config()), []
    monkeypatch.setattr(app_module.subprocess, "Popen", lambda cmd, **kw: calls.append(cmd))
    monkeypatch.setattr(app_module.QApplication, "quit", lambda: calls.append("quit"))

    def click(d):
        button(d).click()
        assert not d.leaving
        button(d).click()
        return 0

    monkeypatch.setattr(app_module.SettingsDialog, "exec", click)
    c.open_settings()
    assert calls[0][1:] == ["--uninstall", "--yes"] and calls[1] == "quit"
    c.tray.hide()


@pytest.mark.parametrize("before", [False, True])
def test_startup_choice_and_license(tmp_path, monkeypatch, before):
    from miaosnap import setup_window as sw
    calls = []
    monkeypatch.setattr(sw.autostart, "enabled", lambda: before)
    monkeypatch.setattr(sw, "register", lambda *a: calls.append(a))
    monkeypatch.setattr(sw, "default_dir", lambda: tmp_path / "MiaoSnap")
    w = SetupWindow(package(tmp_path / "a"))
    assert w.startup.isChecked() == before  # 升级时保持原来的选择
    w.startup.setChecked(True)
    w.desktop.setChecked(False)
    w.start()
    wait(lambda: w.done)
    assert calls == [(tmp_path / "MiaoSnap", False, True)] and not w.startup.isEnabled()
    assert sw.license_text(tmp_path / "a").startswith("LICENSE.txt")
    assert "gnu.org" in sw.license_text(tmp_path / "没有")
    w.close()


def test_autostart_points_to_installed_program(monkeypatch):
    from types import SimpleNamespace

    from miaosnap import autostart
    saved = []

    class Key:
        __enter__ = lambda self: self
        __exit__ = lambda self, *a: None

    monkeypatch.setitem(ins.sys.modules, "winreg", SimpleNamespace(
        HKEY_CURRENT_USER=1, REG_SZ=1, CreateKey=lambda *a: Key(), SetValueEx=lambda *a: saved.append(a[-1])))
    autostart.set_enabled(True, ins.Path("/x y/MiaoSnap.exe"))
    assert saved[0].startswith('"') and saved[0].endswith('MiaoSnap.exe"') and "python" not in saved[0]


@pytest.mark.parametrize("busy", [2, 10**9])
@pytest.mark.parametrize("upgrade", [False, True])
def test_antivirus_holding_new_files(tmp_path, monkeypatch, busy, upgrade):
    """刚解压的文件夹改不了名：短时间的等一等，一直不行就改用复制。"""
    target = tmp_path / "MiaoSnap"
    if upgrade:
        install(package(tmp_path / "a", "1"), target)
    real, tries = ins.Path.rename, [0]

    def held(self, to):
        if self.parent.name == ".new" and self.name == "_internal":
            tries[0] += 1
            if tries[0] <= busy:
                raise PermissionError(13, "拒绝访问", str(self))
        return real(self, to)

    monkeypatch.setattr(ins, "PATIENCE", 1)
    monkeypatch.setattr(ins.Path, "rename", held)
    install(package(tmp_path / "b", "2"), target)
    assert tries[0] > 1 and (target / "_internal/a.dll").read_text().startswith("_internal/a.dll 2")
    assert (target / EXE).exists() and not (target / ".new").exists() and not (target / ".old").exists()


def test_copy_failure_restores_old_version(tmp_path, monkeypatch):
    target = tmp_path / "MiaoSnap"
    install(package(tmp_path / "a", "1"), target)
    real = ins.Path.rename

    def held(self, to):
        if self.parent.name == ".new" and self.name == "models":
            raise PermissionError(13, "拒绝访问", str(self))
        return real(self, to)

    def broken(*_a, **_k):
        raise ins.shutil.Error([("a", "b", "磁盘满")])

    monkeypatch.setattr(ins, "PATIENCE", 0.3)
    monkeypatch.setattr(ins.Path, "rename", held)
    monkeypatch.setattr(ins.shutil, "copytree", broken)
    with pytest.raises(InstallError):
        install(package(tmp_path / "b", "2"), target)
    for part in PARTS:
        assert (target / part).exists(), part
    assert all((target / n).read_text().startswith(f"{n} 1") for n in (EXE, "_internal/a.dll", "models/en_zh/model.bin"))
