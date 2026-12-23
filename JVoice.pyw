# -*- coding: utf-8 -*-
"""
JVoice - chuyển văn bản tiếng Việt thành giọng nói, MIỄN PHÍ, chạy offline trên máy.
Engine: VieNeu-TTS v3 Turbo (Apache 2.0) - https://github.com/pnnbao97/VieNeu-TTS
Có 25 giọng mẫu + clone giọng riêng từ một đoạn ghi âm 3-8 giây.
"""
import contextlib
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
from concurrent.futures import ThreadPoolExecutor, as_completed
from xml.etree import ElementTree

# Mỗi câu được đọc trên một luồng riêng; numpy mà tự chia thêm luồng nữa thì các câu giành CPU của nhau.
# Phải đặt trước khi numpy được nạp.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

import tkinter as tk
from tkinter import filedialog, messagebox

import customtkinter as ctk

from jvoice_loi import Player, Sessions, clean_markup, fix_numbers, make_srt, write_json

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
    from importlib.util import module_from_spec, spec_from_loader
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "khoi_dong.pyw")
    loader = SourceFileLoader("jvoice_updater", path)
    module = module_from_spec(spec_from_loader("jvoice_updater", loader))
    loader.exec_module(module)
    return module


VOICES_DIR = os.path.join(APP_DIR, "giong_cua_toi")
CONFIG_PATH = os.path.join(APP_DIR, "config.json")
SESSIONS_DIR = os.path.join(APP_DIR, "bai_gan_day")
TARGET_LUFS = -14.0  # mức âm lượng YouTube dùng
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
    write_json(CONFIG_PATH, cfg)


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


def loudness_gain(path):
    """Số dB cần cộng để file đạt TARGET_LUFS; 0 nếu không đo được (vd file toàn khoảng lặng)."""
    exe = ffmpeg_exe()
    if not exe:
        return 0.0
    p = subprocess.run([exe, "-hide_banner", "-nostats", "-i", path, "-af", "ebur128=framelog=quiet", "-f", "null", "-"],
                       capture_output=True, creationflags=NO_WINDOW)
    m = re.findall(r"I:\s+(-?[\d.]+) LUFS", p.stderr.decode("utf-8", "replace"))
    if not m or float(m[-1]) < -60:
        return 0.0
    return min(15.0, max(-15.0, TARGET_LUFS - float(m[-1])))


def save_audio(wav, path, speed=1.0, loud=False):
    """Lưu numpy float32 48kHz ra mp3/wav, có chỉnh tốc độ (giữ nguyên cao độ) và cân âm lượng."""
    import soundfile as sf
    tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
    tmp.close()
    try:
        sf.write(tmp.name, wav, SAMPLE_RATE)
        filters = []
        if abs(speed - 1.0) > 0.01:
            filters.append(f"atempo={speed:.2f}")
        if loud:
            filters.append(f"volume={loudness_gain(tmp.name):.2f}dB")
            filters.append("alimiter=limit=0.89:level=disabled")  # chặn đỉnh ở -1 dB để không vỡ tiếng
        args = ["-i", tmp.name]
        if filters:
            args += ["-filter:a", ",".join(filters)]
        args += ["-ar", str(SAMPLE_RATE)]
        if path.lower().endswith(".mp3"):
            args += ["-codec:a", "libmp3lame", "-b:a", "192k"]
        run_ffmpeg(args + [path])
    finally:
        os.remove(tmp.name)


def assemble(job, file_index, opts):
    """Ghép các câu của một file. Trả về (âm thanh, {số thứ tự câu: (bắt đầu, kết thúc)}, mốc phụ đề), tính bằng giây."""
    import numpy as np
    gap_s = np.zeros(int(SAMPLE_RATE * opts["gap_sentence"]), dtype=np.float32)
    gap_p = np.zeros(int(SAMPLE_RATE * opts["gap_para"]), dtype=np.float32)
    parts, spans, marks, pos = [], {}, [], 0
    for i, sg in enumerate(job["segs"]):
        if sg["file"] != file_index or sg["wav"] is None:
            continue
        wav, t0 = np.asarray(sg["wav"], dtype=np.float32), pos / SAMPLE_RATE
        spans[i] = (t0, t0 + len(wav) / SAMPLE_RATE)
        marks += [(t0 + a, t0 + b, text) for a, b, text in sg["marks"]]
        gap = gap_p if sg["para_end"] else gap_s
        parts += [wav, gap]
        pos += len(wav) + len(gap)
    if not parts:
        return np.zeros(0, dtype=np.float32), {}, []
    return np.concatenate(parts[:-1]), spans, marks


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


def spoken_parts(text, words=()):
    """Những gì engine thật sự đọc: danh sách (chữ gốc, chữ để đọc) hoặc số giây lặng."""
    out = []
    for part in parse_tags(text)[0]:
        if isinstance(part, str):
            # từ điển không được đụng vào thẻ
            spoken = "".join(x if SOUND_RE.fullmatch(x) else fix_numbers(apply_dictionary(x, words))
                             for x in re.split(f"({SOUND_RE.pattern})", part))
            out.append((part, spoken))
        else:
            out.append(part)
    return out


