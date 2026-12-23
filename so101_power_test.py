"""Load all follower joints at once (8 degrees toward centre, 3 s) and report the supply voltage.

Stops at once if a joint moves 4 degrees the wrong way. Torque is always turned off at the end.
"""

import os
import time

import so101_settings as cfg
from lerobot.motors import SerialMotorsBus

from so101_setup import MOTORS

STEP = round(8 * 4096 / 360)
WRONG = round(4 * 4096 / 360)

bus = SerialMotorsBus(port=os.environ.get("SO101_PORT", cfg.FOLLOWER_PORT), motors=MOTORS)
bus.connect()
read = lambda reg: bus.sync_read(reg, normalize=False, num_retry=3)  # noqa: E731
volts = []
try:
    start, low, high = read("Present_Position"), read("Min_Position_Limit"), read("Max_Position_Limit")
    sign = {m: 1 if (low[m] + high[m]) // 2 > start[m] else -1 for m in MOTORS}
    print("idle voltage:", {m: v / 10 for m, v in read("Present_Voltage").items()})
    bus.sync_write("Goal_Position", start, normalize=False)
    bus.enable_torque()
    t0 = time.perf_counter()
    while (t := time.perf_counter() - t0) < 3:
        goal = {m: round(start[m] + sign[m] * STEP * min(t, 1.0)) for m in MOTORS}
        bus.sync_write("Goal_Position", goal, normalize=False)
        pos = read("Present_Position")
        volts.append(min(read("Present_Voltage").values()) / 10)
        wrong = [m for m in MOTORS if (pos[m] - start[m]) * sign[m] <= -WRONG]
        if wrong:
            print("moving the wrong way, stopped:", wrong)
            break
        time.sleep(0.03)
    print("moved (steps of wanted", STEP, "):", {m: (pos[m] - start[m]) * sign[m] for m in MOTORS})
    print("load:", read("Present_Load"))
except ConnectionError as e:
    print("CONNECTION LOST:", str(e)[:150])
finally:
    if volts:
        print(f"voltage under load: lowest {min(volts)} V over {len(volts)} readings")
    try:
        bus.disable_torque(num_retry=5)
    finally:
        bus.disconnect(disable_torque=False)
