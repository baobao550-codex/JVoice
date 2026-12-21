"""So file audio với văn bản gốc: chép lời bằng faster-whisper rồi đối chiếu từng câu.
Dùng: python check_audio.py audio.mp3 [script.txt] [--model small]"""
import argparse, difflib, re, sys, unicodedata


def norm_words(t):
    t = unicodedata.normalize("NFC", t.lower())
    return re.findall(r"\w+", t)


def strip_tone(t):
    t = unicodedata.normalize("NFD", t)
    return "".join(c for c in t if unicodedata.category(c) != "Mn").replace("đ", "d")


def same_sound(a, b):
    """Khác dấu, khác s/x, ch/tr, d/gi/r hoặc chỉ khác khoảng trắng: máy nghe dễ nhầm, không chắc là lỗi."""
    def k(t):
        t = strip_tone(t).replace(" ", "")
        for x, y in (("tr", "ch"), ("gi", "d"), ("r", "d"), ("x", "s")):
            t = t.replace(x, y)
        return t
    return k(a) == k(b)


def fmt(s):
    m, s = divmod(s, 60)
    return f"{int(m):02d}:{s:04.1f}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("audio"); ap.add_argument("script", nargs="?"); ap.add_argument("--model", default="small")
    a = ap.parse_args()
    from faster_whisper import WhisperModel
    model = WhisperModel(a.model, device="cpu", compute_type="int8")
    segs, _ = model.transcribe(a.audio, language="vi", word_timestamps=True, beam_size=5, vad_filter=False,
                               condition_on_previous_text=False)
    words = [w for s in segs for w in (s.words or [])]
    asr = [(nw, w.start, w.end) for w in words for nw in norm_words(w.word)]
    print("=== CHÉP LỜI ===")
    print(" ".join(w.word.strip() for w in words))
    # khoảng lặng dài giữa các từ
    gaps = [(asr[i][2], asr[i + 1][1]) for i in range(len(asr) - 1) if asr[i + 1][1] - asr[i][2] > 1.2]
    for g in gaps:
        print(f"[LẶNG] {fmt(g[0])} - {fmt(g[1])} ({g[1]-g[0]:.1f}s)")
    if not a.script:
        return
    ref_text = open(a.script, encoding="utf-8").read()
    ref = norm_words(ref_text)
    hyp = [x[0] for x in asr]
    sm = difflib.SequenceMatcher(a=ref, b=hyp, autojunk=False)
    issues = []
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            continue
        t = asr[min(j1, len(asr) - 1)][1] if asr else 0
        ctx = " ".join(ref[max(0, i1 - 4):i1])
        issues.append((t, op, " ".join(ref[i1:i2]), " ".join(hyp[j1:j2]), ctx))
    acc = sm.ratio() * 100
    print(f"\n=== SO VỚI VĂN BẢN: khớp {acc:.1f}% ({len(ref)} từ gốc, {len(hyp)} từ nghe được) ===")
    labels = {"replace": "ĐỌC KHÁC", "delete": "THIẾU", "insert": "THỪA/LẶP"}
    minor = 0
    for t, op, r, h, ctx in issues:
        if op == "replace" and same_sound(r, h):
            minor += 1  # chỉ khác dấu: thường do máy nghe nhầm, nghe lại cho chắc
            print(f"[CÓ THỂ DO MÁY NGHE - nghe lại] ~{fmt(t)}  gốc «{r}»  →  nghe «{h}»")
            continue
        print(f"[{labels[op]}] ~{fmt(t)}  sau '...{ctx}':  gốc «{r}»  →  nghe «{h}»")
    if not issues:
        print("Không thấy lệch chữ nào.")


if __name__ == "__main__":
    main()
