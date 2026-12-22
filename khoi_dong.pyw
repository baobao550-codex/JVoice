# -*- coding: utf-8 -*-
"""
Trình khởi động JVoice + bộ cập nhật từ GitHub.

- Mở JVoice ngay, không tự cập nhật lúc khởi động. Khi GitHub có bản mới, trong JVoice
  hiện nút "Cập nhật"; bấm là JVoice tải bản mới, rồi gọi file này để mở lại.
- Thư viện (requirements.txt) đổi thì cài lại sau khi JVoice đã đóng, để không bị khóa file.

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
PIP_PENDING = os.path.join(APP_DIR, "can_cai_thu_vien.txt")  # có file này = còn phải chạy pip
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


def download_and_install(status, run_pip=True):
    """Tải bản mới và chép đè. Trả về True nếu requirements.txt đổi.
    run_pip=False: chưa chạy pip, chỉ đánh dấu để lần mở sau chạy (khi JVoice đã đóng)."""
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

        req_changed = _read(os.path.join(HERE, "requirements.txt")) != old_req
        if req_changed:
            if run_pip:
                install_requirements(status)
            else:
                os.makedirs(APP_DIR, exist_ok=True)
                open(PIP_PENDING, "w").close()
        return req_changed
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def install_requirements(status):
    status("Đang cập nhật thư viện (có thể mất vài phút)...")
    py = os.path.join(HERE, ".venv", "Scripts", "python.exe")
    if not os.path.exists(py):
        py = sys.executable
    r = subprocess.run([py, "-m", "pip", "install", "--upgrade", "-r", os.path.join(HERE, "requirements.txt")],
                       capture_output=True, text=True, creationflags=NO_WINDOW)
    log("pip: " + (r.stdout[-2000:] + r.stderr[-2000:]).strip())
    if r.returncode == 0:
        try:
            os.remove(PIP_PENDING)
        except OSError:
            pass


def can_update():
    """Tắt cập nhật bằng file tat_cap_nhat.txt; thư mục phát triển (.git) cũng không cập nhật."""
    return not (os.path.exists(DISABLE_FILE) or os.path.isdir(os.path.join(HERE, ".git")))


def newer_version():
    """Phiên bản mới hơn trên GitHub, hoặc None. Không ném lỗi ra ngoài."""
    if not can_update():
        return None
    try:
        new = remote_version()
        return new if parse_version(new) > parse_version(local_version()) else None
    except Exception:  # noqa: BLE001
        log("khong kiem tra duoc ban moi:\n" + traceback.format_exc())
        return None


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


def pythonw():
    exe = sys.executable
    if exe.lower().endswith("python.exe"):
        exe = exe[:-10] + "pythonw.exe"
    return exe


def launch_app():
    subprocess.Popen([pythonw(), os.path.join(HERE, "JVoice.pyw")], cwd=HERE)


def restart_after_update():
    """JVoice gọi hàm này sau khi tải bản mới, ngay trước khi tự đóng."""
    subprocess.Popen([pythonw(), os.path.join(HERE, "khoi_dong.pyw"), "--sau-cap-nhat"], cwd=HERE)


def main():
    if "--sau-cap-nhat" in sys.argv:
        time.sleep(1.5)  # chờ cửa sổ JVoice cũ đóng hẳn
    if os.path.exists(PIP_PENDING):  # bản mới cần thư viện mới: cài khi JVoice chưa mở
        import tkinter as tk
        root = tk.Tk()
        root.title("JVoice")
        root.resizable(False, False)
        var = tk.StringVar(value="Đang cập nhật thư viện cho bản mới (có thể mất vài phút)...")
        tk.Label(root, textvariable=var, font=("Segoe UI", 11), padx=30, pady=20).pack()
        root.eval("tk::PlaceWindow . center")
        t = threading.Thread(target=install_requirements, args=(lambda m: None,), daemon=True)
        t.start()

        def poll():
            if t.is_alive():
                root.after(300, poll)
            else:
                root.destroy()
        poll()
        root.mainloop()
        t.join()
    launch_app()


if __name__ == "__main__":
    main()
