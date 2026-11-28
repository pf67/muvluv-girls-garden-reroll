import argparse
import os
import unittest
from PIL import Image

import muvluv_driver as md
import run_reroll as rr
from target_matcher import RoundGachaTracker, build_target_specs, match_targets_in_text


class TargetMatcherTest(unittest.TestCase):
    def test_official_simplified_chinese_names(self):
        self.assertEqual(match_targets_in_text("尤莉亚·巴恩斯"), {"yuria"})
        self.assertEqual(match_targets_in_text("尤莉亚·伯恩斯"), {"yuria"})
        self.assertEqual(match_targets_in_text("榊野希罗"), {"hiiro"})
        self.assertEqual(match_targets_in_text("榊野绯世"), {"hiiro"})
        self.assertEqual(match_targets_in_text("多萝西娅·柯克兰"), {"dorothea"})
        self.assertEqual(match_targets_in_text("埃维·莱纳哈特"), {"evie"})
        self.assertEqual(match_targets_in_text("蕾拉·詹金斯"), {"laila"})
        self.assertEqual(match_targets_in_text("菲·德雷泽"), {"fee"})
        self.assertEqual(match_targets_in_text("莉迪亚·埃尔德里奇"), {"lydia"})

    def test_evie_and_laila_are_distinct(self):
        hits = match_targets_in_text("SSR 埃维·莱纳哈特 与 SSR 蕾拉·詹金斯")
        self.assertEqual(hits, {"evie", "laila"})

    def test_false_positive_exclusions_for_fee(self):
        self.assertEqual(match_targets_in_text("崔亦菲", allow_short_fee=True), set())
        self.assertEqual(match_targets_in_text("菲尔博尔根·格弗勒", allow_short_fee=True), set())
        self.assertEqual(match_targets_in_text("期间限定芭菲", allow_short_fee=True), set())
        self.assertEqual(match_targets_in_text("崔亦菲 与 菲·德雷泽", allow_short_fee=True), {"fee"})
        self.assertEqual(match_targets_in_text("菲", allow_short_fee=True), {"fee"})
        self.assertEqual(match_targets_in_text("个人资料 菲", allow_short_fee=False), set())

    def test_duplicate_same_character_does_not_graduate(self):
        tracker = RoundGachaTracker()
        tracker.record_pull_evidence(1, "p1.png", ["尤莉亚·巴恩斯"], ["尤莉亚·巴恩斯"])
        tracker.record_pull_evidence(2, "p2.png", ["尤莉亚·巴恩斯"], ["尤莉亚"])
        res = tracker.evaluate_graduation(required_distinct=2)
        self.assertFalse(res["should_stop"])
        self.assertEqual(res["distinct_count"], 1)

    def test_one_target_plus_non_target_ssr_does_not_graduate(self):
        tracker = RoundGachaTracker()
        tracker.record_pull_evidence(1, "p1.png", ["榊野希罗", "阿妮丝·贝内特"], ["榊野希罗", "阿妮丝·贝内特"])
        res = tracker.evaluate_graduation(required_distinct=2)
        self.assertFalse(res["should_stop"])
        self.assertEqual(res["matched_ids"], ["hiiro"])

    def test_two_distinct_targets_across_pulls_graduates(self):
        tracker = RoundGachaTracker()
        tracker.record_pull_evidence(1, "p1.png", ["榊野希罗"], ["榊野希罗"])
        tracker.record_pull_evidence(2, "p2.png", ["菲·德雷泽"], ["菲·德雷泽"])
        res = tracker.evaluate_graduation(required_distinct=2)
        self.assertTrue(res["should_stop"])
        self.assertEqual(res["decision"], "graduate_confirmed")
        self.assertEqual(res["matched_ids"], ["fee", "hiiro"])

    def test_fail_closed_when_only_vlm_sees_second_target(self):
        tracker = RoundGachaTracker()
        tracker.record_pull_evidence(1, "p1.png", ["多萝西娅·柯克兰"], ["多萝西娅·柯克兰", "莉迪亚·埃尔德里奇"])
        res = tracker.evaluate_graduation(required_distinct=2)
        self.assertTrue(res["should_stop"])
        self.assertEqual(res["decision"], "hold_for_human_review")

    def test_custom_target_specs_aliases_and_marquee_split(self):
        specs = build_target_specs(["鸣泷七彩|七彩", "姬川泉花", "阿妮丝·贝内特"])
        self.assertEqual(len(specs), 3)
        tracker = RoundGachaTracker(target_specs=specs)
        tracker.record_pull_evidence(1, "p1.png", ["鸣泷七彩"], ["七彩"])
        tracker.record_pull_evidence(2, "p2.png", ["内特   阿妮丝"], ["阿妮丝·贝内特"])
        res1 = tracker.evaluate_graduation(required_distinct=1)
        self.assertTrue(res1["should_stop"])
        res2 = tracker.evaluate_graduation(required_distinct=2)
        self.assertTrue(res2["should_stop"])
        self.assertEqual(res2["distinct_count"], 2)
        res3 = tracker.evaluate_graduation(required_distinct=3)
        self.assertFalse(res3["should_stop"])

    def test_url_normalizers(self):
        self.assertEqual(
            md.normalize_ocr_urls("http://127.0.0.1:18082/"),
            ("http://127.0.0.1:18082/ocr", "http://127.0.0.1:18082/health"),
        )
        self.assertEqual(
            md.normalize_ocr_urls("http://10.0.0.2:9000/ocr"),
            ("http://10.0.0.2:9000/ocr", "http://10.0.0.2:9000/health"),
        )
        self.assertEqual(
            md.normalize_vlm_urls("http://127.0.0.1:18080"),
            ("http://127.0.0.1:18080/v1/chat/completions", "http://127.0.0.1:18080/v1/models"),
        )
        self.assertEqual(
            md.normalize_vlm_urls("https://api.example.com/v1/chat/completions"),
            ("https://api.example.com/v1/chat/completions", "https://api.example.com/v1/models"),
        )

    def test_resolve_runtime_settings_from_config_and_cli_overrides(self):
        def make_args(**kw):
            defaults = {
                "config": None,
                "game_exe": None,
                "ocr_url": None,
                "vlm_url": None,
                "vlm_model": None,
                "vlm_api_key": None,
                "birthday": None,
                "birthday_month": None,
                "birthday_day": None,
                "target_characters": None,
                "required_target_count": None,
                "max_rounds": None,
                "idle_guard_ms": None,
            }
            defaults.update(kw)
            return argparse.Namespace(**defaults)

        base = rr.resolve_runtime_settings(make_args())
        self.assertEqual((base["birthday_month"], base["birthday_day"]), (6, 7))
        self.assertEqual(base["required_target_count"], 2)
        self.assertEqual(len(base["target_specs"]), 7)
        self.assertTrue(base["game_exe"].endswith("muv_luv_girlsgardenx_cl.exe"))

        overridden = rr.resolve_runtime_settings(
            make_args(
                game_exe=r"E:\Games\MuvLuv\muv_luv_girlsgardenx_cl.exe",
                ocr_url="http://127.0.0.1:28082/ocr",
                vlm_url="http://127.0.0.1:28080",
                vlm_model="auto",
                birthday="8月15日",
                target_characters=["鸣泷七彩,菲·德雷泽"],
                required_target_count=1,
            )
        )
        self.assertEqual(overridden["game_exe"], r"E:\Games\MuvLuv\muv_luv_girlsgardenx_cl.exe")
        self.assertEqual(overridden["ocr_url"], "http://127.0.0.1:28082/ocr")
        self.assertEqual(overridden["vlm_url"], "http://127.0.0.1:28080")
        self.assertEqual(overridden["vlm_model"], "auto")
        self.assertEqual((overridden["birthday_month"], overridden["birthday_day"]), (8, 15))
        self.assertEqual(overridden["required_target_count"], 1)
        self.assertEqual(len(overridden["target_specs"]), 2)

        paths = md.configure_runtime_paths(game_exe=overridden["game_exe"])
        self.assertEqual(paths["game_dir"], r"E:\Games\MuvLuv")
        self.assertTrue(paths["wgc_helper"].endswith("WgcCapture.exe"))
        md.configure_runtime_paths()

        with self.assertRaises(ValueError):
            rr.resolve_runtime_settings(make_args(birthday="6-31"))
        with self.assertRaises(ValueError):
            rr.resolve_runtime_settings(make_args(target_characters=["鸣泷七彩"], required_target_count=2))

    def test_detail_screen_ssr_check_on_round6_fixtures(self):
        r6 = os.path.join(
            os.path.dirname(__file__),
            "runs",
            "run-20261127-012913",
            "round-006",
        )
        for fn in ("roster-target-check-01.png", "roster-target-check-02.png"):
            fp = os.path.join(r6, fn)
            if os.path.isfile(fp):
                ok, reason = rr.is_character_detail_ssr(Image.open(fp).convert("RGB"), [])
                self.assertTrue(ok, f"{fn} failed: {reason}")


if __name__ == "__main__":
    unittest.main()
