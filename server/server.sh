#!/usr/bin/env bash
# Runs on the GPU server, called by "./so101 server ..." on the laptop.
# Everything stays inside the folder this file is in. No sudo, nothing in ~/.bashrc.
set -euo pipefail

BASE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$BASE"
export UV_CACHE_DIR="$BASE/cache/uv" UV_PYTHON_INSTALL_DIR="$BASE/cache/python" HF_HOME="$BASE/cache/hf"
export TORCH_HOME="$BASE/cache/torch" PYTHONUNBUFFERED=1
PY="$BASE/venv/bin/python"

die() { echo "오류: $*" >&2; exit 1; }
uses_slurm() { command -v sbatch >/dev/null; }

cmd_info() {
    echo "서버: $(hostname), 폴더: $BASE"
    echo "남은 용량: $(df -Ph "$BASE" | awk 'NR==2 {print $4}')"
    if uses_slurm; then
        echo "작업 관리: Slurm (학습은 sbatch로 제출합니다)"
        sinfo -o "%P %G %l %a" 2>/dev/null | head -15 || true
    else
        echo "작업 관리: 없음 (학습을 바로 실행합니다)"
    fi
    if command -v nvidia-smi >/dev/null; then
        nvidia-smi --query-gpu=index,name,driver_version,memory.used,memory.total,utilization.gpu --format=csv || true
    else
        echo "여기서는 GPU가 보이지 않습니다. Slurm이면 정상일 수 있습니다."
    fi
    [ -x "$PY" ] && "$PY" -c 'from importlib.metadata import version as v; print("LeRobot", v("lerobot"), "/ torch", v("torch"))' \
        || echo "LeRobot: 아직 설치 안 됨"
    echo "데이터: $(ls data 2>/dev/null | tr '\n' ' ')"
    echo "학습 기록: $(ls runs 2>/dev/null | tr '\n' ' ')"
}

# setup LEROBOT_VERSION TORCH(auto|default|cu126|cpu)
cmd_setup() {
    local version="$1" torch="$2" uv driver
    mkdir -p bin data runs logs cache
    uv="$BASE/bin/uv" # our own: one already on the server may be too old for --torch-backend
    [ -x "$uv" ] || curl -LsSf https://astral.sh/uv/install.sh | env UV_UNMANAGED_INSTALL="$BASE/bin" sh
    if [ "$torch" = auto ]; then
        # The default Linux wheels are CUDA 13 builds and need driver 580.65 or newer.
        driver="$(nvidia-smi --query-gpu=driver_version --format=csv,noheader 2>/dev/null | head -1 || true)"
        torch=default
        if [ -n "$driver" ] && [ "$(printf '%s\n580.65\n' "$driver" | sort -V | head -1)" != 580.65 ]; then
            torch=cu126
        fi
        echo "GPU 드라이버: ${driver:-확인 못 함}, PyTorch: $torch"
    fi
    [ -x "$PY" ] || "$uv" venv --python 3.12 venv
    # One step, so that the torch build and LeRobot's version limits are settled together.
    local backend=()
    [ "$torch" = default ] || backend=(--torch-backend "$torch" --reinstall-package torch --reinstall-package torchvision --reinstall-package torchcodec)
    "$uv" pip install --python "$PY" "${backend[@]}" "lerobot[${SO101_EXTRAS:-training}]==$version" ${SO101_PACKAGES:-}
    "$PY" -c 'import torch; print("설치 끝. torch", torch.__version__, "/ 여기서 GPU 사용 가능:", torch.cuda.is_available())'
}

is_running() { # RUN
    local id
    [ -f "logs/$1.job" ] || return 1
    id="$(cat "logs/$1.job")"
    case "$id" in
        slurm:*) [ -n "$(squeue -h -j "${id#slurm:}" 2>/dev/null)" ] ;;
        *) kill -0 -- "-$id" 2>/dev/null ;;
    esac
}

# start RUN DATASET POLICY STEPS BATCH DEVICE GPU SBATCH_OPTIONS
cmd_start() {
    local run="$1" dataset="$2" device="$6" gpu="$7" sbatch_options="$8" id
    [ -x "$PY" ] || die "먼저 ./so101 server setup 을 실행하십시오."
    if [ ! -d "runs/$run/checkpoints/last" ]; then
        [ -d "data/$dataset" ] || die "서버에 데이터 $dataset 이(가) 없습니다. ./so101 server send 로 보내십시오."
        [ ! -e "runs/$run" ] || is_running "$run" || die "runs/$run 이(가) 저장된 것 없이 남아 있습니다. --run 으로 다른 이름을 쓰십시오."
    fi
    if is_running "$run"; then die "$run 은(는) 이미 돌고 있습니다."; fi
    mkdir -p logs runs
    if uses_slurm; then
        # shellcheck disable=SC2086  # options are split on purpose
        id="$(sbatch --parsable --job-name="so101-$run" --output="$BASE/logs/$run.log" --open-mode=append \
            $sbatch_options "$BASE/server.sh" train "$BASE" "$@")"
        echo "slurm:${id%%;*}" >"logs/$run.job"
        echo "Slurm에 제출했습니다. 작업 번호 ${id%%;*}"
        return
    fi
    if [ "$device" = cuda ]; then
        gpu="$(pick_gpu "$gpu")"
        export CUDA_DEVICE_ORDER=PCI_BUS_ID CUDA_VISIBLE_DEVICES="$gpu"
        echo "GPU $gpu 번을 씁니다."
    fi
    # setsid: keeps running after the connection closes, and gives a group that stop can end.
    setsid nohup bash "$BASE/server.sh" train "$BASE" "$@" >>"logs/$run.log" 2>&1 </dev/null &
    echo $! >"logs/$run.job"
    sleep 2
    is_running "$run" || { tail -20 "logs/$run.log"; die "시작하자마자 꺼졌습니다."; }
    echo "시작했습니다. 이 창이나 접속을 닫아도 계속 돕니다."
}

