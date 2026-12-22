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
import unicodedata
import zipfile
from xml.etree import ElementTree

import tkinter as tk
from tkinter import filedialog, messagebox

import customtkinter as ctk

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


def load_updater():
    """Nạp khoi_dong.pyw (bộ cập nhật) như một module."""
    from importlib.machinery import SourceFileLoader
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "khoi_dong.pyw")
    return SourceFileLoader("jvoice_updater", path).load_module()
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
    # không cắt ở dấu chấm nằm trong [thẻ]
    sents = [x.strip() for x in re.split(r"(?<=[.!?…])\s+(?![^\[\]\n]*\])|\n+", paragraph) if x.strip()]
    out, cur = [], ""
    for x in sents:
        if cur and not re.search(r"\w", TAG_RE.sub("", x)):  # chỉ có thẻ: gắn vào câu trước
            cur += " " + x
        elif cur and (len(cur) >= 60 or len(cur) + 1 + len(x) > max_chars):  # chỉ gộp câu rất ngắn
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
    sounds = len(SOUND_RE.findall(text))  # tiếng cười, thở dài... dài ngắn tùy lần đọc
    syl = count_syllables(SOUND_RE.sub(" ", text))
    lo, hi = syl * 0.13 + 0.3, syl * 0.33 + 1.0 + 2.0 * sounds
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
    """Thay từ theo từ điển cách đọc (khớp nguyên từ, không phân biệt hoa thường).
    Mục viết toàn chữ hoa chỉ khớp chữ hoa, để "AI" không đụng vào "ai" trong "đừng nói với ai"."""
    for src, dst in entries:
        if src:
            text = re.sub(r"(?<!\w)" + re.escape(src) + r"(?!\w)", lambda _m, d=dst: d, text,
                          flags=0 if src.isupper() else re.IGNORECASE)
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


# ----------------------------------------------------------------- thẻ biểu cảm
# Engine chỉ tạo được 3 âm: [cười], [thở dài], [hắng giọng]; thẻ khác nó đọc thành chữ.
# Vì vậy JVoice tự hiểu các cách viết khác nhau và quy về: 1 trong 3 âm đó, một khoảng lặng, hoặc bỏ qua.
TAG_RE = re.compile(r"\[[^\[\]\n]{1,60}\]|\([^()\n]{1,40}\)")
SOUND_RE = re.compile(r"\[(?:cười|thở dài|hắng giọng)\]")
_NUMBERS = {"nửa": 0.5, "một": 1, "hai": 2, "vài": 2, "ba": 3, "bốn": 4, "năm": 5}
_HOW = (r"(?: (?:khẽ|nhẹ|nhàng|lớn|to|nhỏ|khúc|khích|ha|hả|hì|hihi|haha|hehe|mỉa|mai|nhạt|buồn|gượng|gạo|khổ|khinh|bỉ|trừ|"
        r"khoái|chí|sảng|vui|vẻ|thành|tiếng|phá|lên|một|cái|hơi|hiền|ấm|áp|ngượng|ngùng|chua|chát|cay|đắng|lạnh|lùng|rộ|"
        r"giòn|tan|xòa|xoà|mệt|mỏi|nặng|nề|não|chán|nản|thất|vọng|nhõm|dài|ra|rất|thật|softly|quietly|loudly|lightly))*")
_SOUND_TAGS = [
    ("[cười]", r"(?:bật |phì |khẽ |phá lên )?cười" + _HOW
     + r"|(?:soft |light |small )?(?:laugh|chuckle|giggle)(?:s|ing)?" + _HOW),
    ("[thở dài]", r"(?:khẽ )?thở (?:dài|hắt|phào|ra)" + _HOW + r"|(?:soft |deep )?sigh(?:s|ing)?" + _HOW),
    ("[hắng giọng]", r"(?:khẽ )?(?:hắng giọng|đằng hắng|tằng hắng)" + _HOW + r"|ho (?:khẽ|nhẹ|khan)"
     r"|clear(?:s|ing)? (?:his |her )?throat"),
]
# [cười khẽ]: người dùng không muốn có tiếng cười (engine cười quá ngắn, nghe cụt) -> hiểu thẻ nhưng không tạo âm
_SILENT_TAG = r"(?:khẽ cười|cười (?:rất |hơi )?khẽ)" + _HOW
_PAUSE = (r"(?:tạm )?(?:ngừng|ngưng|dừng|nghỉ|ngắt)(?: nghỉ)?|(?:khoảng |im )?lặng|pause|silence|beat"
          r"|lấy hơi|hít(?: vào| thở)?(?: thật)?(?: sâu)?")
_PAUSE_HOW = (r"(?: (?:lại|giọng|nửa|một|hai|vài|ba|bốn|năm|nhịp|chút|lát|lúc|hơi|giây|s|sec|seconds?|ngắn|dài|lâu|rất|nhẹ|"
              r"khoảng|trong|sâu|short|long|\d+(?:[.,]\d+)?(?:s|giây)?))*")


def _plain(t):
    t = unicodedata.normalize("NFD", t.lower().replace("đ", "d"))
    return "".join(c for c in t if unicodedata.category(c) != "Mn")


def _tag_match(pattern, name):
    """Khớp cả thẻ; thẻ gõ không dấu ([cuoi khe]) thì so với mẫu bỏ dấu."""
    return re.fullmatch(_plain(pattern) if name.isascii() else pattern, name)


def _pause_seconds(name):
    """Độ dài khoảng lặng của thẻ ngừng/nghỉ, hoặc None nếu không phải thẻ đó."""
    if not _tag_match(f"(?:short |long )?(?:{_PAUSE}){_PAUSE_HOW}", name):
        return None
    words = _plain(name)
    m = re.search(r"\d+(?:[.,]\d+)?", words)
    num = float(m.group().replace(",", ".")) if m else next(
        (v for k, v in _NUMBERS.items() if re.search(rf"\b{_plain(k)}\b", words)), None)
    if re.search(r"giay|\bs\b|\ds\b|sec", words):
        return min(num or 1.0, 10.0)
    if re.search(r"\b(dai|lau|long)\b", words):
        return 1.5
    if "nhip" in words:
        return min(0.6 * (num or 1), 10.0)
    if re.search(r"\b(ngan|nhe|chut|short)\b", words):
        return 0.4
    return min(num, 10.0) if m else 0.6


