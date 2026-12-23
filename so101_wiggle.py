"""Find a loose wire: watch every motor's power while someone gently moves one connector at a time.

The arm stays limp and nothing moves. A mark in each motor's memory is lost when it restarts,
so even a cut too short to see is reported. Ctrl+C ends it.
"""

import os
import time

import so101_settings as cfg
from lerobot.motors import SerialMotorsBus

from so101_setup import MOTORS

NAMES = dict(zip(MOTORS, ["1", "2", "3", "4", "5", "6"], strict=True))
MARK = 77  # any Acceleration value; it lives in RAM and is set again whenever the arm is used

bus = SerialMotorsBus(port=os.environ.get("SO101_PORT", cfg.FOLLOWER_PORT), motors=MOTORS)


def lost_marks() -> list[str]:
    """Motors that do not answer or have restarted. Their marks are written again."""
    lost = []
    for m in MOTORS:
        try:
            if bus.read("Acceleration", m, normalize=False, num_retry=0) != MARK:
                lost.append(m)
                bus.write("Acceleration", m, MARK, normalize=False, num_retry=2)
        except ConnectionError:
            lost.append(m)
    return lost


bus.connect()
try:
    bus.disable_torque(num_retry=5)
    for m in MOTORS:
        bus.write("Acceleration", m, MARK, normalize=False, num_retry=5)
    print("팔의 힘을 껐습니다. 선을 한 곳씩 살살 흔들어 보십시오. 끝낼 때는 Ctrl+C입니다.")
    began, count, quiet = time.monotonic(), 0, time.monotonic()
    while True:
        first = lost_marks()
        if first:
            time.sleep(0.03)
            again = [m for m in lost_marks() if m in first]  # one garbled answer is not a cut
            if again or len(first) > 1:
                count += 1
                numbers = ", ".join(NAMES[m] for m in first)
                print(f"\a[{time.monotonic() - began:6.1f}초] 끊김 {count}회째: {numbers}번 모터", flush=True)
                time.sleep(0.5)
                lost_marks()
                quiet = time.monotonic()
        elif time.monotonic() - quiet > 5:
            quiet = time.monotonic()
            print(f"[{quiet - began:6.1f}초] 정상 (지금까지 끊김 {count}회)", flush=True)
except KeyboardInterrupt:
    print(f"끝냈습니다. 끊김 {count}회")
finally:
    try:
        bus.disconnect(disable_torque=False)
    except ConnectionError:
        pass
