"""Open and close only the gripper three times and log the supply. Every other joint stays limp.

A supply that is too weak sags before it drops out; a loose contact drops out from a normal voltage.
"""

import os
import time

import so101_settings as cfg
from lerobot.motors import SerialMotorsBus

from so101_setup import MOTORS

CYCLES, HALF_S, MA_PER_COUNT = 3, 2.0, 6.5

bus = SerialMotorsBus(port=os.environ.get("SO101_PORT", cfg.FOLLOWER_PORT), motors=MOTORS)
bus.connect()
read = lambda reg: bus.sync_read(reg, normalize=False, num_retry=1)  # noqa: E731
rows, lost = [], None
try:
    low, high = (bus.read(r, "gripper", normalize=False, num_retry=3) for r in ("Min_Position_Limit", "Max_Position_Limit"))
    shut, wide = round(low + 0.03 * (high - low)), round(low + 0.9 * (high - low))
    here = bus.read("Present_Position", "gripper", normalize=False, num_retry=3)
    route = [here, *[wide, shut] * CYCLES]
    bus.write("Goal_Position", "gripper", here, normalize=False)
    bus.enable_torque("gripper")
    t0 = time.perf_counter()
    for a, b in zip(route, route[1:]):
        t1 = time.perf_counter()
        while (part := (time.perf_counter() - t1) / HALF_S) < 1.15:
            bus.write("Goal_Position", "gripper", round(a + (b - a) * min(part, 1.0)), normalize=False)
            volts, amps = read("Present_Voltage"), read("Present_Current")
            rows.append((time.perf_counter() - t0, min(volts.values()) / 10, sum(abs(c) for c in amps.values()) * MA_PER_COUNT, volts, part))
        pos = bus.read("Present_Position", "gripper", normalize=False, num_retry=3)
        print(f"{'open' if b == wide else 'shut'}: {(pos - low) / (high - low) * 100:5.1f} %")
except ConnectionError as e:
    lost = e
    print("DROPPED OUT:", str(e)[:120])
finally:
    if rows:
        print(f"{len(rows)} readings, voltage {min(r[1] for r in rows)}-{max(r[1] for r in rows)} V, peak current {max(r[2] for r in rows):.0f} mA")
        print("lowest per motor (V), board side first:", {m: min(r[3][m] for r in rows) / 10 for m in MOTORS})
        dips, previous = [], -1.0
        for r in rows:
            if r[1] <= 4.2:
                if r[0] - previous > 0.05:
                    dips.append(r)
                previous = r[0]
        print(f"{len(dips)} dips to 4.2 V or less:")
        for t, v, i, volts, part in dips[:15]:
            print(f"  {t:5.2f} s ({part * 100:3.0f} % of the stroke) {i:4.0f} mA  " + " ".join(f"{x / 10}" for x in volts.values()))
        if lost:
            print("last readings (s, V, mA):", [(round(t, 2), v, round(i)) for t, v, i, *_ in rows[-12:]])
    try:
        bus.disable_torque(num_retry=5)
    finally:
        bus.disconnect(disable_torque=False)
