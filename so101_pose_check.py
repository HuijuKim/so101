"""Read-only: compare the current pose of both SO-101 arms (never enables torque)."""

import json

import so101_settings as cfg  # before lerobot: it says where the calibration is
from lerobot.motors import Motor, MotorCalibration, MotorNormMode, SerialMotorsBus
from lerobot.utils.constants import HF_LEROBOT_CALIBRATION

CAL = HF_LEROBOT_CALIBRATION
ARMS = {
    "leader": (cfg.LEADER_PORT, CAL / f"teleoperators/so_leader/{cfg.LEADER_ID}.json"),
    "follower": (cfg.FOLLOWER_PORT, CAL / f"robots/so_follower/{cfg.FOLLOWER_ID}.json"),
}
NAMES = ["shoulder_pan", "shoulder_lift", "elbow_flex", "wrist_flex", "wrist_roll", "gripper"]

pose = {}
for arm, (port, path) in ARMS.items():
    cal = {k: MotorCalibration(**v) for k, v in json.loads(path.read_text()).items()}
    motors = {
        n: Motor(i, "sts3215", MotorNormMode.RANGE_0_100 if n == "gripper" else MotorNormMode.DEGREES)
        for i, n in enumerate(NAMES, 1)
    }
    bus = SerialMotorsBus(port=port, motors=motors, calibration=cal)
    bus.connect()
    try:
        pose[arm] = bus.sync_read("Present_Position", num_retry=5)
        print(f"{arm}: calibration matches motors = {bus.is_calibrated}")
    finally:
        bus.disconnect(disable_torque=False)

pose["leader"]["wrist_roll"] = cfg.leader_to_follower_roll(pose["leader"]["wrist_roll"])
print(f"{'joint':<14} {'leader':>8} {'follower':>8} {'diff':>8}   (degrees; gripper in %)")
for n in NAMES:
    a, b = pose["leader"][n], pose["follower"][n]
    print(f"{n:<14} {a:>8.1f} {b:>8.1f} {a - b:>8.1f}")
