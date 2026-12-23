"""Kiểm tra nhanh phần lõi (không cần model). Chạy: python -m unittest discover kiem_tra"""
import os
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import jvoice_bieu_cam as bc  # noqa: E402
import jvoice_loi as loi  # noqa: E402

_loader = SourceFileLoader("jvoice_app", os.path.join(ROOT, "JVoice.pyw"))
app = module_from_spec(spec_from_loader("jvoice_app", _loader))
_loader.exec_module(app)
SR = app.SAMPLE_RATE


def seg(text, secs, file=0, para_end=False, warn=""):
    wav = None if secs is None else np.full(int(SR * secs), 0.1, dtype=np.float32)
    marks = [] if secs is None else [(0.0, secs, text)]
    return {"file": file, "para_end": para_end, "text": text, "wav": wav, "warn": warn, "marks": marks,
            "key": ("Hải Đăng", 0.6, text), "ok": False}


class FakeEngine(app.Engine):
    def __init__(self, workers=4, fail_on=None):
        super().__init__()
        self.workers, self.fail_on, self.active, self.peak = workers, fail_on, 0, 0
        self.guard = threading.Lock()

    def speak(self, text, voice, temperature):
        with self.guard:
            self.active += 1
            self.peak = max(self.peak, self.active)
        time.sleep(0.02)
        with self.guard:
            self.active -= 1
        if text == self.fail_on:
            raise RuntimeError("hỏng")
        return np.full(int(SR * 0.25 * app.count_syllables(text)), 0.1, dtype=np.float32)


class Text(unittest.TestCase):
    def test_markup(self):
        self.assertEqual(loi.clean_markup("## Tiêu đề 🎉\n- **Ý một** nhé\n---\nxem [đây](https://a.vn/x)"),
                         "Tiêu đề \nÝ một nhé\n\nxem đây")

    def test_markup_keeps_tags_and_math(self):
        for t in ("Anh ấy [thở dài] rồi đi.", "2 * 3 * 4 = 24", "snake_case_name", "-5 độ", "Dòng 1\n\nDòng 2"):
            self.assertEqual(loi.clean_markup(t), t)

    def test_numbers(self):
        for a, b in {"giá 50k thôi": "giá 50 nghìn thôi", "video 4k": "video 4k", "màn 4K": "màn 4K",
                     "có $500 nhé": "có 500 đô la nhé", "$1.5 tỷ": "1,5 tỷ đô la", "lãi 1.5 tỷ": "lãi 1,5 tỷ",
                     "1.500 tỷ": "1.500 tỷ", "100$": "100 đô la", "1.2.3 triệu": "1.2.3 triệu"}.items():
            self.assertEqual(loi.fix_numbers(a), b)


