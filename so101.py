"""SO-101 한 곳에서 쓰기. 사용법은 README.md, 도움말은 ./so101 --help"""

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

import so101_hold
import so101_server
import so101_settings as cfg

SCRIPTS = Path(sys.executable).parent


def run(tool: str, *args: str, dry: bool = False) -> int:
    program = tool.removeprefix("lerobot-")
    if program in ("teleoperate", "record", "rollout"):  # these drive the follower: with our gripper settings
        command = [sys.executable, str(cfg.HERE / "so101_lerobot.py"), program, *args]
    else:
        command = [str(SCRIPTS / (f"{tool}.exe" if cfg.WINDOWS else tool)), *args]
    if dry:
        print(subprocess.list2cmdline(command))
        return 0
    with subprocess.Popen(command) as process:
        while True:
            try:
                return process.wait()
            except KeyboardInterrupt:  # the program got the same Ctrl+C and is turning the torque off: let it finish
                continue


def follower_args(cameras: bool) -> list[str]:
    args = [
        "--robot.type=so101_follower",
        f"--robot.port={cfg.FOLLOWER_PORT}",
        f"--robot.id={cfg.FOLLOWER_ID}",
        "--robot.max_relative_target=30",
        f"--robot.position_p_coefficient={cfg.P_COEFFICIENT}",
    ]
    if cameras and cfg.CAMERAS:
        cams = ", ".join(
            f"{name}: {{type: opencv, index_or_path: {index}, width: {cfg.CAMERA_WIDTH}, "
            f"height: {cfg.CAMERA_HEIGHT}, fps: {cfg.CAMERA_FPS}}}"
            for name, index in cfg.CAMERAS.items()
        )
        args.append(f"--robot.cameras={{ {cams} }}")
    return args


def leader_args() -> list[str]:
    return ["--teleop.type=so101_leader", f"--teleop.port={cfg.LEADER_PORT}", f"--teleop.id={cfg.LEADER_ID}"]


def need_cameras() -> None:
    if not cfg.CAMERAS:
        sys.exit("카메라가 설정되지 않았습니다. ./so101 cameras로 번호를 찾아 so101_settings.py의 CAMERAS에 적으십시오.")


def hf_user() -> str:
    from huggingface_hub import HfApi
    from huggingface_hub.errors import HfHubHTTPError

    if not os.environ.get("HF_TOKEN"):
        sys.exit(".env 파일의 HF_TOKEN이 비어 있습니다.")
    try:
        return HfApi().whoami()["name"]
    except HfHubHTTPError as e:
        sys.exit(f"HF_TOKEN을 확인하십시오. {e}")


def dataset_root():
    from lerobot.utils.constants import HF_LEROBOT_HOME

    return HF_LEROBOT_HOME


def check(_) -> int:
    """키, 포트, 카메라 설정을 확인합니다(팔은 움직이지 않습니다)."""
    from serial.tools import list_ports

    ports = {p.device for p in list_ports.comports()}
    for name, port in (("리더", cfg.LEADER_PORT), ("팔로워", cfg.FOLLOWER_PORT)):
        print(f"{name} 팔 {port}: {'연결됨' if port in ports else '연결 안 됨'}")
    print(f"카메라 설정: {cfg.CAMERAS or '없음'}")

    if os.environ.get("ANTHROPIC_API_KEY"):
        import anthropic

        try:
            anthropic.Anthropic().models.retrieve(cfg.CLAUDE_MODEL)  # free
            print(f"Claude 키: 정상 ({cfg.CLAUDE_MODEL})")
        except anthropic.AuthenticationError:
            print("Claude 키: 틀렸습니다")
        except anthropic.APIError as e:
            print(f"Claude 키: 확인하지 못했습니다 ({type(e).__name__})")
    else:
        print("Claude 키: 비어 있음 (.env의 ANTHROPIC_API_KEY)")
    print(f"Hugging Face 토큰: 정상 ({hf_user()})" if os.environ.get("HF_TOKEN") else "Hugging Face 토큰: 비어 있음 (.env의 HF_TOKEN)")
    return 0


def cameras(_) -> int:
    """연결된 카메라의 번호를 찾고 사진을 outputs 폴더에 저장합니다."""
    return run("lerobot-find-cameras", "opencv")


def teleop(args) -> int:
    """리더 팔로 팔로워 팔을 조종합니다."""
    return run("lerobot-teleoperate", *follower_args(cameras=False), *leader_args(), dry=args.dry_run)


