"""로봇팔 설정. 포트나 카메라가 바뀌면 여기만 고칩니다. 키는 .env 파일에 넣습니다."""

import os
from pathlib import Path

HERE = Path(__file__).resolve().parent
WINDOWS = os.name == "nt"

if not WINDOWS:
    # On the shared lab PC everything stays in this folder: recordings, calibration, downloads. Import this
    # module before lerobot, which reads these when it is imported.
    os.environ.setdefault("HF_LEROBOT_HOME", str(HERE / "lerobot_home"))
    os.environ.setdefault("HF_HOME", str(HERE / "server" / "cache" / "hf"))
    os.environ.setdefault("TORCH_HOME", str(HERE / "server" / "cache" / "torch"))


def port_of(board: str, otherwise: str) -> str:
    """The port a controller board is on now. Its serial number stays the same on every computer."""
    try:
        from serial.tools import list_ports
    except ImportError:
        return otherwise
    return next((p.device for p in list_ports.comports() if p.serial_number == board), otherwise)


# 보드 일련번호로 포트를 찾습니다. 컴퓨터나 USB 구멍을 바꿔도 그대로 두면 됩니다. 보드를 교체했을 때만 고칩니다.
LEADER_PORT = port_of("5AE7044823", "COM5" if WINDOWS else "/dev/leader-board-not-found")
LEADER_ID = "leader_arm"
# 연구실 팔로워(보드 5B42076605)가 꽂혀 있으면 그 팔을, 아니면 내 팔로워를 씁니다. 보정값은 팔마다 따로 저장됩니다.
LAB_PORT = port_of("5B42076605", "")
FOLLOWER_PORT = LAB_PORT or port_of("5AE7044904", "COM6" if WINDOWS else "/dev/follower-board-not-found")
FOLLOWER_ID = "lab_follower" if LAB_PORT else "follower_arm"

# 내 리더와 연구실 팔로워는 5번 관절(손목 비틀림)의 0도 방향이 다릅니다. 집게 방향을 눈으로 맞추고 잰 차이입니다.
WRIST_ROLL_OFFSET = 100.0 if LAB_PORT else 0.0


def leader_to_follower_roll(degrees: float) -> float:
    """The leader's wrist_roll in the follower's frame.

    Wrapped to one turn, so the jump of the leader's own reading at 180 degrees never reaches the follower.
    """
    return (degrees + WRIST_ROLL_OFFSET + 180) % 360 - 180 if WRIST_ROLL_OFFSET else degrees

# 카메라를 연결하면 이름과 번호를 적습니다. 번호는 "./so101 cameras"로 찾습니다.
# 예: CAMERAS = {"front": 1, "wrist": 2}
CAMERAS: dict[str, int] = {"wrist": 1} if WINDOWS else {}
CAMERA_WIDTH, CAMERA_HEIGHT, CAMERA_FPS = 640, 480, 30

# 목표를 따라가는 힘. 클수록 덜 처지지만, 너무 크면 떨리거나 전원이 끊길 수 있습니다.
P_COEFFICIENT = 16  # 관절 전체
# 팔 무게를 많이 받는 2번과 3번만 따로 올립니다. 16에서 32로 올리면 처지는 각도가 절반쯤 됩니다
# 떨리거나, 천천히 움직여도 모터 전원이 끊기면 24, 16 순서로 내립니다
JOINT_P = {} if LAB_PORT else {"shoulder_lift": 32, "elbow_flex": 32}  # 연구실 팔의 모터 설정은 바꾸지 않습니다

# 집게를 약하고 부드럽게 움직입니다. 팔을 편 채 집게가 세게 출발하면 모터 전원이 끊기던 문제를 피합니다.
# 물건을 더 세게 쥐어야 하면 GRIPPER_TORQUE를 조금씩 올립니다(최대 500). 끊기면 다시 내립니다.
GRIPPER_TORQUE = 250
GRIPPER_ACCELERATION = 15

# Claude 조종
CLAUDE_MODEL = "claude-opus-5-6"
MAX_STEP_DEG = 15.0  # 한 번에 한 관절이 움직일 수 있는 최대 각도 (집게는 최대 50%)
SPEED_DEG_S = 20.0  # 움직이는 속도
MAX_TURNS = 40  # 명령 하나에 Claude를 부르는 최대 횟수

# GPU 서버. ssh로 접속할 때 쓰는 이름을 넣습니다. 예: "gpu" (~/.ssh/config의 Host) 또는 "id@server.ac.jp"
# "local"이면 이 컴퓨터의 GPU로 학습합니다(연구실 우분투 PC)
SERVER = "" if WINDOWS else "local"
SERVER_DIR = "so101" if WINDOWS else str(HERE / "server")  # 서버에서 쓸 폴더. 홈 용량이 작으면 "/data/내아이디/so101" 처럼 큰 디스크로 바꿉니다
SSH_OPTIONS: list[str] = []  # 특별한 옵션이 필요할 때만. 예: ["-o", "IdentityFile=C:/Users/me/.ssh/my_key"]
# 서버가 Slurm을 쓸 때만 적용됩니다. 파티션 이름과 시간 제한은 관리자에게 확인해 고칩니다
SBATCH_OPTIONS = "--gres=gpu:1 --cpus-per-task=8 --mem=32G --time=24:00:00"


def load_keys() -> None:
    """Put the non-empty values of .env into the environment."""
    path = HERE / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        name, sep, value = line.partition("=")
        name, value = name.strip(), value.strip().strip("\"'")
        if sep and value and not name.startswith("#"):
            os.environ[name] = value