class Tags(unittest.TestCase):
    # danh sách người dùng gửi: mọi thẻ đều phải có tác dụng
    WANTED = """bật cười|cười lớn|cười khúc khích|cười trừ|cười gượng|cười mỉm|laughs|giggles|snickers|chuckles|hít sâu|
        thở phào|nghẹn giọng|run giọng|nức nở|ngậm ngùi|thút thít|inhales deeply|exhales|sigh of relief|crying|sobs|hắng giọng|
        tặc lưỡi|chép miệng|ho nhẹ|hắt hơi|ngáp|nuốt nước bọt|há hốc|clears throat|tutting|coughs|sneezes|yawns|gulps|gasps|
        thì thầm|nói nhỏ|giọng trầm|nói chậm lại|nói nhanh hơn|hào hứng|ngạc nhiên|mỉa mai|nghiêm túc|buồn bã|dịu dàng|
        nhấn mạnh|whispers|low voice|slowly|excited|surprised|sarcastic|serious|sad|gently|tạm dừng|ngừng hai nhịp|
        lặng đi một giây|pause|long pause"""

    def test_every_tag_has_effect(self):
        plain = bc.parse_tags("Chào bạn.")[0]
        for t in [x.strip() for x in self.WANTED.split("|")] + [t for _g, ts in bc.MENU for t in ts]:
            parts, skipped = bc.parse_tags(f"[{t}] Chào bạn.")
            self.assertEqual(skipped, [], t)
            self.assertNotEqual(parts, plain, t)

    def test_sound_files_exist(self):
        for effects, *_ in bc._COMPILED:
            for e in effects:
                if isinstance(e, bc.Sfx):
                    self.assertGreater(len(bc.load_sound(e.name)), SR * 0.2)
                elif isinstance(e, bc._Style):
                    self.assertIn(e.name, bc.STYLES)

    def test_scope(self):
        say = lambda t: [(p.text, p.styles) for p in bc.parse_tags(t)[0] if isinstance(p, bc.Say)]
        self.assertEqual(say("[thì thầm] Đừng nói. Tôi biết."), [("Đừng nói.", ("thi_tham",)), ("Tôi biết.", ())])
        self.assertEqual(say("[buồn bã] [nói chậm lại] Anh đi rồi."), [("Anh đi rồi.", ("buon", "cham"))])
        self.assertEqual(say("[nhấn mạnh] không bao giờ, bỏ cuộc."), [("không bao giờ,", ("nhan_manh",)), ("bỏ cuộc.", ())])

    def test_not_tags(self):
        self.assertEqual(bc.parse_tags("Anh ấy (buồn) nói [1] (năm 2020).")[0],
                         [bc.Say("Anh ấy (buồn) nói [1] (năm 2020).", ())])
        self.assertEqual(bc.parse_tags("[cuối video] A [nghỉ hưu] b")[1], ["[cuối video]", "[nghỉ hưu]"])
        self.assertEqual(bc.parse_tags("[cười khẽ] Ừ."), ([bc.Say("Ừ.", ())], []))

    def test_style_on_own_line(self):
        self.assertEqual(app.split_sentences("Câu một dài hơn sáu mươi ký tự để không bị gộp với câu nào khác nhé.\n[thì thầm]\nCâu hai."),
                         ["Câu một dài hơn sáu mươi ký tự để không bị gộp với câu nào khác nhé.", "[thì thầm] Câu hai."])

    def test_styles_change_audio(self):
        t = np.arange(SR * 2) / SR
        wav = (0.2 * np.sign(np.sin(2 * np.pi * 150 * t))).astype(np.float32)
        out = {n: bc.apply_style(wav, (n,), app.filter_audio) for n in bc.STYLES}
        for n, y in out.items():
            self.assertTrue(np.isfinite(y).all() and abs(y).max() < 1, n)
            tempo = bc.merge_styles((n,))["tempo"]
            self.assertAlmostEqual(len(y) / SR, 2 / tempo, delta=0.15, msg=n)
        self.assertLess(out["noi_nho"].std(), wav.std() * 0.6)
        self.assertGreater(out["nhan_manh"].std(), wav.std() * 1.2)
        self.assertIs(bc.apply_style(wav, (), None), wav)


