import importlib.util
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image, ImageDraw


PROJECT_ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = PROJECT_ROOT / "tools" / "pet_production.py"
SPEC = importlib.util.spec_from_file_location("pet_production", MODULE_PATH)
pet_production = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(pet_production)


class PetProductionTests(unittest.TestCase):
    def test_contract_has_all_nine_states(self):
        config = json.loads((PROJECT_ROOT / "pipeline" / "config.json").read_text(encoding="utf-8"))
        expected = {
            "idle": 6,
            "running-right": 8,
            "running-left": 8,
            "waving": 4,
            "jumping": 5,
            "failed": 8,
            "waiting": 6,
            "running": 6,
            "review": 6,
        }
        self.assertEqual({state["id"]: state["count"] for state in config["states"]}, expected)
        self.assertEqual([state["row"] for state in config["states"]], list(range(9)))
        self.assertEqual(config["runtime_atlas_columns"], 16)
        self.assertEqual(config["codex_atlas_columns"], 8)
        for state in config["states"]:
            self.assertEqual(len(state["durations"]), state["count"])
            self.assertGreaterEqual(state["grid"][0] * state["grid"][1], state["count"])
            runtime_count = state.get("runtime_count", state["count"])
            runtime_durations = state.get("runtime_durations", state["durations"])
            self.assertEqual(len(runtime_durations), runtime_count)
            self.assertEqual(sum(runtime_durations), sum(state["durations"]))
        for state_id in ("running-right", "running-left"):
            runtime_state = next(state for state in config["states"] if state["id"] == state_id)
            self.assertEqual(runtime_state["runtime_count"], 16)
            self.assertEqual(runtime_state["runtime_keyframe_stride"], 2)

    def test_running_left_is_declared_as_same_timing_mirror(self):
        config = json.loads((PROJECT_ROOT / "pipeline" / "config.json").read_text(encoding="utf-8"))
        states = {state["id"]: state for state in config["states"]}

        self.assertEqual(states["running-left"]["mirror_of"], "running-right")
        self.assertEqual(states["running-left"]["count"], states["running-right"]["count"])
        self.assertEqual(
            states["running-left"]["durations"],
            states["running-right"]["durations"],
        )
        self.assertEqual(states["running-left"]["runtime_count"], 16)
        self.assertEqual(
            states["running-left"]["runtime_durations"],
            states["running-right"]["runtime_durations"],
        )

    def test_running_left_frames_are_exact_same_index_mirrors(self):
        right_dir = PROJECT_ROOT / "pipeline" / "actions" / "running-right" / "frames"
        left_dir = PROJECT_ROOT / "pipeline" / "actions" / "running-left" / "frames"

        for index in range(8):
            with Image.open(right_dir / f"{index:02d}.png") as right_image:
                expected = np.asarray(
                    right_image.convert("RGBA").transpose(Image.Transpose.FLIP_LEFT_RIGHT),
                    dtype=np.uint8,
                )
            with Image.open(left_dir / f"{index:02d}.png") as left_image:
                actual = np.asarray(left_image.convert("RGBA"), dtype=np.uint8)
            np.testing.assert_array_equal(actual, expected)

    def test_running_left_runtime_frames_are_exact_same_index_mirrors(self):
        right_dir = PROJECT_ROOT / "pipeline" / "actions" / "running-right" / "runtime-frames"
        left_dir = PROJECT_ROOT / "pipeline" / "actions" / "running-left" / "runtime-frames"

        for index in range(16):
            with Image.open(right_dir / f"{index:02d}.png") as right_image:
                expected = np.asarray(
                    right_image.convert("RGBA").transpose(Image.Transpose.FLIP_LEFT_RIGHT),
                    dtype=np.uint8,
                )
            with Image.open(left_dir / f"{index:02d}.png") as left_image:
                actual = np.asarray(left_image.convert("RGBA"), dtype=np.uint8)
            np.testing.assert_array_equal(actual, expected)

    def test_running_left_metadata_records_deterministic_derivation(self):
        action_dir = PROJECT_ROOT / "pipeline" / "actions" / "running-left"
        metadata = json.loads((action_dir / "metadata.json").read_text(encoding="utf-8"))

        self.assertTrue(metadata["derived"])
        self.assertEqual(metadata["source_state"], "running-right")
        self.assertEqual(metadata["transform"], "horizontal-mirror")
        self.assertEqual(metadata["frame_order"], "preserved")
        self.assertFalse((action_dir / "source.png").exists())
        self.assertFalse((action_dir / "approval.json").exists())
        self.assertEqual(len(metadata["frames"]), 8)
        self.assertEqual(metadata["runtime"]["count"], 16)
        self.assertEqual(len(metadata["runtime"]["frames"]), 16)

    def test_extract_states_resolves_mirror_dependency_once(self):
        right = {
            "id": "running-right",
            "count": 8,
            "durations": [120] * 8,
        }
        left = {
            "id": "running-left",
            "count": 8,
            "durations": [120] * 8,
            "mirror_of": "running-right",
        }
        config = {"states": [right, left]}
        events = []

        def fake_split(_config, state, *, require_approval=True):
            events.append(("split", state["id"], require_approval))
            return {"state": state["id"]}

        def fake_mirror(_config, state, source_state):
            events.append(("mirror", state["id"], source_state["id"]))
            return {"state": state["id"]}

        with patch.object(pet_production, "split_sheet", side_effect=fake_split), patch.object(
            pet_production, "mirror_action_frames", side_effect=fake_mirror
        ):
            pet_production.extract_states(config, [left, right])

        self.assertEqual(
            events,
            [
                ("split", "running-right", True),
                ("mirror", "running-left", "running-right"),
            ],
        )

    def test_derived_state_cannot_be_approved_or_rejected_directly(self):
        config = json.loads((PROJECT_ROOT / "pipeline" / "config.json").read_text(encoding="utf-8"))

        for operation in ("approve", "reject"):
            with self.assertRaisesRegex(ValueError, "derived from running-right"):
                pet_production.source_managed_state(config, "running-left", operation)

    def test_background_removal_only_erases_border_connected_white(self):
        image = Image.new("RGBA", (128, 128), (255, 255, 255, 255))
        draw = ImageDraw.Draw(image)
        draw.rectangle((25, 20, 102, 110), fill=(30, 30, 45, 255))
        draw.rectangle((40, 35, 87, 95), fill=(255, 255, 255, 255))
        keyed, metadata = pet_production.border_connected_alpha(image)
        alpha = np.asarray(keyed.getchannel("A"))
        self.assertEqual(int(alpha[0, 0]), 0)
        self.assertEqual(int(alpha[60, 60]), 255)
        self.assertIsNotNone(metadata["alpha_bbox"])

    def test_green_key_edges_are_despilled(self):
        large = Image.new("RGB", (256, 256), (0, 255, 0))
        draw = ImageDraw.Draw(large)
        draw.ellipse((48, 28, 208, 228), fill=(92, 54, 148))
        antialiased = large.resize((64, 64), Image.Resampling.LANCZOS).convert("RGBA")
        keyed, _ = pet_production.border_connected_alpha(antialiased)
        pixels = np.asarray(keyed)
        partial = (pixels[..., 3] > 0) & (pixels[..., 3] < 252)
        green_dominance = pixels[..., 1].astype(int) - np.maximum(
            pixels[..., 0].astype(int), pixels[..., 2].astype(int)
        )
        self.assertFalse(np.any(green_dominance[partial] > 1))

    def test_green_key_removes_enclosed_background_holes(self):
        image = Image.new("RGBA", (128, 128), (0, 255, 0, 255))
        draw = ImageDraw.Draw(image)
        draw.ellipse((20, 20, 108, 108), fill=(92, 54, 148, 255))
        draw.ellipse((44, 44, 84, 84), fill=(10, 140, 10, 255))
        draw.ellipse((50, 50, 78, 78), fill=(0, 255, 0, 255))
        draw.rectangle((88, 58, 96, 70), fill=(12, 150, 12, 255))

        keyed, metadata = pet_production.border_connected_alpha(image)

        self.assertEqual(keyed.getpixel((64, 64))[3], 0)
        self.assertEqual(keyed.getpixel((46, 64))[3], 0)
        self.assertEqual(keyed.getpixel((92, 64))[3], 0)
        self.assertTrue(metadata["global_chroma_key"])
        self.assertGreater(metadata["enclosed_chroma_pixels"], 0)

    def test_ratio_normalization_preserves_target_shape(self):
        image = Image.new("RGBA", (384, 512), (0, 0, 0, 0))
        normalized = pet_production.crop_or_pad_to_ratio(image, 768 / 832)
        normalized = normalized.resize((768, 832), Image.Resampling.LANCZOS)
        self.assertEqual(normalized.size, (768, 832))

    def test_jump_normalization_reserves_space_for_vertical_lift(self):
        grounded = Image.new("RGBA", (200, 200), (0, 0, 0, 0))
        airborne = Image.new("RGBA", (200, 200), (0, 0, 0, 0))
        ImageDraw.Draw(grounded).rectangle((40, 20, 159, 179), fill=(120, 80, 160, 255))
        ImageDraw.Draw(airborne).rectangle((40, 5, 159, 129), fill=(120, 80, 160, 255))

        frames, metrics = pet_production.normalize_action_frames(
            [grounded, airborne], {"id": "jumping", "ground_frames": [0]}, (300, 320)
        )

        for frame in frames:
            left, top, right, bottom = frame.getchannel("A").getbbox()
            self.assertGreaterEqual(left, 16)
            self.assertGreaterEqual(top, 16)
            self.assertLessEqual(right, 284)
            self.assertLessEqual(bottom, 304)
        self.assertEqual(metrics[0]["bottom"], 304)
        self.assertLess(metrics[1]["bottom"], metrics[0]["bottom"])

    def test_directional_gait_metrics_detect_static_and_alternating_rows(self):
        static = Image.new("RGBA", (768, 832), (0, 0, 0, 0))
        ImageDraw.Draw(static).rectangle((320, 480, 447, 815), fill=(120, 80, 160, 255))
        static_metrics = pet_production.directional_gait_metrics([static.copy() for _ in range(8)])
        self.assertEqual(static_metrics["adjacent_change_mean"], 0)
        self.assertEqual(static_metrics["phase_pair_change_mean"], 0)
        self.assertEqual(static_metrics["adjacent_change_cv"], 0)

        animated = []
        offsets = (-150, -100, -40, 50, 150, 100, 40, -50)
        for offset in offsets:
            frame = Image.new("RGBA", (768, 832), (0, 0, 0, 0))
            draw = ImageDraw.Draw(frame)
            draw.rectangle((344, 360, 423, 650), fill=(120, 80, 160, 255))
            draw.rectangle((344 + offset, 620, 383 + offset, 815), fill=(240, 180, 160, 255))
            draw.rectangle((384 - offset, 620, 423 - offset, 815), fill=(220, 150, 140, 255))
            animated.append(frame)
        animated_metrics = pet_production.directional_gait_metrics(animated)
        self.assertGreater(animated_metrics["adjacent_change_mean"], 0.1)
        self.assertEqual(len(animated_metrics["adjacent_changes"]), 8)
        self.assertEqual(len(animated_metrics["phase_pair_changes"]), 4)

    def test_directional_gait_metrics_reward_even_phase_pairs(self):
        frames = []
        lower_positions = (60, 210, 360, 510, 80, 230, 380, 530)
        for lower_x in lower_positions:
            frame = Image.new("RGBA", (768, 832), (0, 0, 0, 0))
            draw = ImageDraw.Draw(frame)
            draw.rectangle((344, 360, 423, 650), fill=(120, 80, 160, 255))
            draw.rectangle((lower_x, 620, lower_x + 99, 815), fill=(240, 180, 160, 255))
            frames.append(frame)

        metrics = pet_production.directional_gait_metrics(frames)

        self.assertLess(metrics["adjacent_change_cv"], 0.25)
        self.assertGreater(metrics["phase_pair_change_mean"], 0.03)
        self.assertLess(metrics["phase_pair_change_mean"], 0.09)

    def test_initialized_idle_frames_are_high_resolution_rgba(self):
        frames = sorted((PROJECT_ROOT / "pipeline" / "actions" / "idle" / "frames").glob("*.png"))
        self.assertEqual(len(frames), 6)
        for frame_path in frames:
            with Image.open(frame_path) as frame:
                self.assertEqual(frame.size, (768, 832))
                self.assertEqual(frame.mode, "RGBA")
                self.assertIsNotNone(frame.getchannel("A").getbbox())
                self.assertEqual(frame.getpixel((0, 0))[3], 0)

    def test_idle_frames_share_center_and_baseline(self):
        metadata_path = PROJECT_ROOT / "pipeline" / "actions" / "idle" / "metadata.json"
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        centers = [frame["center_x"] for frame in metadata["frames"]]
        bottoms = [frame["bottom"] for frame in metadata["frames"]]
        self.assertLessEqual(max(centers) - min(centers), 1.0)
        self.assertEqual(max(bottoms) - min(bottoms), 0)

    def test_waving_prompt_locks_idle_proportions_and_scale(self):
        config = json.loads((PROJECT_ROOT / "pipeline" / "config.json").read_text(encoding="utf-8"))
        waving = next(state for state in config["states"] if state["id"] == "waving")
        prompt = pet_production.make_prompt(config, waving)

        self.assertIn("match the canonical idle reference's head width", prompt)
        self.assertIn("same head-to-shoe height and foot baseline within 1%", prompt)

    def test_waving_frames_keep_a_stable_idle_sized_silhouette(self):
        action_dir = PROJECT_ROOT / "pipeline" / "actions" / "waving"
        metadata = json.loads((action_dir / "metadata.json").read_text(encoding="utf-8"))
        approval = json.loads((action_dir / "approval.json").read_text(encoding="utf-8"))
        bboxes = [frame["normalized_alpha_bbox"] for frame in metadata["frames"]]
        heights = [bottom - top for left, top, right, bottom in bboxes]
        centers = [frame["center_x"] for frame in metadata["frames"]]
        bottoms = [frame["bottom"] for frame in metadata["frames"]]

        self.assertGreaterEqual(min(heights), 790)
        self.assertLessEqual(max(heights), 800)
        self.assertLessEqual(max(heights) - min(heights), 4)
        self.assertLessEqual(max(centers) - min(centers), 1.0)
        self.assertEqual(max(bottoms) - min(bottoms), 0)
        self.assertTrue(approval["visual_checks"]["proportions_consistent_with_canonical"])

    def test_waving_head_proportions_match_idle(self):
        def longest_foreground_run(row):
            foreground = np.flatnonzero(row > 16)
            if not len(foreground):
                return 0
            cuts = np.flatnonzero(np.diff(foreground) > 1)
            starts = np.r_[0, cuts + 1]
            ends = np.r_[cuts, len(foreground) - 1]
            return int(np.max(foreground[ends] - foreground[starts] + 1))

        def head_metrics(frame_path):
            with Image.open(frame_path) as image:
                alpha = np.asarray(image.convert("RGBA"))[:, :, 3]
            ys, _ = np.where(alpha > 16)
            top, bottom = int(ys.min()), int(ys.max()) + 1
            height = bottom - top
            profile = np.array(
                [longest_foreground_run(alpha[y]) for y in range(top, bottom)],
                dtype=float,
            )
            smooth = np.convolve(profile, np.ones(7) / 7, mode="same")
            head_peak = int(np.argmax(smooth[: round(height * 0.16)]))
            neck_start = head_peak + 5
            neck_end = round(height * 0.24)
            head_height = neck_start + int(np.argmin(smooth[neck_start:neck_end]))
            return float(smooth[head_peak]), head_height, head_height / height

        idle_frames = sorted((PROJECT_ROOT / "pipeline" / "actions" / "idle" / "frames").glob("*.png"))
        waving_frames = sorted((PROJECT_ROOT / "pipeline" / "actions" / "waving" / "frames").glob("*.png"))
        idle = np.array([head_metrics(path) for path in idle_frames])
        waving = np.array([head_metrics(path) for path in waving_frames])

        self.assertTrue(np.all((waving[:, 0] >= 152) & (waving[:, 0] <= 168)))
        self.assertTrue(np.all((waving[:, 1] >= 147) & (waving[:, 1] <= 162)))
        self.assertTrue(np.all((waving[:, 2] >= 0.185) & (waving[:, 2] <= 0.205)))
        self.assertLessEqual(np.ptp(waving[:, 0]) / waving[:, 0].mean(), 0.04)
        self.assertLessEqual(np.ptp(waving[:, 1]) / waving[:, 1].mean(), 0.04)
        self.assertLessEqual(abs(waving[:, 0].mean() / idle[:, 0].mean() - 1), 0.05)
        self.assertLessEqual(abs(waving[:, 1].mean() / idle[:, 1].mean() - 1), 0.04)

    def test_csharp_animation_contract_matches_pipeline_config(self):
        config = json.loads((PROJECT_ROOT / "pipeline" / "config.json").read_text(encoding="utf-8"))
        source = (PROJECT_ROOT / "src" / "Program.cs").read_text(encoding="utf-8")
        matches = re.findall(r'AddState\("([^"]+)",\s*(\d+),\s*(\d+),\s*new int\[\]\s*\{([^}]+)\}', source)
        csharp = {
            name: {
                "row": int(row),
                "count": int(count),
                "durations": [int(value.strip()) for value in durations.split(",")],
            }
            for name, row, count, durations in matches
        }
        expected = {
            state["id"]: {
                "row": state["row"],
                "count": state.get("runtime_count", state["count"]),
                "durations": state.get("runtime_durations", state["durations"]),
            }
            for state in config["states"]
        }
        self.assertEqual(csharp, expected)

    def test_csharp_scale_menu_and_persistence_limit_match(self):
        source = (PROJECT_ROOT / "src" / "Program.cs").read_text(encoding="utf-8")
        matches = re.findall(r'AddScaleItem\("(\d+)%",\s*([0-9.]+)f\)', source)
        scale_options = [(int(percent), float(scale)) for percent, scale in matches]
        expected = [
            (75, 0.75),
            (100, 1.0),
            (125, 1.25),
            (150, 1.5),
            (200, 2.0),
            (250, 2.5),
            (300, 3.0),
        ]
        self.assertEqual(scale_options, expected)
        self.assertRegex(source, r"Scale\s*>\s*3\.0f")

    def test_assistant_window_interaction_contract(self):
        program = (PROJECT_ROOT / "src" / "Program.cs").read_text(encoding="utf-8")
        integration = (PROJECT_ROOT / "src" / "AgentIntegration.cs").read_text(encoding="utf-8")

        for message_type in (
            "hide-bubble",
            "toggle-fullscreen",
            "begin-window-resize",
            "set-window-topmost",
            "set-window-opacity",
            "exit-app",
        ):
            self.assertIn(message_type, integration)
        self.assertIn("WmNcHitTest", integration)
        self.assertIn("WmNcCalcSize", integration)
        self.assertIn("WmNcLeftButtonDown", integration)
        self.assertIn("WsThickFrame", integration)
        self.assertIn("parameters.Style |= WsThickFrame", integration)
        self.assertIn("private const int ResizeGrip = 14", integration)
        self.assertIn("Padding = new Padding(0)", integration)
        self.assertNotIn("Padding = new Padding(ResizeGrip)", integration)
        self.assertIn("const int radius = 48", integration)
        self.assertIn("ReleaseCapture()", integration)
        self.assertIn("ResizeEnd", integration)
        self.assertIn("_windowSettings.Save(width, height)", integration)
        self.assertIn("WindowState = FormWindowState.Maximized", integration)
        self.assertIn("BeginInvoke(new Action(_pet.RequestExit))", integration)
        self.assertIn('\\"topmost\\":', integration)
        self.assertIn('\\"opacity\\":', integration)
        self.assertIn("TopMost = _windowSettings.TopMost", integration)
        self.assertIn("Opacity = AssistantWindowSettings.ClampOpacity", integration)
        self.assertNotIn("TopMost = _pet.TopMost", integration)
        self.assertNotIn("_assistantBubble.SetAssistantTopMost", program)
        self.assertIn("_agentBackend.Dispose()", program)

    def test_assistant_visibility_and_agent_work_suppress_auto_movement(self):
        source = (PROJECT_ROOT / "src" / "Program.cs").read_text(encoding="utf-8")

        self.assertRegex(
            source,
            re.compile(r"StartWalking\(\).*?if \(_agentBusy \|\| _assistantVisible\) return;", re.DOTALL),
        )
        self.assertRegex(
            source,
            r"return !_agentBusy && !_assistantVisible && !_dragging && _settings\.AutoPlay && !_isExiting;",
        )
        self.assertIn("_random.Next(180, 361)", source)


if __name__ == "__main__":
    unittest.main()
