"""로봇, 카메라, 키 없이 도는 시험: .venv\\Scripts\\python.exe -m unittest test_so101"""

import contextlib
import gc
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import anthropic
import httpx2
import numpy as np

import so101
import so101_claude as sc
import so101_hold
import so101_server
import so101_settings as cfg
from so101_arm import JOINTS, Arm, SafetyStop, SimBus


def reply(*content, stop="tool_use"):
    return {
        "id": "msg_1", "type": "message", "role": "assistant", "model": cfg.CLAUDE_MODEL, "content": list(content),
        "stop_reason": stop, "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1},
    }


def use(name, **args):
    return {"type": "tool_use", "id": f"toolu_{name}", "name": name, "input": args}


def move(*targets):
    return use("move", reason="시험", targets=[{"joint": j, "angle": a} for j, a in targets])


DONE = reply({"type": "text", "text": "끝났습니다."}, stop="end_turn")


class ArmTest(unittest.TestCase):
    def setUp(self):
        mock.patch.object(cfg, "SPEED_DEG_S", 1000).start()
        self.addCleanup(mock.patch.stopall)
        self.arm = Arm.simulated()

    def test_step_and_range_are_limited(self):
        plan, notes = self.arm.plan({"elbow_flex": 0, "shoulder_lift": -300, "gripper": 100})
        self.assertEqual(plan, {"elbow_flex": 80.0, "shoulder_lift": -100.0, "gripper": 52.0})
        self.assertEqual(len(notes), 3)

    def test_go_back_returns_to_start(self):
        start = dict(self.arm.goal)
        for target in (80, 65, 50):
            self.arm.move(self.arm.plan({"elbow_flex": target})[0])
        self.arm.go_back()
        self.assertEqual({j: round(v) for j, v in self.arm.positions().items()}, {j: round(v) for j, v in start.items()})

    def test_go_back_ends_when_the_start_was_past_the_range(self):
        """Folded by hand, a joint can rest a little outside its calibrated range."""
        self.arm.bus.pos["elbow_flex"] = 100.4
        self.arm = Arm(self.arm.bus, self.arm.limits)
        self.arm.move({"elbow_flex": 90.0})
        moves, move = [], self.arm.move

        def counted(*args, **kwargs):
            moves.append(args)
            if len(moves) > 20:
                raise AssertionError("go_back does not end")
            return move(*args, **kwargs)

        self.arm.move = counted
        self.arm.go_back()
        self.assertEqual(self.arm.goal["elbow_flex"], 100.0)

    def test_runaway_joint_loses_torque(self):
        bus, off = self.arm.bus, []
        bus.sync_write = lambda _, goal, **k: bus.pos.update(elbow_flex=bus.pos["elbow_flex"] + 20)
        bus.disable_torque = lambda j, **k: off.append(j)
        with self.assertRaises(SafetyStop):
            self.arm.move({"elbow_flex": 85.0})
        self.assertEqual(off, ["elbow_flex"])
        with self.assertRaises(SafetyStop):
            self.arm.move({"elbow_flex": 85.0})

    def test_blocked_joint_stops_pushing(self):
        self.arm.bus.sync_write = lambda *a, **k: None
        self.arm.goal["elbow_flex"] = 85.0
        problems = self.arm.move({"elbow_flex": 70.0})
        self.assertIn("blocked", problems[0])
        self.assertEqual(self.arm.goal["elbow_flex"], 85.0)  # 95 measured, 10 allowed

    def test_hot_motor_stops(self):
        read = self.arm.bus.sync_read
        self.arm.bus.sync_read = lambda r, **k: {"gripper": 70} if r == "Present_Temperature" else read(r)
        with self.assertRaises(SafetyStop):
            self.arm.move({"elbow_flex": 90.0})

    def test_connected_arm_outlives_connect(self):
        """LeRobot's Robot turns the torque off in __del__, so the arm must keep it alive."""
        from lerobot.robots import so_follower

        cal = SimpleNamespace(range_min=1000, range_max=3000)

        class Bus(SimBus):
            is_connected, is_calibrated, calibration = False, True, dict.fromkeys(JOINTS, cal)

            def connect(self):
                self.is_connected = True

            def torque_disabled(self, motor):
                return contextlib.nullcontext()

            def write(self, register, motor, value, **_):
                self.written = getattr(self, "written", {}) | {(motor, register): value}

            def disconnect(self, disable_torque=True):
                self.is_connected = False

        class Robot:
            def __init__(self, config):
                self.bus = Bus()

            def configure(self): ...

            def __del__(self):
                self.bus.disconnect()

        with mock.patch.object(so_follower, "SO101Follower", Robot), mock.patch.object(cfg, "CAMERAS", {}):
            arm = Arm.connect()
        gc.collect()
        self.assertTrue(arm.bus.is_connected)
        self.assertEqual(arm.bus.written[("gripper", "Torque_Limit")], cfg.GRIPPER_TORQUE)
        self.assertEqual(arm.bus.written[("gripper", "Acceleration")], cfg.GRIPPER_ACCELERATION)
        for joint, p in cfg.JOINT_P.items():
            self.assertEqual(arm.bus.written[(joint, "P_Coefficient")], p)
        arm.close()
        self.assertFalse(arm.bus.is_connected)
        arm.close()  # already off: nothing to do, no error


