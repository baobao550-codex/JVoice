# -*- coding: utf-8 -*-
"""Phần lõi của JVoice không dính tới giao diện: dọn văn bản, phụ đề SRT, bài gần đây, trình phát trong app."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import wave

SAMPLE_RATE = 48000


def write_json(path, data):
    """Ghi ra file tạm rồi mới thay, để mất điện giữa chừng không làm hỏng file cũ."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


# ----------------------------------------------------------------- dọn văn bản
_EMOJI = re.compile("[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U00002B00-\U00002BFF\U0000FE0F\U0000200B-\U0000200D\U00002060\U0000FEFF]")


def clean_markup(text):
    """Bỏ ký hiệu trình bày khi dán từ ChatGPT, web (**đậm**, # tiêu đề, gạch đầu dòng, emoji)."""
    text = _EMOJI.sub("", text)
    text = re.sub(r"\[([^\[\]\n]+)\]\(https?://[^)\s]+\)", r"\1", text)  # [chữ](link) -> chữ
    text = re.sub(r"(\*{1,3}|_{2,3}|`+)(?=\S)(.+?)(?<=\S)\1", r"\2", text)
    text = re.sub(r"(?m)^[ \t]*(?:#{1,6}[ \t]+|>[ \t]+|[-*•▪●–—][ \t]+)", "", text)
    text = re.sub(r"(?m)^[ \t]*[-*_=]{3,}[ \t]*$", "", text)
    return re.sub(r"[ \t]{2,}", " ", text)


def fix_numbers(text):
    """Vài cách viết mà engine đọc chưa thuận tai: 50k, $500, 1.5 tỷ. Số còn lại engine tự lo."""
    text = re.sub(r"(?<![\w.,])(\d{2,}(?:[.,]\d+)?|\d+[.,]\d+)k(?!\w)", r"\1 nghìn", text)
    text = re.sub(r"(?<!\w)\$\s?(\d+(?:[.,]\d+)*)((?:\s(?:nghìn|triệu|tỷ|tỉ))?)(?!\w)", r"\1\2 đô la", text)
    text = re.sub(r"(\d)\s?\$(?!\w)", r"\1 đô la", text)
    # dấu chấm thập phân kiểu Anh trước triệu/tỷ: 1.5 tỷ -> 1,5 tỷ (1.500 tỷ vẫn là một nghìn năm trăm)
    return re.sub(r"(?<![\d.,])(\d+)\.(\d{1,2})(?=\s(?:nghìn|triệu|tỷ|tỉ)(?!\w))", r"\1,\2", text)


