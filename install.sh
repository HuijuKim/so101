#!/usr/bin/env bash
# Installs everything inside this folder. No sudo, and nothing outside the folder is changed.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
case "$PWD" in *[!A-Za-z0-9_./-]*) echo "폴더 경로에 영어, 숫자, _ - 만 있는 곳에 푸십시오: $PWD" >&2; exit 1 ;; esac
command -v curl >/dev/null || { echo "curl이 없습니다. 관리자에게 설치를 부탁하십시오." >&2; exit 1; }
free_gb=$(df -Pk . | awk 'NR==2 {print int($4 / 1048576)}')
[ "$free_gb" -ge 25 ] || { echo "남은 용량이 ${free_gb}GB입니다. 25GB 이상 필요합니다." >&2; exit 1; }
# pynput needs evdev, which has to be compiled with system headers. evdev-binary is the same module, prebuilt.
echo 'evdev ; python_version < "3"' >server/overrides.txt
export UV_OVERRIDE="$PWD/server/overrides.txt"
export SO101_EXTRAS="feetech,core_scripts,training" SO101_PACKAGES="anthropic evdev-binary"
bash server/server.sh setup "$(cat server/lerobot_version)" "${1:-auto}"
echo
./so101 check
if [ -n "$(ls /dev/ttyACM* /dev/ttyUSB* 2>/dev/null)" ] && ! id -nG | grep -qw dialout; then
    echo "로봇 보드를 쓰려면 관리자에게 이 명령을 부탁하십시오(한 번만, 그 뒤 다시 로그인): sudo usermod -aG dialout $USER"
fi
