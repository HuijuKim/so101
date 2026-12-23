"""Keep the follower arm powered in one terminal, and take look / move / release from other commands.

Each command is its own process, and torque goes off when the process that opened the arm ends.
So one process (`hold`) owns the arm, and the others talk to it over a local, keyed connection.
"""

import json
import secrets
import sys
import threading
import time
from multiprocessing import AuthenticationError
from multiprocessing.connection import Client, Listener

import so101_settings as cfg
from so101_arm import JOINTS, MAX_TEMP_C, Arm, SafetyStop

STATE = cfg.HERE / ".hold.json"
PICTURES = cfg.HERE / "outputs" / "look"


class Holder:
    def __init__(self, arm: Arm):
        self.arm, self.lock, self.released = arm, threading.Lock(), threading.Event()

    def report(self) -> str:
        pos = self.arm.positions()
        lines = [f"{'joint':<14}{'measured':>9}{'goal':>8}{'min':>8}{'max':>8}"]
        for j in JOINTS:
            low, high = self.arm.limits[j]
            lines.append(f"{j:<14}{pos[j]:>9.1f}{self.arm.goal[j]:>8.1f}{low:>8.0f}{high:>8.0f}")
        return "\n".join(lines)

    def pictures(self) -> list[str]:
        import cv2

        PICTURES.mkdir(parents=True, exist_ok=True)
        saved = []
        for name, rgb in self.arm.images().items():
            path = PICTURES / f"{name}.jpg"
            ok, jpg = cv2.imencode(".jpg", cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 90])
            if not ok:
                raise RuntimeError(f"cannot encode the picture of camera {name}")
            path.write_bytes(jpg.tobytes())
            saved.append(f"picture: {path}")
        return saved or ["no camera is configured"]

    def handle(self, request: dict) -> dict:
        """Answer one request. A failure is an answer too: the arm stays held."""
        with self.lock:
            if self.released.is_set():
                return {"ok": False, "text": "the arm was already released"}
            try:
                return {"ok": True, "text": "\n".join(self._do(request))}
            except SafetyStop as e:
                return {"ok": False, "text": f"안전 정지: {e}\nhold 터미널에서 팔을 받치고 Ctrl+C로 끝내십시오."}
            except ConnectionError as e:
                self.arm.broken = True
                return {"ok": False, "text": f"모터 연결이 끊겼습니다. 전원과 선을 확인하십시오. {e}"}
            except Exception as e:  # noqa: BLE001  a bad request or a camera fault must not drop the arm
                return {"ok": False, "text": f"{type(e).__name__}: {e}"}

    def _do(self, request: dict) -> list[str]:
        command = request["command"]
        if command == "look":
            return [self.report(), *self.pictures()]
        if command == "move":
            plan, notes = self.arm.plan(request["targets"])
            print("이동: " + ", ".join(f"{j} {self.arm.goal[j]:.0f} -> {a:.0f}" for j, a in plan.items()))
            notes += self.arm.move(plan)
            return [*notes, self.report(), *self.pictures()]
        if command == "release":
            print("시작 자세로 되돌아가서 힘을 풉니다.")
            self.arm.go_back()
            self.released.set()
            return ["시작 자세로 돌아가 힘을 풀었습니다."]
        raise ValueError(f"unknown command {command}")


def serve(listener: Listener, holder: Holder) -> None:
    while not holder.released.is_set():
        try:
            with listener.accept() as connection:
                connection.send(holder.handle(connection.recv()))
        except (AuthenticationError, EOFError, ConnectionError):
            continue  # a stranger, or a client that went away
        except OSError:
            return  # the listener was closed