def record(args) -> int:
    """리더 팔로 시연하면서 녹화합니다."""
    need_cameras()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", args.name):
        sys.exit("이름은 영어, 숫자, -, _ 로만 지으십시오.")
    owner = hf_user() if args.upload else "local"
    code = run(
        "lerobot-record",
        *follower_args(cameras=True),
        *leader_args(),
        f"--dataset.repo_id={owner}/{args.name}",
        f"--dataset.single_task={args.task}",
        f"--dataset.num_episodes={args.episodes}",
        f"--dataset.episode_time_s={args.seconds}",
        f"--dataset.reset_time_s={args.reset}",
        f"--dataset.push_to_hub={str(args.upload).lower()}",
        "--dataset.private=true",
        "--dataset.streaming_encoding=true",
        "--dataset.encoder_threads=2",
        "--dataset.rgb_encoder.vcodec=h264",
        dry=args.dry_run,
    )
    print(f"저장 위치: {dataset_root() / owner} (이름 뒤에 날짜와 시각이 붙습니다)")
    return code


def upload(args) -> int:
    """이 컴퓨터에 녹화한 데이터를 내 Hugging Face 계정에 비공개로 올립니다."""
    root = dataset_root() / "local" / args.name
    if not root.is_dir():
        found = sorted(p.name for p in root.parent.glob("*")) if root.parent.is_dir() else []
        sys.exit(f"{args.name} 이(가) 없습니다. 있는 것: {', '.join(found) or '없음'}")
    repo_id = f"{hf_user()}/{args.name}"
    from lerobot.datasets.lerobot_dataset import LeRobotDataset

    LeRobotDataset(repo_id, root=root).push_to_hub(private=True)
    print(f"올렸습니다(비공개): https://huggingface.co/datasets/{repo_id}")
    return 0


def policy(args) -> int:
    """학습된 모델로 팔로워 팔을 움직입니다."""
    need_cameras()
    local = so101_server.MODELS / args.model
    return run(
        "lerobot-rollout",
        "--strategy.type=base",
        f"--policy.path={local if local.is_dir() else args.model}",
        *follower_args(cameras=True),
        f"--task={args.task}",
        f"--duration={args.seconds}",
        dry=args.dry_run,
    )


def claude(args) -> int:
    """Claude에게 말로 시킵니다."""
    if not os.environ.get("ANTHROPIC_API_KEY"):
        sys.exit(".env 파일의 ANTHROPIC_API_KEY가 비어 있습니다.")
    from so101_claude import session

    session(simulate=args.simulate, auto=args.auto, first_task=args.task or "")
    return 0


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="so101", description="SO-101 로봇팔")
    sub = p.add_subparsers(dest="command", required=True)

    def add(func, name=None):
        s = sub.add_parser(name or func.__name__, help=func.__doc__, description=func.__doc__)
        s.set_defaults(func=func)
        return s

    def dry(s):
        s.add_argument("--dry-run", action="store_true", help="실행하지 않고 명령만 보여 줍니다")

    add(check)
    add(cameras)
    dry(add(teleop))
    s = add(record)
    s.add_argument("name", help="데이터 이름(영어)")
    s.add_argument("task", help='하는 일을 영어 한 문장으로, 예: "Pick up the red cube"')
    s.add_argument("--episodes", type=int, default=10, help="시연 횟수")
    s.add_argument("--seconds", type=int, default=30, help="시연 한 번의 길이(초)")
    s.add_argument("--reset", type=int, default=10, help="시연 사이 정리 시간(초)")
    s.add_argument("--upload", action="store_true", help="끝나면 Hugging Face에 비공개로 올립니다")
    dry(s)
    s = add(upload)
    s.add_argument("name", help="녹화된 폴더 이름")
    s = add(policy)
    s.add_argument("model", help="models 폴더의 이름, 계정/모델, 또는 폴더")
    s.add_argument("task", help="하는 일(녹화할 때 쓴 문장)")
    s.add_argument("--seconds", type=int, default=30, help="움직이는 시간(초)")
    dry(s)
    s = add(claude)
    s.add_argument("task", nargs="?", help="할 일. 비우면 실행한 뒤 입력합니다")
    s.add_argument("--simulate", action="store_true", help="로봇 없이 모의 팔로 연습합니다(API 요금은 듭니다)")
    s.add_argument("--auto", action="store_true", help="동작마다 묻지 않습니다. 익숙해진 뒤에만 쓰십시오")
    so101_hold.add_parser(sub)
    so101_server.add_parser(sub)
    return p


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors="replace")
    cfg.load_keys()
    args = parser().parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
