"""Slow, limited moves of the follower arm, for programs that decide moves themselves."""

import time

import so101_settings as cfg

JOINTS = ["shoulder_pan", "shoulder_lift", "elbow_flex", "wrist_flex", "wrist_roll", "gripper"]
GRIPPER_STEP = 50.0
WRONG_WAY = 12.0  # moved this far against the command: the motor runs away
BLOCKED = 15.0  # still this far from the goal after settling: something is in the way
HOLD_ERROR = 10.0  # how far past a blocked joint the goal may stay
MAX_TEMP_C = 60


class SafetyStop(Exception):
    """The arm must not be moved any further in this session."""


def tune(bus) -> None:
    """Our own motor settings. Call after LeRobot's configure(), with the arm at rest: some joints go limp for a moment."""
    # A joint that carries weight sags in proportion to 1 / P.
    with bus.torque_disabled(list(cfg.JOINT_P)):
        for joint, p in cfg.JOINT_P.items():
            bus.write("P_Coefficient", joint, p, normalize=False, num_retry=5)
    # A hard start of the gripper while the elbow carries the arm made the motors' supply drop out.
    # Both registers are in RAM, and configure() resets the acceleration, so set them every time.
    bus.write("Torque_Limit", "gripper", cfg.GRIPPER_TORQUE, normalize=False, num_retry=5)
    bus.write("Acceleration", "gripper", cfg.GRIPPER_ACCELERATION, normalize=False, num_retry=5)


class SimBus:
    """Stands in for the motors: joints go where they are sent."""

    def __init__(self):
        self.pos = dict(zip(JOINTS, [0.0, -95.0, 95.0, 60.0, 0.0, 2.0], strict=True))

    def sync_read(self, register, **_):
        return dict(self.pos) if register == "Present_Position" else dict.fromkeys(JOINTS, 25)

    def sync_write(self, register, values, **_):
        self.pos.update(values)

    def disable_torque(self, *_, **__): ...