# ----------------------------------------------------------------- phụ đề
def split_caption(text, max_chars=80):
    """Chia câu dài thành các dòng phụ đề, ưu tiên ngắt sau dấu câu."""
    out = []
    text = " ".join(text.split())
    while len(text) > max_chars:
        window = text[:max_chars + 1]
        cuts = [m.end() for m in re.finditer(r"[,;:.!?…]\s", window) if m.end() >= max_chars * 0.4]
        cut = cuts[-1] if cuts else window.rfind(" ")
        if cut <= 0:
            cut = max_chars
        elif not cuts and len(text) - cut < 12:  # đừng để dòng cuối chỉ còn một hai chữ
            half = text.rfind(" ", 0, len(text) // 2 + 1)
            cut = half if half > 0 else cut
        out.append(text[:cut].strip())
        text = text[cut:].strip()
    if text:
        out.append(text)
    return out


def _stamp(sec):
    ms = max(0, round(sec * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def make_srt(marks, speed=1.0):
    """marks: [(bắt đầu, kết thúc, chữ)] tính theo giây ở tốc độ gốc. Trả về nội dung file .srt."""
    blocks = []
    for start, end, text in marks:
        lines = split_caption(text)
        weights = [len(re.findall(r"\w+", x)) or 1 for x in lines]
        t, total = start, sum(weights)
        for line, w in zip(lines, weights):
            t2 = t + (end - start) * w / total
            blocks.append(f"{len(blocks) + 1}\n{_stamp(t / speed)} --> {_stamp(t2 / speed)}\n{line}\n")
            t = t2
    return "\n".join(blocks)


# ----------------------------------------------------------------- bài gần đây
class Sessions:
    """Lưu các bài đã đọc (từng câu + âm thanh) để tắt app rồi vẫn mở lại sửa tiếp được."""
    KEEP = 10
    SEG_KEYS = ("file", "para_end", "text", "warn", "marks", "key", "ok")
    JOB_KEYS = ("id", "title", "source", "voice", "temp", "paths")

    def __init__(self, root):
        self.root = root

    def save(self, job):
        import numpy as np
        import soundfile as sf
        folder = os.path.join(self.root, job["id"])
        os.makedirs(folder, exist_ok=True)
        segs, wavs = [], []
        for sg in job["segs"]:
            item = {k: sg.get(k) for k in self.SEG_KEYS}
            item["samples"] = None if sg["wav"] is None else len(sg["wav"])
            segs.append(item)
            if sg["wav"] is not None:
                wavs.append(np.asarray(sg["wav"], dtype=np.float32))
        # tên file âm thanh đổi mỗi lần lưu, job.json trỏ tới bản mới: không bao giờ lệch nhau
        audio = f"tieng_{time.time_ns()}.flac"
        sf.write(os.path.join(folder, audio), np.concatenate(wavs) if wavs else np.zeros(1, np.float32),
                 SAMPLE_RATE, format="FLAC", subtype="PCM_16")
        data = {k: job.get(k) for k in self.JOB_KEYS}
        data.update({"segs": segs, "audio": audio, "saved": time.time()})
        write_json(os.path.join(folder, "job.json"), data)
        for f in os.listdir(folder):
            if f.startswith("tieng_") and f != audio:
                _remove(os.path.join(folder, f))
        for old in self.list()[self.KEEP:]:
            self.delete(old["id"])

    def _read(self, sid):
        with open(os.path.join(self.root, sid, "job.json"), encoding="utf-8") as f:
            return json.load(f)

    def list(self):
        """Các bài đã lưu, mới nhất trước."""
        out = []
        try:
            ids = os.listdir(self.root)
        except OSError:
            return out
        for sid in ids:
            try:
                d = self._read(sid)
                segs = d["segs"]
                out.append({"id": sid, "title": d["title"], "saved": d["saved"], "voice": d["voice"],
                            "total": len(segs), "done": sum(s["samples"] is not None for s in segs),
                            "seconds": sum(s["samples"] or 0 for s in segs) / SAMPLE_RATE})
            except (OSError, ValueError, KeyError, TypeError):
                continue
        return sorted(out, key=lambda x: x["saved"], reverse=True)

    def load(self, sid):
        import soundfile as sf
        d = self._read(sid)
        audio, _sr = sf.read(os.path.join(self.root, sid, d["audio"]), dtype="float32")
        pos = 0
        for sg in d["segs"]:
            n = sg.pop("samples")
            sg["wav"] = None
            if n is not None:
                sg["wav"] = audio[pos:pos + n].copy()
                pos += n
            sg["marks"] = [tuple(m) for m in sg["marks"] or []]
            sg["key"] = tuple(sg["key"]) if sg["key"] else None
        d["id"] = sid
        return {k: d.get(k) for k in (*self.JOB_KEYS, "segs")}

    def delete(self, sid):
        shutil.rmtree(os.path.join(self.root, sid), ignore_errors=True)


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


# ----------------------------------------------------------------- phát tiếng trong app
class Player:
    """Phát file wav PCM16 ngay trong app: phát, tạm dừng, tua. Windows dùng winsound có sẵn của Python;
    nó không có tạm dừng/tua nên mỗi lần phát là cắt phần còn lại ra file tạm rồi phát từ đó."""

    def __init__(self):
        self.path = None
        self.length = 0.0
        self.playing = False
        self._offset = 0.0   # vị trí (giây) lúc bắt đầu phát
        self._started = 0.0
        self._proc = None
        self._tmp = None

    def load(self, path):
        self.stop()
        with wave.open(path, "rb") as w:
            self.length = w.getnframes() / w.getframerate()
        self.path, self._offset = path, 0.0

    @property
    def position(self):
        if not self.playing:
            return self._offset
        return min(self.length, self._offset + time.monotonic() - self._started)

    def play(self, start=None):
        if not self.path:
            return
        start = self.position if start is None else start
        self._silence()
        if start >= self.length - 0.05:
            start = 0.0
        self._offset = max(0.0, start)
        self._output(self._tail(self._offset))
        self._started, self.playing = time.monotonic(), True

    def pause(self):
        self._offset = self.position
        self.playing = False
        self._silence()

    def seek(self, sec):
        sec = min(max(0.0, sec), self.length)
        if self.playing:
            self.play(sec)
        else:
            self._offset = sec

    def stop(self):
        self._silence()
        self.playing, self._offset = False, 0.0

    def tick(self):
        """Gọi định kỳ; trả về True đúng lúc vừa phát hết."""
        if self.playing and self.position >= self.length:
            self.stop()
            return True
        return False

    def close(self):
        self.stop()
        if self._tmp:
            _remove(self._tmp)

    def _tail(self, start):
        if start <= 0.01:
            return self.path
        if self._tmp:
            _remove(self._tmp)
        fd, self._tmp = tempfile.mkstemp(prefix="jvoice_phat_", suffix=".wav")
        os.close(fd)
        with wave.open(self.path, "rb") as r, wave.open(self._tmp, "wb") as w:
            w.setparams(r.getparams())
            r.setpos(min(r.getnframes(), int(start * r.getframerate())))
            while True:
                data = r.readframes(1 << 18)
                if not data:
                    break
                w.writeframes(data)
        return self._tmp

    def _output(self, path):
        if sys.platform == "win32":
            import winsound
            winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
        elif shutil.which("ffplay"):
            self._proc = subprocess.Popen(["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", path])

    def _silence(self):
        if sys.platform == "win32":
            import winsound
            winsound.PlaySound(None, 0)
        elif self._proc:
            self._proc.terminate()
            self._proc.wait()
            self._proc = None
