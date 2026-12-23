# -*- coding: utf-8 -*-
"""Thẻ biểu cảm của JVoice: hiểu thẻ [tiếng Việt] / [tiếng Anh] và tạo ra hiệu ứng nghe được.

Engine chỉ tự tạo được 3 âm: [cười], [thở dài], [hắng giọng]; thẻ khác nó đọc thành chữ. JVoice quy mọi thẻ về:
- ENGINE: một trong 3 âm đó, bằng chính giọng đang đọc;
- ÂM THU SẴN: phát file trong am_mieng/ (ho, hắt hơi, ngáp, cười lớn...), nguồn ghi ở am_mieng/NGUON.md;
- HIỆU ỨNG: tiếng động như [hổ gầm], [máy khoan], phát file trong am_thanh/, danh sách ở am_thanh/danh_sach.json;
- SẮC THÁI: đọc bình thường rồi xử lý âm thanh (thì thầm, trầm, chậm, run...), có tác dụng tới hết câu;
- KHOẢNG LẶNG; hoặc bỏ qua nếu không hiểu."""
import json
import os
import re
import unicodedata
from collections import namedtuple

SAMPLE_RATE = 48000
SOUNDS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "am_mieng")
EFFECTS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "am_thanh")

TAG_RE = re.compile(r"\[[^\[\]\n]{1,60}\]|\([^()\n]{1,40}\)")
SOUND_RE = re.compile(r"\[(?:cười|thở dài|hắng giọng)\]")  # thẻ gửi thẳng cho engine

Say = namedtuple("Say", "text styles")  # chữ để đọc + các sắc thái
# âm thu sẵn; tên có "/" là hiệu ứng trong am_thanh/. sec: độ dài mỗi lần (None = nguyên bản), times: số lần
Sfx = namedtuple("Sfx", "name sec times", defaults=(None, 1))
_Engine = namedtuple("_Engine", "tag")
_Style = namedtuple("_Style", "name")
_SILENT = object()  # hiểu thẻ nhưng cố ý không tạo âm

# Sắc thái: tempo (nhân tốc độ), pitch (nửa cung), gain (dB), bass/treble (dB), run (độ rung 0-1),
# whisper (thì thào), temp (cộng vào mức Biểu cảm của engine), formant (True = trầm cả chất giọng)
STYLES = {
    "thi_tham": dict(whisper=True, tempo=0.94, gain=-3),
    "noi_nho": dict(gain=-8, tempo=0.96, treble=-3),
    "tram": dict(pitch=-2.5, formant=True, bass=2, tempo=0.97),
    "cham": dict(tempo=0.8),
    "nhanh": dict(tempo=1.22),
    "hao_hung": dict(tempo=1.1, pitch=1.5, gain=2, treble=2, temp=0.15),
    "ngac_nhien": dict(tempo=1.04, pitch=2.5, gain=1.5, temp=0.15),
    "mia_mai": dict(tempo=0.87, pitch=0.8, treble=2),
    "nghiem_tuc": dict(tempo=0.93, pitch=-1.2, gain=1, temp=-0.1),
    "buon": dict(tempo=0.84, pitch=-1.2, gain=-3, treble=-3, temp=-0.1),
    "ngam_ngui": dict(tempo=0.86, pitch=-0.8, gain=-4, treble=-3, run=0.25),
    "diu_dang": dict(tempo=0.92, gain=-3, bass=2, treble=-4),
    "am_ap": dict(tempo=0.95, pitch=-0.8, bass=3, treble=-3),
    "nhan_manh": dict(tempo=0.86, gain=4),
    "run": dict(tempo=0.94, gain=-1, run=1.0),
    "nghen": dict(tempo=0.86, pitch=-0.5, gain=-4, treble=-3, run=0.6),
    "thuong": {},
}

_LAUGH_HOW = (r"(?: (?:nhẹ|nhàng|nhỏ|hì|hihi|buồn|vui|vẻ|thành|tiếng|một|cái|hơi|hiền|ấm|áp|ngượng|ngùng|xòa|xoà|rất|thật|"
              r"softly|quietly|lightly))*")