class Effects(unittest.TestCase):
    LIST = [{"file": "ho_gam", "the": "hổ gầm", "goi_khac": ["cọp gầm", "tiger roar"], "nhom": "Con vật"},
            {"file": "mua", "the": "mưa rơi", "goi_khac": ["mưa"], "nhom": "Thiên nhiên"}]

    def test_lookup(self):
        with mock.patch.object(bc, "_EFFECT_INDEX", bc._index_effects(self.LIST)):
            for t in ("hổ gầm", " Hổ Gầm ", "tiếng hổ gầm", "ho gam", "cọp gầm", "tiger roar"):
                self.assertEqual(bc.parse_tags(f"[{t}] Chạy đi!"), ([bc.Sfx("am_thanh/ho_gam"), bc.Say("Chạy đi!", ())], []), t)
            self.assertEqual(bc.parse_tags("Trời (mưa) to.")[0], [bc.Say("Trời (mưa) to.", ())])  # ngoặc tròn là lời văn
            self.assertEqual(bc.parse_tags("[hổ gầm, dừng 2 giây]")[0], [bc.Sfx("am_thanh/ho_gam"), 2.0])
        self.assertEqual(bc.parse_tags("[hổ bay] Chạy.")[1], ["[hổ bay]"])

    def test_amount(self):
        tiger = lambda sec=None, times=1: [bc.Sfx("am_thanh/ho_gam", sec, times)]
        with mock.patch.object(bc, "_EFFECT_INDEX", bc._index_effects(self.LIST)):
            for t, want in {"hổ gầm - 2 giây": tiger(2), "hổ gầm - 2 lần": tiger(times=2), " hổ gầm-1,5 giây": tiger(1.5),
                            "hổ gầm – hai lần": tiger(times=2), "ho gam - 2 giay": tiger(2), "hổ gầm 3s": tiger(3),
                            "hổ gầm x3": tiger(times=3), "hổ gầm - 2 giây - 3 lần": tiger(2, 3), "hổ gầm - 3 lần - 2 giây": tiger(2, 3),
                            "hổ gầm - 2 giây/ 3 lần": tiger(2, 3), "hổ gầm - 3 lần/2 giây": tiger(2, 3), "ho gam - 2 giay / 3 lan": tiger(2, 3),
                            "hổ gầm - 2 giây/3 lần, mưa": tiger(2, 3) + [bc.Sfx("am_thanh/mua")], "hổ gầm/mưa": tiger() + [bc.Sfx("am_thanh/mua")],
                            "hổ gầm - 999 giây": tiger(60), "khoảng lặng - 5 giây": [5.0], "khoảng lặng 5 giây": [5.0],
                            "khoảng lặng - mười giây": [10], "khoang lang - 5 giay": [5.0], "im lặng: 1,5 giây": [1.5],
                            "hổ gầm - 1,5 giây, mưa - 3 giây": tiger(1.5) + [bc.Sfx("am_thanh/mua", 3)],
                            "ho - 2 lần": [bc.Sfx("ho", None, 2)]}.items():
                self.assertEqual(bc.parse_tags(f"[{t}]"), (want, []), t)
            self.assertEqual(bc.parse_tags("[cười - 2 lần]")[0], bc.parse_tags("[cười] [cười]")[0])
            self.assertEqual(bc.parse_tags("[rồng - 2 giây] A")[1], ["[rồng - 2 giây]"])
            self.assertNotEqual(app.take_key("[hổ gầm - 2 giây]", (), "x", .6), app.take_key("[hổ gầm]", (), "x", .6))

    def test_length(self):
        wav = np.sin(np.arange(SR * 3) * 0.05).astype(np.float32) * 0.5
        with mock.patch.dict(bc._cache, {"am_thanh/ho_gam": wav, "am_thanh/mua": wav}), mock.patch.object(bc, "_LOOPED", {"am_thanh/mua"}):
            for name in ("ho_gam", "mua"):
                for sec, times, want in ((2, 1, 2), (7.5, 1, 7.5), (None, 2, 6.2), (2, 3, 6.4), (3, 1, 3)):
                    y = bc.render_sound(bc.Sfx("am_thanh/" + name, sec, times))
                    self.assertAlmostEqual(len(y) / SR, want, places=3)
                    self.assertTrue(np.isfinite(y).all() and abs(y).max() < 1)
            quiet = lambda y: min(np.sqrt((y[i:i + 2400] ** 2).mean()) for i in range(0, SR * 7, 2400))
            self.assertGreater(quiet(bc.render_sound(bc.Sfx("am_thanh/mua", 7.5))), 0.2)  # nối liền, không hở
            self.assertEqual(quiet(bc.render_sound(bc.Sfx("am_thanh/ho_gam", 7.5))), 0)
        late = np.concatenate([np.full(SR * 2, 0.01, np.float32), np.full(SR, 0.5, np.float32)])  # tiếng chính nằm ở cuối
        self.assertGreater(bc.fit_sound(late, 1).max(), 0.4)

    def test_every_effect_plays(self):
        for e in bc.EFFECTS:
            for name in [e["the"], *e["goi_khac"]]:
                self.assertEqual(bc.parse_tags(f"[{name}]")[0], [bc.Sfx("am_thanh/" + e["file"])], name)
            wav = bc.load_sound("am_thanh/" + e["file"])
            self.assertTrue(SR * 0.05 < len(wav) < SR * 6 and wav.ndim == 1, e["the"])


class Srt(unittest.TestCase):
    def test_times_and_speed(self):
        s = loi.make_srt([(0, 2, "Xin chào."), (2.5, 5, "Tạm biệt.")], speed=1.25)
        self.assertIn("1\n00:00:00,000 --> 00:00:01,600\nXin chào.\n", s)
        self.assertIn("2\n00:00:02,000 --> 00:00:04,000\nTạm biệt.\n", s)

    def test_split(self):
        text = "Nhiều người nghĩ rằng giàu có là do may mắn, nhưng sự thật thì lại khác hẳn so với những gì họ vẫn thường tưởng tượng ra."
        lines = loi.split_caption(text)
        self.assertEqual(" ".join(lines), text)
        self.assertTrue(all(len(x) <= 80 for x in lines))
        self.assertEqual("".join(loi.split_caption("a" * 200)), "a" * 200)


class Assemble(unittest.TestCase):
    OPTS = {"gap_sentence": 0.5, "gap_para": 1.0}

    def test_spans(self):
        job = {"segs": [seg("a", 1), seg("b", 2, para_end=True), seg("c", 1), seg("d", None), seg("khác", 9, file=1)]}
        wav, spans, marks = app.assemble(job, 0, self.OPTS)
        self.assertEqual(spans, {0: (0, 1), 1: (1.5, 3.5), 2: (4.5, 5.5)})
        self.assertEqual([m[0] for m in marks], [0, 1.5, 4.5])
        self.assertAlmostEqual(len(wav) / SR, 5.5)

    def test_loudness_and_speed(self):
        t = np.arange(SR * 4) / SR
        quiet = (0.06 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "a.wav")
            app.save_audio(quiet, p, speed=2.0, loud=True)
            self.assertAlmostEqual(app.audio_duration(p), 2.0, delta=0.05)
            self.assertLess(abs(app.loudness_gain(p)), 1.0)
            app.save_audio(np.zeros(SR, dtype=np.float32), p, loud=True)  # toàn khoảng lặng: không lỗi