def hold(simulate: bool) -> None:
    print("준비하는 중입니다. 20초쯤 걸릴 수 있습니다.", flush=True)
    from so101_claude import finish

    try:
        ask({"command": "ping"})
    except (OSError, ValueError, AuthenticationError):
        pass
    else:
        sys.exit("hold가 이미 켜져 있습니다.")
    try:
        arm = Arm.simulated() if simulate else Arm.connect()
    except (SafetyStop, ConnectionError, OSError, RuntimeError) as e:
        sys.exit(f"팔로워 팔이나 카메라를 연결하지 못했습니다. 다른 연동 프로그램이 켜져 있으면 끄십시오. {e}")
    holder, key = Holder(arm), secrets.token_hex(32)
    listener = None
    try:
        listener = Listener(("127.0.0.1", 0), authkey=bytes.fromhex(key))
        STATE.write_text(json.dumps({"port": listener.address[1], "key": key}), encoding="utf-8")
        threading.Thread(target=serve, args=(listener, holder), daemon=True).start()
        print("모의 팔입니다." if simulate else "팔로워 팔에 힘이 들어갔습니다. 팔 주변을 비우십시오. 급하면 전원 어댑터를 뽑으십시오.")
        print("이 창을 켜 두십시오. 끝낼 때는 ./so101 release 또는 Ctrl+C입니다. 창을 그냥 닫지 마십시오.")
        last = time.monotonic()
        while not holder.released.wait(0.2):  # short waits, so that Ctrl+C works on Windows
            if time.monotonic() - last > 5 and not arm.broken:
                last = time.monotonic()
                with holder.lock:
                    watch(arm)
    except KeyboardInterrupt:
        print("\n끝냅니다.")
    finally:
        STATE.unlink(missing_ok=True)
        with holder.lock:
            if holder.released.is_set():
                arm.close()
            else:
                finish(arm)
                holder.released.set()
        if listener:
            listener.close()


def watch(arm: Arm) -> None:
    try:
        temperature = arm.bus.sync_read("Present_Temperature", normalize=False, num_retry=5)
    except ConnectionError as e:
        arm.broken = True
        print(f"모터 연결이 끊겼습니다. 팔을 받치고 Ctrl+C를 누르십시오. {e}")
        return
    hot = {j: t for j, t in temperature.items() if t >= MAX_TEMP_C}
    if hot:
        arm.broken = True
        print(f"모터가 뜨겁습니다. 팔을 받치고 Ctrl+C를 누르십시오. {hot}")


def ask(request: dict) -> dict:
    """Send one request to the running holder. OSError when there is none."""
    state = json.loads(STATE.read_text(encoding="utf-8"))
    with Client(("127.0.0.1", state["port"]), authkey=bytes.fromhex(state["key"])) as connection:
        connection.send(request)
        return connection.recv()


def send(request: dict) -> int:
    try:
        answer = ask(request)
    except (OSError, EOFError, ValueError, AuthenticationError):
        sys.exit("hold가 켜져 있지 않습니다. 다른 터미널에서 ./so101 hold 를 먼저 실행하십시오.")
    print(answer["text"])
    return 0 if answer["ok"] else 1


def target(text: str) -> tuple[str, float]:
    joint, sep, value = text.partition("=")
    angle = float(value)
    if not sep or joint not in JOINTS or not abs(angle) < 1000:
        raise ValueError
    return joint, angle


def add_parser(sub) -> None:
    def add(name, text, func):
        s = sub.add_parser(name, help=text, description=text)
        s.set_defaults(func=func)
        return s

    s = add("hold", "팔의 힘을 유지하면서 look, move, release를 기다립니다(전용 터미널)", lambda a: hold(a.simulate) or 0)
    s.add_argument("--simulate", action="store_true", help="로봇 없이 모의 팔로 연습합니다")
    add("look", "사진을 찍고 관절 각도를 봅니다", lambda _: send({"command": "look"}))
    s = add("move", "관절을 지정한 각도로 천천히 움직입니다", lambda a: send({"command": "move", "targets": dict(a.targets)}))
    s.add_argument("targets", nargs="+", type=target, metavar="관절=각도", help="예: elbow_flex=80 gripper=50")
    add("release", "온 길로 되돌아가 시작 자세에서 힘을 풉니다", lambda _: send({"command": "release"}))
