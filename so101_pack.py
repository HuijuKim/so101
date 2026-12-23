"""Pack this folder for the lab's Ubuntu PC: python so101_pack.py -> so101-ubuntu.tar.gz

Left out: keys (.env), the virtual environment, recordings and models.
"""

import io
import tarfile
from importlib.metadata import version

import so101_settings as cfg
from lerobot.utils.constants import HF_LEROBOT_CALIBRATION

SKIP = {"so101.cmd", ".gitignore"}
OUT = cfg.HERE / "so101-ubuntu.tar.gz"


def main() -> None:
    files = {}
    for path in [*cfg.HERE.iterdir(), cfg.HERE / "server" / "server.sh"]:
        if path.is_file() and path.name not in SKIP and path.suffix in ("", ".py", ".md", ".sh") and path.name != ".env":
            text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
            text = text.replace(".\\\\so101", "./so101").replace("./so101", "./so101")
            files[path.relative_to(cfg.HERE).as_posix()] = text
    files["server/lerobot_version"] = version("lerobot") + "\n"
    files[".env"] = "# 공용 PC이므로 키는 되도록 넣지 않습니다. 학습에는 필요 없습니다.\nANTHROPIC_API_KEY=\nHF_TOKEN=\n"
    for path in HF_LEROBOT_CALIBRATION.rglob("*.json"):
        files[f"lerobot_home/calibration/{path.relative_to(HF_LEROBOT_CALIBRATION).as_posix()}"] = path.read_text()
    with tarfile.open(OUT, "w:gz") as tar:
        for name, text in sorted(files.items()):
            data = text.encode()
            item = tarfile.TarInfo(f"so101/{name}")
            item.size, item.mode = len(data), 0o600 if name == ".env" else 0o755 if name in ("so101", "install.sh") else 0o644
            tar.addfile(item, io.BytesIO(data))
    print(f"{OUT} ({OUT.stat().st_size // 1024} KB, {len(files)} files)")
    print("\n".join(sorted(files)))


if __name__ == "__main__":
    main()
