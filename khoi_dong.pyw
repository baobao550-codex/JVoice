# -*- coding: utf-8 -*-
"""
Trình khởi động JVoice: kiểm tra bản mới trên GitHub, tự cập nhật, rồi mở JVoice.

- Chỉ dùng thư viện có sẵn của Python, không cần cài gì thêm.
- Không có mạng hoặc GitHub lỗi -> bỏ qua, mở JVoice như bình thường.
- Repo riêng tư: dán token chỉ-đọc vào %APPDATA%\\MyVoiceTool\\github_token.txt
- Tắt tự cập nhật: tạo file %APPDATA%\\MyVoiceTool\\tat_cap_nhat.txt
"""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.request
import zipfile

REPO = "baobao550-codex/JVoice"
BRANCH = "main"
HERE = os.path.dirname(os.path.abspath(__file__))
APP_DIR = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "MyVoiceTool")
TOKEN_FILE = os.path.join(APP_DIR, "github_token.txt")
DISABLE_FILE = os.path.join(APP_DIR, "tat_cap_nhat.txt")
LOG_FILE = os.path.join(APP_DIR, "log.txt")
NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
# không bao giờ ghi đè / xóa những thứ này trong thư mục cài đặt
KEEP = {".venv", ".git", "__pycache__"}


def log(msg):
    try:
        os.makedirs(APP_DIR, exist_ok=True)
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(time.strftime("[%Y-%m-%d %H:%M:%S] ") + "[cap nhat] " + msg + "\n")
    except OSError:
        pass


def parse_version(v):
    parts = []
    for p in v.strip().lstrip("vV").split("."):
        try:
            parts.append(int(p))
        except ValueError:
            parts.append(0)
    return tuple(parts)


def local_version():
    try:
        with open(os.path.join(HERE, "VERSION"), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return "0"


def _request(url, accept, timeout):
    headers = {"Accept": accept, "User-Agent": "JVoice-updater", "X-GitHub-Api-Version": "2022-11-28"}
    try:
        with open(TOKEN_FILE, encoding="utf-8") as f:
            token = f.read().strip()
        if token:
            headers["Authorization"] = "Bearer " + token
    except OSError:
        pass
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=timeout) as r:
        return r.read()


def remote_version():
    url = f"https://api.github.com/repos/{REPO}/contents/VERSION?ref={BRANCH}"
    return _request(url, "application/vnd.github.raw", 8).decode("utf-8").strip()


def download_and_install(status):
    status("Đang tải bản mới...")
    data = _request(f"https://api.github.com/repos/{REPO}/zipball/{BRANCH}", "application/vnd.github+json", 120)
    tmp = tempfile.mkdtemp(prefix="jvoice_")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            z.extractall(tmp)
        roots = [d for d in os.listdir(tmp) if os.path.isdir(os.path.join(tmp, d))]
        if len(roots) != 1 or not os.path.isfile(os.path.join(tmp, roots[0], "JVoice.pyw")):
            raise RuntimeError("Gói tải về không đúng cấu trúc")
        src = os.path.join(tmp, roots[0])

        old_req = _read(os.path.join(HERE, "requirements.txt"))
        status("Đang cài bản mới...")
        for dirpath, dirnames, filenames in os.walk(src):
            dirnames[:] = [d for d in dirnames if d not in KEEP]
            rel = os.path.relpath(dirpath, src)
            dest_dir = HERE if rel == "." else os.path.join(HERE, rel)
            os.makedirs(dest_dir, exist_ok=True)
            for name in filenames:
                s, d = os.path.join(dirpath, name), os.path.join(dest_dir, name)
                if _read(s) != _read(d):  # chỉ ghi file đã thay đổi
                    if name.lower().endswith(".exe") and os.path.exists(d):
                        _move_aside(d)
                    shutil.copyfile(s, d)

        if _read(os.path.join(HERE, "requirements.txt")) != old_req:
            status("Đang cập nhật thư viện (có thể mất vài phút)...")
            py = os.path.join(HERE, ".venv", "Scripts", "python.exe")
            if not os.path.exists(py):
                py = sys.executable
            r = subprocess.run([py, "-m", "pip", "install", "--upgrade", "-r", os.path.join(HERE, "requirements.txt")],
                               capture_output=True, text=True, creationflags=NO_WINDOW)
            log("pip: " + (r.stdout[-2000:] + r.stderr[-2000:]).strip())
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _move_aside(path):
    """JVoice.exe có thể đang chạy: Windows không cho ghi đè nhưng cho đổi tên."""
    old = path + ".cu"
    try:
        os.remove(old)
    except OSError:
        pass
    os.replace(path, old)


def _read(path):
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError:
        return None


def check_and_update(status):
    """Trả về (đã_cập_nhật, phiên_bản_mới). Không bao giờ ném lỗi ra ngoài."""
    if os.path.exists(DISABLE_FILE) or os.path.isdir(os.path.join(HERE, ".git")):
        return False, None  # tắt cập nhật, hoặc đây là thư mục phát triển
    try:
        cur, new = local_version(), remote_version()
        if parse_version(new) <= parse_version(cur):
            return False, None
        log(f"co ban moi {new} (dang dung {cur})")
        download_and_install(status)
        log(f"da cap nhat len {new}")
        return True, new
    except Exception:  # noqa: BLE001
        log("khong cap nhat duoc:\n" + traceback.format_exc())
        return False, None


def launch_app():
    exe = sys.executable
    if exe.lower().endswith("python.exe"):
        exe = exe[:-10] + "pythonw.exe"
    subprocess.Popen([exe, os.path.join(HERE, "JVoice.pyw")], cwd=HERE)


def main():
    # cửa sổ nhỏ chỉ hiện khi thật sự có bản mới, để lần mở bình thường không bị chậm
    result = {}
    t = threading.Thread(target=lambda: result.update(r=check_and_update(lambda m: result.update(msg=m))), daemon=True)
    t.start()
    t.join(1.5)
    if t.is_alive() or result.get("r", (False,))[0]:
        import tkinter as tk
        root = tk.Tk()
        root.title("JVoice")
        root.resizable(False, False)
        var = tk.StringVar(value="Đang kiểm tra bản mới...")
        tk.Label(root, textvariable=var, font=("Segoe UI", 11), padx=30, pady=20).pack()
        root.eval("tk::PlaceWindow . center")

        def poll():
            if result.get("msg"):
                var.set(result["msg"])
            if t.is_alive():
                root.after(200, poll)
                return
            ok, ver = result.get("r", (False, None))
            if ok:
                var.set(f"Đã cập nhật JVoice lên bản {ver}. Đang mở...")
                root.after(1500, root.destroy)
            else:
                root.destroy()
        poll()
        root.mainloop()
        t.join()
    launch_app()


if __name__ == "__main__":
    main()
