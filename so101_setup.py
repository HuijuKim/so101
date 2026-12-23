"""SO-101 motor setup, one motor per call (non-interactive version of lerobot-setup-motors).

Usage:
    python so101_setup.py find            # what single motor is on the bus now (baud, id)
    python so101_setup.py set <motor>     # give the lone motor on the bus that motor's id
    python so101_setup.py scan            # every id answering at the default baud rate
"""

import os
import sys

import so101_settings as cfg
from lerobot.motors import Motor, MotorNormMode, SerialMotorsBus

PORT = os.environ.get("SO101_PORT", cfg.FOLLOWER_PORT)
N = MotorNormMode.RANGE_M100_100
MOTORS = {
    "shoulder_pan": Motor(1, "sts3215", N),
    "shoulder_lift": Motor(2, "sts3215", N),
    "elbow_flex": Motor(3, "sts3215", N),
    "wrist_flex": Motor(4, "sts3215", N),
    "wrist_roll": Motor(5, "sts3215", N),
    "gripper": Motor(6, "sts3215", MotorNormMode.RANGE_0_100),
}


def main() -> None:
    cmd = sys.argv[1]
    bus = SerialMotorsBus(port=PORT, motors=MOTORS)
    bus._connect(handshake=False)
    try:
        if cmd == "find":
            baud, mid = bus._find_single_motor("gripper")
            print(f"found one motor: id={mid} baud={baud}")
        elif cmd == "set":
            motor = sys.argv[2]
            bus.setup_motor(motor)
            print(f"'{motor}' motor id set to {MOTORS[motor].id}")
        elif cmd == "scan":
            found = bus._scan(bus._definition("gripper"))
            print(f"ids at {bus.default_baudrate} baud: {sorted(found)}")
    finally:
        bus._close()


if __name__ == "__main__":
    main()
