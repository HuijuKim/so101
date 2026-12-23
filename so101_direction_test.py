"""Nudge each follower joint 5 degrees toward its centre, one at a time, and report the direction.

Torque is cut as soon as a joint moves 2 degrees the wrong way, and after 1.2 s at most.
Changes no setting; only Goal_Position and Torque_Enable are written.
"""

import os
import time

import so101_settings as cfg
from lerobot.motors import SerialMotorsBus

from so101_setup import MOTORS

STEP = round(5 * 4096 / 360)
WRONG = round(2 * 4096 / 360)

bus = SerialMotorsBus(port=os.environ.get("SO101_PORT", cfg.FOLLOWER_PORT), motors=MOTORS)
bus.connect()
try:
    for m in MOTORS:
        rd = lambda reg: bus.read(reg, m, normalize=False, num_retry=3)  # noqa: B023,E731
        start, phase = rd("Present_Position"), rd("Phase")
        mid = (rd("Min_Position_Limit") + rd("Max_Position_Limit")) // 2
        sign = 1 if mid > start else -1
        bus.write("Goal_Position", m, start, normalize=False)
        moved, load, verdict = 0, 0, "did not move"
        bus.enable_torque(m)
        try:
            bus.write("Goal_Position", m, start + sign * STEP, normalize=False)
            t0 = time.perf_counter()
            while time.perf_counter() - t0 < 1.2:
                moved, load = (rd("Present_Position") - start) * sign, rd("Present_Load")
                if moved <= -WRONG:
                    verdict = "REVERSED"
                    break
                if moved >= STEP * 0.6:
                    verdict = "ok"
                    break
        finally:
            bus.disable_torque(m, num_retry=5)
        print(f"{m:<14} phase={phase:3} wanted={sign * STEP:+4} moved={moved * sign:+4} load={load:+5} -> {verdict}")
        time.sleep(0.3)
finally:
    bus.disable_torque(num_retry=5)
    bus.disconnect(disable_torque=False)