class ClaudeTest(unittest.TestCase):
    """Uses the real SDK with a scripted server."""

    def setUp(self):
        mock.patch.object(cfg, "SPEED_DEG_S", 1000).start()
        mock.patch("builtins.print").start()
        self.addCleanup(mock.patch.stopall)
        self.arm = Arm.simulated()
        self.arm.cameras = {"front": SimpleNamespace(read_latest=lambda **k: np.zeros((48, 64, 3), np.uint8))}
        self.sent, self.messages = [], []

    def play(self, *replies, answers=(), auto=False):
        replies, answers = list(replies), list(answers)

        def serve(request):
            self.sent.append((request.headers, json.loads(request.content)))
            return httpx2.Response(200, json=replies.pop(0))

        client = anthropic.Anthropic(
            api_key="test", http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(serve))
        )
        sc.do_task(client, self.arm, self.messages, "팔을 펴", auto, ask=lambda _: answers.pop(0))
        self.assertFalse(replies or answers)

    def test_approved_move(self):
        self.play(reply(use("look")), reply(move(("elbow_flex", 85))), DONE, answers=[""])
        self.assertEqual(self.arm.positions()["elbow_flex"], 85.0)
        headers, body = self.sent[-1]
        self.assertIn("server-side-fallback-2026-07-01", headers["anthropic-beta"])
        self.assertEqual(body["model"], "claude-opus-5-6")
        self.assertEqual([m["role"] for m in body["messages"]], ["user", "assistant"] * 2 + ["user"])
        self.assertEqual(body["messages"][-1]["content"][0]["content"][-1]["type"], "image")
        # append-only: each request starts with the one before
        for (_, a), (_, b) in zip(self.sent, self.sent[1:]):
            self.assertEqual(b["messages"][: len(a["messages"])], a["messages"])

    def test_refused_move_does_not_run(self):
        before = self.arm.positions()
        self.play(reply(move(("elbow_flex", 85))), DONE, answers=["n 손이 있음"])
        self.assertEqual(self.arm.positions(), before)
        result = self.sent[-1][1]["messages"][-1]["content"][0]
        self.assertTrue(result["is_error"])
        self.assertIn("손이 있음", result["content"])

    def test_quit(self):
        with self.assertRaises(sc.Quit):
            self.play(reply(move(("elbow_flex", 85))), answers=["q"])

    def test_bad_target_is_reported(self):
        self.play(reply(move(("tail", 5))), DONE)
        self.assertTrue(self.sent[-1][1]["messages"][-1]["content"][0]["is_error"])

    def test_incomplete_answer_runs_nothing(self):
        before = self.arm.positions()
        for stop in ("refusal", "max_tokens"):
            self.play(reply(move(("elbow_flex", 85)), stop=stop))
        bad = reply(move(("elbow_flex", 85)), stop="schema_enforcement_failed")
        self.play(bad, bad, bad)
        self.assertEqual(self.arm.positions(), before)
        self.play(DONE)
        roles = [m["role"] for m in self.sent[-1][1]["messages"]]
        self.assertEqual(roles, ["user", "assistant"] * 3 + ["user"])

    def test_turn_limit(self):
        with mock.patch.object(cfg, "MAX_TURNS", 2):
            self.play(reply(use("look")), reply(use("look")))
        self.assertEqual(self.messages[-1]["role"], "assistant")