def _resolve_tag(tag):
    """Thẻ -> danh sách tác dụng (chuỗi = âm của engine, số = giây lặng); None = không biết thẻ này."""
    name = " ".join(unicodedata.normalize("NFC", tag[1:-1]).lower().strip(" .…!").split())

    def one(n):  # 0 = hiểu thẻ nhưng cố ý không tạo âm
        if _tag_match(_SILENT_TAG, n):
            return 0
        for sound, pattern in _SOUND_TAGS:
            if _tag_match(pattern, n):
                return sound
        return _pause_seconds(n)

    whole = one(name)
    if whole is not None:
        return [whole] if whole else []
    parts = [one(n) for n in re.split(r"\s*[,;/+]\s*|\s+(?:rồi|và)\s+", name) if n]  # [cười khẽ, ngừng một nhịp]
    return [p for p in parts if p] if parts and None not in parts else None


def parse_tags(text):
    """Tách văn bản theo thẻ biểu cảm. Trả về (phần, thẻ bỏ qua): mỗi phần là chuỗi để đọc hoặc số giây lặng.
    Thẻ [ngoặc vuông] không hiểu thì không đọc lên; (ngoặc tròn) và số như [1] thì giữ nguyên là văn bản."""
    parts, buf, skipped, pos = [], "", [], 0

    def flush():
        nonlocal buf
        t = re.sub(r"\s+([,.!?;:…])", r"\1", " ".join(buf.split()))
        if re.search(r"\w", t):
            parts.append(t)
        buf = ""

    for m in TAG_RE.finditer(text):
        tag = m.group()
        effects = _resolve_tag(tag)
        if effects is None and (tag[0] == "(" or not re.search(r"[^\W\d_]", tag)):
            continue
        buf += text[pos:m.start()]
        pos = m.end()
        if effects is None:
            skipped.append(tag)
        buf += " "
        for e in effects or []:
            if isinstance(e, str):
                buf += f" {e} "
            else:
                flush()
                parts.append(e)
    buf += text[pos:]
    flush()
    return parts, skipped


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

    def speak_tagged(self, text, voice, temperature, words=(), checked=True):
        """Đọc một câu có thể chứa thẻ biểu cảm; thẻ ngừng/nghỉ thành khoảng lặng thật.
        Trả về (wav, cảnh_báo)."""
        import numpy as np
        wavs, warns = [], []
        for part in parse_tags(text)[0]:
            if not isinstance(part, str):
                wavs.append(np.zeros(int(SAMPLE_RATE * part), dtype=np.float32))
                continue
            # từ điển không được đụng vào thẻ
            spoken = "".join(x if SOUND_RE.fullmatch(x) else apply_dictionary(x, words)
                             for x in re.split(f"({SOUND_RE.pattern})", part))
            wav, why = (self.speak_checked(spoken, voice, temperature) if checked
                        else (self.speak(spoken, voice, temperature), ""))
            wavs.append(np.asarray(wav, dtype=np.float32))
            if why:
                warns.append(why)
        if not wavs:  # câu chỉ có thẻ không hỗ trợ
            return np.zeros(int(SAMPLE_RATE * 0.05), dtype=np.float32), ""
        return np.concatenate(wavs), "; ".join(dict.fromkeys(warns))


# ----------------------------------------------------------------- giao diện (Studio tối)
MY_PREFIX = "★ "
FONT = "Segoe UI" if sys.platform == "win32" else "Inter"
C = {
    "bg": "#0f1117", "side": "#151823", "card": "#171b27", "line": "#242a3b", "field": "#11141d",
    "btn": "#242a3b", "btn_hover": "#2f3650", "nav_on": "#262b40", "text": "#e6e8ef", "soft": "#c9cfdd",
    "muted": "#7d869c", "accent": "#8b5cf6", "accent_hover": "#7c3aed", "accent2": "#22d3ee",
    "warn": "#f87171", "wave_off": "#2f3550",
}


def make_logo(size):
    """Logo JVoice: ô vuông bo góc chuyển màu tím -> xanh, chữ J + sóng âm.
    Vẽ ở cỡ lớn rồi thu nhỏ cho nét; cỡ <= 32 px dùng nét đậm, ít chi tiết hơn để vẫn đọc được."""
    from PIL import Image, ImageDraw
    n = 1024
    grad = Image.new("RGB", (64, 64))
    a, b = (0x8b, 0x5c, 0xf6), (0x22, 0xd3, 0xee)
    px = grad.load()
    for y in range(64):
        for x in range(64):
            t = (x + y) / 126
            px[x, y] = tuple(int(a[k] + (b[k] - a[k]) * t) for k in range(3))
    mask = Image.new("L", (n, n), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, n - 1, n - 1), radius=n * 0.24, fill=255)
    img = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    img.paste(grad.resize((n, n), Image.BICUBIC), (0, 0), mask)
    d = ImageDraw.Draw(img)

    def bar(x, top, bottom, w):  # thanh đứng bo tròn hai đầu, tâm x (đơn vị: phần trăm cạnh)
        d.rounded_rectangle([v * n / 100 for v in (x - w / 2, top, x + w / 2, bottom)], radius=w * n / 200, fill="white")

    def letter_j(x, top, bottom, r, w):  # x = tâm nét đứng, r = bán kính móc (tính ở tâm nét)
        cx, cy = x - r, bottom - r - w / 2
        d.rounded_rectangle([v * n / 100 for v in (x - w / 2, top, x + w / 2, cy + w / 2)], radius=w * n / 200, fill="white")
        o = r + w / 2
        d.arc([v * n / 100 for v in (cx - o, cy - o, cx + o, cy + o)], start=0, end=180, fill="white", width=round(w * n / 100))
        e = cx - r
        d.ellipse([v * n / 100 for v in (e - w / 2, cy - w / 2, e + w / 2, cy + w / 2)], fill="white")

    if size <= 32:
        letter_j(56.5, 16, 84, 18, 15)
        bar(81.5, 36, 64, 11)
    else:
        letter_j(52.5, 20, 80, 16, 11)
        bar(68.5, 36, 64, 7)
        bar(81.5, 43, 57, 7)
    return img.resize((size, size), Image.LANCZOS)


def save_icon(path):
    """Ghi file .ico có đủ cỡ, mỗi cỡ vẽ riêng."""
    imgs = [make_logo(s) for s in (256, 128, 64, 48, 40, 32, 24, 20, 16)]
    imgs[0].save(path, format="ICO", sizes=[i.size for i in imgs], append_images=imgs[1:])


