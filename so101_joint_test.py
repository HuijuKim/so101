"""Move ONE follower joint by a few degrees and log load, current and supply voltage.

Usage: python so101_joint_test.py <motor> <degrees>
Every other joint stays limp. Torque is always turned off at the end.
"""

import os
import sys
import time

import so101_settings as cfg
from lerobot.motors import SerialMotorsBus

from so101_setup import MOTORS

motor, degrees = sys.argv[1], float(sys.argv[2])
if abs(degrees) > 20:
    sys.exit("at most 20 degrees")

bus = SerialMotorsBus(port=os.environ.get("SO101_PORT", cfg.FOLLOWER_PORT), motors=MOTORS)
bus.connect()


def read(reg: str) -> int:
    return bus.read(reg, motor, normalize=False, num_retry=3)


try:
    start = read("Present_Position")
    low, high = read("Min_Position_Limit"), read("Max_Position_Limit")
    goal = max(low, min(high, round(start + degrees * 4096 / 360)))
    print(f"{motor}: start={start} goal={goal} limits=[{low}, {high}] idle voltage={read('Present_Voltage') / 10} V")
    bus.write("Goal_Position", motor, start, normalize=False)
    bus.enable_torque(motor)
    t0 = time.perf_counter()
    while (t := time.perf_counter() - t0) < 3:
        # ramp over 1 s, then hold
        bus.write("Goal_Position", motor, round(start + (goal - start) * min(t, 1.0)), normalize=False)
        print(
            f"t={t:4.1f}s pos={read('Present_Position'):5} load={read('Present_Load'):5} "
            f"current={read('Present_Current'):4} voltage={read('Present_Voltage') / 10} V status={read('Status')}"
        )
        time.sleep(0.2)
finally:
    bus.disable_torque(num_retry=5)
    bus.disconnect(disable_torque=False)
