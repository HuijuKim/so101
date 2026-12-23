"""Lift the folded arm a little, work the gripper and wrist, log the supply, and fold back.

Start with the arm folded. If the supply drops out here, the arm falls only a little.
Usage: python so101_stress_test.py [rounds] [--raised]
--raised unfolds to the middle pose and works the gripper there: a drop-out then lets the arm fall.
"""

import sys
import time

from so101_arm import Arm, SafetyStop

TRUSTED = ["shoulder_pan", "shoulder_lift", "elbow_flex", "wrist_flex"]  # the other two report false dips
raised = "--raised" in sys.argv
numbers = [a for a in sys.argv[1:] if a.isdigit()]
rounds = int(numbers[0]) if numbers else 4

arm = Arm.connect()
rows, detail = [], []
check = arm._check_direction


def check_and_log(*args) -> None:
    check(*args)
    volts = arm.bus.sync_read("Present_Voltage", normalize=False, num_retry=1)
    amps = arm.bus.sync_read("Present_Current", normalize=False, num_retry=1)
    rows.append((time.perf_counter(), min(volts[m] for m in TRUSTED) / 10, sum(abs(c) for c in amps.values()) * 6.5))
    detail.append((time.perf_counter(), {j: round(a, 1) for j, a in arm.goal.items()}, volts, amps))


arm._check_direction = check_and_log


def go(**targets: float) -> None:
    while any(abs(arm.goal[j] - a) > 0.05 for j, a in targets.items()):
        before = dict(arm.goal)
        if problems := arm.move(arm.plan(targets)[0]):
            raise SafetyStop("; ".join(problems))
        if arm.goal == before:
            return  # at the edge of the range


try:
    start = arm.positions()
    if start["shoulder_lift"] > -75 or start["elbow_flex"] < 75:
        raise SafetyStop("팔을 접은 뒤 다시 하십시오.")
    roll = start["wrist_roll"]
    if raised:
        for part in (0.2, 0.4, 0.6, 0.8, 1.0):
            middle = {"shoulder_lift": -8.0, "elbow_flex": 16.0, "wrist_flex": 0.0}
            go(**{j: start[j] + (a - start[j]) * part for j, a in middle.items()})
        print(f"raised, lowest {min(r[1] for r in rows)} V, peak {max(r[2] for r in rows):.0f} mA", flush=True)
    else:
        go(shoulder_lift=-72, elbow_flex=80)
    way_up = list(arm.history)
    for n in range(rounds):
        if raised:
            go(gripper=90)
            go(gripper=65)  # every drop-out came when the wide open gripper began to close
        else:
            go(gripper=50, wrist_roll=roll + 12)
            go(gripper=5, wrist_roll=roll - 12)
        print(f"round {n + 1} ok, lowest so far {min(r[1] for r in rows)} V, peak {max(r[2] for r in rows):.0f} mA", flush=True)
    arm.history = [*way_up, dict(arm.goal)]  # fold back without repeating the rounds
    arm.go_back()
    print("folded back", flush=True)
except ConnectionError as e:
    print("DROPPED OUT:", str(e)[:120])
    print("last readings (s ago, V, mA):", [(round(rows[-1][0] - t, 2), v, round(i)) for t, v, i in rows[-10:]])
except SafetyStop as e:
    print("stopped:", e)
finally:
    if rows:
        print(f"{len(rows)} readings, {min(r[1] for r in rows)}-{max(r[1] for r in rows)} V, peak {max(r[2] for r in rows):.0f} mA")
        worst = max(range(len(rows)), key=lambda i: rows[i][2])
        print("around the highest current: s, gripper goal, then per motor mA (V)")
        for t, goal, volts, amps in detail[max(0, worst - 4) : worst + 5]:
            print(f"  {t - detail[worst][0]:+.2f} {goal['gripper']:5.1f}  " + "  ".join(f"{j[:9]} {amps[j] * 6.5:.0f} ({volts[j] / 10})" for j in volts))
        print("peaks over 1.5 A:", sum(r[2] > 1500 for r in rows))
    arm.close()
