![Synaphi의 Ray Cluster Manager: 내 PC들을 작은 창 하나에서 보고 클릭 한 번으로 원격 접속](docs/images/banner.png)

# RCM (Ray Cluster Manager)

[English](README.md) · **한국어** · [日本語](README.ja.md) · [Español](README.es.md) · [简体中文](README.zh-CN.md)

**내 Windows PC들이 얼마나 뜨겁고, 바쁘고, 찼는지 작은 창 하나에서 보고, 클릭 한 번으로 원격 접속합니다.**

[다운로드](https://github.com/Synaphi/rcm/releases/latest) · [설치](#설치) · [화면 읽는 법](#화면-읽는-법) · [안전한가요?](#안전한가요)

*그림에 나오는 PC 이름, 주소, 수치는 모두 지어낸 것입니다.*

데스크톱, 노트북, 거실 PC까지 여러 대를 쓰다 보면 작업이 아직 도는지, 디스크가 찼는지 보려고 자리를 옮기거나 일일이 접속하게 됩니다. RCM은 그걸 한눈에 보여 줍니다.

- **서버도 가입도 없습니다.** PC 목록은 [Tailscale](https://tailscale.com)에서 가져오고, PC끼리 직접 주고받습니다.
- **실제 센서 값을 봅니다.** CPU와 GPU 사용률, 온도, 전력, 메모리, 디스크 공간, SSD 온도, 네트워크 속도가 나옵니다.
- **원격 데스크톱이 클릭 한 번입니다.** PC를 고르고 **RDP**를 누르면 됩니다. 비밀번호는 Windows가 직접 묻습니다.
- **문제가 생기면 알려 줍니다.** CPU가 너무 뜨겁거나, C: 드라이브가 차거나, 어느 PC의 RCM이 응답하지 않으면 바탕화면 알림이 뜹니다.
- **PC가 한 대여도 쓸 수 있습니다.** Tailscale이 없으면 이 PC만 보여 줍니다.

이름은 예전 흔적입니다. 초기 버전은 Ray 계산 클러스터를 관리했지만 지금 버전은 Ray를 실행하지 않습니다.

## 화면 읽는 법

![번호 1부터 12까지 붙인 메인 창](docs/images/main-guide.png)

| 번호 | 내용 |
|---|---|
| 1 | **Fleet**: 켜진 PC 수, 평균 CPU 사용률, 가장 뜨거운 CPU, 전체 메모리와 네트워크 사용량 |
| 2 | **상태 표시**: 윗줄은 지금 상태나 문제, 아랫줄은 지나가는 잡학 상식입니다 |
| 3 | **Node**: PC 이름. `●` 켜짐, `○` 꺼짐, `◐` 오래된 값. `(me)`가 이 PC입니다 |
| 4 | **C/G%**: CPU 사용률 / GPU 사용률. 꺼진 PC는 마지막으로 보인 뒤 지난 시간 |
| 5 | **Tmp**: CPU 온도 / NVIDIA GPU 온도(°C) |
| 6 | **RAM**: 사용량 / 전체(GB) |
| 7 | **Disk C:/SSD**: C: 드라이브가 찬 정도와 SSD 온도 |
| 8 | **CPU/GPU W**: CPU와 NVIDIA GPU가 쓰는 전력(W) |
| 9 | **Png**: 응답 시간(ms) |
| 10 | **Cn**: 유선(`Eth`)인지 와이파이(`Wi`)인지, 그리고 네트워크 이름 |
| 11 | **RDP**: 고른 PC로 원격 데스크톱 접속 |
| 12 | **Cleanup**: 이 PC에 남은 프로세스 찾기 |

주황색 줄은 경고 기준, 빨간색 줄은 위험 기준을 넘은 PC이고, 회색 줄은 꺼진 PC입니다. `--`는 그 PC에서 읽을 수 없는 값입니다.

## 이런 것도 됩니다

### Setup: 어느 PC에 뭐가 빠졌지?

![Setup 탭: PC와 프로그램별로 설치됨, 빠짐, 꺼짐을 보여 주는 표](docs/images/setup.png)

모든 PC에 있어야 할 프로그램을 적어 두면 빠진 곳이 보입니다. `missing` 칸을 누르면 설치합니다. 기본 점검 항목은 3개(로그인할 때 자동 시작, 온도 드라이버, 재시작 대기)이고, 그림의 Git과 7-Zip처럼 원하는 항목을 작은 텍스트 파일에 추가할 수 있습니다. 방법은 [AI_GUIDE.md](AI_GUIDE.md)(영어) 7번에 있습니다.

다른 PC에서 온 설치 요청은 그 PC를 직접 허용한 뒤에만 받습니다. [안전한가요?](#안전한가요)를 참고하세요.

### Process Cleanup: 도구들이 남기고 간 프로세스 찾기

![Process Cleanup: 종료 추천, 확인 필요, 보호 프로세스가 하나씩 있고 아래에 자세한 내용이 나온 창](docs/images/cleanup.png)

편집기, 개발 서버, AI 도구는 꺼진 뒤에도 프로세스를 남길 때가 많습니다. RCM은 그런 프로세스를 이유와 함께 보여 주고 *Recommended*(종료 추천), *Review*(직접 확인), *Protected*(종료 불가)로 나눕니다. **End Selected**를 누르기 전에는 아무것도 끝내지 않습니다.

### 설정과 도움말

| PC와 원격 데스크톱 계정 | 경고 기준 |
|---|---|
| ![설정: 이름, 주소, 원격 데스크톱 계정](docs/images/settings-nodes.png) | ![설정: 온도, CPU, 메모리 기준](docs/images/settings-monitoring.png) |

프로그램 화면은 영어이고, 안에 든 도움말은 한국어, 영어, 일본어, 스페인어, 중국어로 볼 수 있습니다.

![RCM 안의 한국어 도움말](docs/images/help-ko.png)

## 설치

C: 드라이브에 설치된 64비트 Windows 10(1809) 이상과 관리자 계정이 필요합니다.

1. **여러 PC를 보려면** PC마다 Tailscale을 설치하고 같은 계정으로 로그인합니다. 한 대만 볼 때는 건너뜁니다.
2. [Releases](https://github.com/Synaphi/rcm/releases/latest)에서 `RCM-Setup-<버전>.zip`을 받아 **전부 풉니다**.
3. `Install.cmd`를 더블클릭하고 관리자 승인 창에서 「예」를 누릅니다.
4. Windows PC마다 2번과 3번을 반복합니다. 30초쯤 지나면 다른 PC들이 목록에 나타납니다.

설치 중에 [PawnIO](https://pawnio.eu)를 추가할지 묻습니다. 다른 제작자가 만든 드라이버이며 CPU 온도를 볼 때 필요합니다. 나머지 기능은 없어도 됩니다.

**원격 데스크톱으로 접속하려면** 접속할 PC가 Windows Pro 이상이어야 하고, 그 PC의 Windows 설정 > 시스템에서 원격 데스크톱을 켜야 합니다. 계정 이름은 RCM의 Settings > Nodes & RDP에 적어 둘 수 있습니다.

**업데이트**는 새 ZIP의 `Install.cmd`를 실행하면 됩니다. 설정은 그대로 남습니다. **지울 때**는 `Uninstall.cmd`를 실행합니다. 설정을 지우기 전에 물어봅니다.

### Windows 경고가 뜹니다

이 프로그램에는 **코드 서명이 없습니다.** 그래서 「Windows의 PC 보호」 창이 뜰 수 있고, 백신이 처음 보는 프로그램이라고 경고할 수도 있습니다. RCM 때문에 보안 기능을 끄지는 마세요. 대신 이렇게 확인할 수 있습니다.

- 받은 ZIP의 SHA-256을 릴리스 페이지의 값과 비교합니다: `Get-FileHash .\RCM-Setup-<버전>.zip`
- 또는 공개된 소스로 [직접 빌드](#직접-빌드하기)합니다

스마트 앱 컨트롤이 켜진 PC에서는 실행할 수 없습니다.

## 안전한가요?

Windows가 CPU 센서를 관리자에게만 열어 주기 때문에 RCM은 관리자 권한으로 실행됩니다. 그래서 무엇을 하는지 알고 쓰시는 것이 좋습니다.

- 이 PC와 Tailscale이 쓰는 주소 대역에만 응답합니다. 와이파이나 인터넷 등 다른 곳에서 온 연결은 방화벽이 꺼져 있어도 내용을 읽기 전에 끊습니다. 드문 예외 하나는 SECURITY.md에 적었습니다.
- 내 Tailscale 네트워크의 다른 기기는 수치, PC 이름, 경고를 **볼 수** 있습니다. 항목 설치나 등록된 스크립트 실행처럼 무언가를 바꾸는 요청은 요청하는 쪽의 주소를 `controller_ips`에 직접 넣지 않는 한 거절합니다. 이 목록은 처음에 비어 있고, 같은 PC의 다른 프로그램이 보낸 요청도 거절합니다.
- 비밀번호를 묻거나 저장하거나 보내지 않습니다. 회원 가입, 사용 정보 수집, 자동 업데이트가 없습니다.
- 포트 8866을 인터넷에 열지 마세요.

자세한 내용과 한계는 [SECURITY.md](SECURITY.md)(영어)에 있습니다.

## 이상해 보일 때

| 증상 | 해결 |
|---|---|
| CPU 온도가 `--` | Setup 탭의 PawnIO 칸을 눌러 설치한 뒤 RCM을 다시 시작합니다 |
| GPU 온도와 전력이 `--` | NVIDIA 카드만 읽을 수 있습니다. AMD와 Intel 그래픽은 사용률만 나옵니다 |
| PC는 켜져 있는데 수치가 없음 | 그 PC에서 RCM을 켭니다. Tailscale보다 RCM을 먼저 설치했다면 `Install.cmd`를 한 번 더 실행합니다 |
| 이 PC만 보임 | 모든 PC의 Tailscale이 같은 계정으로 로그인돼 있는지 확인합니다 |
| 창이 사라짐 | 창을 닫아도 RCM은 계속 실행됩니다. 알림 영역의 아이콘을 더블클릭하면 열리고, 우클릭하면 종료할 수 있습니다 |

설정과 기록은 `%APPDATA%\RayClusterManager`에 있습니다. 아직 시험하지 못한 환경은 Windows 10, AMD나 Intel 그래픽 카드가 있는 PC, 회사 보안 정책이 걸린 PC입니다.

## AI에게 설정 맡기기

[AI_GUIDE.md](AI_GUIDE.md)는 Claude Code나 Codex 같은 AI가 읽는 안내서(영어)입니다. 모든 설정, 읽기 전용 점검 방법, HTTP API, 지킬 규칙이 들어 있습니다. 압축을 푼 폴더를 AI로 열고 *「AI_GUIDE.md를 읽고 이 PC에 맞게 RCM을 설정해 줘」*라고 하면 됩니다.

## 직접 빌드하기

64비트 Python 3.12가 필요합니다. 아래 스크립트는 소스를 시험하고, EXE를 만들고, 임시 프로필로 실행해 본 뒤 `release\RCM-Setup-<버전>.zip`을 만듭니다. RCM을 설치하지는 않습니다. 빌드에 필요한 파일은 이 폴더 안의 `.venv`와 `build`에만 받습니다.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\build.ps1
```

위 그림들은 `docs\make_screenshots.py`가 지어낸 PC 목록으로 실제 프로그램을 띄워 찍은 것입니다.

## 지원

개인이 쓰던 도구를 있는 그대로 공개한 것입니다. 오류는 Issues에 남겨 주시면 좋지만, 개별 도움이나 빠른 답변은 약속드리기 어렵습니다. 기록이나 화면을 올리기 전에 PC 이름, 계정 이름, 주소를 지워 주세요.

## 라이선스

[Apache License 2.0](LICENSE). Copyright 2026 Synaphi. 다른 사람이 만든 부분은 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)에 적었습니다. Tailscale, PawnIO, Windows, Ray는 각 소유자의 것이며 RCM과 관계가 없습니다.