class Arm:
    def __init__(self, bus, limits: dict[str, tuple[float, float]], cameras: dict | None = None):
        self.bus, self.limits, self.cameras = bus, limits, cameras or {}
        self.goal = self.positions()
        self.history = [dict(self.goal)]
        self.broken = False

    @classmethod
    def simulated(cls):
        return cls(SimBus(), {j: (0.0, 100.0) if j == "gripper" else (-100.0, 100.0) for j in JOINTS})

    @classmethod
    def connect(cls):
        from lerobot.cameras.opencv import OpenCVCamera, OpenCVCameraConfig
        from lerobot.robots.so_follower import SO101Follower, SO101FollowerConfig

        robot = SO101Follower(
            SO101FollowerConfig(
                port=cfg.FOLLOWER_PORT, id=cfg.FOLLOWER_ID, position_p_coefficient=cfg.P_COEFFICIENT
            )
        )
        cameras = {}
        try:
            # Cameras first: nothing holds torque yet if one of them fails.
            for name, index in cfg.CAMERAS.items():
                camera = OpenCVCamera(
                    OpenCVCameraConfig(
                        index_or_path=index, fps=cfg.CAMERA_FPS, width=cfg.CAMERA_WIDTH, height=cfg.CAMERA_HEIGHT
                    )
                )
                camera.connect()
                cameras[name] = camera
            robot.bus.connect()
            if not robot.bus.is_calibrated:
                raise SafetyStop("팔로워 팔의 보정값이 저장된 파일과 다릅니다. 먼저 보정하고 전원을 껐다 켜십시오.")
            # The goal register is 0 after a power cycle: aim at the present pose before torque comes on.
            here = robot.bus.sync_read("Present_Position", num_retry=5)
            robot.bus.sync_write("Goal_Position", here)
            robot.configure()
            tune(robot.bus)
            limits = {}
            for joint, cal in robot.bus.calibration.items():
                half = (cal.range_max - cal.range_min) / 2 * 360 / 4095
                limits[joint] = (0.0, 100.0) if joint == "gripper" else (-half, half)
            arm = cls(robot.bus, limits, cameras)
            arm.robot = robot  # keep it: LeRobot turns the torque off when this object is garbage collected
            return arm
        except BaseException:
            if robot.bus.is_connected:
                robot.bus.disconnect(True)
            for camera in cameras.values():
                camera.disconnect()
            raise

    def positions(self) -> dict[str, float]:
        pos = self.bus.sync_read("Present_Position", num_retry=5)
        return {j: float(pos[j]) for j in JOINTS}

    def images(self) -> dict:
        """The latest RGB frame of each camera."""
        return {name: camera.read_latest(max_age_ms=2000) for name, camera in self.cameras.items()}

    def plan(self, targets: dict[str, float]) -> tuple[dict[str, float], list[str]]:
        """Limit the wanted joint angles to the calibrated range and to one step from the last goal."""
        plan, notes = {}, []
        for joint, wanted in targets.items():
            low, high = self.limits[joint]
            step = GRIPPER_STEP if joint == "gripper" else cfg.MAX_STEP_DEG
            allowed = min(max(wanted, low), high)
            allowed = min(max(allowed, self.goal[joint] - step), self.goal[joint] + step)
            if abs(allowed - wanted) > 0.05:
                notes.append(f"{joint}: asked {wanted:.1f}, limited to {allowed:.1f}")
            plan[joint] = allowed
        return plan, notes

    def move(self, plan: dict[str, float], remember: bool = True) -> list[str]:
        """Ramp to an already limited plan, watching every joint. Returns what went wrong, if anything."""
        if self.broken:
            raise SafetyStop("앞에서 안전 정지한 팔은 다시 움직이지 않습니다.")
        hot = [j for j, t in self.bus.sync_read("Present_Temperature", normalize=False, num_retry=5).items() if t >= MAX_TEMP_C]
        if hot:
            self.broken = True
            raise SafetyStop(f"모터가 {MAX_TEMP_C}도 이상으로 뜨겁습니다: {hot}")

        begin, begin_pos = dict(self.goal), self.positions()
        seconds = max((abs(plan[j] - begin[j]) for j in plan), default=0) / cfg.SPEED_DEG_S
        t0 = time.perf_counter()
        while True:
            part = 1.0 if seconds == 0 else min((time.perf_counter() - t0) / seconds, 1.0)
            self.goal.update({j: begin[j] + (plan[j] - begin[j]) * part for j in plan})
            self.bus.sync_write("Goal_Position", self.goal)
            self._check_direction(begin, begin_pos, plan)
            if part >= 1.0:
                break
            time.sleep(0.03)
        for _ in range(10):  # settle
            time.sleep(0.05)
            self._check_direction(begin, begin_pos, plan)

        problems = []
        pos = self.positions()
        for joint in plan:
            error = self.goal[joint] - pos[joint]
            if joint != "gripper" and abs(error) > BLOCKED:
                self.goal[joint] = pos[joint] + (HOLD_ERROR if error > 0 else -HOLD_ERROR)
                problems.append(f"{joint} stopped {abs(error):.0f} degrees short: probably blocked")
            elif joint == "gripper" and abs(error) > HOLD_ERROR:
                self.goal[joint] = pos[joint] + (HOLD_ERROR if error > 0 else -HOLD_ERROR)
                problems.append("gripper did not reach its goal: it is probably holding something")
        if problems:
            self.bus.sync_write("Goal_Position", self.goal)
        if remember:
            self.history.append(dict(self.goal))
        return problems

    def _check_direction(self, begin, begin_pos, plan) -> None:
        pos = self.positions()
        for joint, target in plan.items():
            sign = 1 if target >= begin[joint] else -1
            if (pos[joint] - begin_pos[joint]) * sign < -WRONG_WAY:
                self.broken = True
                self.bus.disable_torque(joint, num_retry=5)
                raise SafetyStop(f"{joint} 모터가 반대로 돌아 힘을 껐습니다. 팔로워 전원을 껐다 켜십시오.")

    def go_back(self) -> None:
        """Retrace the poses of this session to the pose it started in."""
        for past in reversed(self.history[:-1]):
            # The arm may have started a little outside the calibrated range, where no goal can take it.
            pose = {j: min(max(a, self.limits[j][0]), self.limits[j][1]) for j, a in past.items()}
            while any(abs(pose[j] - self.goal[j]) > 0.05 for j in JOINTS):
                plan, _ = self.plan(pose)
                if self.move(plan, remember=False):
                    raise SafetyStop("되돌아가다가 막혔습니다.")

    def close(self) -> None:
        """Turn the torque off: a raised arm falls."""
        try:
            if getattr(self.bus, "is_connected", True):
                self.bus.disable_torque(num_retry=5)
        finally:
            if getattr(self.bus, "is_connected", False):
                self.bus.disconnect(disable_torque=False)
            for camera in self.cameras.values():
                camera.disconnect()
