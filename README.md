# SO-101 로봇팔

우분투에서는 이렇게 설치합니다. 관리자 권한은 필요 없고 이 폴더 안에만 설치됩니다. 자세한 순서는 [우분투_사용법.md](우분투_사용법.md)에 있습니다.

```
git clone https://github.com/HuijuKim/so101.git
cd so101
./install.sh
```

보정값(`lerobot_home/calibration`)과 보드 일련번호는 내가 쓰는 팔의 것입니다. 다른 팔에는 맞지 않으므로 직접 보정하고 `so101_settings.py`를 고쳐야 합니다. 아래는 Windows 노트북 기준입니다.

PowerShell에서 `cd C:\Users\me\lerobot` 한 뒤 실행합니다.

| 하고 싶은 일 | 명령 | 필요한 것 |
|---|---|---|
| 연결과 키 확인 | `./so101 check` | |
| 리더 팔로 조종 | `./so101 teleop` | 두 팔 |
| 카메라 번호 찾기 | `./so101 cameras` | 카메라 |
| 시연 녹화 | `./so101 record cube "Pick up the red cube" --episodes 10` | 두 팔, 카메라 |
| 녹화하고 바로 업로드 | 위 명령 뒤에 `--upload` | HF_TOKEN |
| 녹화해 둔 것 업로드 | `./so101 upload 폴더이름` | HF_TOKEN |
| 학습된 모델로 움직이기 | `./so101 policy 계정/모델 "Pick up the red cube"` | 팔로워, 카메라 |
| Claude에게 시키기 | `./so101 claude` | 팔로워, 카메라, ANTHROPIC_API_KEY |
| 로봇 없이 Claude 연습 | `./so101 claude --simulate` | ANTHROPIC_API_KEY |
| Claude Code에서 바로 조종 (API 키 불필요) | `./so101 hold`를 켜 두고 Claude Code에 말하기 | 팔로워, 카메라 |
| 연구실 우분투 PC로 옮기기 | `.venv\Scripts\python.exe so101_pack.py` ([우분투_사용법.md](우분투_사용법.md)) | |
| GPU 서버에서 학습 | `./so101 server ...` ([서버_사용법.md](서버_사용법.md)) | 서버 접속 권한 |

## 처음 한 번

1. `.env`를 메모장으로 열어 키를 넣고 저장합니다. 이 파일은 남에게 보내지 않습니다.
2. `./so101 cameras`를 실행하고 `outputs` 폴더의 사진으로 카메라 번호를 확인합니다.
3. `so101_settings.py`의 `CAMERAS`에 적습니다. 예: `CAMERAS = {"front": 1}`
4. `./so101 check`로 확인합니다.

## 안전

- 켜기 전에 팔 주변을 비우고, 급하면 팔로워 전원 어댑터를 뽑습니다.
- 끄면 힘이 풀려 팔이 떨어집니다. 접거나 받친 뒤 끕니다.
- 다시 보정하면 팔로워 전원을 껐다 켭니다. 안 하면 모터가 반대로 돌 수 있습니다.
- 12V 어댑터는 꽂지 않습니다.
- 집게는 약하고 부드럽게 움직이도록 되어 있습니다(`so101_settings.py`의 `GRIPPER_TORQUE`). 팔을 편 채 세게 움직이면 모터 전원이 끊길 수 있습니다. `lerobot-teleoperate` 등을 직접 실행하면 적용되지 않으니 `./so101`로 실행합니다.
- Claude는 동작마다 승인을 받습니다. Enter는 실행, `n 이유`는 거부, `q`는 끝내기입니다.
- Claude에게 시키는 동안 카메라 사진이 Anthropic으로 전송됩니다.

## 고칠 때

`.venv\Scripts\python.exe -m unittest test_so101` 로 로봇과 키 없이 시험합니다.
