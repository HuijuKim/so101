"""Read-only: print health and limit registers of one SO-101 arm (SO101_PORT, default the follower)."""

import os

import so101_settings as cfg
from lerobot.motors import SerialMotorsBus

from so101_setup import MOTORS

REGS = [
    "Present_Position", "Goal_Position", "Min_Position_Limit", "Max_Position_Limit", "Homing_Offset",
    "Present_Voltage", "Present_Temperature", "Present_Load", "Present_Current", "Status",
    "Torque_Enable", "Torque_Limit", "Max_Torque_Limit", "P_Coefficient", "Operating_Mode",
]

bus = SerialMotorsBus(port=os.environ.get("SO101_PORT", cfg.FOLLOWER_PORT), motors=MOTORS)
bus.connect()
try:
    print(f"{'register':<20}" + "".join(f"{m:>15}" for m in MOTORS))
    for reg in REGS:
        row = []
        for m in MOTORS:
            try:
                row.append(str(bus.read(reg, m, normalize=False, num_retry=3)))
            except Exception as e:  # show which register a motor does not answer
                row.append(type(e).__name__[:13])
        print(f"{reg:<20}" + "".join(f"{v:>15}" for v in row))
finally:
    bus.disconnect(disable_torque=False)