class CommandTest(unittest.TestCase):
    def command(self, *argv):
        calls = []
        with (
            mock.patch.object(cfg, "CAMERAS", {"front": 1, "wrist": 2}),
            mock.patch.object(so101.subprocess, "Popen", lambda c: calls.append(c) or mock.MagicMock()),
            mock.patch("builtins.print"),
        ):
            args = so101.parser().parse_args(argv)
            args.func(args)
        self.assertTrue(calls[0][1].endswith("so101_lerobot.py"))
        return calls[0][3:]

    def test_record_options_are_accepted_by_lerobot(self):
        import draccus
        from lerobot.robots import so_follower  # noqa: F401
        from lerobot.scripts.lerobot_record import RecordConfig

        got = draccus.parse(RecordConfig, args=self.command("record", "cube", "Pick up the red cube"))
        self.assertEqual(got.dataset.single_task, "Pick up the red cube")
        self.assertEqual(got.dataset.repo_id.split("_")[0], "local/cube")
        self.assertFalse(got.dataset.push_to_hub)
        self.assertTrue(got.dataset.private)
        self.assertEqual(got.robot.cameras["wrist"].index_or_path, 2)
        self.assertEqual((got.robot.port, got.teleop.port), (cfg.FOLLOWER_PORT, cfg.LEADER_PORT))

    def test_teleop_options_are_accepted_by_lerobot(self):
        import draccus
        from lerobot.scripts.lerobot_teleoperate import TeleoperateConfig

        got = draccus.parse(TeleoperateConfig, args=self.command("teleop"))
        self.assertEqual(got.robot.max_relative_target, 30)

    def test_lerobot_programs_use_our_motor_settings(self):
        import so101_lerobot
        from lerobot.scripts import lerobot_record, lerobot_rollout, lerobot_teleoperate  # noqa: F401

        calls = []
        bus = SimpleNamespace(
            sync_read=lambda r, **k: {"gripper": 5.0},
            sync_write=lambda r, v, **k: calls.append((r, v)),
            write=lambda r, m, v, **k: calls.append((r, m, v)),
            torque_disabled=lambda m: contextlib.nullcontext(),
        )
        with (
            mock.patch.object(cfg, "JOINT_P", {"elbow_flex": 32}),  # empty while the lab's arm is plugged in
            mock.patch.object(so101_lerobot, "lerobot_configure", lambda robot: calls.append("lerobot")),
        ):
            so101_lerobot.SO101Follower.configure(SimpleNamespace(bus=bus))
        self.assertEqual(calls[:2], [("Goal_Position", {"gripper": 5.0}), "lerobot"])
        self.assertEqual({c[0]: c[2] for c in calls[2:]}, {"P_Coefficient": 32, "Torque_Limit": 250, "Acceleration": 15})
        for program in so101_lerobot.PROGRAMS:
            self.assertTrue(callable(sys.modules[f"lerobot.scripts.lerobot_{program}"].main))

    def test_leader_wrist_roll_is_given_in_the_follower_frame(self):
        import so101_lerobot

        def roll(leader, offset):
            read = lambda self: {"wrist_roll.pos": leader, "gripper.pos": 7.0}  # noqa: E731
            with mock.patch.object(cfg, "WRIST_ROLL_OFFSET", offset), mock.patch.object(so101_lerobot, "lerobot_get_action", read):
                action = so101_lerobot.SOLeader.get_action(None)
            self.assertEqual(action["gripper.pos"], 7.0)
            return action["wrist_roll.pos"]

        self.assertEqual(roll(-97.5, 0.0), -97.5)
        self.assertAlmostEqual(roll(-97.5, 100.0), 2.5)
        # The leader's reading jumps from -180 to 180 here. The follower must not be sent around.
        self.assertAlmostEqual(roll(-179.9, 100.0), -79.9)
        self.assertAlmostEqual(roll(179.9, 100.0), -80.1)

    def test_keys_file(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {}, clear=True):
            Path(d, ".env").write_text('# x\nANTHROPIC_API_KEY=\nHF_TOKEN = "abc" \n', encoding="utf-8-sig")
            with mock.patch.object(cfg, "HERE", Path(d)):
                cfg.load_keys()
            self.assertEqual(dict(os.environ), {"HF_TOKEN": "abc"})