# The GPU asked for, else the one with the least memory in use, and only if nobody seems to be using it.
pick_gpu() {
    if [ "$1" != auto ]; then echo "$1"; return; fi
    local best
    best="$(nvidia-smi --query-gpu=memory.used,index --format=csv,noheader,nounits 2>/dev/null | sort -n | head -1)"
    [ -n "$best" ] || die "GPU가 보이지 않습니다."
    [ "${best%%,*}" -lt 1000 ] || die "모든 GPU를 누군가 쓰고 있습니다. 확인한 뒤 써도 되면 --gpu 번호 를 붙이십시오."
    echo "${best##*, }"
}

# train BASE RUN DATASET POLICY STEPS BATCH DEVICE ... (inside the job; Slurm runs a copy of this file)
cmd_train() {
    local run="$2" dataset="$3" policy="$4" steps="$5" batch="$6" device="$7" save last
    BASE="$1" PY="$1/venv/bin/python"
    cd "$BASE"
    export UV_CACHE_DIR="$BASE/cache/uv" HF_HOME="$BASE/cache/hf" TORCH_HOME="$BASE/cache/torch"
    echo "=== $(date '+%F %T') $(hostname) $run"
    if [ "$device" = cuda ]; then
        # LeRobot falls back to the CPU without stopping, which would take days.
        "$PY" -c 'import sys, torch; sys.exit(not torch.cuda.is_available())' || die "PyTorch가 GPU를 쓰지 못합니다."
    fi
    last="runs/$run/checkpoints/last/pretrained_model/train_config.json"
    if [ -f "$last" ]; then
        echo "저장된 곳부터 이어서 합니다."
        "$BASE/venv/bin/lerobot-train" --config_path="$BASE/$last" --resume=true --steps="$steps"
    else
        save=$((steps / 5 > 10000 ? 10000 : steps / 5))
        "$BASE/venv/bin/lerobot-train" \
            --dataset.repo_id="local/$dataset" --dataset.root="$BASE/data/$dataset" --dataset.video_backend=pyav \
            --policy.type="$policy" --policy.device="$device" --policy.push_to_hub=false \
            --output_dir="$BASE/runs/$run" --job_name="$run" \
            --steps="$steps" --batch_size="$batch" --save_freq="$((save > 0 ? save : 1))" --log_freq=100 \
            --trackio.push_to_hub=false
    fi
    echo "=== $(date '+%F %T') 학습 끝"
}

cmd_status() {
    local run="$1"
    [ -f "logs/$run.job" ] || die "$run 기록이 없습니다. 있는 것: $(ls runs 2>/dev/null | tr '\n' ' ')"
    if tail -3 "logs/$run.log" 2>/dev/null | grep -q '학습 끝$'; then
        echo "상태: 끝남"
    elif is_running "$run"; then
        echo "상태: 실행 중 ($(cat "logs/$run.job"))"
        case "$(cat "logs/$run.job")" in slurm:*) squeue -j "$(cut -d: -f2 "logs/$run.job")" || true ;; esac
    else
        echo "상태: 끝나기 전에 멈춤 (같은 start 명령을 다시 실행하면 저장된 곳부터 이어집니다)"
    fi
    echo "저장된 단계: $(ls "runs/$run/checkpoints" 2>/dev/null | grep -v '^last$' | tr '\n' ' ')"
    echo "--- 기록 끝부분"
    tail -c 6000 "logs/$run.log" 2>/dev/null | tr '\r' '\n' | tail -15
}

cmd_stop() {
    local run="$1" id
    is_running "$run" || die "$run 은(는) 돌고 있지 않습니다."
    id="$(cat "logs/$run.job")"
    case "$id" in
        slurm:*) scancel "${id#slurm:}" ;;
        *) kill -TERM -- "-$id" ;;
    esac
    echo "$run 을(를) 멈췄습니다."
}

# The newest saved step of a run
cmd_last() {
    [ -d "runs/$1/checkpoints/last" ] || die "$1 에 저장된 모델이 아직 없습니다."
    basename "$(readlink "runs/$1/checkpoints/last")"
}

command="${1:?}"
shift
case "$command" in
    info | setup | start | train | status | stop | last) "cmd_$command" "$@" ;;
    *) die "모르는 명령: $command" ;;
esac