class Reading(unittest.TestCase):
    def test_parallel_order_and_marks(self):
        segs = [seg(f"câu số {i} đây nhé", None) for i in range(12)]
        e = FakeEngine()
        self.assertTrue(e.speak_many(segs, "x", 0.6, (), True, threading.Event(), lambda s: None))
        self.assertGreater(e.peak, 1)
        self.assertTrue(all(s["wav"] is not None and s["marks"][0][2] == s["text"] for s in segs))

    def test_pause_tag_marks(self):
        wav, _w, marks = FakeEngine().speak_tagged("Một hai [dừng 2 giây] ba bốn [cười]", "x", 0.6)
        self.assertEqual([(m[0], m[2]) for m in marks], [(0, "Một hai"), (2.5, "ba bốn")])

    def test_stop_keeps_finished(self):
        segs, stop, seen = [seg(f"câu số {i}", None) for i in range(40)], threading.Event(), []

        def progress(s):
            seen.append(s)
            if len(seen) == 5:
                stop.set()
        self.assertFalse(FakeEngine().speak_many(segs, "x", 0.6, (), True, stop, progress))
        have = sum(s["wav"] is not None for s in segs)
        self.assertTrue(5 <= have < 20)

    def test_error_reported(self):
        segs = [seg(f"câu số {i}", None) for i in range(10)]
        with self.assertRaises(RuntimeError):
            FakeEngine(fail_on="câu số 3").speak_many(segs, "x", 0.6, (), True, threading.Event(), lambda s: None)

    def test_key(self):
        k = lambda t, w=(), temp=0.6: app.take_key(t, w, "x", temp)
        self.assertEqual(k("Chào AI"), k("Chào  AI"))
        self.assertNotEqual(k("Chào AI"), k("Chào AI", [("AI", "ây ai")]))
        self.assertNotEqual(k("Chào"), k("Chào", temp=0.7))
        self.assertNotEqual(k("Chào [cười]"), k("Chào"))
        self.assertNotEqual(k("[thì thầm] Chào"), k("Chào"))
        self.assertNotEqual(k("[ho] Chào"), k("Chào"))


class SessionStore(unittest.TestCase):
    def test_roundtrip_and_prune(self):
        with tempfile.TemporaryDirectory() as d:
            st = loi.Sessions(d)
            job = {"id": "a", "title": "Bài", "source": "x", "voice": "Hải Đăng", "temp": 0.6, "paths": ["p.mp3"],
                   "segs": [seg("một", 1), seg("hai", None), seg("ba", 2, warn="ngắn")]}
            st.save(job)
            st.save(job)  # lưu đè
            self.assertEqual(len(os.listdir(os.path.join(d, "a"))), 2)
            got = st.load("a")
            self.assertIsNone(got["segs"][1]["wav"])
            np.testing.assert_allclose(got["segs"][2]["wav"], job["segs"][2]["wav"], atol=1e-4)
            self.assertEqual(got["segs"][0]["key"], job["segs"][0]["key"])
            self.assertEqual(got["segs"][0]["marks"], [(0.0, 1, "một")])
            self.assertEqual((st.list()[0]["done"], st.list()[0]["total"]), (2, 3))
            os.makedirs(os.path.join(d, "hong"))  # thư mục hỏng thì bỏ qua
            for i in range(12):
                st.save({**job, "id": f"b{i:02d}"})
            self.assertEqual([r["id"] for r in st.list()], [f"b{i:02d}" for i in range(11, 1, -1)])


class Playback(unittest.TestCase):
    def test_seek_pause_tail(self):
        out = []
        p = loi.Player()
        p._output, p._silence = out.append, lambda: None
        with tempfile.TemporaryDirectory() as d:
            f = os.path.join(d, "a.wav")
            app.save_audio(np.zeros(SR * 4, dtype=np.float32), f)
            p.load(f)
            p.play()
            self.assertEqual(out[-1], f)
            p.seek(3)
            self.assertAlmostEqual(app.audio_duration(out[-1]), 1.0, places=1)
            time.sleep(0.05)
            p.pause()
            self.assertTrue(3.04 < p.position < 3.5 and not p.playing)
            p.play()
            p._started -= 5
            self.assertTrue(p.tick())
            self.assertEqual((p.playing, p.position), (False, 0.0))
            p.close()


if __name__ == "__main__":
    unittest.main()
