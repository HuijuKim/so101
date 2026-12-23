"""Run a LeRobot program with this arm's own motor settings.

Usage: python so101_lerobot.py teleoperate|record|rollout <LeRobot's own options>
LeRobot sets the motors up itself when it connects, so the settings go in right after it does.
"""

import importlib
import sys

import so101_settings as cfg
from so101_arm import tune  # first: its settings say where LeRobot keeps its files

from lerobot.robots.so_follower import SO101Follower
from lerobot.teleoperators.so_leader import SOLeader

PROGRAMS = ("teleoperate", "record", "rollout")
lerobot_configure = SO101Follower.configure
lerobot_get_action = SOLeader.get_action


def configure(self) -> None:
    # The goal register is 0 after a power cycle: aim at the present pose before torque comes on.
    self.bus.sync_write("Goal_Position", self.bus.sync_read("Present_Position", num_retry=5))
    lerobot_configure(self)
    tune(self.bus)


def get_action(self) -> dict[str, float]:
    # Here and not on the way to the robot, so that a recording holds what the follower was told.
    action = lerobot_get_action(self)
    return {**action, "wrist_roll.pos": cfg.leader_to_follower_roll(action["wrist_roll.pos"])}


SO101Follower.configure = configure
SOLeader.get_action = get_action

if __name__ == "__main__":
    program = sys.argv[1]
    if program not in PROGRAMS:
        sys.exit(f"unknown program {program}")
    sys.argv = [f"lerobot-{program}", *sys.argv[2:]]
    importlib.import_module(f"lerobot.scripts.lerobot_{program}").main()
