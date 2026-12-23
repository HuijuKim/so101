"""GPU 서버에서 학습하기. ssh와 scp로 server/server.sh를 부릅니다."""

import re
import shlex
import subprocess
import sys
from importlib.metadata import version

import so101_settings as cfg

NAME = r"[A-Za-z0-9][A-Za-z0-9_-]*"
MODELS = cfg.HERE / "models"


def is_local() -> bool:
    return cfg.SERVER == "local"


def ssh(command: str, capture: bool = False) -> str:
    done = subprocess.run(
        ["bash", "-c", command] if is_local() else ["ssh", *cfg.SSH_OPTIONS, cfg.SERVER, command], stdout=subprocess.PIPE if capture else None, encoding="utf-8"
    )
    if done.returncode == 255 and not is_local():
        sys.exit(f"서버 {cfg.SERVER}에 접속하지 못했습니다. 주소, 키, VPN을 확인하십시오.")
    if done.returncode:
        sys.exit(done.returncode)
    return done.stdout or ""


def scp(source: str, target: str) -> None:
    if is_local():
        command = ["cp", "-r", source.removeprefix("local:"), target.removeprefix("local:")]
    else:
        command = ["scp", "-r", *cfg.SSH_OPTIONS, source, target]
    if subprocess.call(command):
        sys.exit("파일을 옮기지 못했습니다.")


def remote(*args, capture: bool = False) -> str:
    return ssh(f"bash {shlex.join([f'{cfg.SERVER_DIR}/server.sh', *map(str, args)])}", capture)


def need_server() -> None:
    if not cfg.SERVER:
        sys.exit("so101_settings.py의 SERVER가 비어 있습니다. 서버_사용법.md를 보십시오.")
    if not re.fullmatch(r"[A-Za-z0-9_./-]+", cfg.SERVER_DIR):
        sys.exit("SERVER_DIR에는 영어, 숫자, . _ - / 만 쓰십시오.")


def push_script() -> None:
    if is_local():
        return  # it is already here
    ssh(f"mkdir -p {cfg.SERVER_DIR}")
    scp(str(cfg.HERE / "server" / "server.sh"), f"{cfg.SERVER}:{cfg.SERVER_DIR}/server.sh")


def find_dataset(root, name: str):
    """A recorded dataset by folder name, whichever account it was recorded under."""
    found = [p for p in root.glob(f"*/{name}") if (p / "meta" / "info.json").is_file()]
    if len(found) != 1:
        there = sorted({p.parent.parent.name for p in root.glob("*/*/meta/info.json")})
        sys.exit(f"{name} 데이터를 {'찾지 못했습니다' if not found else '하나로 정하지 못했습니다'}. 있는 것: {', '.join(there) or '없음'}")
    return found[0]


def info(_) -> None:
    """서버의 GPU, 남은 용량, 설치 상태를 봅니다."""
    push_script()
    remote("info")


def setup(args) -> None:
    """서버에 LeRobot을 설치합니다(관리자 권한 불필요, 처음 한 번)."""
    push_script()
    # The same version as here, so that this laptop can load the trained model.
    remote("setup", version("lerobot"), args.torch)


def send(args) -> None:
    """녹화한 데이터를 서버로 보냅니다."""
    from lerobot.utils.constants import HF_LEROBOT_HOME

    source = find_dataset(HF_LEROBOT_HOME, args.name)
    data = f"{cfg.SERVER_DIR}/data"
    if is_local():  # same disk: no second copy
        ssh(f"mkdir -p {data} && ln -sfn {shlex.quote(str(source))} {data}/{args.name}")
        return
    # Sent under another name first: a broken transfer never looks like a complete dataset.
    ssh(f"mkdir -p {data} && if [ -e {data}/{args.name} ]; then echo '이미 서버에 있습니다.'; exit 3; fi; rm -rf {data}/{args.name}.part")
    scp(str(source), f"{cfg.SERVER}:{data}/{args.name}.part")
    ssh(f"mv {data}/{args.name}.part {data}/{args.name}")
    print(f"보냈습니다: {args.name}")


def start(args) -> None:
    """서버에서 학습을 시작합니다. 멈춘 학습이면 이어서 합니다."""
    run = args.run or f"{args.name}_{args.policy}"
    if is_local():
        send(args)
    push_script()
    remote("start", run, args.name, args.policy, args.steps, args.batch, args.device, args.gpu, cfg.SBATCH_OPTIONS)
    print(f"진행 확인: ./so101 server status {run}")


def status(args) -> None:
    """학습이 어디까지 됐는지 봅니다."""
    remote("status", args.run)


def stop(args) -> None:
    """학습을 멈춥니다. 저장된 단계는 남습니다."""
    remote("stop", args.run)


def get(args) -> None:
    """학습된 모델을 노트북으로 가져옵니다."""
    step = remote("last", args.run, capture=True).strip()
    if not re.fullmatch(r"\d+", step):
        sys.exit(f"저장된 단계를 알 수 없습니다: {step!r}")
    target = MODELS / f"{args.run}-{int(step)}"
    if target.exists():
        sys.exit(f"이미 있습니다: {target}")
    MODELS.mkdir(exist_ok=True)
    part = target.with_name(f"{target.name}.part")
    if part.exists():
        sys.exit(f"가져오다 만 폴더가 있습니다. 지우고 다시 하십시오: {part}")
    scp(f"{cfg.SERVER}:{cfg.SERVER_DIR}/runs/{args.run}/checkpoints/{step}/pretrained_model", str(part))
    part.rename(target)
    print(f'가져왔습니다. 실행: ./so101 policy {target.name} "녹화할 때 쓴 문장"')


def add_parser(sub) -> None:
    p = sub.add_parser("server", aliases=["train"], help="GPU 서버에서 학습합니다", description="GPU 서버에서 학습합니다")
    actions = p.add_subparsers(dest="action", required=True)

    def name(value: str) -> str:
        if not re.fullmatch(NAME, value):
            raise ValueError
        return value

    def add(func, *names):
        s = actions.add_parser(func.__name__, help=func.__doc__, description=func.__doc__)
        s.set_defaults(func=lambda args: need_server() or func(args) or 0)
        for n, text in names:
            s.add_argument(n, type=name, help=text)
        return s

    dataset, run = ("name", "녹화된 폴더 이름"), ("run", "학습 이름")
    add(info)
    add(setup).add_argument(
        "--torch", default="auto", choices=["auto", "default", "cu126", "cpu"], help="보통은 그대로 둡니다"
    )
    add(send, dataset)
    s = add(start, dataset)
    s.add_argument("--policy", default="act", type=name, help="모델 종류 (기본 act)")
    s.add_argument("--steps", type=int, default=100_000, help="학습 횟수")
    s.add_argument("--batch", type=int, default=8, help="한 번에 보는 양. GPU 메모리가 부족하면 줄입니다")
    s.add_argument("--run", type=name, help="학습 이름 (기본 데이터이름_모델)")
    s.add_argument("--gpu", default="auto", type=name, help="GPU 번호 (기본 비어 있는 것)")
    s.add_argument("--device", default="cuda", choices=["cuda", "cpu"], help="보통은 그대로 둡니다")
    for func in (status, stop, get):
        add(func, run)