_SIGH_HOW = (r"(?: (?:khẽ|nhẹ|nhàng|nhỏ|một|cái|hơi|tiếng|mệt|mỏi|nặng|nề|não|chán|nản|thất|vọng|buồn|dài|ra|rất|thật|"
             r"softly|quietly|heavily))*")
_CRY_HOW = r"(?: (?:nhẹ|khẽ|nhỏ|lên|một|cái|tiếng|softly|quietly))*"
_V = r"(?:giọng |nói |đọc |bằng giọng |giọng nói |in an? )?"          # [giọng buồn], [nói buồn]
_E = r"(?:(?: lại| hơn| dần| đi| lên| xuống| rất| một chút| giọng| tone| voice)*)"

# (tác dụng, mẫu) - so cả thẻ, dòng trên được ưu tiên
_TAGS = [
    # người dùng không muốn có tiếng cười ở [cười khẽ] (engine cười quá ngắn, nghe cụt)
    ([_SILENT], r"(?:khẽ cười|cười (?:rất |hơi )?khẽ)"),
    # --- cười
    ([Sfx("bat_cuoi")], r"(?:bật|phì|òa|oà) cười(?: thành tiếng| lớn| to)?|laugh(?:s|ing|ter)?|bursts? (?:out|into) laugh(?:ing|ter)"),
    ([Sfx("cuoi_lon")], r"(?:phá lên )?cười (?:rất )?(?:lớn|to|phá lên|vang|ha hả|haha|ha ha|sảng khoái|khoái chí|giòn tan|rộ|rộ lên)"
     r"|phá lên cười|(?:loud |big )laugh(?:s|ing|ter)?|laugh(?:s|ing)? (?:loudly|hard|out loud)"),
    ([Sfx("cuoi_khuc_khich")], r"cười (?:khúc khích|rúc rích|hihi|hi hi|hehe|he he)|khúc khích|giggl(?:e|es|ing)(?: softly)?"),
    ([Sfx("cuoi_tru")], r"cười (?:trừ|xòa|xoà|ngượng|ngượng ngùng)|awkward laugh|laughs? (?:awkwardly|nervously)|nervous laugh(?:ter)?"),
    ([Sfx("cuoi_guong")], r"cười (?:gượng|gượng gạo|nhạt|khổ|mỉa|mỉa mai|khinh|khinh bỉ|chua chát|cay đắng|lạnh|lạnh lùng)"
     r"|(?:fake|forced|bitter) laugh"),
    ([Sfx("cuoi_mim")], r"(?:cười mỉm|mỉm cười)" + _LAUGH_HOW + r"|smil(?:e|es|ing)|snicker(?:s|ing)?|smirk(?:s|ing)?"),
    ([_Engine("[cười]")], r"cười" + _LAUGH_HOW + r"|(?:soft |light |small )?chuckl(?:e|es|ing)" + _LAUGH_HOW
     + r"|(?:soft |light |small )laugh|laughs? (?:softly|quietly|lightly)"),
    # --- hơi thở, cảm xúc
    ([Sfx("hit_sau")], r"(?:lấy hơi|hít|hít vào|hít thở|hít một hơi)(?: thật)?(?: sâu| dài)?|(?:deep )?(?:inhale|breath)(?:s|ing)?(?: deeply)?"
     r"|(?:inhaling|breathes?|breathing)(?: in)?(?: deeply)?|takes? a (?:deep )?breath"),
    ([Sfx("tho_phao")], r"thở (?:phào|ra|hắt|hắt ra)(?: nhẹ| nhẹ nhõm| nhõm| dài| một cái| một hơi)*|exhal(?:e|es|ing)(?: deeply| slowly)?"
     r"|(?:sighs? (?:of|in|with) relief)|relieved sigh"),
    ([_Engine("[thở dài]")], r"(?:khẽ )?thở dài" + _SIGH_HOW + r"|(?:soft |deep |heavy )?sigh(?:s|ing)?" + _SIGH_HOW),
    ([Sfx("nuc_no"), _Style("run")], r"(?:khóc|nức nở|khóc nức nở|òa khóc|oà khóc|bật khóc|nghẹn ngào khóc)" + _CRY_HOW
     + r"|cr(?:y|ies|ying)" + _CRY_HOW + r"|sob(?:s|bing)?" + _CRY_HOW + r"|weep(?:s|ing)?"),
    ([Sfx("thut_thit"), _Style("nghen")], r"(?:khóc )?(?:thút thít|sụt sịt|sụt sùi)" + _CRY_HOW + r"|sniff(?:s|ing|le|les|ling)?"),
    ([_Style("nghen")], r"(?:giọng )?(?:nghẹn|nghẹn ngào|nghẹn lại|nghẹn giọng|nghẹn lời)|(?:voice )?chok(?:ed|ing)(?: up)?|voice break(?:s|ing)"),
    ([_Style("run")], r"(?:giọng )?(?:run|run run|run rẩy|run giọng)|trembling(?: voice)?|shaky(?: voice)?|voice trembl(?:es|ing)"),
    ([_Style("ngam_ngui")], _V + r"(?:ngậm ngùi|bùi ngùi|xúc động|xót xa)|emotional|wistful(?:ly)?"),
    # --- âm miệng
    ([_Engine("[hắng giọng]")], r"(?:khẽ )?(?:hắng giọng|đằng hắng|tằng hắng)(?: nhẹ| khẽ| một cái| một tiếng)*"
     r"|clear(?:s|ing)? (?:his |her |their )?throat"),
    ([Sfx("tac_luoi")], r"(?:tặc|tắc|chậc) lưỡi|chậc(?: chậc)?|tut(?:s|ting)?(?: tut)?|tsk(?: tsk)?|clicks? tongue"),
    ([Sfx("chep_mieng")], r"(?:chép|chẹp) (?:miệng|môi)|(?:lip smack|smack(?:s|ing)? (?:his |her )?lips)"),
    ([Sfx("ho_nhe")], r"(?:khẽ )?(?:ho nhẹ|ho khẽ|húng hắng ho|ho khẽ một tiếng|ho một tiếng)|(?:light |soft |small )cough|coughs? (?:softly|lightly)"),
    ([Sfx("ho")], r"ho(?: khan| lớn| sặc sụa| mạnh)?|cough(?:s|ing)?"),
    ([Sfx("hat_hoi")], r"(?:hắt|nhảy) (?:hơi|xì|mũi)|hắt xì hơi|sneez(?:e|es|ing)"),
    ([Sfx("ngap")], r"ngáp(?: dài| ngắn| ngủ| một cái)*|yawn(?:s|ing)?"),
    ([Sfx("nuot")], r"nuốt (?:nước bọt|khan|nước miếng)|gulp(?:s|ing)?|swallow(?:s|ing)?(?: hard)?"),
    ([Sfx("ha_hoc")], r"há (?:hốc|hốc mồm|hốc miệng|miệng)|(?:giật mình|thở gấp)|gasp(?:s|ing)?"),
    # --- sắc thái giọng
    ([_Style("thi_tham")], _V + r"(?:thì thầm|thì thào|thầm thì)" + _E + r"|whisper(?:s|ing|ed)?"),
    ([_Style("noi_nho")], _V + r"(?:nhỏ|khẽ|nhỏ nhẹ|nhỏ giọng|hạ giọng|thỏ thẻ)" + _E + r"|hạ giọng|nhỏ giọng|quiet(?:ly)?|softly"),
    ([_Style("tram")], _V + r"(?:trầm|trầm ấm|trầm lắng|trầm thấp)" + _E + r"|(?:low|deep) (?:voice|tone)"),
    ([_Style("cham")], _V + r"(?:chậm|chậm rãi|từ từ|từ tốn)" + _E + r"|slow(?:s|ly|er|ing)?(?: down)?"),
    ([_Style("nhanh")], _V + r"(?:nhanh|dồn dập|gấp gáp|vội|vội vã)" + _E + r"|fast(?:er)?|quick(?:ly|er)?|rushed|hurried(?:ly)?"),
    ([_Style("hao_hung")], _V + r"(?:hào hứng|phấn khích|phấn khởi|háo hức|vui|vui vẻ|vui tươi|hồ hởi|sôi nổi)" + _E
     + r"|excited(?:ly)?|happ(?:y|ily)|cheerful(?:ly)?|enthusiastic(?:ally)?"),
    ([_Style("ngac_nhien")], _V + r"(?:ngạc nhiên|bất ngờ|kinh ngạc|sửng sốt|sốc)" + _E + r"|surprised|shocked|amazed|astonished"),
    ([_Style("mia_mai")], _V + r"(?:mỉa mai|châm biếm|giễu cợt|mỉa)" + _E + r"|sarcastic(?:ally)?|mocking(?:ly)?"),
    ([_Style("nghiem_tuc")], _V + r"(?:nghiêm túc|nghiêm nghị|nghiêm|dứt khoát|đanh thép)" + _E + r"|serious(?:ly)?|stern(?:ly)?|firm(?:ly)?"),
    ([_Style("buon")], _V + r"(?:buồn|buồn bã|buồn rầu|u buồn|đau buồn|thất vọng|chán nản)" + _E + r"|sad(?:ly)?|sorrowful(?:ly)?|disappointed"),
    ([_Style("diu_dang")], _V + r"(?:dịu dàng|nhẹ nhàng|dịu|êm ái|êm dịu|trìu mến)" + _E + r"|gentl(?:e|y)|tender(?:ly)?|soft(?: voice| tone)?"),
    ([_Style("am_ap")], _V + r"(?:ấm áp|ấm)" + _E + r"|warm(?:ly)?(?: voice| tone)?"),
    ([_Style("nhan_manh")], _V + r"(?:nhấn mạnh|nhấn giọng|nhấn)" + _E + r"|emphasi[sz](?:e|es|ed|ing)|emphatic(?:ally)?"),
    ([_Style("thuong")], _V + r"(?:bình thường|thường|tự nhiên)" + _E + r"|normal(?: voice)?|neutral"),
]