class HoldTest(unittest.TestCase):
    """The real local connection, with a simulated arm."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(cfg, "SPEED_DEG_S", 1000).start()
        mock.patch.object(so101_hold, "STATE", Path(folder.name, "hold.json")).start()
        mock.patch.object(so101_hold, "PICTURES", Path(folder.name, "look")).start()
        mock.patch("builtins.print").start()
        self.arm = Arm.simulated()
        self.arm.cameras = {"front": SimpleNamespace(read_latest=lambda **k: np.zeros((48, 64, 3), np.uint8), disconnect=lambda: None)}
        self.arm.bus.disable_torque = self.off = mock.Mock()
        mock.patch.object(Arm, "simulated", return_value=self.arm).start()
        self.thread = threading.Thread(target=so101_hold.hold, args=(True,), daemon=True)
        self.thread.start()
        for _ in range(100):
            if so101_hold.STATE.exists():
                break
            time.sleep(0.05)

    def end(self):
        answer = so101_hold.ask({"command": "release"})
        self.thread.join(5)
        self.assertFalse(self.thread.is_alive())
        return answer

    def test_look_move_release(self):
        start = self.arm.positions()
        self.assertTrue(so101_hold.ask({"command": "look"})["ok"])
        self.assertTrue((so101_hold.PICTURES / "front.jpg").is_file())
        for angle in (80, 40):
            answer = so101_hold.ask({"command": "move", "targets": {"elbow_flex": angle}})
        self.assertIn("limited to 65.0", answer["text"])
        self.off.assert_not_called()  # still held between commands
        self.assertTrue(self.end()["ok"])
        self.assertAlmostEqual(self.arm.positions()["elbow_flex"], start["elbow_flex"])
        self.off.assert_called_once()
        self.assertFalse(so101_hold.STATE.exists())

    def test_faults_keep_the_arm_held(self):
        self.assertFalse(so101_hold.ask({"command": "dance"})["ok"])
        self.arm.cameras["front"].read_latest = mock.Mock(side_effect=TimeoutError("camera"))
        self.assertIn("camera", so101_hold.ask({"command": "look"})["text"])
        self.off.assert_not_called()
        self.end()

    def test_wrong_key_is_refused(self):
        state = json.loads(so101_hold.STATE.read_text())
        so101_hold.STATE.write_text(json.dumps(state | {"key": "00" * 32}))
        with self.assertRaises(so101_hold.AuthenticationError):
            so101_hold.ask({"command": "look"})
        so101_hold.STATE.write_text(json.dumps(state))
        self.end()

    def test_second_holder_is_refused(self):
        with self.assertRaises(SystemExit):
            so101_hold.hold(True)
        self.end()

    def test_bad_targets(self):
        for text in ("elbow_flex", "tail=3", "elbow_flex=nan", "elbow_flex=x"):
            with self.assertRaises(ValueError):
                so101_hold.target(text)
        self.end()


class ServerTest(unittest.TestCase):
    def setUp(self):
        self.ssh = mock.patch.object(so101_server, "ssh", return_value="000200\n").start()
        self.scp = mock.patch.object(so101_server, "scp", lambda s, t: self.copies.append((s, t))).start()
        self.copies = []
        mock.patch.object(cfg, "SERVER", "gpu").start()
        mock.patch("builtins.print").start()
        self.addCleanup(mock.patch.stopall)

    def go(self, *argv):
        args = so101.parser().parse_args(["server", *argv])
        return args.func(args)

    def test_start(self):
        self.go("start", "cube", "--steps", "50")
        self.assertEqual(
            self.ssh.call_args.args[0], f"bash {cfg.SERVER_DIR}/server.sh start cube_act cube act 50 8 cuda auto '{cfg.SBATCH_OPTIONS}'"
        )

    def test_shell_characters_in_names_are_refused(self):
        with mock.patch("sys.stderr"), self.assertRaises(SystemExit):
            self.go("status", "a;rm -rf x")
        self.ssh.assert_not_called()

    def test_get_keeps_an_existing_model(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(so101_server, "MODELS", Path(d)):
            Path(d, "cube_act-200").mkdir()
            with self.assertRaises(SystemExit):
                self.go("get", "cube_act")
        self.assertEqual(self.copies, [])

    def test_no_server_set(self):
        with mock.patch.object(cfg, "SERVER", ""), self.assertRaises(SystemExit):
            self.go("info")
        self.ssh.assert_not_called()

    def test_script_has_unix_line_endings(self):
        self.assertNotIn(b"\r", (cfg.HERE / "server" / "server.sh").read_bytes())


if __name__ == "__main__":
    unittest.main()