class App(ctk.CTk):
    def __init__(self):
        ctk.set_appearance_mode("dark")
        super().__init__(fg_color=C["bg"])
        self.title(f"{APP_NAME} v{APP_VERSION}  ·  giọng đọc tiếng Việt, miễn phí, chạy offline")
        self.geometry("1180x760")
        self.minsize(900, 600)
        self.cfg = load_config()
        if not self.cfg.get("tuned_hai_dang"):  # cài đặt đã thử nghiệm cho giọng Hải Đăng
            self.cfg.update({"tuned_hai_dang": 1, "temperature": 0.6})
            self.cfg.setdefault("voice", "Hải Đăng")
        self.engine = Engine()
        self.busy = False
        self.ready = False
        self.job = None  # kết quả lần chuyển đổi gần nhất, để sửa từng câu
        self.last_output = None
        self._ico = None
        self._prog_max = 1
        self._wave_peaks = None
        self._wave_frac = 0.0

        self._logo = None
        try:
            logo = make_logo(256)
            self._logo = ctk.CTkImage(logo, size=(36, 36))
            from PIL import ImageTk
            self._icon = ImageTk.PhotoImage(logo.resize((64, 64)))
            self.iconphoto(True, self._icon)
            if sys.platform == "win32":  # biểu tượng JVoice trên thanh tiêu đề + thanh tác vụ (thay logo Python)
                os.makedirs(APP_DIR, exist_ok=True)
                self._ico = os.path.join(APP_DIR, "jvoice.ico")
                save_icon(self._ico)
                self.iconbitmap(self._ico)
                self.iconbitmap(default=self._ico)
        except Exception:  # noqa: BLE001
            traceback.print_exc()

        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self._build_sidebar()
        content = ctk.CTkFrame(self, fg_color="transparent")
        content.grid(row=0, column=1, sticky="nsew", padx=20, pady=(18, 14))
        content.grid_columnconfigure(0, weight=1)
        content.grid_rowconfigure(0, weight=1)
        self.pages = {}
        for key in ("tts", "fix", "clone", "dict"):
            f = ctk.CTkFrame(content, fg_color="transparent")
            f.grid(row=0, column=0, sticky="nsew")
            self.pages[key] = f
        self._build_player(content)
        self._build_tts_tab()
        self._build_fix_tab()
        self._build_clone_tab()
        self._build_dict_tab()
        self.show_page("tts")

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._set_buttons(False)
        threading.Thread(target=self._load_engine, daemon=True).start()
        self.new_version = None
        self.after(3000, self.check_update)

    # ---------- khung chung
    def font(self, size=13, weight="normal"):
        return ctk.CTkFont(family=FONT, size=size, weight=weight)

    def card(self, parent, **kw):
        return ctk.CTkFrame(parent, fg_color=C["card"], border_color=C["line"], border_width=1,
                            corner_radius=12, **kw)

    def heading(self, parent, text):
        return ctk.CTkLabel(parent, text=text.upper(), text_color=C["muted"], font=self.font(11, "bold"))

    def button(self, parent, text, command, primary=False, **kw):
        if primary:
            kw.setdefault("height", 46)
            return ctk.CTkButton(parent, text=text, command=command, fg_color=C["accent"],
                                 hover_color=C["accent_hover"], text_color="white", corner_radius=10,
                                 font=self.font(15, "bold"), **kw)
        kw.setdefault("height", 32)
        return ctk.CTkButton(parent, text=text, command=command, fg_color=C["btn"], hover_color=C["btn_hover"],
                             text_color=C["soft"], corner_radius=8, font=self.font(13), **kw)

    def entry(self, parent, var, **kw):
        return ctk.CTkEntry(parent, textvariable=var, fg_color=C["field"], border_color=C["line"],
                            text_color=C["text"], font=self.font(13), **kw)

    def check(self, parent, text, var):
        return ctk.CTkCheckBox(parent, text=text, variable=var, onvalue=True, offvalue=False, font=self.font(13),
                               text_color=C["soft"], fg_color=C["accent"], hover_color=C["accent_hover"],
                               border_color=C["muted"], checkbox_width=18, checkbox_height=18, corner_radius=5)

    def listbox(self, parent, **kw):
        return tk.Listbox(parent, bg=C["field"], fg=C["soft"], selectbackground="#3b3270",
                          selectforeground="white", highlightthickness=0, bd=0, relief="flat",
                          activestyle="none", font=(FONT, 11), **kw)

    def _build_sidebar(self):
        side = ctk.CTkFrame(self, fg_color=C["side"], corner_radius=0, width=220)
        side.grid(row=0, column=0, sticky="ns")
        side.grid_propagate(False)
        side.pack_propagate(False)
        ctk.CTkFrame(side, fg_color=C["line"], width=1, corner_radius=0).pack(side="right", fill="y")
        ctk.CTkLabel(side, text="  JVoice", image=self._logo, compound="left", font=self.font(22, "bold"),
                     text_color="white").pack(anchor="w", padx=18, pady=(20, 26))
        self.nav = {}
        for key, label in (("tts", "🎙   Chuyển thành giọng"), ("fix", "🛠   Sửa câu đọc lỗi"),
                           ("clone", "🧬   Giọng của tôi"), ("dict", "📖   Từ điển cách đọc")):
            b = ctk.CTkButton(side, text=label, anchor="w", height=40, corner_radius=8, fg_color="transparent",
                              hover_color=C["nav_on"], text_color=C["muted"], font=self.font(13, "bold"),
                              command=lambda k=key: self.show_page(k))
            b.pack(fill="x", padx=12, pady=2)
            self.nav[key] = b
        self.version_label = ctk.CTkLabel(side, text=f"Phiên bản {APP_VERSION}\nChạy offline · Miễn phí\nEngine: VieNeu-TTS", justify="left",
                     text_color="#5c6479", font=self.font(11))
        self.version_label.pack(side="bottom", anchor="w", padx=20, pady=16)
        # nút cập nhật: chỉ hiện khi GitHub có bản mới
        self.update_btn = ctk.CTkButton(side, text="⬆  Cập nhật", height=40, corner_radius=8,
                                        fg_color=C["accent"], hover_color=C["accent_hover"], text_color="white",
                                        font=self.font(13, "bold"), command=self.do_update)

    def show_page(self, key):
        self.pages[key].tkraise()
        for k, b in self.nav.items():
            on = k == key
            b.configure(fg_color=C["nav_on"] if on else "transparent", text_color="white" if on else C["muted"])

    def _build_player(self, parent):
        bar = self.card(parent)
        bar.grid(row=1, column=0, sticky="ew", pady=(14, 0))
        bar.grid_columnconfigure(1, weight=1)
        self.play_btn = ctk.CTkButton(bar, text="▶", width=40, height=40, corner_radius=20, fg_color=C["accent"],
                                      hover_color=C["accent_hover"], font=self.font(16), command=self.play_last)
        self.play_btn.grid(row=0, column=0, rowspan=2, padx=(14, 12), pady=12)
        self.wave = tk.Canvas(bar, height=40, bg=C["card"], highlightthickness=0, bd=0)
        self.wave.grid(row=0, column=1, sticky="ew", pady=(12, 0))
        self.wave.bind("<Configure>", lambda _e: self._draw_wave())
        self.status = tk.StringVar(value="Đang nạp model giọng nói (lần đầu sẽ tải về khoảng vài trăm MB, chờ chút)...")
        ctk.CTkLabel(bar, textvariable=self.status, anchor="w", text_color=C["muted"], font=self.font(12)
                     ).grid(row=1, column=1, sticky="ew", pady=(2, 10))
        self.path_label = ctk.CTkLabel(bar, text="", anchor="w", text_color=C["accent2"], font=self.font(12, "bold"),
                                       cursor="hand2")
        self.path_label.bind("<Button-1>", lambda _e: self.reveal(self.last_output))
        self.open_btn = self.button(bar, "📂  Mở thư mục", self.open_last_folder, width=130)
        self.open_btn.grid(row=0, column=2, rowspan=2, padx=14)

    def set_last_output(self, path):
        """Ghi nhớ file vừa xuất và hiện đường dẫn (bấm vào để mở thư mục chứa file)."""
        self.last_output = path
        self.path_label.configure(text=f"📁  {path}   (bấm để mở thư mục)")
        self.path_label.grid(row=2, column=1, sticky="ew", pady=(0, 10))

    def reveal(self, path):
        """Mở thư mục chứa file và chọn sẵn file đó trong File Explorer."""
        if not path:
            return
        if sys.platform == "win32" and os.path.isfile(path):
            subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])  # noqa: S603,S607
        else:
            d = os.path.dirname(path)
            os.makedirs(d, exist_ok=True)
            if sys.platform == "win32":
                os.startfile(d)  # noqa: S606

    def open_last_folder(self):
        if self.last_output:
            self.reveal(self.last_output)
        else:
            self.open_output()

    def show_done(self, title, paths, extra=""):
        """Hộp thoại khi xuất xong: hiện đường dẫn, nút Nghe / Mở thư mục."""
        win = ctk.CTkToplevel(self, fg_color=C["bg"])
        win.title(APP_NAME)
        win.resizable(False, False)
        if self._ico:
            win.after(250, lambda: win.iconbitmap(self._ico))
        box = self.card(win)
        box.pack(fill="both", expand=True, padx=14, pady=14)
        ctk.CTkLabel(box, text="  " + title, image=self._logo, compound="left", font=self.font(17, "bold"),
                     text_color="white").pack(anchor="w", padx=16, pady=(14, 8))
        ctk.CTkLabel(box, text="Đã lưu tại:" if len(paths) == 1 else f"Đã lưu {len(paths)} file, file đầu tiên:",
                     text_color=C["muted"], font=self.font(12)).pack(anchor="w", padx=16)
        path_var = tk.StringVar(value=paths[0])
        e = self.entry(box, path_var, width=560, state="readonly")
        e.pack(fill="x", padx=16, pady=(4, 6))
        if extra:
            ctk.CTkLabel(box, text=extra, text_color=C["warn"], font=self.font(12), justify="left"
                         ).pack(anchor="w", padx=16)
        row = ctk.CTkFrame(box, fg_color="transparent")
        row.pack(fill="x", padx=16, pady=(10, 16))

        def play():
            if sys.platform == "win32":
                os.startfile(paths[0])  # noqa: S606

        def copy():
            self.clipboard_clear()
            self.clipboard_append(paths[0])
            self.status.set("Đã chép đường dẫn.")

        self.button(row, "📂  Mở thư mục", lambda: self.reveal(paths[0]), primary=True, width=170).pack(side="left")
        self.button(row, "▶  Nghe", play, height=46, width=100).pack(side="left", padx=8)
        self.button(row, "Chép đường dẫn", copy, height=46, width=140).pack(side="left")
        self.button(row, "Đóng", win.destroy, height=46, width=80).pack(side="right")
        win.transient(self)
        win.update_idletasks()  # đặt hộp thoại giữa cửa sổ JVoice
        x = self.winfo_rootx() + (self.winfo_width() - win.winfo_reqwidth()) // 2
        y = self.winfo_rooty() + (self.winfo_height() - win.winfo_reqheight()) // 3
        win.geometry(f"+{max(0, x)}+{max(0, y)}")
        win.after(100, win.lift)

    def _set_prog(self, value):
        self._wave_frac = max(0.0, min(1.0, value / max(1, self._prog_max)))
        self._draw_wave()

    def _draw_wave(self):
        cv = self.wave
        cv.delete("all")
        w, h = cv.winfo_width(), int(cv["height"])
        n = max(10, w // 7)
        if self._wave_peaks is not None and len(self._wave_peaks):
            src = self._wave_peaks
            peaks = [src[int(i * len(src) / n)] for i in range(n)]
        else:
            import math
            peaks = [0.25 + 0.6 * abs(math.sin(i * 0.45)) * (0.6 + 0.4 * abs(math.sin(i * 1.7))) for i in range(n)]
        lit = int(n * self._wave_frac)
        for i, p in enumerate(peaks):
            bh = max(3, int(p * (h - 4)))
            x = i * 7 + 2
            cv.create_line(x, (h - bh) / 2, x, (h + bh) / 2, width=4, capstyle="round",
                           fill=C["accent"] if i < lit else C["wave_off"])

    def _set_wave_from_job(self, job):
        try:
            import numpy as np
            wavs = [np.abs(np.asarray(sg["wav"], dtype=np.float32)) for sg in job["segs"] if sg["wav"] is not None]
            if not wavs:
                return
            a = np.concatenate(wavs)
            k = 400
            a = a[: len(a) // k * k].reshape(k, -1).max(axis=1)
            self._wave_peaks = list(np.clip(a / (a.max() or 1), 0.08, 1.0))
            self._wave_frac = 1.0
            self._draw_wave()
        except Exception:  # noqa: BLE001
            traceback.print_exc()

    def play_last(self):
        if self.last_output and os.path.isfile(self.last_output) and sys.platform == "win32":
            os.startfile(self.last_output)  # noqa: S606
        elif not self.last_output:
            self.status.set("Chưa có file nào. Bấm CHUYỂN ĐỔI trước.")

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
        self.voice_combo.configure(values=values or [""])
        self.my_list.delete(0, "end")
        for n in self.engine.my_voices:
            self.my_list.insert("end", n)
        want = select or self.cfg.get("voice")
        self.voice_var.set(want if want in values else (values[0] if values else ""))

    def _on_voice_change(self, *_):
        v = self.voice_var.get()
        mine = v.startswith(MY_PREFIX)
        self.voice_title.configure(text=v[len(MY_PREFIX):] if mine else (v or "—"))
        self.voice_sub.configure(text="Giọng bạn tự tạo (clone)" if mine else "Giọng mẫu")

    # ---------- trang chuyển văn bản
    def _build_tts_tab(self):
        root = self.pages["tts"]
        root.grid_columnconfigure(0, weight=1)
        root.grid_rowconfigure(0, weight=1)

        left = self.card(root)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 14))
        left.grid_columnconfigure(0, weight=1)
        left.grid_rowconfigure(1, weight=1)
        top = ctk.CTkFrame(left, fg_color="transparent")
        top.grid(row=0, column=0, sticky="ew", padx=16, pady=(14, 6))
        self.heading(top, "Văn bản").pack(side="left")
        self.button(top, "Xóa", lambda: (self.text.delete("1.0", "end"), self._on_text_change()), width=60
                    ).pack(side="right")
        self.button(top, "📄  Nhập file (txt, docx)", self.import_text, width=170).pack(side="right", padx=6)
        self.text = ctk.CTkTextbox(left, wrap="word", font=self.font(14), fg_color=C["card"], text_color="#d5d9e4",
                                   border_width=0, undo=True, scrollbar_button_color=C["btn"])
        self.text.grid(row=1, column=0, sticky="nsew", padx=10)
        self.text.bind("<KeyRelease>", self._on_text_change)
        self.text.bind("<<Paste>>", lambda _e: self.after(10, self._on_text_change))
        self.char_count = tk.StringVar(value="0 ký tự")
        ctk.CTkLabel(left, textvariable=self.char_count, text_color="#6b7389", font=self.font(11)
                     ).grid(row=2, column=0, sticky="w", padx=16)

        out = ctk.CTkFrame(left, fg_color="transparent")
        out.grid(row=3, column=0, sticky="ew", padx=16, pady=(6, 14))
        out.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(out, text="Lưu vào", text_color=C["muted"], font=self.font(12)).grid(row=0, column=0, sticky="w")
        onedrive_voice = os.path.join(os.path.expanduser("~"), "OneDrive", "Tài liệu", "voice")
        default_out = self.cfg.get("output_dir") or (
            onedrive_voice if os.path.isdir(onedrive_voice)
            else os.path.join(os.path.expanduser("~"), "Documents", "voice"))
        self.output_dir = tk.StringVar(value=default_out)
        self.entry(out, self.output_dir).grid(row=0, column=1, sticky="ew", padx=8)
        self.button(out, "Chọn...", self.pick_output, width=70).grid(row=0, column=2, columnspan=2, sticky="ew")
        ctk.CTkLabel(out, text="Tên file", text_color=C["muted"], font=self.font(12)
                     ).grid(row=1, column=0, sticky="w", pady=(6, 0))
        self.file_name = tk.StringVar()
        self.entry(out, self.file_name, placeholder_text="để trống = tự đặt").grid(
            row=1, column=1, sticky="ew", padx=8, pady=(6, 0))
        self.fmt = tk.StringVar(value=self.cfg.get("format", "mp3"))
        ctk.CTkSegmentedButton(out, values=["mp3", "wav"], variable=self.fmt, selected_color=C["accent"],
                               selected_hover_color=C["accent_hover"], unselected_color=C["btn"],
                               font=self.font(12)).grid(row=1, column=2, columnspan=2, sticky="ew", pady=(6, 0))

        right = ctk.CTkFrame(root, fg_color="transparent", width=300)
        right.grid(row=0, column=1, sticky="ns")
        vbox = self.card(right)
        vbox.pack(fill="x")
        self.heading(vbox, "Giọng đọc").pack(anchor="w", padx=16, pady=(14, 8))
        sel = ctk.CTkFrame(vbox, fg_color="#1f2434", border_color=C["accent"], border_width=2, corner_radius=10)
        sel.pack(fill="x", padx=14)
        av = ctk.CTkFrame(sel, width=34, height=34, corner_radius=17, fg_color=C["accent"])
        av.pack(side="left", padx=10, pady=10)
        names = ctk.CTkFrame(sel, fg_color="transparent")
        names.pack(side="left", fill="x", expand=True)
        self.voice_title = ctk.CTkLabel(names, text="Hải Đăng", font=self.font(14, "bold"), text_color="white",
                                        anchor="w", height=18)
        self.voice_title.pack(anchor="w")
        self.voice_sub = ctk.CTkLabel(names, text="Giọng mẫu", font=self.font(11), text_color=C["muted"],
                                      anchor="w", height=14)
        self.voice_sub.pack(anchor="w")
        self.preview_btn = ctk.CTkButton(sel, text="▶", width=34, height=34, corner_radius=17, fg_color=C["btn"],
                                         hover_color=C["btn_hover"], command=self.preview)
        self.preview_btn.pack(side="right", padx=10)
        self.voice_var = tk.StringVar()
        self.voice_var.trace_add("write", self._on_voice_change)
        self.voice_combo = ctk.CTkOptionMenu(vbox, variable=self.voice_var, values=[""], fg_color=C["btn"],
                                             button_color=C["btn"], button_hover_color=C["btn_hover"],
                                             dropdown_fg_color=C["side"], dropdown_hover_color=C["nav_on"],
                                             font=self.font(12), dropdown_font=self.font(12), dynamic_resizing=False)
        self.voice_combo.pack(fill="x", padx=14, pady=(10, 4))
        ctk.CTkLabel(vbox, text="Đổi giọng ở đây · ★ = giọng bạn tự tạo · ▶ nghe thử", text_color=C["muted"],
                     font=self.font(11)).pack(anchor="w", padx=16, pady=(0, 12))

        sbox = self.card(right)
        sbox.pack(fill="x", pady=14)
        self.heading(sbox, "Cài đặt").pack(anchor="w", padx=16, pady=(14, 2))
        self.speed = self._slider(sbox, "Tốc độ đọc", 0.7, 1.4, self.cfg.get("speed", 1.0))
        self.temperature = self._slider(sbox, "Biểu cảm (thấp = đều, ổn định)", 0.3, 1.0,
                                        self.cfg.get("temperature", 0.6))
        self.split_files = tk.BooleanVar(value=False)
        self.auto_fix = tk.BooleanVar(value=self.cfg.get("auto_fix", True))
        self.check(sbox, "Tự phát hiện câu lỗi và đọc lại", self.auto_fix).pack(anchor="w", padx=16, pady=(4, 6))
        self.check(sbox, "Mỗi đoạn thành một file riêng", self.split_files).pack(anchor="w", padx=16, pady=(0, 14))

        self.convert_btn = self.button(right, "▶  CHUYỂN ĐỔI", self.convert, primary=True)
        self.convert_btn.pack(fill="x")
        ctk.CTkLabel(right, justify="left", text_color="#5c6479", font=self.font(11), text=(
            "Thẻ biểu cảm: [cười], [thở dài], [hắng giọng],\n[ngừng một nhịp], [nghỉ dài], [dừng 2 giây].\n"
            "Đọc lỗi/lặp chữ thì giảm Biểu cảm."
        )).pack(anchor="w", padx=4, pady=10)

    def _slider(self, parent, label, lo, hi, value):
        var = tk.DoubleVar(value=value)
        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.pack(fill="x", padx=16, pady=(8, 0))
        ctk.CTkLabel(row, text=label, text_color=C["soft"], font=self.font(13)).pack(side="left")
        val = ctk.CTkLabel(row, text="", text_color=C["text"], font=self.font(13, "bold"))
        val.pack(side="right")
        upd = lambda *_: val.configure(text=f"{var.get():.2f}")
        var.trace_add("write", upd)
        upd()
        ctk.CTkSlider(parent, from_=lo, to=hi, variable=var, progress_color=C["accent"], button_color="white",
                      button_hover_color=C["soft"], fg_color="#2a3044", height=16).pack(fill="x", padx=10, pady=(2, 4))
        return var

    # ---------- trang sửa câu lỗi
    def _build_fix_tab(self):
        root = self.pages["fix"]
        root.grid_columnconfigure(0, weight=1)
        root.grid_rowconfigure(1, weight=1)
        ctk.CTkLabel(root, justify="left", anchor="w", text_color=C["soft"], font=self.font(13), text=(
            "Sau khi CHUYỂN ĐỔI, mọi câu hiện ở đây. Câu màu đỏ có dấu ⚠ là câu tool nghi bị lỗi.\n"
            "Bấm đúp một câu để nghe. Câu nào vấp thì bấm \"Đọc lại câu này\" (mỗi lần ra một kiểu khác), "
            "hoặc sửa chữ rồi đọc lại. Xong bấm LƯU LẠI FILE.")).grid(row=0, column=0, columnspan=2, sticky="w",
                                                                    pady=(0, 12))
        box = self.card(root)
        box.grid(row=1, column=0, sticky="nsew", padx=(0, 14))
        self.seg_list = self.listbox(box)
        sb = ctk.CTkScrollbar(box, command=self.seg_list.yview, button_color=C["btn"])
        self.seg_list.config(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y", padx=(0, 4), pady=8)
        self.seg_list.pack(side="left", fill="both", expand=True, padx=(12, 4), pady=12)
        self.seg_list.bind("<Double-Button-1>", lambda _e: self.play_segment())
        side = ctk.CTkFrame(root, fg_color="transparent", width=230)
        side.grid(row=1, column=1, sticky="ns")
        self.button(side, "▶  Nghe câu này", self.play_segment, height=38).pack(fill="x")
        self.redo_btn = self.button(side, "↻  Đọc lại câu này", self.redo_segment, height=38)
        self.redo_btn.pack(fill="x", pady=8)
        self.edit_btn = self.button(side, "✎  Sửa chữ rồi đọc lại", self.edit_segment, height=38)
        self.edit_btn.pack(fill="x")
        self.button(side, "Tới câu ⚠ tiếp theo", self.next_flagged, height=38).pack(fill="x", pady=8)
        self.save_btn = self.button(side, "LƯU LẠI FILE", self.save_job, primary=True)
        self.save_btn.pack(fill="x", pady=(18, 0))
        self.fix_info = tk.StringVar(value="Chưa có kết quả. Hãy chuyển đổi ở trang đầu.")
        ctk.CTkLabel(root, textvariable=self.fix_info, text_color=C["muted"], font=self.font(12)
                     ).grid(row=2, column=0, sticky="w", pady=(8, 0))

    # ---------- trang từ điển
    def _build_dict_tab(self):
        root = self.pages["dict"]
        ctk.CTkLabel(root, justify="left", anchor="w", text_color=C["soft"], font=self.font(13), text=(
            "Từ nào tool đọc sai thì thêm vào đây, mỗi dòng một từ theo dạng:  chữ gốc => cách đọc\n"
            "Tool sẽ tự thay trước khi đọc (không đổi văn bản của bạn). Mục viết HOA (như AI) chỉ thay chữ viết HOA.")).pack(anchor="w")
        ctk.CTkLabel(root, justify="left", anchor="w", text_color=C["muted"], font=ctk.CTkFont("Consolas", 12), text=(
            "Ví dụ:  AI => ây ai   ·   YouTube => diu túp   ·   TP.HCM => thành phố Hồ Chí Minh   ·   k => nghìn"
        )).pack(anchor="w", pady=(4, 10))
        box = self.card(root)
        box.pack(fill="both", expand=True)
        self.dict_text = ctk.CTkTextbox(box, font=ctk.CTkFont("Consolas", 14), fg_color=C["card"],
                                        text_color="#d5d9e4", border_width=0)
        self.dict_text.pack(fill="both", expand=True, padx=10, pady=10)
        self.dict_text.insert("1.0", self.cfg.get("dictionary", "AI => ây ai\nYouTube => diu túp\n"))
        self.button(root, "Lưu từ điển", self.remember, primary=True, width=180).pack(anchor="e", pady=(12, 0))

    def dictionary(self):
        return parse_dictionary(self.dict_text.get("1.0", "end-1c"))

    # ---------- trang tạo giọng
    def _build_clone_tab(self):
        root = self.pages["clone"]
        ctk.CTkLabel(root, justify="left", anchor="w", text_color=C["soft"], font=self.font(13), text=(
            "Tạo giọng riêng từ file ghi âm (mp3, wav, m4a, mp4...). Chỉ cần 3–8 giây giọng nói rõ ràng.\n"
            "• Chọn đoạn nói liền mạch, không nhạc nền, không người khác chen vào. Tool sẽ tự lọc ồn.\n"
            "• Giọng sẽ bắt chước cả cách đọc của đoạn mẫu, nên chọn đoạn đọc đúng kiểu bạn muốn.\n"
            "• Chỉ clone giọng của bạn hoặc người đã đồng ý.")).pack(anchor="w", pady=(0, 12))

        form = self.card(root)
        form.pack(fill="x")
        form.grid_columnconfigure(1, weight=1)
        lab = lambda r, t: ctk.CTkLabel(form, text=t, text_color=C["soft"], font=self.font(13)).grid(
            row=r, column=0, sticky="w", padx=16, pady=6)
        lab(0, "File ghi âm")
        self.src_path = tk.StringVar()
        self.entry(form, self.src_path).grid(row=0, column=1, sticky="ew", padx=6, pady=(14, 6))
        self.button(form, "Chọn...", self.pick_source, width=80).grid(row=0, column=2, padx=(0, 16), pady=(14, 6))
        self.src_info = tk.StringVar()
        ctk.CTkLabel(form, textvariable=self.src_info, text_color=C["muted"], font=self.font(12)
                     ).grid(row=1, column=1, sticky="w", padx=6)
        lab(2, "Bắt đầu từ giây")
        self.start_sec = tk.StringVar(value="0")
        self.entry(form, self.start_sec, width=90).grid(row=2, column=1, sticky="w", padx=6)
        lab(3, "Độ dài đoạn mẫu (3–8 giây)")
        self.len_sec = tk.StringVar(value="8")
        self.entry(form, self.len_sec, width=90).grid(row=3, column=1, sticky="w", padx=6)
        lab(4, "Tên giọng")
        self.clone_name = tk.StringVar(value="Giọng của tôi")
        self.entry(form, self.clone_name, width=280).grid(row=4, column=1, sticky="w", padx=6)
        self.denoise = tk.BooleanVar(value=True)
        self.check(form, "Lọc tiếng ồn (nên bật)", self.denoise).grid(row=5, column=1, sticky="w", padx=6, pady=8)
        bb = ctk.CTkFrame(form, fg_color="transparent")
        bb.grid(row=6, column=0, columnspan=3, sticky="ew", padx=16, pady=(4, 16))
        self.listen_clip_btn = self.button(bb, "▶  Nghe đoạn mẫu đã cắt", self.listen_clip, height=46, width=200)
        self.listen_clip_btn.pack(side="left")
        self.clone_btn = self.button(bb, "TẠO GIỌNG", self.create_voice, primary=True)
        self.clone_btn.pack(side="left", fill="x", expand=True, padx=(10, 0))

        mbox = self.card(root)
        mbox.pack(fill="both", expand=True, pady=(14, 0))
        self.heading(mbox, "Giọng của tôi").pack(anchor="w", padx=16, pady=(14, 0))
        self.my_list = self.listbox(mbox, height=5)
        self.my_list.pack(side="left", fill="both", expand=True, padx=16, pady=12)
        side = ctk.CTkFrame(mbox, fg_color="transparent")
        side.pack(side="right", fill="y", padx=16, pady=12)
        self.button(side, "Dùng giọng này", self.use_selected, width=150).pack(fill="x")
        self.button(side, "Xóa giọng", self.delete_selected, width=150).pack(fill="x", pady=8)

    # ---------- hành động
    def _set_buttons(self, on):
        for b in (self.convert_btn, self.clone_btn, self.preview_btn, self.redo_btn, self.edit_btn, self.save_btn):
            b.configure(state="normal" if on else "disabled")

    def _on_text_change(self, _e=None):
        text = self.text.get("1.0", "end-1c")
        info = f"{len(text):,} ký tự".replace(",", ".")
        skipped = list(dict.fromkeys(parse_tags(text)[1]))
        if skipped:
            info += "  ·  Thẻ sẽ bỏ qua, không đọc: " + ", ".join(skipped[:4]) + (" ..." if len(skipped) > 4 else "")
        self.char_count.set(info)

    def import_text(self):
        path = filedialog.askopenfilename(filetypes=[("Văn bản", "*.txt *.docx"), ("Tất cả", "*.*")])
        if not path:
            return
        try:
            self.text.delete("1.0", "end")
            self.text.insert("1.0", read_text_file(path))
            self._on_text_change()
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
        skipped = list(dict.fromkeys(parse_tags(text)[1]))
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
        self._prog_max = len(segs)
        self._wave_peaks = None
        self._set_prog(0)
        job = {"segs": segs, "paths": paths, "voice": voice, "temp": temp, "speed": speed, "words": words}

        def work():
            os.makedirs(out_dir, exist_ok=True)
            t0 = time.time()
            for i, sg in enumerate(segs, 1):
                self.after(0, self.status.set, f"Đang đọc câu {i}/{len(segs)}... ({int(time.time() - t0)} giây)")
                sg["wav"], sg["warn"] = self.engine.speak_tagged(sg["text"], voice, temp, words, checked=auto)
                self.after(0, self._set_prog, i)
            self.write_job(job)
            return time.time() - t0

        def done(secs):
            self.job = job
            self.set_last_output(paths[0])
            self._set_wave_from_job(job)
            self.refresh_segments()
            bad = sum(1 for sg in segs if sg["warn"])
            msg = f"Xong trong {secs:.0f} giây · {os.path.basename(paths[-1])}"
            if len(paths) > 1:
                msg = f"Xong trong {secs:.0f} giây · đã lưu {len(paths)} file"
            if bad:
                msg += f"  ·  {bad} câu nghi lỗi, xem trang Sửa câu đọc lỗi."
            self.status.set(msg)
            extra = f"⚠ Có {bad} câu tool nghi bị lỗi, xem lại ở trang \"Sửa câu đọc lỗi\"." if bad else ""
            if skipped:
                extra += ("\n" if extra else "") + "Thẻ JVoice chưa làm được nên đã bỏ qua: " + ", ".join(skipped[:8])
            self.show_done("Đã tạo xong", paths, extra)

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
                self.seg_list.itemconfig(i - 1, foreground=C["warn"])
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
            return self.engine.speak_tagged(sg["text"], voice, temp, words)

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
        win = ctk.CTkToplevel(self, fg_color=C["bg"])
        win.title(f"Sửa câu {i + 1}")
        win.geometry("720x240")
        box = ctk.CTkTextbox(win, wrap="word", font=self.font(14), fg_color=C["card"], border_color=C["line"],
                             border_width=1, text_color="#d5d9e4")
        box.pack(fill="both", expand=True, padx=14, pady=14)
        box.insert("1.0", self.job["segs"][i]["text"])

        def ok():
            t = box.get("1.0", "end-1c").strip()
            win.destroy()
            if t:
                self._redo(i, t)

        self.button(win, "Đọc lại với chữ mới", ok, primary=True, width=220).pack(pady=(0, 14))
        win.transient(self)
        win.after(100, win.grab_set)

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
            self._set_wave_from_job(job)
            self.status.set("Đã lưu lại: " + ", ".join(os.path.basename(p) for p in paths))
            self.set_last_output(paths[0])
            self.show_done("Đã lưu lại", paths)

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

    def _seconds(self, var, default):
        try:
            return float(var.get().replace(",", "."))
        except ValueError:
            return default

    def listen_clip(self):
        src = self.src_path.get().strip()
        if not os.path.isfile(src):
            messagebox.showwarning(APP_NAME, "Chọn file ghi âm trước.")
            return
        path = os.path.join(tempfile.gettempdir(), "voicetool_clip.wav")
        try:
            run_ffmpeg(["-ss", f"{self._seconds(self.start_sec, 0.0):.2f}",
                        "-t", f"{self._seconds(self.len_sec, 8.0):.2f}", "-i", src, "-ac", "1", "-ar", "44100", path])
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
        start = self._seconds(self.start_sec, 0.0)
        length = min(8.0, max(3.0, self._seconds(self.len_sec, 8.0)))
        den = self.denoise.get()

        def work():
            return self.engine.create_voice(name, src, start, length, den)

        def done(saved):
            self.refresh_voices(select=MY_PREFIX + saved)
            self.remember()
            self.status.set(f"Đã tạo giọng \"{saved}\". Bấm ▶ cạnh tên giọng ở trang đầu để nghe thử.")
            messagebox.showinfo(APP_NAME, f"Đã tạo giọng \"{saved}\"!\nGiọng đã được chọn sẵn ở trang Chuyển thành giọng.")

        self.run_bg(work, done, "Đang lọc ồn và tạo giọng...")

    def _selected_my_voice(self):
        sel = self.my_list.curselection()
        return self.my_list.get(sel[0]) if sel else None

    def use_selected(self):
        n = self._selected_my_voice()
        if n:
            self.voice_var.set(MY_PREFIX + n)
            self.status.set(f"Đã chọn giọng {n}.")
            self.show_page("tts")

    def delete_selected(self):
        n = self._selected_my_voice()
        if n and messagebox.askyesno(APP_NAME, f"Xóa giọng \"{n}\"?"):
            self.engine.delete_voice(n)
            self.refresh_voices()

    # ---------- cập nhật từ GitHub
    def check_update(self):
        """Hỏi GitHub ở luồng nền; có bản mới thì hiện nút Cập nhật. Tự hỏi lại mỗi 3 giờ."""
        def work():
            try:
                new = load_updater().newer_version()
            except Exception:  # noqa: BLE001
                traceback.print_exc()
                new = None
            self.after(0, self._show_update, new)
        threading.Thread(target=work, daemon=True).start()
        self.after(3 * 3600 * 1000, self.check_update)

    def _show_update(self, new):
        if not new or new == self.new_version:
            return
        self.new_version = new
        self.update_btn.configure(text=f"⬆  Cập nhật lên v{new}", state="normal")
        self.update_btn.pack(side="bottom", fill="x", padx=12, pady=(0, 4), before=self.version_label)
        if not self.busy:
            self.status.set(f"Có bản JVoice mới (v{new}). Bấm nút \"Cập nhật\" ở cột bên trái.")

    def do_update(self):
        if not self.new_version:
            return
        if self.busy:
            messagebox.showinfo(APP_NAME, "JVoice đang chạy việc khác. Chờ xong rồi bấm Cập nhật nhé.")
            return
        if self.job and not messagebox.askyesno(
                APP_NAME, "Cập nhật xong JVoice sẽ tự mở lại, danh sách câu ở trang \"Sửa câu đọc lỗi\" sẽ mất.\n"
                          "File đã xuất vẫn còn nguyên. Cập nhật luôn?"):
            return
        updater = load_updater()
        self.update_btn.configure(state="disabled", text="Đang cập nhật...")

        def status(msg):
            self.after(0, self.status.set, msg)

        def work():
            updater.download_and_install(status, run_pip=False)  # thư viện mới (nếu có) cài khi mở lại

        def done(_res):
            updater.log(f"da cap nhat len {self.new_version} tu nut trong app")
            self.status.set(f"Đã tải bản {self.new_version}. Đang mở lại JVoice...")
            self.after(800, lambda: self._restart(updater))

        def failed(err):
            updater.log(f"cap nhat that bai: {err!r}")
            self.update_btn.configure(state="normal", text=f"⬆  Thử cập nhật lại (v{self.new_version})")
            self.status.set("Chưa cập nhật được. Kiểm tra mạng rồi bấm lại nút Cập nhật.")
            messagebox.showerror(APP_NAME, f"Chưa cập nhật được (kiểm tra mạng rồi thử lại).\n\nChi tiết: {err}")

        self.run_bg(work, done, f"Đang tải JVoice v{self.new_version}...", failed=failed)

    def _restart(self, updater):
        try:
            self.remember()
        except Exception:  # noqa: BLE001
            pass
        updater.restart_after_update()
        self.destroy()

    # ---------- chạy nền
    def run_bg(self, work, done, msg, failed=None):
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
            if err and failed:
                failed(err)
            elif err:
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
    if sys.platform == "win32":  # để Windows coi JVoice là app riêng, không gộp chung biểu tượng Python
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("baobao550.JVoice")
        except Exception:  # noqa: BLE001
            pass
    App().mainloop()
