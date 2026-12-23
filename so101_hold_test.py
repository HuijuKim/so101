"""Find what makes the supply drop: hold the arm just above a support, in three stages.

Start with the arm unfolded and resting on a box, so that a drop-out cannot let it fall.
"""

import sys
import time

from so101_arm import JOINTS, Arm, SafetyStop

arm = Arm.connect()
rows, stage = [], "lift"  # (time, stage, lowest V of motors 1-4, mA per motor)


def sample() -> None:
    volts = arm.bus.sync_read("Present_Voltage", normalize=False, num_retry=1)
    amps = arm.bus.sync_read("Present_Current", normalize=False, num_retry=1)
    rows.append((time.perf_counter(), stage, min(volts[j] for j in JOINTS[:4]) / 10, {j: round(amps[j] * 6.5) for j in JOINTS}))


def hold(seconds: float) -> None:
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        sample()


check = arm._check_direction
arm._check_direction = lambda *a: (check(*a), sample())
try:
    start = arm.positions()
    if not (-15 < start["shoulder_lift"] < 55 and -40 < start["elbow_flex"] < 45):
        raise SafetyStop("팔을 편 자세로 상자에 얹은 뒤 다시 하십시오.")
    arm.bus.disable_torque("gripper", num_retry=5)
    raised = {"shoulder_lift": -4.0, "elbow_flex": 14.0}  # the pose where it dropped out, just above the box
    # First off the box where it lies, then across in steps, with the hand going up and back.
    path = [{"shoulder_lift": start["shoulder_lift"] - 8, "elbow_flex": start["elbow_flex"] - 8}]
    path += [{j: path[0][j] + (raised[j] - path[0][j]) * k / 4 for j in raised} for k in range(1, 5)]
    if "--loaded" in sys.argv:  # come to the pose from below, so that the elbow carries the forearm instead of friction
        path[-1:] = [{"shoulder_lift": -4.0, "elbow_flex": 28.0}, raised]
    for pose in path:
        if problems := arm.move(arm.plan(pose)[0]):
            raise SafetyStop("; ".join(problems))
    pos = arm.positions()
    print("lifted:", {j: round(pos[j] - start[j], 1) for j in JOINTS[:4]}, flush=True)
    stage = "1 hold, gripper limp"
    hold(3)
    stage = "2 hold, gripper on"
    here = arm.positions()["gripper"]
    arm.goal["gripper"] = here
    arm.bus.sync_write("Goal_Position", arm.goal)
    arm.bus.enable_torque("gripper")
    hold(3)
    stage = "3 gripper moving"
    for _ in range(14):
        for g in (90, 65):
            arm.move(arm.plan({"gripper": g})[0], remember=False)
    stage = "lower"
    arm.go_back()
    print("all stages passed")
except ConnectionError as e:
    print(f"DROPPED OUT in stage '{stage}':", str(e)[:110])
except SafetyStop as e:
    print("stopped:", e)
finally:
    for name in dict.fromkeys(r[1] for r in rows):
        part = [r for r in rows if r[1] == name]
        peak = {j[:10]: max(r[3][j] for r in part) for j in JOINTS}
        print(f"{name:<22}{len(part):>6} readings {part[-1][0] - part[0][0]:5.1f} s  lowest {min(r[2] for r in part)} V  peak mA {peak}")
    odd = [i for i, r in enumerate(rows) if sum(r[3].values()) > 1500 or r[2] < 4.1]
    for i in odd[:6]:
        t, name, volts, amps = rows[i]
        print(f"  spike at {t - rows[0][0]:.2f} s in '{name}': {volts} V {amps}")
    try:
        arm.close()
        print("torque off")
    except ConnectionError as e:
        print("torque off not confirmed:", str(e)[:90])