def _load_effects():
    """Đọc am_thanh/danh_sach.json: [{file, the, goi_khac, nhom, noi}]. Thiếu hoặc hỏng file thì coi như chưa có hiệu ứng nào."""
    try:
        with open(os.path.join(EFFECTS_DIR, "danh_sach.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return []


EFFECTS = _load_effects()
_NUMBERS = {"nửa": 0.5, "một": 1, "hai": 2, "vài": 2, "ba": 3, "bốn": 4, "năm": 5, "sáu": 6, "bảy": 7, "tám": 8, "chín": 9, "mười": 10}
MAX_SEC, MAX_TIMES = 60.0, 20
_PAUSE = r"(?:tạm )?(?:ngừng|ngưng|dừng|nghỉ|ngắt)(?: nghỉ)?|(?:khoảng |im )?lặng|pause[sd]?|silence|beat"
_PAUSE_HOW = (r"(?: (?:lại|đi|giọng|nửa|một|hai|vài|ba|bốn|năm|nhịp|chút|lát|lúc|hơi|giây|s|sec|seconds?|ngắn|dài|lâu|rất|nhẹ|"
              r"khoảng|trong|short|long|for|\d+(?:[.,]\d+)?(?:s|giây)?))*")

# Danh sách cho nút "Chèn thẻ" trong app: (nhóm, [thẻ])
MENU = [
    ("Tiếng cười", ["cười", "bật cười", "cười lớn", "cười khúc khích", "cười trừ", "cười gượng", "cười mỉm"]),
    ("Hơi thở, cảm xúc", ["hít sâu", "thở dài", "thở phào", "nghẹn giọng", "run giọng", "nức nở", "ngậm ngùi", "thút thít"]),
    ("Âm miệng", ["hắng giọng", "tặc lưỡi", "chép miệng", "ho nhẹ", "hắt hơi", "ngáp", "nuốt nước bọt", "há hốc"]),
    ("Sắc thái (tới hết câu)", ["thì thầm", "nói nhỏ", "giọng trầm", "giọng ấm áp", "nói chậm lại", "nói nhanh hơn", "hào hứng",
                                "ngạc nhiên", "mỉa mai", "nghiêm túc", "buồn bã", "dịu dàng", "nhấn mạnh"]),
    ("Nhịp ngắt", ["tạm dừng", "ngừng một nhịp", "ngừng hai nhịp", "lặng đi một giây", "nghỉ dài", "khoảng lặng - 2 giây",
                   "khoảng lặng - 5 giây"]),
]


# Hiệu ứng cho nút "Chèn thẻ", chia theo nhóm như trong danh_sach.json
EFFECT_MENU = [(g, [e["the"] for e in EFFECTS if e["nhom"] == g]) for g in dict.fromkeys(e["nhom"] for e in EFFECTS)]


# ----------------------------------------------------------------- hiểu thẻ
def _plain(t):
    t = unicodedata.normalize("NFD", t.lower().replace("đ", "d"))
    return "".join(c for c in t if unicodedata.category(c) != "Mn")


def _index_effects(effects):
    """Tên thẻ -> hiệu ứng, gồm cả cách gọi khác và cách gõ không dấu. Trùng nhau thì tên chính, rồi mục đứng trước được ưu tiên."""
    names = [(e["the"], e) for e in effects] + [(a, e) for e in effects for a in e.get("goi_khac", [])]
    out = {}
    for form in (str, _plain):
        for name, e in names:
            out.setdefault(form(name), [Sfx("am_thanh/" + e["file"])])
    return out


_EFFECT_INDEX = _index_effects(EFFECTS)
_COMPILED = [(fx, re.compile(p), re.compile(_plain(p))) for fx, p in _TAGS]
_PAUSE_RE = re.compile(f"(?:short |long )?(?:{_PAUSE}){_PAUSE_HOW}")
_PAUSE_PLAIN_RE = re.compile(_plain(_PAUSE_RE.pattern))


def _pause_seconds(name):
    """Độ dài khoảng lặng của thẻ ngừng/nghỉ, hoặc None nếu không phải thẻ đó."""
    name = re.sub(r"\s*[-–—:]\s*", " ", name)  # [khoảng lặng - 5 giây]
    if not (_PAUSE_PLAIN_RE if name.isascii() else _PAUSE_RE).fullmatch(name):
        return None
    words = _plain(name)
    m = re.search(r"\d+(?:[.,]\d+)?", words)
    num = float(m.group().replace(",", ".")) if m else next(
        (v for k, v in _NUMBERS.items() if re.search(rf"\b{_plain(k)}\b", words)), None)
    if re.search(r"giay|\bs\b|\ds\b|sec", words):
        return min(num or 1.0, MAX_SEC)
    if re.search(r"\b(dai|lau|long)\b", words):
        return 1.5
    if "nhip" in words:
        return min(0.6 * (num or 1), MAX_SEC)
    if re.search(r"\b(ngan|nhe|chut|short)\b", words):
        return 0.4
    return min(num, MAX_SEC) if m else 0.6


# phần đuôi "- 2 giây", "- 2 lần", "- 2 giây/ 3 lần", "x2" của thẻ; so trên chữ đã bỏ dấu
_AMOUNT_RE = re.compile(r"(?:\s*[-–—:,/]\s*|\s+)(?:(\d+(?:[.,]\d+)?|" + "|".join(_plain(k) for k in _NUMBERS)
                        + r")\s*(giay|s|sec|seconds?|lan|times?|x)|x\s*(\d+))$")
_NUMBERS_PLAIN = {_plain(k): v for k, v in _NUMBERS.items()}


def _split_amount(name):
    """"hổ gầm - 2 giây - 3 lần" -> ("hổ gầm", 2.0, 3); không ghi thì là None."""
    sec = times = None
    while m := _AMOUNT_RE.search(_plain(name)):  # bỏ dấu không làm đổi số ký tự nên vị trí vẫn khớp
        num, unit = m.group(1) or m.group(3), m.group(2) or "x"
        value = _NUMBERS_PLAIN.get(num) or float(num.replace(",", "."))
        if unit in ("lan", "time", "times", "x"):
            times = min(MAX_TIMES, max(1, round(value)))
        else:
            sec = min(MAX_SEC, max(0.1, value))
        name = name[:m.start()]
    return name, sec, times


def _with_amount(effects, sec, times):
    """Áp số giây, số lần lên âm và khoảng lặng. Âm do engine tạo chỉ lặp được, sắc thái giọng thì giữ nguyên."""
    out = []
    for e in effects:
        if isinstance(e, Sfx):
            out.append(e._replace(sec=sec, times=times or 1))
        elif isinstance(e, _Engine):
            out += [e] * min(times or 1, 5)
        elif isinstance(e, (int, float)):
            out.append(min(MAX_SEC, (sec or e) * (times or 1)))
        else:
            out.append(e)
    return out


def _resolve_tag(tag):
    """Thẻ -> danh sách tác dụng (_Engine, Sfx, _Style hoặc số giây lặng); None = không biết thẻ này."""
    name = " ".join(unicodedata.normalize("NFC", tag[1:-1]).lower().strip(" .…!").split())

    def one(n):
        for effects, exact, plain in _COMPILED:
            # thẻ gõ không dấu ([cuoi lon]) thì so với mẫu bỏ dấu
            if exact.fullmatch(n) or (n.isascii() and plain.fullmatch(n)):
                return effects
        sec = _pause_seconds(n)
        if sec is not None:
            return [sec]
        return _EFFECT_INDEX.get(n) or _EFFECT_INDEX.get(re.sub(r"^(?:tiếng|tieng|âm thanh|am thanh) ", "", n))

    def one_with_amount(n):
        found = one(n)
        if found is None:
            base, sec, times = _split_amount(n)
            found = one(base) if sec or times else None
            found = found and _with_amount(found, sec, times)
        return found

    found = one_with_amount(name)
    if found is None:  # thẻ ghép: [cười trừ, ngừng một nhịp]
        pieces = [one_with_amount(n) for n in re.split(r"\s*(?:,(?!\d)|/(?!\s*\d)|[;+])\s*|\s+(?:rồi|và|and)\s+", name) if n]
        if not pieces or None in pieces:
            return None
        found = [e for p in pieces for e in p]
    return [e for e in found if e is not _SILENT]


def _is_effect(e):
    return isinstance(e, Sfx) and "/" in e.name


def has_style(text):
    """Trong đoạn này có thẻ sắc thái (thẻ tác dụng lên chữ đi sau nó) không."""
    return any(isinstance(e, _Style) for m in TAG_RE.finditer(text) for e in _resolve_tag(m.group()) or [])


def parse_tags(text):
    """Tách văn bản theo thẻ. Trả về (phần, thẻ bỏ qua); mỗi phần là Say, Sfx hoặc số giây lặng.
    Thẻ [ngoặc vuông] không hiểu thì không đọc lên; (ngoặc tròn) lạ, chỉ sắc thái hoặc hiệu ứng, và số như [1] thì giữ nguyên là văn bản."""
    parts, skipped, pos = [], [], 0
    buf, styles = "", ()

    def flush():
        nonlocal buf
        t = re.sub(r"\s+([,.!?;:…])", r"\1", " ".join(buf.split()))
        if re.search(r"\w", t):
            parts.append(Say(t, styles))
        buf = ""

    def add(t):
        """Thêm chữ; sắc thái chỉ kéo dài tới hết câu ([nhấn mạnh]: tới dấu câu gần nhất)."""
        nonlocal buf, styles
        while styles:
            ends = r"[.!?…,;:]+(?=\s|$)" if "nhan_manh" in styles else r"[.!?…]+(?=\s|$)"
            m = next((m for m in re.finditer(ends, t)
                      if re.search(r"\w", SOUND_RE.sub("", buf) + t[:m.start()])), None)
            if m is None:
                break
            buf += t[:m.end()]
            flush()
            styles, t = (), t[m.end():]
        buf += t

    for m in TAG_RE.finditer(text):
        tag = m.group()
        effects = _resolve_tag(tag)
        if tag[0] == "(" and (effects is None or any(isinstance(e, _Style) or _is_effect(e) for e in effects)):
            continue  # "(buồn)", "(mưa)" trong ngoặc tròn thường là lời văn thật
        if effects is None and not re.search(r"[^\W\d_]", tag):
            continue
        add(text[pos:m.start()] + " ")
        pos = m.end()
        if effects is None:
            skipped.append(tag)
        for e in effects or []:
            if isinstance(e, _Engine):
                buf += f" {e.tag} "
            elif isinstance(e, _Style):
                if re.search(r"\w", SOUND_RE.sub("", buf)):  # đổi sắc thái giữa câu
                    flush()
                    styles = ()
                styles = () if e.name == "thuong" else (*(s for s in styles if s != e.name), e.name)
            else:
                flush()
                parts.append(e)
    add(text[pos:])
    flush()
    return parts, skipped


# ----------------------------------------------------------------- tạo âm thanh
_cache = {}


def load_sound(name):
    """Âm thu sẵn (float32, 48 kHz)."""
    if name not in _cache:
        import soundfile as sf
        path = os.path.join(EFFECTS_DIR, name.split("/")[1] + ".ogg") if "/" in name else os.path.join(SOUNDS_DIR, name + ".flac")
        _cache[name] = sf.read(path, dtype="float32")[0]
    return _cache[name]


_LOOPED = {"am_thanh/" + e["file"] for e in EFFECTS if e.get("noi")}  # tiếng kéo dài (mưa, đám đông): nối liền khi cần dài hơn


def _fade(wav, sec_in, sec_out):
    import numpy as np
    wav = wav.copy()
    a, b = min(int(SAMPLE_RATE * sec_in), len(wav) // 2), min(int(SAMPLE_RATE * sec_out), len(wav) // 2)
    if a:
        wav[:a] *= np.sin(np.linspace(0, np.pi / 2, a, dtype=np.float32))
    if b:
        wav[-b:] *= np.cos(np.linspace(0, np.pi / 2, b, dtype=np.float32))
    return wav


def fit_sound(wav, sec, looped=False):
    """Cho âm dài đúng sec giây: dài quá thì lấy đoạn vang nhất, ngắn quá thì lặp lại cho đủ."""
    import numpy as np
    n = max(1, int(SAMPLE_RATE * sec))
    if n < len(wav):
        power = np.cumsum(np.concatenate([[0.0], wav.astype(np.float64) ** 2]))
        window = power[n:] - power[:-n]
        best = int(window.argmax())
        # ưu tiên giữ phần mở đầu; chỉ dời đi khi phần chính của tiếng nằm ở sau
        start = 0 if window[0] >= 0.5 * window[best] else best
        return _fade(wav[start:start + n], 0.02 if start else 0.0, min(0.3, sec * 0.2))
    if n == len(wav):
        return wav
    out = np.zeros(n, dtype=np.float32)
    lap = min(int(SAMPLE_RATE * 0.5), len(wav) // 3) if looped else -int(SAMPLE_RATE * 0.2)
    pos = 0
    while pos < n:
        piece = wav if pos == 0 or not looped else _fade(wav, lap / SAMPLE_RATE, 0)
        piece = piece[:n - pos]
        out[pos:pos + len(piece)] += piece
        pos += len(wav) - lap
    return _fade(np.clip(out, -0.97, 0.97), 0.0, min(0.3, sec * 0.2))


def render_sound(sfx):
    """Âm của một thẻ, đã tính số giây và số lần."""
    import numpy as np
    wav = load_sound(sfx.name)
    if sfx.sec:
        wav = fit_sound(wav, sfx.sec, sfx.name in _LOOPED)
    if sfx.times > 1:
        gap = np.zeros(int(SAMPLE_RATE * 0.2), dtype=np.float32)
        wav = np.concatenate([wav] + [gap, wav] * (sfx.times - 1))
    return wav


def merge_styles(names):
    """Gộp nhiều sắc thái thành một bộ thông số: tempo nhân với nhau, còn lại cộng dồn."""
    out = dict(tempo=1.0, pitch=0.0, gain=0.0, bass=0.0, treble=0.0, run=0.0, temp=0.0, whisper=False, formant=False)
    for n in names:
        for k, v in STYLES[n].items():
            out[k] = out[k] * v if k == "tempo" else (out[k] or v) if isinstance(v, bool) else out[k] + v
    out["tempo"] = min(1.5, max(0.65, out["tempo"]))
    out["run"] = min(1.0, out["run"])
    return out


def style_filters(p):
    """Thông số -> chuỗi bộ lọc ffmpeg (rỗng nếu không cần)."""
    f = []
    if p["tempo"] != 1.0 or p["pitch"]:
        f.append(f"rubberband=tempo={p['tempo']:.3f}:pitch={2 ** (p['pitch'] / 12):.4f}"
                 f":formant={'shifted' if p['formant'] else 'preserved'}")
    if p["run"]:  # giọng run: cao độ và độ lớn cùng dao động khoảng 6 lần mỗi giây
        f.append(f"vibrato=f=6.2:d={0.12 * p['run']:.3f}")
        f.append(f"tremolo=f=5.4:d={0.4 * p['run']:.3f}")
    if p["bass"]:
        f.append(f"bass=g={p['bass']}:f=180")
    if p["treble"]:
        f.append(f"treble=g={p['treble']}:f=5000")
    if p["gain"]:
        f.append(f"volume={p['gain']}dB")
    return ",".join(f)


def whisper(wav):
    """Đổi giọng nói thành thì thào: giữ hình dạng phổ (khẩu hình) của từng khung, thay dây thanh bằng tiếng hơi."""
    import numpy as np
    n, hop = 2048, 512
    x = np.asarray(wav, dtype=np.float32)
    if len(x) < n:
        return x
    win = np.hanning(n + 1)[:-1].astype(np.float32)
    noise = np.random.default_rng(1).standard_normal(len(x) + 2 * n).astype(np.float32)
    padded = np.concatenate([np.zeros(n, np.float32), x, np.zeros(n, np.float32)])
    out, norm = np.zeros(len(padded), np.float32), np.zeros(len(padded), np.float32)
    freq = np.fft.rfftfreq(n, 1 / SAMPLE_RATE)
    # hơi thở gần như không có tiếng dưới 500 Hz và sáng hơn giọng thường
    tilt = np.clip(freq / 600, 0.03, 1) * np.clip(freq / 1500, 0.5, 2.2)
    lifter = np.zeros(n)
    keep = int(SAMPLE_RATE * 0.0022)  # bỏ phần lặp theo chu kỳ dây thanh, chỉ giữ đường bao phổ
    lifter[:keep] = lifter[-keep + 1:] = 1
    for i in range(0, len(padded) - n + 1, hop):
        mag = np.abs(np.fft.rfft(padded[i:i + n] * win))
        env = np.exp(np.fft.rfft(np.fft.irfft(np.log(mag + 1e-5), n) * lifter).real)
        z = np.fft.rfft(noise[i:i + n] * win)
        out[i:i + n] += np.fft.irfft(z * env * tilt, n).astype(np.float32) * win
        norm[i:i + n] += win ** 2
    y = (out / np.maximum(norm, 1e-3))[n:n + len(x)]
    level = np.sqrt((x ** 2).mean()) / (np.sqrt((y ** 2).mean()) + 1e-9)
    return np.clip(y * level * 0.6, -0.95, 0.95).astype(np.float32)


def apply_style(wav, names, run_filter):
    """Áp sắc thái lên âm thanh đã đọc. run_filter(wav, bộ lọc) chạy ffmpeg."""
    import numpy as np
    if not names or not len(wav):
        return wav
    p = merge_styles(names)
    if p["whisper"]:
        wav = whisper(wav)
        p["pitch"] = 0.0
    filters = style_filters(p)
    return np.clip(run_filter(wav, filters), -0.97, 0.97) if filters else wav