def take_key(text, words, voice, temp):
    """Hai câu cùng khóa thì đọc ra như nhau, nên dùng lại được bản đã đọc."""
    spoken = "|".join(p[1] if isinstance(p, tuple) else f"<{p}>" for p in spoken_parts(text, words))
    return voice, round(temp, 2), spoken


class Stopped(Exception):
    """Người dùng bấm Dừng."""


# ----------------------------------------------------------------- engine
class Engine:
    """Bọc VieNeu-TTS: nạp model một lần, quản lý giọng mẫu + giọng của tôi."""

    def __init__(self):
        self.tts = None
        self.lock = threading.Lock()
        self.my_voices = {}  # tên -> dict(speaker_emb, codes)
        self.workers = 1  # số câu đọc cùng lúc

    def load(self, precision="fp32"):
        """Mặc định engine đọc từng câu một và tận dụng CPU kém. JVoice cho mỗi câu một luồng, đọc nhiều câu
        cùng lúc: đo trên 4 nhân nhanh hơn khoảng 2,7 lần, âm thanh giống hệt từng mẫu."""
        from vieneu import Vieneu
        workers = min(8, max(1, (os.cpu_count() or 2) // 2))
        if workers > 1:
            self.tts = Vieneu(precision=precision, threads=1)
            core = getattr(self.tts, "engine", None)
            # khóa của engine chỉ để xếp hàng các lần đọc; mỗi lần đọc giữ trạng thái riêng nên bỏ được
            if getattr(self.tts, "backend", "") == "onnx" and hasattr(core, "_lock"):
                core._lock = contextlib.nullcontext()
                self.workers = workers
        if self.workers == 1:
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
        with self.lock if self.workers == 1 else contextlib.nullcontext():
            return self.tts.infer(text, voice=v, temperature=temperature)

    def speak_checked(self, text, voice, temperature, retries=2, stop=None):
        """Đọc, tự kiểm tra; nếu nghi lỗi thì đọc lại (biểu cảm giảm dần) và giữ bản tốt nhất.
        Trả về (wav, cảnh_báo) - cảnh_báo rỗng nếu ổn."""
        best = None
        for i in range(retries + 1):
            if stop is not None and stop.is_set():
                raise Stopped
            wav = self.speak(text, voice, max(0.3, temperature - 0.15 * i))
            score, why = check_take(wav, text)
            if best is None or score < best[0]:
                best = (score, wav, why)
            if score == 0:
                break
        return best[1], best[2]

    def speak_tagged(self, text, voice, temperature, words=(), checked=True, stop=None):
        """Đọc một câu có thể chứa thẻ biểu cảm; thẻ ngừng/nghỉ thành khoảng lặng thật.
        Trả về (wav, cảnh_báo, mốc) - mốc là [(bắt đầu, kết thúc, chữ)] để làm phụ đề."""
        import numpy as np
        wavs, warns, marks, pos = [], [], [], 0
        for part in spoken_parts(text, words):
            if stop is not None and stop.is_set():
                raise Stopped
            if isinstance(part, tuple):
                shown, spoken = part
                wav, why = (self.speak_checked(spoken, voice, temperature, stop=stop) if checked
                            else (self.speak(spoken, voice, temperature), ""))
                wav = np.asarray(wav, dtype=np.float32)
                shown = " ".join(SOUND_RE.sub(" ", shown).split())
                if re.search(r"\w", shown):
                    marks.append((pos / SAMPLE_RATE, (pos + len(wav)) / SAMPLE_RATE, shown))
                if why:
                    warns.append(why)
            else:
                wav = np.zeros(int(SAMPLE_RATE * part), dtype=np.float32)
            wavs.append(wav)
            pos += len(wav)
        if not wavs:  # câu chỉ có thẻ không hỗ trợ
            return np.zeros(int(SAMPLE_RATE * 0.05), dtype=np.float32), "", []
        return np.concatenate(wavs), "; ".join(dict.fromkeys(warns)), marks

    def speak_many(self, segs, voice, temperature, words, checked, stop, progress):
        """Đọc nhiều câu song song, ghi thẳng kết quả vào từng câu. Trả về False nếu bị dừng giữa chừng."""
        def one(sg):
            sg["wav"], sg["warn"], sg["marks"] = self.speak_tagged(sg["text"], voice, temperature, words, checked, stop)
            return sg

        with ThreadPoolExecutor(self.workers) as pool:
            futures = [pool.submit(one, sg) for sg in segs]
            try:
                for f in as_completed(futures):
                    try:
                        progress(f.result())
                    except Stopped:
                        pass
            except BaseException:
                stop.set()  # một câu lỗi hẳn: đừng bắt người dùng chờ các câu còn lại
                raise
        return not stop.is_set()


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
        self.sessions = Sessions(SESSIONS_DIR)
        self.player = Player()
        self.track = None        # thứ đang nạp trong trình phát: {"what", "spans", "speed"}
        self._loading_track = 0  # tăng mỗi lần bấm nghe, để bỏ qua lần giải mã cũ
        self.converting = False
        self.stop_event = threading.Event()
        self._now_seg = None     # câu đang phát, được tô màu ở trang Sửa câu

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
        for key in ("tts", "fix", "recent", "clone", "dict"):
            f = ctk.CTkFrame(content, fg_color="transparent")
            f.grid(row=0, column=0, sticky="nsew")
            self.pages[key] = f
        self._build_player(content)
        self._build_tts_tab()
        self._build_fix_tab()
        self._build_recent_tab()
        self._build_clone_tab()
        self._build_dict_tab()
        self.show_page("tts")

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._set_buttons(False)
        threading.Thread(target=self._load_engine, daemon=True).start()
        self.new_version = None
        self.bind("<Control-Return>", self._on_ctrl_enter)
        self.after(100, self._tick)
        self.after(10000, self._autosave_draft)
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
                           ("recent", "🕘   Bài gần đây"),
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
        if key == "recent":
            self.refresh_recent()
        for k, b in self.nav.items():
            on = k == key
            b.configure(fg_color=C["nav_on"] if on else "transparent", text_color="white" if on else C["muted"])

    def _build_player(self, parent):
        bar = self.card(parent)
        bar.grid(row=1, column=0, sticky="ew", pady=(14, 0))
        bar.grid_columnconfigure(1, weight=1)
        self.play_btn = ctk.CTkButton(bar, text="▶", width=40, height=40, corner_radius=20, fg_color=C["accent"],
                                      hover_color=C["accent_hover"], font=self.font(16), command=self.toggle_play)
        self.play_btn.grid(row=0, column=0, rowspan=2, padx=(14, 12), pady=12)
        self.wave = tk.Canvas(bar, height=40, bg=C["card"], highlightthickness=0, bd=0)
        self.wave.grid(row=0, column=1, sticky="ew", pady=(12, 0))
        self.wave.bind("<Configure>", lambda _e: self._draw_wave())
        self.wave.bind("<Button-1>", self._on_wave_click)
        self.time_label = ctk.CTkLabel(bar, text="", text_color=C["soft"], font=self.font(12), width=96)
        self.time_label.grid(row=0, column=2, padx=(10, 0), pady=(12, 0))
        self.status = tk.StringVar(value="Đang nạp model giọng nói (lần đầu sẽ tải về khoảng vài trăm MB, chờ chút)...")
        ctk.CTkLabel(bar, textvariable=self.status, anchor="w", text_color=C["muted"], font=self.font(12)
                     ).grid(row=1, column=1, sticky="ew", pady=(2, 10))
        self.path_label = ctk.CTkLabel(bar, text="", anchor="w", text_color=C["accent2"], font=self.font(12, "bold"),
                                       cursor="hand2")
        self.path_label.bind("<Button-1>", lambda _e: self.reveal(self.last_output))
        self.open_btn = self.button(bar, "📂  Mở thư mục", self.open_last_folder, width=130)
        self.open_btn.grid(row=0, column=3, rowspan=2, padx=14)

    def set_last_output(self, path):
        """Ghi nhớ file vừa xuất và hiện đường dẫn (bấm vào để mở thư mục chứa file)."""
        self.last_output = path
        self._loading_track += 1  # nút ▶ phải phát file mới, không phải câu lẻ vừa nghe trước đó
        old, self.player.path = self.player.path, None
        self.player.stop()
        if old:
            self._drop_temp(old)
        self.time_label.configure(text="")
        self._show_position()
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

        def copy():
            self.clipboard_clear()
            self.clipboard_append(paths[0])
            self.status.set("Đã chép đường dẫn.")

        self.button(row, "📂  Mở thư mục", lambda: self.reveal(paths[0]), primary=True, width=170).pack(side="left")
        self.button(row, "▶  Nghe", lambda: self.play_file(paths[0]), height=46, width=100).pack(side="left", padx=8)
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
        self._wave_span = n * 7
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

    # ---------- phát tiếng ngay trong app
    def play_audio(self, what, render, spans=None, speed=1.0, start=0.0):
        """Tạo file wav ở luồng nền (render(đường_dẫn)) rồi phát từ giây start.
        spans: {số thứ tự câu: (bắt đầu, kết thúc)} để tô câu đang phát."""
        self._loading_track += 1
        ticket = self._loading_track

        def work():
            fd, path = tempfile.mkstemp(prefix="jvoice_nghe_", suffix=".wav")
            os.close(fd)
            try:
                render(path)
                peaks = self._peaks(path)
                self.after(0, ready, path, peaks, None)
            except Exception as e:  # noqa: BLE001
                traceback.print_exc()
                self.after(0, ready, path, None, e)

        def ready(path, peaks, err):
            if err or ticket != self._loading_track:
                self._drop_temp(path)
                if err:
                    self.status.set(f"Không phát được: {err}")
                return
            old = self.player.path
            self.player.load(path)
            if old:
                self._drop_temp(old)
            self.track = {"what": what, "spans": spans or {}, "speed": speed}
            self._wave_peaks = peaks
            self.player.play(start / speed)
            self._show_position()

        threading.Thread(target=work, daemon=True).start()

    @staticmethod
    def _drop_temp(path):
        try:
            os.remove(path)
        except OSError:
            pass

    @staticmethod
    def _peaks(path, k=400):
        """Độ cao sóng âm để vẽ, đọc từng khúc để bài dài không tốn RAM."""
        import numpy as np
        import soundfile as sf
        with sf.SoundFile(path) as f:
            size = max(1, f.frames // k)
            peaks = [float(np.abs(b).max()) for b in f.blocks(blocksize=size, dtype="float32") if len(b)]
        top = max(peaks, default=0) or 1
        return [min(1.0, max(0.08, p / top)) for p in peaks]

    def play_file(self, path, spans=None, speed=1.0):
        if not os.path.isfile(path):
            self.status.set("Không tìm thấy file, có thể đã bị xóa hoặc chuyển chỗ.")
            return
        if spans is None and self.job and path in self.job["paths"]:
            spans, speed = self.job.get("spans", {}).get(path, ({}, 1.0))
        self.play_audio(path, lambda out: run_ffmpeg(["-i", path, "-acodec", "pcm_s16le", out]), spans, speed)

    def toggle_play(self):
        if self.player.playing:
            self.player.pause()
        elif self.player.path:
            self.player.play()
        elif self.last_output:
            self.play_file(self.last_output)
        else:
            self.status.set("Chưa có gì để nghe. Bấm CHUYỂN ĐỔI trước.")
        self._show_position()

    def _on_wave_click(self, e):
        if self.player.path and not self.converting:
            self.player.seek(self.player.length * min(1.0, max(0.0, e.x / max(1, self._wave_span))))
            self._show_position()

    def _tick(self):
        if self.player.playing:
            self.player.tick()
            self._show_position()
        self.after(100, self._tick)

    def _show_position(self):
        p = self.player
        self.play_btn.configure(text="⏸" if p.playing else "▶")
        if not p.path:
            return
        fmt = lambda s: f"{int(s) // 60}:{int(s) % 60:02d}"
        self.time_label.configure(text=f"{fmt(p.position)} / {fmt(p.length)}")
        if not self.converting:
            self._wave_frac = p.position / p.length if p.length else 0.0
            self._draw_wave()
        now = None
        if p.playing:
            t = p.position * self.track["speed"]
            now = next((i for i, (a, b) in self.track["spans"].items() if a <= t < b), None)
        if now != self._now_seg:
            before, self._now_seg = self._now_seg, now
            self._paint_segment(before)
            self._paint_segment(now)
            if now is not None:
                self.seg_list.see(now)

    def _paint_segment(self, i):
        """Tô lại màu một dòng ở trang Sửa câu theo trạng thái của nó."""
        if i is None or not self.job or i >= self.seg_list.size():
            return
        sg = self.job["segs"][i]
        color = C["warn"] if sg["warn"] else "#5c6479" if sg["wav"] is None else C["soft"]
        self.seg_list.itemconfig(i, foreground=color, background="#1d3a44" if i == self._now_seg else C["field"])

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
        self.status.set("Sẵn sàng. Dán văn bản, chọn giọng rồi bấm CHUYỂN ĐỔI (hoặc Ctrl+Enter).")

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
        if self.cfg.get("draft"):  # văn bản đang làm dở lần trước
            self.text.insert("1.0", self.cfg["draft"])
            self.after(200, self._on_text_change)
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

        side = ctk.CTkFrame(root, fg_color="transparent")
        side.grid(row=0, column=1, sticky="ns")
        # nút chính ghim ở đáy, phần cài đặt phía trên cuộn được khi cửa sổ thấp
        self.convert_btn = self.button(side, "▶  CHUYỂN ĐỔI", self.convert, primary=True)
        self.convert_btn.pack(side="bottom", fill="x", pady=(10, 0))
        right = ctk.CTkScrollableFrame(side, fg_color="transparent", width=296, corner_radius=0,
                                       scrollbar_button_color=C["btn"], scrollbar_button_hover_color=C["btn_hover"])
        right.pack(side="top", fill="both", expand=True)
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
        ctk.CTkLabel(vbox, text="★ = giọng bạn tự tạo · ▶ nghe thử", text_color=C["muted"],
                     font=self.font(11)).pack(anchor="w", padx=16, pady=(0, 12))

        sbox = self.card(right)
        sbox.pack(fill="x", pady=14)
        self.heading(sbox, "Cài đặt").pack(anchor="w", padx=16, pady=(14, 2))
        self.speed = self._slider(sbox, "Tốc độ đọc", 0.7, 1.4, self.cfg.get("speed", 1.0))
        self.temperature = self._slider(sbox, "Biểu cảm (thấp = đều, ổn định)", 0.3, 1.0,
                                        self.cfg.get("temperature", 0.6))
        self.gap_sentence = self._slider(sbox, "Nghỉ giữa câu (giây)", 0.0, 1.5, self.cfg.get("gap_sentence", 0.25))
        self.gap_para = self._slider(sbox, "Nghỉ giữa đoạn (giây)", 0.0, 3.0, self.cfg.get("gap_para", 0.5))
        self.split_files = tk.BooleanVar(value=False)
        self.srt = tk.BooleanVar(value=self.cfg.get("srt", True))
        self.loud = tk.BooleanVar(value=self.cfg.get("loud", True))
        self.auto_fix = tk.BooleanVar(value=self.cfg.get("auto_fix", True))
        self.check(sbox, "Tự phát hiện câu lỗi và đọc lại", self.auto_fix).pack(anchor="w", padx=16, pady=(8, 6))
        self.check(sbox, "Cân âm lượng chuẩn YouTube", self.loud).pack(anchor="w", padx=16, pady=(0, 6))
        self.check(sbox, "Xuất kèm phụ đề .srt", self.srt).pack(anchor="w", padx=16, pady=(0, 6))
        self.check(sbox, "Mỗi đoạn thành một file riêng", self.split_files).pack(anchor="w", padx=16, pady=(0, 14))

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
            "Bấm đúp (hoặc phím cách) để nghe một câu. Câu nào vấp thì bấm \"Đọc lại câu này\" (mỗi lần ra một kiểu khác), "
            "hoặc sửa chữ\nrồi đọc lại. Đổi tốc độ, khoảng nghỉ ở trang đầu cũng chỉ cần bấm LƯU LẠI FILE, không phải đọc lại.")).grid(row=0, column=0, columnspan=2, sticky="w",
                                                                    pady=(0, 12))
        box = self.card(root)
        box.grid(row=1, column=0, sticky="nsew", padx=(0, 14))
        self.seg_list = self.listbox(box)
        sb = ctk.CTkScrollbar(box, command=self.seg_list.yview, button_color=C["btn"])
        self.seg_list.config(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y", padx=(0, 4), pady=8)
        self.seg_list.pack(side="left", fill="both", expand=True, padx=(12, 4), pady=12)
        self.seg_list.bind("<Double-Button-1>", lambda _e: self.play_segment())
        self.seg_list.bind("<space>", lambda _e: self.play_segment())
        side = ctk.CTkFrame(root, fg_color="transparent", width=230)
        side.grid(row=1, column=1, sticky="ns")
        self.button(side, "▶  Nghe câu này", self.play_segment, height=38).pack(fill="x")
        self.button(side, "⏩  Nghe liền từ câu này", self.play_from_segment, height=38).pack(fill="x", pady=(8, 0))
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

    # ---------- trang bài gần đây
    def _build_recent_tab(self):
        root = self.pages["recent"]
        ctk.CTkLabel(root, justify="left", anchor="w", text_color=C["soft"], font=self.font(13), text=(
            f"JVoice tự giữ {Sessions.KEEP} bài gần nhất, kể cả bài bị dừng giữa chừng. Bấm đúp để mở lại: nghe, sửa từng câu,\n"
            "đổi tốc độ rồi lưu lại, hoặc bấm CHUYỂN ĐỔI để đọc tiếp phần còn thiếu mà không phải đọc lại từ đầu.")).pack(
                anchor="w", pady=(0, 12))
        box = self.card(root)
        box.pack(fill="both", expand=True)
        self.recent_list = self.listbox(box)
        self.recent_list.pack(side="left", fill="both", expand=True, padx=16, pady=12)
        self.recent_list.bind("<Double-Button-1>", lambda _e: self.open_recent())
        side = ctk.CTkFrame(box, fg_color="transparent")
        side.pack(side="right", fill="y", padx=16, pady=12)
        self.open_recent_btn = self.button(side, "Mở bài này", self.open_recent, width=150)
        self.open_recent_btn.pack(fill="x")
        self.del_recent_btn = self.button(side, "Xóa khỏi danh sách", self.delete_recent, width=150)
        self.del_recent_btn.pack(fill="x", pady=8)
        self.recent = []

    def refresh_recent(self):
        self.recent = self.sessions.list()
        self.recent_list.delete(0, "end")
        for r in self.recent:
            when = time.strftime("%d/%m %H:%M", time.localtime(r["saved"]))
            part = "" if r["done"] == r["total"] else f"   (mới đọc {r['done']}/{r['total']} câu)"
            secs = int(r["seconds"])
            self.recent_list.insert("end", f"{when}   ·   {secs // 60}:{secs % 60:02d}   ·   {r['title']}{part}")
        if not self.recent:
            self.recent_list.insert("end", "Chưa có bài nào.")

    def _recent_selected(self):
        sel = self.recent_list.curselection()
        return self.recent[sel[0]] if sel and sel[0] < len(self.recent) else None

    def open_recent(self):
        r = self._recent_selected()
        if not r or self.busy:
            return
        now = self.text.get("1.0", "end-1c").strip()

        def done(job):
            source = job.get("source") or ""
            if now and now != source.strip() and not messagebox.askyesno(
                    APP_NAME, "Ô văn bản đang có nội dung khác. Thay bằng văn bản của bài này?"):
                self.status.set("Chưa mở bài, văn bản của bạn vẫn giữ nguyên.")
                return
            self.text.delete("1.0", "end")
            self.text.insert("1.0", source)
            self._on_text_change()
            self.job = job
            if job["paths"] and os.path.isfile(job["paths"][0]):
                self.set_last_output(job["paths"][0])
            for v in (job["voice"], MY_PREFIX + job["voice"]):
                if v in self.voice_combo.cget("values"):
                    self.voice_var.set(v)
            self.temperature.set(job["temp"])
            self.refresh_segments()
            self.show_page("fix")
            self.status.set(f"Đã mở lại bài \"{job['title']}\".")

        self.run_bg(lambda: self.sessions.load(r["id"]), done, "Đang mở bài...")

    def delete_recent(self):
        r = self._recent_selected()
        if r and not self.busy and messagebox.askyesno(
                APP_NAME, f"Xóa bài \"{r['title']}\" khỏi danh sách?\nFile mp3/wav đã xuất vẫn còn nguyên."):
            self.sessions.delete(r["id"])
            self.refresh_recent()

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
        for b in (self.convert_btn, self.clone_btn, self.preview_btn, self.redo_btn, self.edit_btn, self.save_btn,
                  self.open_recent_btn, self.del_recent_btn):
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
            "auto_fix": bool(self.auto_fix.get()), "srt": bool(self.srt.get()), "loud": bool(self.loud.get()),
            "gap_sentence": round(self.gap_sentence.get(), 2), "gap_para": round(self.gap_para.get(), 2),
            "draft": self.text.get("1.0", "end-1c"),
            "dictionary": self.dict_text.get("1.0", "end-1c"),
        })
        save_config(self.cfg)

    def _autosave_draft(self):
        """Giữ văn bản đang gõ, lỡ tắt máy cũng không mất."""
        draft = self.text.get("1.0", "end-1c")
        if self.ready and draft != self.cfg.get("draft"):
            try:
                self.remember()
            except OSError:
                traceback.print_exc()
        self.after(10000, self._autosave_draft)

    def export_options(self):
        return {"speed": round(self.speed.get(), 2), "gap_sentence": self.gap_sentence.get(),
                "gap_para": self.gap_para.get(), "loud": bool(self.loud.get()), "srt": bool(self.srt.get())}

    def _on_ctrl_enter(self, _e=None):
        if not self.converting:
            self.convert()
        return "break"

    def stop_convert(self):
        self.stop_event.set()
        self.convert_btn.configure(state="disabled", text="Đang dừng...")
        self.status.set("Đang dừng, chờ đọc nốt câu dở vài giây. Các câu đã đọc được giữ lại.")

    def _reusable(self):
        """Các câu đã đọc ổn ở bài đang mở, tra theo khóa."""
        return {sg["key"]: sg for sg in (self.job["segs"] if self.job else [])
                if sg["wav"] is not None and sg["key"] and (not sg["warn"] or sg.get("ok"))}

    def convert(self):
        if self.busy or not self.ready:
            return
        source = self.text.get("1.0", "end-1c")
        text = clean_markup(source).strip()
        if not text:
            messagebox.showwarning(APP_NAME, "Bạn chưa dán văn bản.")
            return
        skipped = list(dict.fromkeys(parse_tags(text)[1]))
        self.remember()
        voice, temp, ext = self.current_voice(), self.temperature.get(), self.fmt.get()
        opts, auto, words = self.export_options(), self.auto_fix.get(), self.dictionary()
        out_dir = self.output_dir.get()
        named = self.file_name.get().strip()
        base = safe_name(named or time.strftime("voice_%Y%m%d_%H%M%S"))
        paras = split_paragraphs(text)
        groups = [[p] for p in paras] if self.split_files.get() else [paras]
        old = self._reusable()
        segs = []
        for fi, group in enumerate(groups):
            for para in group:
                sents = split_sentences(para)
                for k, sent in enumerate(sents):
                    key = take_key(sent, words, voice, temp)
                    had = old.get(key, {})
                    segs.append({"file": fi, "para_end": k == len(sents) - 1, "text": sent, "key": key,
                                 "wav": had.get("wav"), "warn": had.get("warn", ""), "marks": had.get("marks", []),
                                 "ok": had.get("ok", False)})
        todo = [sg for sg in segs if sg["wav"] is None]
        if not todo and messagebox.askyesno(
                APP_NAME, "Các câu này đã đọc rồi.\n\nCó: đọc lại toàn bộ thành bản mới.\n"
                          "Không: giữ giọng đã đọc, chỉ xuất lại file (nhanh)."):
            for sg in segs:
                sg.update(wav=None, warn="", marks=[], ok=False)
            todo = segs
        reused = len(segs) - len(todo)
        names = [f"{base}_{i:03d}" for i in range(1, len(groups) + 1)] if len(groups) > 1 else [base]
        paths = []
        for name in names:
            path = os.path.join(out_dir, f"{name}.{ext}")
            n = 2
            while os.path.exists(path):
                path = os.path.join(out_dir, f"{name} ({n}).{ext}")
                n += 1
            paths.append(path)
        first = re.sub(r"\s+", " ", TAG_RE.sub(" ", text)).strip()
        sid = f"{time.strftime('%Y%m%d_%H%M%S')}_{time.time_ns() % 1000000:06d}"
        if self.job and self.job.get("source") == source and any(sg["wav"] is None for sg in self.job["segs"]):
            sid = self.job["id"]  # đọc tiếp bài vừa dừng: ghi đè đúng bài đó trong Bài gần đây
        job = {"id": sid,
               "title": named or (first[:60] + ("..." if len(first) > 60 else "")), "source": source,
               "segs": segs, "paths": paths, "voice": voice, "temp": temp}
        chars = sum(len(sg["text"]) for sg in todo) or 1
        self.stop_event = stop = threading.Event()
        self.player.stop()
        self._show_position()
        self.job = job  # hiện danh sách câu ngay; câu nào đọc xong là nghe được luôn
        self.refresh_segments()
        self._wave_peaks = None
        self._prog_max = chars
        self.converting = True
        self._set_prog(0)
        state = {"chars": 0, "count": 0, "t0": time.time()}

        def progress(sg):  # chạy ở luồng nền
            state["chars"] += len(sg["text"])
            state["count"] += 1
            left = (time.time() - state["t0"]) * (chars - state["chars"]) / state["chars"]
            self.after(0, show, segs.index(sg), state["count"], state["chars"], left)

        def show(i, count, n_chars, left):
            self._set_prog(n_chars)
            self._update_segment_row(i)
            if not stop.is_set():
                eta = f"còn khoảng {left / 60:.0f} phút" if left >= 90 else f"còn khoảng {left:.0f} giây"
                self.status.set(f"Đã đọc {count}/{len(todo)} câu · {eta}" + (f" · dùng lại {reused} câu cũ" if reused else ""))

        def work():
            try:
                finished = self.engine.speak_many(todo, voice, temp, words, auto, stop, progress)
                if finished:
                    os.makedirs(out_dir, exist_ok=True)
                    self.after(0, self.status.set, "Đang ghép và xuất file...")
                    self.write_job(job, opts)
            finally:
                if any(sg["wav"] is not None for sg in segs):
                    self._save_session(job)
            return finished, time.time() - state["t0"]

        def cleanup():
            self.converting = False
            self.convert_btn.configure(text="▶  CHUYỂN ĐỔI", command=self.convert, fg_color=C["accent"],
                                       hover_color=C["accent_hover"])
            self.refresh_segments()

        def failed(err):
            cleanup()
            self.status.set(f"Lỗi: {err}")
            messagebox.showerror(APP_NAME, f"{err}\n\nCác câu đã đọc được giữ lại, bấm CHUYỂN ĐỔI để đọc tiếp.")

        def done(res):
            cleanup()
            finished, secs = res
            if not finished:
                have = sum(sg["wav"] is not None for sg in segs)
                self.status.set(f"Đã dừng, giữ lại {have}/{len(segs)} câu. Bấm CHUYỂN ĐỔI để đọc tiếp.")
                return
            self.set_last_output(paths[0])
            bad = sum(1 for sg in segs if sg["warn"])
            msg = f"Xong trong {secs:.0f} giây · " + (
                f"đã lưu {len(paths)} file" if len(paths) > 1 else os.path.basename(paths[0]))
            if bad:
                msg += f"  ·  {bad} câu nghi lỗi, xem trang Sửa câu đọc lỗi."
            self.status.set(msg)
            extra = f"⚠ Có {bad} câu tool nghi bị lỗi, xem lại ở trang \"Sửa câu đọc lỗi\"." if bad else ""
            if skipped:
                extra += ("\n" if extra else "") + "Thẻ JVoice chưa làm được nên đã bỏ qua: " + ", ".join(skipped[:8])
            self.show_done("Đã tạo xong", paths, extra)

        self.run_bg(work, done, "Đang chuyển đổi...", failed=failed)
        self.convert_btn.configure(state="normal", text="■  DỪNG", command=self.stop_convert, fg_color="#b4394a",
                                   hover_color="#93293a")

    def _save_session(self, job):
        """Lưu vào Bài gần đây; lỗi (vd đầy ổ đĩa) thì chỉ ghi log, không làm hỏng việc chính."""
        try:
            self.sessions.save(job)
        except Exception:  # noqa: BLE001
            traceback.print_exc()

    def write_job(self, job, opts):
        """Ghép các câu và ghi ra file, kèm phụ đề nếu bật."""
        job["spans"] = {}
        for fi, path in enumerate(job["paths"]):
            wav, spans, marks = assemble(job, fi, opts)
            if not len(wav):
                continue
            save_audio(wav, path, opts["speed"], opts["loud"])
            job["spans"][path] = (spans, opts["speed"])
            if opts["srt"]:
                with open(os.path.splitext(path)[0] + ".srt", "w", encoding="utf-8-sig") as f:
                    f.write(make_srt(marks, opts["speed"]))

    # ---------- sửa từng câu
    def _segment_row(self, i):
        sg = self.job["segs"][i]
        mark = "⚠ " if sg["warn"] else "… " if sg["wav"] is None else "   "
        txt = sg["text"] if len(sg["text"]) < 140 else sg["text"][:137] + "..."
        return f"{mark}{i + 1:>3}. {txt}"

    def _update_segment_row(self, i):
        """Vẽ lại một dòng, giữ nguyên dòng đang chọn."""
        chosen = i in self.seg_list.curselection()
        self.seg_list.delete(i)
        self.seg_list.insert(i, self._segment_row(i))
        if chosen:
            self.seg_list.selection_set(i)
        self._paint_segment(i)

    def refresh_segments(self, keep=None):
        self.seg_list.delete(0, "end")
        self._now_seg = None
        if not self.job:
            return
        for i in range(len(self.job["segs"])):
            self.seg_list.insert("end", self._segment_row(i))
            self._paint_segment(i)
        bad = sum(1 for sg in self.job["segs"] if sg["warn"])
        self.fix_info.set(f"{len(self.job['segs'])} câu, {bad} câu nghi lỗi. File: " + ", ".join(
            os.path.basename(p) for p in self.job["paths"][:5]))
        if keep is not None:
            self.seg_list.selection_set(keep)
            self.seg_list.see(keep)

    def _seg_index(self):
        sel = self.seg_list.curselection()
        if not self.job or not sel:
            messagebox.showinfo(APP_NAME, "Chọn một câu trong danh sách trước.")
            return None
        return sel[0]

    def _read_segment(self):
        """Câu đang chọn, nếu đã đọc xong."""
        i = self._seg_index()
        if i is not None and self.job["segs"][i]["wav"] is None:
            self.status.set(f"Câu {i + 1} chưa đọc xong.")
            return None
        return i

    def play_segment(self):
        i = self._read_segment()
        if i is None:
            return
        wav, speed = self.job["segs"][i]["wav"], self.speed.get()
        self.play_audio(f"câu {i + 1}", lambda out: save_audio(wav, out, speed),
                        {i: (0.0, len(wav) / SAMPLE_RATE)}, speed)

    def play_from_segment(self):
        """Phát cả bài (bản mới nhất, chưa cần lưu) bắt đầu từ câu đang chọn."""
        i = self._read_segment()
        if i is None:
            return
        opts = self.export_options()
        wav, spans, _marks = assemble(self.job, self.job["segs"][i]["file"], opts)
        self.play_audio("cả bài", lambda out: save_audio(wav, out, opts["speed"], opts["loud"]),
                        spans, opts["speed"], start=spans[i][0])

    def _redo(self, i, new_text=None):
        job = self.job
        sg = job["segs"][i]
        text = new_text if new_text is not None else sg["text"]
        voice, temp, words = job["voice"], self.temperature.get(), self.dictionary()

        def work():
            res = self.engine.speak_tagged(text, voice, temp, words)
            if text != sg["text"]:
                # sửa luôn trong văn bản gốc, để lần chuyển đổi sau không quay lại câu cũ
                src = job.get("source") or ""
                if src.count(sg["text"]) == 1:
                    job["source"] = src.replace(sg["text"], text)
            old_text, sg["text"] = sg["text"], text
            sg["wav"], sg["warn"], sg["marks"] = res
            sg["key"], sg["ok"] = take_key(text, words, voice, job["temp"]), True
            self._save_session(job)
            return old_text

        def done(old_text):
            if old_text != text and self.text.get("1.0", "end-1c").count(old_text) == 1:
                at = self.text.search(old_text, "1.0", "end")
                if at:
                    self.text.delete(at, f"{at}+{len(old_text)}c")
                    self.text.insert(at, text)
                    self._on_text_change()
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
        missing = sum(sg["wav"] is None for sg in job["segs"])
        if missing and not messagebox.askyesno(
                APP_NAME, f"Còn {missing} câu chưa đọc. Xuất file chỉ gồm các câu đã đọc?\n\n"
                          "Muốn đọc nốt thì chọn Không rồi bấm CHUYỂN ĐỔI ở trang đầu."):
            return
        self.remember()
        opts = self.export_options()

        def work():
            for p in job["paths"]:
                os.makedirs(os.path.dirname(p), exist_ok=True)
            self.write_job(job, opts)
            return job["paths"]

        def done(paths):
            self.status.set("Đã lưu lại: " + ", ".join(os.path.basename(p) for p in paths))
            self.set_last_output(paths[0])
            self.show_done("Đã lưu lại", paths)

        self.run_bg(work, done, "Đang lưu lại file...")

    def preview(self):
        if self.busy or not self.ready:
            return
        voice, temp, speed = self.current_voice(), self.temperature.get(), self.speed.get()

        def done(wav):
            self.status.set("Đang phát thử.")
            self.play_audio("đọc thử", lambda out: save_audio(wav, out, speed))

        self.run_bg(lambda: self.engine.speak_checked(SAMPLE_TEXT, voice, temp)[0], done,
                    f"Đang tạo câu đọc thử bằng giọng {voice}...")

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
        start, length = self._seconds(self.start_sec, 0.0), self._seconds(self.len_sec, 8.0)
        self.play_audio("đoạn mẫu", lambda out: run_ffmpeg(
            ["-ss", f"{start:.2f}", "-t", f"{length:.2f}", "-i", src, "-ac", "1", "-ar", "44100", "-acodec", "pcm_s16le", out]))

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
        self.player.close()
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
        if self.converting and not messagebox.askyesno(
                APP_NAME, "JVoice đang đọc dở. Vẫn đóng?\nCác câu đã đọc được giữ trong \"Bài gần đây\"."):
            return
        try:
            self.remember()
            if self.converting and any(sg["wav"] is not None for sg in self.job["segs"]):
                self.stop_event.set()
                self._save_session(self.job)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
        self.player.close()
        if self.player.path:
            self._drop_temp(self.player.path)
        self.destroy()
        os._exit(0)  # không chờ các câu đang đọc dở ở luồng nền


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
