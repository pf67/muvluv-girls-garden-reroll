import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

from PIL import Image

import run_reroll as runner


GRAY = (189, 189, 189)
PINK = (213, 92, 158)


def label(text, x, y, width, height):
    cx, cy = round(x * width), round(y * height)
    h = max(5, round(height * 0.023))
    return {"text": text, "nx": x, "ny": y, "bbox": [cx - h, cy - h // 2, cx + h, cy + h // 2]}


def form(fill=GRAY, status="请先通过验证", *, extra=(), size=(640, 360), footer=True):
    w, h = size
    img = Image.new("RGB", size, (31, 38, 47))
    img.paste(fill, (round(w * .2), round(h * .685), round(w * .8), round(h * .745)))
    texts = [("访客登入", .16), (status, .27), ("图像验证", .34), *extra, ("登入", .715)]
    if footer:
        texts.append(("返回", .78))
    img.info["lines"] = [label(text, .5, y, w, h) for text, y in texts]
    return img


def title_screen():
    img = Image.new("RGB", (640, 360), (30, 30, 60))
    img.paste((150, 110, 110), (60, 240, 540, 310))
    img.info["lines"] = [
        label("少女庭园", .22, .10, *img.size),
        label("世界02-03", .50, .77, *img.size),
        label("TOUCH TO START", .50, .87, *img.size),
    ]
    return img


class GuestLoginTest(unittest.TestCase):
    def replay(self, pages, *, held=None, click_error=None):
        """Run the real round loop for the login handoff and its first game action."""
        pages = iter([*pages, title_screen(), title_screen()])
        driver = Mock(spec=runner.m.MuvLuvWindowDriver)
        driver.pid = 1

        def capture(out_path=None):
            img = next(pages)
            if out_path is not None:
                img.save(out_path)
            return img, "replay"

        driver.capture_client.side_effect = capture
        driver.ocr.side_effect = lambda img: img.info["lines"]
        driver.click_bg.return_value = {"mode": "bg"}
        driver.click_bg.side_effect = click_error
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(runner.time, "sleep"),
            patch.object(runner.m, "mute_process_audio_sessions"),
            patch.object(runner.m, "left_button_is_down", side_effect=held, return_value=False),
            patch.object(runner, "ask_vlm_next_ui_action", side_effect=AssertionError("unexpected planner input")),
            patch("builtins.input", side_effect=AssertionError("unexpected console prompt")),
            patch.object(runner, "log_info"),
        ):
            root = Path(tmp)
            ledger = runner.EpisodeLedger(root / "ledger.jsonl")
            runner.execute_round(driver, 1, root, ledger, max_steps_per_round=2)
            events = [json.loads(s) for s in ledger.path.read_text(encoding="utf-8").splitlines()]
            for event in events:
                if "frame" in event["payload"]:
                    self.assertTrue(Path(event["payload"]["frame"]).is_file())
        self.assertEqual(next(pages, None), None)
        driver.drag_fg.assert_not_called()
        driver.drag_bg.assert_not_called()
        self.assertEqual(events[-1]["payload"]["action"], "click_touch_to_start")
        driver.click_fg.assert_called_once()
        return driver, [event["kind"] for event in events]

    def test_enabled_button_with_unchanged_instruction_submits_once_and_resumes(self):
        gray = form()
        pink = form(PINK)
        blank = Image.new("RGB", pink.size, "black")
        driver, kinds = self.replay([gray] * 8 + [blank, pink, pink, blank, pink])
        driver.click_bg.assert_called_once_with(.5, .715, activate=False)
        self.assertEqual(kinds, ["captcha_blocked", "guest_login_submitted", "guest_login_resumed", "step_executed"])

    def test_waits_until_mouse_released_and_reads_current_button_again(self):
        driver, _ = self.replay([form(PINK), form(), form(PINK)], held=[True, False])
        driver.click_bg.assert_called_once_with(.5, .715, activate=False)
        driver, _ = self.replay([form(PINK), form()], held=[True])
        driver.click_bg.assert_not_called()

    def test_gray_failed_or_partial_forms_never_trigger_submit(self):
        partial = form(PINK, footer=False)
        partial.info["lines"].extend(title_screen().info["lines"])
        driver, kinds = self.replay([
            form(status="验证成功"), form(PINK, extra=[("向右滑动", .62)]),
            form(PINK, extra=[("验证失败，请重试", .62)]), partial, form((80, 100, 130)),
        ])
        driver.click_bg.assert_not_called()
        self.assertNotIn("guest_login_submitted", kinds)

    def test_waits_for_a_new_ready_state_after_a_new_challenge(self):
        driver, kinds = self.replay([form(PINK), form(PINK), form(extra=[("验证已过期", .62)]), form(), form(PINK)])
        self.assertEqual(driver.click_bg.call_args_list, [call(.5, .715, activate=False)] * 2)
        self.assertEqual(kinds.count("guest_login_submitted"), 2)

    def test_post_failure_still_observes_a_manual_redirect(self):
        driver, kinds = self.replay([form(), form(PINK), form(PINK)], click_error=OSError("window unavailable"))
        driver.click_bg.assert_called_once()
        self.assertIn("guest_login_submit_error", kinds)
        self.assertNotIn("guest_login_submitted", kinds)

    def test_color_requires_both_sides_of_the_normal_button_at_any_scale(self):
        for size in [(640, 360), (1280, 720), (892, 534)]:
            with self.subTest(size=size):
                img = form(PINK, size=size)
                self.assertEqual(runner.guest_login_view(img, img.info["lines"])[0], "ready")
                w, h = size
                img.paste(GRAY, (w // 2, round(h * .685), round(w * .8), round(h * .745)))
                self.assertEqual(runner.guest_login_view(img, img.info["lines"])[0], "waiting")

    def test_account_chooser_is_distinct_from_guest_form(self):
        img = form()
        lines = [label("帐号登入", .35, .56, *img.size), label("访客登入", .65, .56, *img.size)]
        self.assertEqual(runner.guest_login_view(img, lines), ("chooser", None))


if __name__ == "__main__":
    unittest.main()
