# -*- coding: utf-8 -*-
"""
JVoice - chuyển văn bản tiếng Việt thành giọng nói, MIỄN PHÍ, chạy offline trên máy.
Engine: VieNeu-TTS v3 Turbo (Apache 2.0) - https://github.com/pnnbao97/VieNeu-TTS
Có 25 giọng mẫu + clone giọng riêng từ một đoạn ghi âm 3-8 giây.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import zipfile
from xml.etree import ElementTree

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

APP_NAME = "JVoice"
# giữ thư mục dữ liệu cũ để không mất giọng clone, từ điển, cài đặt
APP_DIR = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "MyVoiceTool")


def _read_version():
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "VERSION"), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return "?"


APP_VERSION = _read_version()
VOICES_DIR = os.path.join(APP_DIR, "giong_cua_toi")
CONFIG_PATH = os.path.join(APP_DIR, "config.json")
SAMPLE_RATE = 48000
SAMPLE_TEXT = "Xin chào các bạn, đây là giọng đọc thử. Hôm nay mình sẽ chia sẻ với các bạn một câu chuyện rất thú vị."
NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


# ----------------------------------------------------------------- tiện ích
def load_config():
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_config(cfg):
    os.makedirs(APP_DIR, exist_ok=True)
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


def safe_name(name):
    name = re.sub(r'[\\/:*?"<>|]+', "_", name).strip()
    return name[:80] or "voice"


def read_docx(path):
    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    with zipfile.ZipFile(path) as z:
        root = ElementTree.fromstring(z.read("word/document.xml"))
    return "\n".join("".join(t.text or "" for t in p.iter(ns + "t")) for p in root.iter(ns + "p"))


def read_text_file(path):
    if path.lower().endswith(".docx"):
        return read_docx(path)
    with open(path, "rb") as f:
        raw = f.read()
    for enc in ("utf-8-sig", "utf-16", "cp1258"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1")


def ffmpeg_exe():
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001
        return shutil.which("ffmpeg")


def run_ffmpeg(args):
    exe = ffmpeg_exe()
    if not exe:
        raise RuntimeError("Không tìm thấy ffmpeg. Hãy chạy lại CAI_DAT.bat.")
    p = subprocess.run([exe, "-hide_banner", "-loglevel", "error", "-y", *args],
                       capture_output=True, creationflags=NO_WINDOW)
    if p.returncode != 0:
        raise RuntimeError("ffmpeg lỗi: " + p.stderr.decode("utf-8", "replace")[-500:])


def audio_duration(path):
    """Thời lượng (giây) của file bất kỳ, dùng ffmpeg để đọc."""
    exe = ffmpeg_exe()
    p = subprocess.run([exe, "-hide_banner", "-i", path], capture_output=True, creationflags=NO_WINDOW)
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", p.stderr.decode("utf-8", "replace"))
    if not m:
        return 0.0
    h, mi, s = m.groups()
    return int(h) * 3600 + int(mi) * 60 + float(s)


def save_audio(wav, path, speed=1.0):
    """Lưu numpy float32 48kHz ra mp3/wav, có chỉnh tốc độ (giữ nguyên cao độ)."""
    import soundfile as sf
    tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
    tmp.close()
    try:
        sf.write(tmp.name, wav, SAMPLE_RATE)
        args = ["-i", tmp.name]
        if abs(speed - 1.0) > 0.01:
            args += ["-filter:a", f"atempo={speed:.2f}"]
        if path.lower().endswith(".mp3"):
            args += ["-codec:a", "libmp3lame", "-b:a", "192k"]
        run_ffmpeg(args + [path])
    finally:
        os.remove(tmp.name)


def split_paragraphs(text):
    return [p.strip() for p in re.split(r"\n\s*\n", text.strip()) if p.strip()]


def split_sentences(paragraph, max_chars=220):
    """Chia một đoạn thành các câu (gộp câu ngắn, tối đa ~max_chars ký tự mỗi phần)."""
    sents = [x.strip() for x in re.split(r"(?<=[.!?…])\s+|\n+", paragraph) if x.strip()]
    out, cur = [], ""
    for x in sents:
        if cur and (len(cur) >= 60 or len(cur) + 1 + len(x) > max_chars):  # chỉ gộp câu rất ngắn
            out.append(cur)
            cur = x
        else:
            cur = (cur + " " + x).strip()
    if cur:
        out.append(cur)
    return out


def count_syllables(text):
    return len(re.findall(r"\w+", text)) or 1


def check_take(wav, text):
    """Đánh giá nhanh 1 lần đọc: trả về (điểm lệch, mô tả). Điểm 0 = bình thường.
    Tiếng Việt đọc thường ~3-6 tiếng/giây; lệch nhiều là dấu hiệu vấp, lặp, nuốt chữ."""
    import numpy as np
    dur = len(wav) / SAMPLE_RATE
    syl = count_syllables(text)
    lo, hi = syl * 0.13 + 0.3, syl * 0.33 + 1.0
    if dur > hi:
        return dur / hi - 1, "dài bất thường (có thể lặp/vấp)"
    if dur < lo:
        return lo / max(dur, 0.01) - 1, "ngắn bất thường (có thể nuốt chữ)"
    # khoảng lặng quá dài ở giữa câu
    frame = int(SAMPLE_RATE * 0.05)
    n = len(wav) // frame
    if n > 4:
        rms = np.sqrt((np.asarray(wav[: n * frame], dtype=np.float32).reshape(n, frame) ** 2).mean(axis=1))
        quiet = rms < max(1e-4, rms.max() * 0.02)
        run = longest = 0
        for q in quiet[2:-2]:
            run = run + 1 if q else 0
            longest = max(longest, run)
        if longest * 0.05 > 1.6:
            return longest * 0.05 - 1.6, "ngắt quãng giữa câu"
    return 0.0, ""


def apply_dictionary(text, entries):
    """Thay từ theo từ điển cách đọc (không phân biệt hoa thường, khớp nguyên từ)."""
    for src, dst in entries:
        if src:
            text = re.sub(r"(?<!\w)" + re.escape(src) + r"(?!\w)", dst, text, flags=re.IGNORECASE)
    return text


def parse_dictionary(raw):
    entries = []
    for line in raw.splitlines():
        if "=>" in line:
            a, b = line.split("=>", 1)
        elif "=" in line:
            a, b = line.split("=", 1)
        else:
            continue
        if a.strip():
            entries.append((a.strip(), b.strip()))
    return entries


# ----------------------------------------------------------------- engine
class Engine:
    """Bọc VieNeu-TTS: nạp model một lần, quản lý giọng mẫu + giọng của tôi."""

    def __init__(self):
        self.tts = None
        self.lock = threading.Lock()
        self.my_voices = {}  # tên -> dict(speaker_emb, codes)

    def load(self, precision="fp32"):
        from vieneu import Vieneu
        self.tts = Vieneu(precision=precision)
        self.load_my_voices()

    def preset_names(self):
        return [vid for _label, vid in self.tts.list_preset_voices()]

    def load_my_voices(self):
        import numpy as np
        self.my_voices = {}
        os.makedirs(VOICES_DIR, exist_ok=True)
        for f in sorted(os.listdir(VOICES_DIR)):
            if f.endswith(".npz"):
                d = np.load(os.path.join(VOICES_DIR, f), allow_pickle=False)
                codes = d["codes"] if "codes" in d.files and d["codes"].size else None
                self.my_voices[f[:-4]] = {"speaker_emb": d["speaker_emb"], "codes": codes}

    def create_voice(self, name, src_path, start, length, denoise):
        """Cắt đoạn [start, start+length] từ file ghi âm → lọc ồn → lưu giọng."""
        import numpy as np
        os.makedirs(VOICES_DIR, exist_ok=True)
        ref = os.path.join(VOICES_DIR, safe_name(name) + "_mau.wav")
        run_ffmpeg(["-ss", f"{start:.2f}", "-t", f"{length:.2f}", "-i", src_path,
                    "-ac", "1", "-ar", "44100", "-af", "highpass=f=70,loudnorm=I=-18:TP=-2", ref])
        with self.lock:
            emb, codes = self.tts.encode_reference(ref, denoise=denoise)
        np.savez(os.path.join(VOICES_DIR, safe_name(name) + ".npz"),
                 speaker_emb=np.asarray(emb, dtype=np.float32),
                 codes=np.asarray(codes if codes is not None else [], dtype=np.int64))
        self.my_voices[safe_name(name)] = {"speaker_emb": np.asarray(emb, dtype=np.float32), "codes": codes}
        return safe_name(name)

    def delete_voice(self, name):
        for suffix in (".npz", "_mau.wav"):
            p = os.path.join(VOICES_DIR, name + suffix)
            if os.path.exists(p):
                os.remove(p)
        self.my_voices.pop(name, None)

    def speak(self, text, voice, temperature):
        v = self.my_voices.get(voice, voice)  # giọng của tôi → dict, giọng mẫu → tên
        with self.lock:
            return self.tts.infer(text, voice=v, temperature=temperature)

    def speak_checked(self, text, voice, temperature, retries=2):
        """Đọc, tự kiểm tra; nếu nghi lỗi thì đọc lại (biểu cảm giảm dần) và giữ bản tốt nhất.
        Trả về (wav, cảnh_báo) - cảnh_báo rỗng nếu ổn."""
        best = None
        for i in range(retries + 1):
            wav = self.speak(text, voice, max(0.3, temperature - 0.15 * i))
            score, why = check_take(wav, text)
            if best is None or score < best[0]:
                best = (score, wav, why)
            if score == 0:
                break
        return best[1], best[2]


# ----------------------------------------------------------------- giao diện
MY_PREFIX = "★ "


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"{APP_NAME} v{APP_VERSION}  (miễn phí, chạy offline)")
        self.geometry("1150x740")
        self.minsize(760, 460)
        self.cfg = load_config()
        if not self.cfg.get("tuned_hai_dang"):  # cài đặt đã thử nghiệm cho giọng Hải Đăng
            self.cfg.update({"tuned_hai_dang": 1, "temperature": 0.6})
            self.cfg.setdefault("voice", "Hải Đăng")
        self.engine = Engine()
        self.busy = False
        self.ready = False

        style = ttk.Style(self)
        try:
            style.theme_use("vista" if sys.platform == "win32" else "clam")
        except tk.TclError:
            pass
        style.configure("Big.TButton", font=("Segoe UI", 12, "bold"), padding=8)

        # thanh trạng thái + tiến trình luôn nằm dưới cùng, không bị khuất khi thu nhỏ cửa sổ
        bottom_bar = ttk.Frame(self)
        bottom_bar.pack(side="bottom", fill="x", padx=8, pady=(0, 6))
        self.progress = ttk.Progressbar(bottom_bar, mode="determinate")
        self.progress.pack(fill="x")
        self.status = tk.StringVar(value="Đang nạp model giọng nói (lần đầu sẽ tải về khoảng vài trăm MB, chờ chút)...")
        ttk.Label(bottom_bar, textvariable=self.status, anchor="w").pack(fill="x", pady=(2, 0))
        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=8, pady=8)
        self.tab_tts = ttk.Frame(nb)
        self.tab_clone = ttk.Frame(nb)
        self.tab_fix = ttk.Frame(nb)
        self.tab_dict = ttk.Frame(nb)
        nb.add(self.tab_tts, text="  Chuyển văn bản thành giọng  ")
        nb.add(self.tab_fix, text="  Sửa câu đọc lỗi  ")
        nb.add(self.tab_clone, text="  Tạo giọng của tôi (clone)  ")
        nb.add(self.tab_dict, text="  Từ điển cách đọc  ")
        self.nb = nb
        self.job = None  # kết quả lần chuyển đổi gần nhất, để sửa từng câu
        self._build_tts_tab()
        self._build_fix_tab()
        self._build_clone_tab()
        self._build_dict_tab()

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._set_buttons(False)
        threading.Thread(target=self._load_engine, daemon=True).start()

    # ---------- nạp model
    def _load_engine(self):
        try:
            self.engine.load(self.cfg.get("precision", "fp32"))
            self.after(0, self._engine_ready)
        except ModuleNotFoundError:
            traceback.print_exc()
            self.after(0, self._load_failed, "Chưa cài xong thư viện. Hãy chạy CAI_DAT.bat, chờ báo \"Xong\" rồi mở lại tool.")
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            self.after(0, self._load_failed, f"Không nạp được model:\n{e}\n\n"
                       "Kiểm tra mạng (lần đầu cần tải model), chạy lại CAI_DAT.bat rồi mở lại tool.")

    def _load_failed(self, msg):
        self.status.set(msg.replace("\n", " "))
        messagebox.showerror(APP_NAME, msg)

    def _engine_ready(self):
        self.ready = True
        self.refresh_voices()
        self._set_buttons(True)
        self.status.set("Sẵn sàng. Dán văn bản, chọn giọng rồi bấm CHUYỂN ĐỔI.")

    def refresh_voices(self, select=None):
        mine = [MY_PREFIX + n for n in self.engine.my_voices]
        values = mine + self.engine.preset_names()
        self.voice_combo["values"] = values
        self.my_list.delete(0, "end")
        for n in self.engine.my_voices:
            self.my_list.insert("end", n)
        want = select or self.cfg.get("voice")
        self.voice_var.set(want if want in values else (values[0] if values else ""))

    # ---------- tab chuyển văn bản
    def _build_tts_tab(self):
        root = self.tab_tts
        right = ttk.Frame(root)  # khung giọng đọc luôn giữ chỗ, ô văn bản co lại khi cửa sổ hẹp
        right.pack(side="right", fill="y", padx=(4, 8), pady=8)
        left = ttk.Frame(root)
        left.pack(side="left", fill="both", expand=True, padx=(8, 4), pady=8)

        bar = ttk.Frame(left)
        bar.pack(fill="x")
        ttk.Label(bar, text="Văn bản", font=("Segoe UI", 10, "bold")).pack(side="left")
        ttk.Button(bar, text="Xóa", command=lambda: self.text.delete("1.0", "end")).pack(side="right")
        ttk.Button(bar, text="Nhập từ file (txt, docx)", command=self.import_text).pack(side="right", padx=4)

        bottom = ttk.Frame(left)  # các nút ở dưới được ưu tiên chỗ, ô văn bản co lại khi cửa sổ nhỏ
        bottom.pack(side="bottom", fill="x")
        frame = ttk.Frame(left)
        frame.pack(fill="both", expand=True, pady=4)
        self.text = tk.Text(frame, wrap="word", font=("Segoe UI", 11), undo=True)
        sb = ttk.Scrollbar(frame, command=self.text.yview)
        self.text.config(yscrollcommand=sb.set)
        self.text.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.text.bind("<<Modified>>", self._on_text_change)
        self.char_count = tk.StringVar(value="0 ký tự")
        ttk.Label(bottom, textvariable=self.char_count).pack(anchor="w")

        out = ttk.Frame(bottom)
        out.pack(fill="x", pady=(6, 0))
        ttk.Label(out, text="Thư mục lưu:").pack(side="left")
        onedrive_voice = os.path.join(os.path.expanduser("~"), "OneDrive", "Tài liệu", "voice")
        default_out = self.cfg.get("output_dir") or (
            onedrive_voice if os.path.isdir(onedrive_voice)
            else os.path.join(os.path.expanduser("~"), "Documents", "voice"))
        self.output_dir = tk.StringVar(value=default_out)
        ttk.Entry(out, textvariable=self.output_dir).pack(side="left", fill="x", expand=True, padx=4)
        ttk.Button(out, text="Chọn...", command=self.pick_output).pack(side="left")

        row = ttk.Frame(bottom)
        row.pack(fill="x", pady=4)
        ttk.Label(row, text="Tên file (để trống = tự đặt):").pack(side="left")
        self.file_name = tk.StringVar()
        ttk.Entry(row, textvariable=self.file_name).pack(side="left", fill="x", expand=True, padx=4)
        self.fmt = tk.StringVar(value=self.cfg.get("format", "mp3"))
        ttk.Combobox(row, textvariable=self.fmt, values=["mp3", "wav"], width=5, state="readonly").pack(side="left")

        self.split_files = tk.BooleanVar(value=False)
        ttk.Checkbutton(bottom, text="Mỗi đoạn (cách nhau 1 dòng trống) thành một file riêng",
                        variable=self.split_files).pack(anchor="w")
        self.auto_fix = tk.BooleanVar(value=self.cfg.get("auto_fix", True))
        ttk.Checkbutton(bottom, text="Tự phát hiện câu đọc lỗi và đọc lại (chậm hơn một chút)",
                        variable=self.auto_fix).pack(anchor="w")

        btns = ttk.Frame(bottom)
        btns.pack(fill="x", pady=(6, 0))
        self.convert_btn = ttk.Button(btns, text="CHUYỂN ĐỔI", style="Big.TButton", command=self.convert)
        self.convert_btn.pack(side="left", fill="x", expand=True)
        ttk.Button(btns, text="Mở thư mục", command=self.open_output).pack(side="left", padx=6)

        box = ttk.LabelFrame(right, text="Giọng đọc")
        box.pack(fill="x")
        self.voice_var = tk.StringVar()
        self.voice_combo = ttk.Combobox(box, textvariable=self.voice_var, state="readonly", width=34)
        self.voice_combo.pack(fill="x", padx=8, pady=(8, 4))
        ttk.Label(box, text="★ = giọng bạn tự tạo. Còn lại là giọng mẫu.", foreground="#666").pack(anchor="w", padx=8)
        self.preview_btn = ttk.Button(box, text="▶ Nghe thử giọng này", command=self.preview)
        self.preview_btn.pack(fill="x", padx=8, pady=8)

        sbox = ttk.LabelFrame(right, text="Cài đặt")
        sbox.pack(fill="x", pady=8)
        self.speed = self._slider(sbox, "Tốc độ đọc", 0.7, 1.4, self.cfg.get("speed", 1.0))
        self.temperature = self._slider(sbox, "Biểu cảm (thấp = đều, ổn định)", 0.3, 1.0,
                                        self.cfg.get("temperature", 0.6))
        ttk.Label(right, foreground="#666", justify="left", text=(
            "Mẹo:\n"
            "• Chèn [cười], [thở dài], [hắng giọng]\n  vào văn bản để thêm cảm xúc.\n"
            "• Nếu đọc lỗi/lặp chữ, giảm Biểu cảm\n  xuống khoảng 0.5–0.6.\n"
            "• Văn bản dài sẽ tự chia nhỏ để đọc.")).pack(anchor="w", pady=6)

    def _slider(self, parent, label, lo, hi, value):
        var = tk.DoubleVar(value=value)
        row = ttk.Frame(parent)
        row.pack(fill="x", padx=8, pady=(6, 0))
        ttk.Label(row, text=label).pack(side="left")
        val = ttk.Label(row, width=5, anchor="e")
        val.pack(side="right")
        upd = lambda *_: val.config(text=f"{var.get():.2f}")
        var.trace_add("write", upd)
        upd()
        ttk.Scale(parent, from_=lo, to=hi, variable=var).pack(fill="x", padx=8, pady=(0, 6))
        return var

    # ---------- tab sửa câu lỗi
    def _build_fix_tab(self):
        root = self.tab_fix
        ttk.Label(root, justify="left", text=(
            "Sau khi CHUYỂN ĐỔI, mọi câu hiện ở đây. Câu có dấu ⚠ là câu tool nghi bị lỗi.\n"
            "Bấm đúp một câu để nghe. Câu nào vấp thì bấm \"Đọc lại câu này\" (mỗi lần đọc ra một kiểu khác),\n"
            "hoặc sửa chữ (vd. viết số thành chữ, tách câu dài) rồi đọc lại. Xong bấm LƯU LẠI FILE.")
                  ).pack(anchor="w", padx=12, pady=10)
        body = ttk.Frame(root)
        body.pack(fill="both", expand=True, padx=12)
        self.seg_list = tk.Listbox(body, font=("Segoe UI", 10), activestyle="dotbox")
        sb = ttk.Scrollbar(body, command=self.seg_list.yview)
        self.seg_list.config(yscrollcommand=sb.set)
        self.seg_list.pack(side="left", fill="both", expand=True)
        sb.pack(side="left", fill="y")
        self.seg_list.bind("<Double-Button-1>", lambda _e: self.play_segment())
        side = ttk.Frame(body)
        side.pack(side="left", fill="y", padx=(8, 0))
        ttk.Button(side, text="▶ Nghe câu này", command=self.play_segment).pack(fill="x")
        self.redo_btn = ttk.Button(side, text="↻ Đọc lại câu này", command=self.redo_segment)
        self.redo_btn.pack(fill="x", pady=6)
        self.edit_btn = ttk.Button(side, text="✎ Sửa chữ rồi đọc lại", command=self.edit_segment)
        self.edit_btn.pack(fill="x")
        ttk.Button(side, text="Chuyển tới câu ⚠ tiếp theo", command=self.next_flagged).pack(fill="x", pady=6)
        self.save_btn = ttk.Button(side, text="LƯU LẠI FILE", style="Big.TButton", command=self.save_job)
        self.save_btn.pack(fill="x", pady=(20, 0))
        self.fix_info = tk.StringVar(value="Chưa có kết quả. Hãy chuyển đổi ở tab đầu.")
        ttk.Label(root, textvariable=self.fix_info, foreground="#666").pack(anchor="w", padx=12, pady=8)

    # ---------- tab từ điển
    def _build_dict_tab(self):
        root = self.tab_dict
        ttk.Label(root, justify="left", text=(
            "Từ nào tool đọc sai thì thêm vào đây, mỗi dòng một từ theo dạng:  chữ gốc => cách đọc\n"
            "Tool sẽ tự thay trước khi đọc (không đổi văn bản của bạn). Ví dụ:")).pack(anchor="w", padx=12, pady=(10, 0))
        ttk.Label(root, foreground="#666", justify="left", text=(
            "AI => ây ai\nYouTube => diu túp\nTP.HCM => thành phố Hồ Chí Minh\nk => nghìn")).pack(anchor="w", padx=24, pady=4)
        self.dict_text = tk.Text(root, font=("Consolas", 11), height=18)
        self.dict_text.pack(fill="both", expand=True, padx=12, pady=6)
        self.dict_text.insert("1.0", self.cfg.get("dictionary", "AI => ây ai\nYouTube => diu túp\n"))
        ttk.Button(root, text="Lưu từ điển", command=self.remember).pack(anchor="e", padx=12, pady=(0, 10))

    def dictionary(self):
        return parse_dictionary(self.dict_text.get("1.0", "end-1c"))

    # ---------- tab tạo giọng
    def _build_clone_tab(self):
        root = self.tab_clone
        ttk.Label(root, justify="left", text=(
            "Tạo giọng riêng từ file ghi âm (mp3, wav, m4a, mp4...). Tool chỉ cần 3–8 giây giọng nói rõ ràng.\n"
            "• Chọn đoạn nói liền mạch, không nhạc nền, không người khác chen vào. Tool sẽ tự lọc ồn.\n"
            "• Giọng sẽ bắt chước cả cách đọc của đoạn mẫu, nên chọn đoạn đọc đúng kiểu bạn muốn.\n"
            "• Chỉ clone giọng của bạn hoặc người đã đồng ý.")).pack(anchor="w", padx=12, pady=12)

        form = ttk.Frame(root)
        form.pack(fill="x", padx=12)
        ttk.Label(form, text="File ghi âm:").grid(row=0, column=0, sticky="w", pady=4)
        self.src_path = tk.StringVar()
        ttk.Entry(form, textvariable=self.src_path, width=70).grid(row=0, column=1, sticky="we", padx=4)
        ttk.Button(form, text="Chọn...", command=self.pick_source).grid(row=0, column=2)
        self.src_info = tk.StringVar()
        ttk.Label(form, textvariable=self.src_info, foreground="#666").grid(row=1, column=1, sticky="w")

        ttk.Label(form, text="Bắt đầu từ giây:").grid(row=2, column=0, sticky="w", pady=4)
        self.start_sec = tk.DoubleVar(value=0.0)
        ttk.Spinbox(form, from_=0, to=36000, increment=0.5, textvariable=self.start_sec, width=10
                    ).grid(row=2, column=1, sticky="w", padx=4)
        ttk.Label(form, text="Độ dài đoạn mẫu (giây):").grid(row=3, column=0, sticky="w", pady=4)
        self.len_sec = tk.DoubleVar(value=8.0)
        ttk.Spinbox(form, from_=3, to=8, increment=0.5, textvariable=self.len_sec, width=10
                    ).grid(row=3, column=1, sticky="w", padx=4)
        ttk.Label(form, text="Tên giọng:").grid(row=4, column=0, sticky="w", pady=4)
        self.clone_name = tk.StringVar(value="Giọng của tôi")
        ttk.Entry(form, textvariable=self.clone_name, width=40).grid(row=4, column=1, sticky="w", padx=4)
        self.denoise = tk.BooleanVar(value=True)
        ttk.Checkbutton(form, text="Lọc tiếng ồn (nên bật)", variable=self.denoise).grid(
            row=5, column=1, sticky="w", padx=4, pady=4)
        form.columnconfigure(1, weight=1)

        bb = ttk.Frame(root)
        bb.pack(fill="x", padx=12, pady=8)
        self.listen_clip_btn = ttk.Button(bb, text="▶ Nghe đoạn mẫu đã cắt", command=self.listen_clip)
        self.listen_clip_btn.pack(side="left")
        self.clone_btn = ttk.Button(bb, text="TẠO GIỌNG", style="Big.TButton", command=self.create_voice)
        self.clone_btn.pack(side="left", fill="x", expand=True, padx=8)

        mbox = ttk.LabelFrame(root, text="Giọng của tôi")
        mbox.pack(fill="both", expand=True, padx=12, pady=8)
        self.my_list = tk.Listbox(mbox, height=6)
        self.my_list.pack(side="left", fill="both", expand=True, padx=8, pady=8)
        side = ttk.Frame(mbox)
        side.pack(side="right", fill="y", padx=8, pady=8)
        ttk.Button(side, text="Dùng giọng này", command=self.use_selected).pack(fill="x")
        ttk.Button(side, text="Xóa giọng", command=self.delete_selected).pack(fill="x", pady=6)

    # ---------- hành động
    def _set_buttons(self, on):
        for b in (self.convert_btn, self.clone_btn, self.preview_btn, self.redo_btn, self.edit_btn, self.save_btn):
            b.state(["!disabled"] if on else ["disabled"])

    def _on_text_change(self, _e=None):
        self.char_count.set(f"{len(self.text.get('1.0', 'end-1c')):,} ký tự")
        self.text.edit_modified(False)

    def import_text(self):
        path = filedialog.askopenfilename(filetypes=[("Văn bản", "*.txt *.docx"), ("Tất cả", "*.*")])
        if not path:
            return
        try:
            self.text.delete("1.0", "end")
            self.text.insert("1.0", read_text_file(path))
            if not self.file_name.get().strip():
                self.file_name.set(os.path.splitext(os.path.basename(path))[0])
        except Exception as e:  # noqa: BLE001
            messagebox.showerror(APP_NAME, f"Không đọc được file:\n{e}")

    def pick_output(self):
        d = filedialog.askdirectory(initialdir=self.output_dir.get() or None)
        if d:
            self.output_dir.set(d)

    def open_output(self):
        d = self.output_dir.get()
        os.makedirs(d, exist_ok=True)
        if sys.platform == "win32":
            os.startfile(d)  # noqa: S606

    def current_voice(self):
        v = self.voice_var.get()
        return v[len(MY_PREFIX):] if v.startswith(MY_PREFIX) else v

    def remember(self):
        self.cfg.update({
            "voice": self.voice_var.get(), "output_dir": self.output_dir.get(), "format": self.fmt.get(),
            "speed": round(self.speed.get(), 2), "temperature": round(self.temperature.get(), 2),
            "auto_fix": bool(self.auto_fix.get()), "dictionary": self.dict_text.get("1.0", "end-1c"),
        })
        save_config(self.cfg)

    def convert(self):
        if self.busy or not self.ready:
            return
        text = self.text.get("1.0", "end-1c").strip()
        if not text:
            messagebox.showwarning(APP_NAME, "Bạn chưa dán văn bản.")
            return
        self.remember()
        voice, temp, speed, ext = self.current_voice(), self.temperature.get(), self.speed.get(), self.fmt.get()
        auto, words = self.auto_fix.get(), self.dictionary()
        out_dir = self.output_dir.get()
        base = safe_name(self.file_name.get().strip() or time.strftime("voice_%Y%m%d_%H%M%S"))
        paras = split_paragraphs(text)
        groups = [[p] for p in paras] if self.split_files.get() else [paras]
        # mỗi câu: {file, para_end, text, wav, warn}
        segs = []
        for fi, group in enumerate(groups):
            for para in group:
                sents = split_sentences(para)
                for k, sent in enumerate(sents):
                    segs.append({"file": fi, "para_end": k == len(sents) - 1, "text": sent, "wav": None, "warn": ""})
        names = [f"{base}_{i:03d}" for i in range(1, len(groups) + 1)] if len(groups) > 1 else [base]
        paths = []
        for name in names:
            path = os.path.join(out_dir, f"{name}.{ext}")
            n = 2
            while os.path.exists(path):
                path = os.path.join(out_dir, f"{name} ({n}).{ext}")
                n += 1
            paths.append(path)
        self.progress.config(maximum=len(segs), value=0)
        job = {"segs": segs, "paths": paths, "voice": voice, "temp": temp, "speed": speed, "words": words}

        def work():
            os.makedirs(out_dir, exist_ok=True)
            t0 = time.time()
            for i, sg in enumerate(segs, 1):
                self.after(0, self.status.set, f"Đang đọc câu {i}/{len(segs)}... ({int(time.time() - t0)} giây)")
                spoken = apply_dictionary(sg["text"], words)
                if auto:
                    sg["wav"], sg["warn"] = self.engine.speak_checked(spoken, voice, temp)
                else:
                    sg["wav"] = self.engine.speak(spoken, voice, temp)
                self.after(0, self.progress.config, {"value": i})
            self.write_job(job)
            return time.time() - t0

        def done(secs):
            self.job = job
            self.refresh_segments()
            bad = sum(1 for sg in segs if sg["warn"])
            msg = f"Xong trong {secs:.0f} giây! Đã lưu {len(paths)} file: {paths[-1]}"
            if bad:
                msg += f"  |  Còn {bad} câu nghi lỗi, xem tab Sửa câu đọc lỗi."
            self.status.set(msg)
            if len(paths) == 1:
                extra = f"\n\nCó {bad} câu tool nghi bị lỗi, bạn có thể nghe lại ở tab \"Sửa câu đọc lỗi\"." if bad else ""
                if messagebox.askyesno(APP_NAME, f"Đã tạo xong:\n{paths[0]}{extra}\n\nNghe thử luôn?") \
                        and sys.platform == "win32":
                    os.startfile(paths[0])  # noqa: S606
            else:
                messagebox.showinfo(APP_NAME, f"Đã tạo {len(paths)} file trong:\n{out_dir}")

        self.run_bg(work, done, "Đang chuyển đổi...")

    def write_job(self, job):
        """Ghép các câu (nghỉ ngắn giữa câu, dài hơn giữa đoạn) và ghi ra file."""
        import numpy as np
        short = np.zeros(int(SAMPLE_RATE * 0.25), dtype=np.float32)
        long_ = np.zeros(int(SAMPLE_RATE * 0.5), dtype=np.float32)
        for fi, path in enumerate(job["paths"]):
            parts = []
            for sg in job["segs"]:
                if sg["file"] == fi and sg["wav"] is not None:
                    parts += [np.asarray(sg["wav"], dtype=np.float32), long_ if sg["para_end"] else short]
            if parts:
                save_audio(np.concatenate(parts[:-1]), path, job["speed"])

    # ---------- sửa từng câu
    def refresh_segments(self, keep=None):
        self.seg_list.delete(0, "end")
        if not self.job:
            return
        for i, sg in enumerate(self.job["segs"], 1):
            mark = "⚠ " if sg["warn"] else "   "
            txt = sg["text"] if len(sg["text"]) < 140 else sg["text"][:137] + "..."
            self.seg_list.insert("end", f"{mark}{i:>3}. {txt}")
            if sg["warn"]:
                self.seg_list.itemconfig(i - 1, foreground="#c0392b")
        bad = sum(1 for sg in self.job["segs"] if sg["warn"])
        self.fix_info.set(f"{len(self.job['segs'])} câu, {bad} câu nghi lỗi. File: " + ", ".join(
            os.path.basename(p) for p in self.job["paths"]))
        if keep is not None:
            self.seg_list.selection_set(keep)
            self.seg_list.see(keep)

    def _seg_index(self):
        sel = self.seg_list.curselection()
        if not self.job or not sel:
            messagebox.showinfo(APP_NAME, "Chọn một câu trong danh sách trước.")
            return None
        return sel[0]

    def play_segment(self):
        i = self._seg_index()
        if i is None:
            return
        path = os.path.join(tempfile.gettempdir(), f"voicetool_cau_{i}.wav")
        try:
            save_audio(self.job["segs"][i]["wav"], path, self.job["speed"])
            if sys.platform == "win32":
                os.startfile(path)  # noqa: S606
        except Exception as e:  # noqa: BLE001
            messagebox.showerror(APP_NAME, str(e))

    def _redo(self, i, new_text=None):
        job = self.job
        sg = job["segs"][i]
        if new_text is not None:
            sg["text"] = new_text
        voice, temp, words = job["voice"], self.temperature.get(), self.dictionary()

        def work():
            spoken = apply_dictionary(sg["text"], words)
            return self.engine.speak_checked(spoken, voice, temp)

        def done(res):
            sg["wav"], sg["warn"] = res
            self.refresh_segments(keep=i)
            self.status.set(f"Đã đọc lại câu {i + 1}. Nghe thử, ưng rồi bấm LƯU LẠI FILE.")
            self.play_segment()

        self.run_bg(work, done, f"Đang đọc lại câu {i + 1}...")

    def redo_segment(self):
        i = self._seg_index()
        if i is not None and not self.busy:
            self._redo(i)

    def edit_segment(self):
        i = self._seg_index()
        if i is None or self.busy:
            return
        win = tk.Toplevel(self)
        win.title(f"Sửa câu {i + 1}")
        win.geometry("700x220")
        box = tk.Text(win, wrap="word", font=("Segoe UI", 11), height=6)
        box.pack(fill="both", expand=True, padx=10, pady=10)
        box.insert("1.0", self.job["segs"][i]["text"])

        def ok():
            t = box.get("1.0", "end-1c").strip()
            win.destroy()
            if t:
                self._redo(i, t)

        ttk.Button(win, text="Đọc lại với chữ mới", command=ok).pack(pady=(0, 10))
        win.transient(self)
        win.grab_set()

    def next_flagged(self):
        if not self.job:
            return
        sel = self.seg_list.curselection()
        start = sel[0] + 1 if sel else 0
        segs = self.job["segs"]
        for k in list(range(start, len(segs))) + list(range(0, start)):
            if segs[k]["warn"]:
                self.seg_list.selection_clear(0, "end")
                self.seg_list.selection_set(k)
                self.seg_list.see(k)
                self.status.set(f"Câu {k + 1}: {segs[k]['warn']}")
                return
        self.status.set("Không còn câu nào bị đánh dấu lỗi.")

    def save_job(self):
        if not self.job or self.busy:
            return
        job = self.job

        def work():
            self.write_job(job)
            return job["paths"]

        def done(paths):
            self.status.set("Đã lưu lại: " + ", ".join(paths))
            if len(paths) == 1 and messagebox.askyesno(APP_NAME, f"Đã lưu lại:\n{paths[0]}\n\nNghe thử?") \
                    and sys.platform == "win32":
                os.startfile(paths[0])  # noqa: S606

        self.run_bg(work, done, "Đang lưu lại file...")

    def preview(self):
        if self.busy or not self.ready:
            return
        voice, temp, speed = self.current_voice(), self.temperature.get(), self.speed.get()

        def work():
            path = os.path.join(tempfile.gettempdir(), "voicetool_preview.wav")
            save_audio(self.engine.speak_checked(SAMPLE_TEXT, voice, temp)[0], path, speed)
            return path

        def done(path):
            self.status.set("Đang phát thử.")
            if sys.platform == "win32":
                os.startfile(path)  # noqa: S606

        self.run_bg(work, done, f"Đang tạo câu đọc thử bằng giọng {voice}...")

    def pick_source(self):
        p = filedialog.askopenfilename(filetypes=[
            ("Âm thanh / video", "*.mp3 *.wav *.m4a *.aac *.ogg *.flac *.wma *.mp4 *.webm *.mov"), ("Tất cả", "*.*")])
        if p:
            self.src_path.set(p)
            if not self.clone_name.get().strip() or self.clone_name.get() == "Giọng của tôi":
                self.clone_name.set(os.path.splitext(os.path.basename(p))[0][:40])
            try:
                d = audio_duration(p)
                self.src_info.set(f"Dài {d:.1f} giây. Hãy chọn đoạn 3–8 giây nói rõ nhất.")
            except Exception:  # noqa: BLE001
                self.src_info.set("")

    def listen_clip(self):
        src = self.src_path.get().strip()
        if not os.path.isfile(src):
            messagebox.showwarning(APP_NAME, "Chọn file ghi âm trước.")
            return
        path = os.path.join(tempfile.gettempdir(), "voicetool_clip.wav")
        try:
            run_ffmpeg(["-ss", f"{self.start_sec.get():.2f}", "-t", f"{self.len_sec.get():.2f}", "-i", src,
                        "-ac", "1", "-ar", "44100", path])
            if sys.platform == "win32":
                os.startfile(path)  # noqa: S606
        except Exception as e:  # noqa: BLE001
            messagebox.showerror(APP_NAME, str(e))

    def create_voice(self):
        if self.busy or not self.ready:
            return
        src, name = self.src_path.get().strip(), self.clone_name.get().strip()
        if not os.path.isfile(src) or not name:
            messagebox.showwarning(APP_NAME, "Cần chọn file ghi âm và đặt tên giọng.")
            return
        if not messagebox.askyesno(APP_NAME, "Xác nhận: đây là giọng của bạn hoặc bạn đã được người đó đồng ý?"):
            return
        start, length, den = self.start_sec.get(), min(8.0, max(3.0, self.len_sec.get())), self.denoise.get()

        def work():
            return self.engine.create_voice(name, src, start, length, den)

        def done(saved):
            self.refresh_voices(select=MY_PREFIX + saved)
            self.remember()
            self.status.set(f"Đã tạo giọng \"{saved}\". Bấm 'Nghe thử giọng này' ở tab đầu để kiểm tra.")
            messagebox.showinfo(APP_NAME, f"Đã tạo giọng \"{saved}\"!\nGiọng đã được chọn sẵn ở tab Chuyển văn bản.")

        self.run_bg(work, done, "Đang lọc ồn và tạo giọng...")

    def _selected_my_voice(self):
        sel = self.my_list.curselection()
        return self.my_list.get(sel[0]) if sel else None

    def use_selected(self):
        n = self._selected_my_voice()
        if n:
            self.voice_var.set(MY_PREFIX + n)
            self.status.set(f"Đã chọn giọng {n}.")

    def delete_selected(self):
        n = self._selected_my_voice()
        if n and messagebox.askyesno(APP_NAME, f"Xóa giọng \"{n}\"?"):
            self.engine.delete_voice(n)
            self.refresh_voices()

    # ---------- chạy nền
    def run_bg(self, work, done, msg):
        self.busy = True
        self.status.set(msg)
        self._set_buttons(False)

        def runner():
            try:
                res = work()
                self.after(0, finish, res, None)
            except Exception as e:  # noqa: BLE001
                traceback.print_exc()
                self.after(0, finish, None, e)

        def finish(res, err):
            self.busy = False
            self._set_buttons(True)
            if err:
                self.status.set(f"Lỗi: {err}")
                messagebox.showerror(APP_NAME, str(err))
            else:
                done(res)

        threading.Thread(target=runner, daemon=True).start()

    def _on_close(self):
        try:
            self.remember()
        except Exception:  # noqa: BLE001
            pass
        self.destroy()


if __name__ == "__main__":
    if sys.stderr is None or sys.stdout is None:  # chạy bằng pythonw: ghi lỗi ra file log
        os.makedirs(APP_DIR, exist_ok=True)
        sys.stdout = sys.stderr = open(os.path.join(APP_DIR, "log.txt"), "a", encoding="utf-8", buffering=1)
    App().mainloop()
