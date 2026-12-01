<!-- mcp-name: io.github.ji5zi5/pasco-capstone-mcp -->

<h1 align="center">PASCO Capstone MCP</h1>

<p align="center">AI와 대화하며 Capstone 실험을 조작하고 데이터를 분석하세요.</p>

<p align="center">
  <a href="https://pypi.org/project/capstone-mcp/"><img src="https://img.shields.io/pypi/v/capstone-mcp.svg" alt="PyPI"></a>
  <a href="https://registry.modelcontextprotocol.io/v0/servers?search=pasco-capstone-mcp"><img src="https://img.shields.io/badge/MCP%20Registry-io.github.ji5zi5%2Fpasco--capstone--mcp-1f6feb.svg" alt="MCP Registry"></a>
  <a href="https://github.com/ji5zi5/pasco-capstone-mcp/actions/workflows/ci.yml"><img src="https://github.com/ji5zi5/pasco-capstone-mcp/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="License: MIT"></a>
  <img src="https://img.shields.io/badge/python-3.12%2B-blue.svg" alt="Python 3.12+">
</p>

<p align="center"><strong>한국어</strong> · <a href="README.en.md">English</a></p>

<p align="center">
  <a href="#시작하기">시작하기</a> &nbsp;·&nbsp;
  <a href="#이렇게-요청하세요">사용 예시</a> &nbsp;·&nbsp;
  <a href="docs/usage.md">상세 사용 가이드</a> &nbsp;·&nbsp;
  <a href="PRIVACY.md">개인정보 보호정책</a>
</p>

---

PASCO Capstone MCP는 AI 클라이언트에서 **PASCO Capstone 화면 조작, `.cap`/CSV 실험 파일 추출, 물리 수치 분석 및 보고서 생성**을 사용할 수 있게 해 주는 비공식 MCP 서버입니다. MCP(Model Context Protocol)를 통해 AI가 로컬 환경의 도구를 호출합니다.

- **오프라인 분석 (크로스플랫폼: Windows / macOS / Linux)**: `.cap`·CSV 파일 읽기, 수치 회귀, 스펙트럼 분석, 물리 실험 계산 및 Markdown/HTML 보고서 생성은 **Capstone 앱 없이** 어떤 OS에서도 바로 실행됩니다.
- **실시간 앱 제어 (Windows 전용)**: Capstone 창 제어, 파일 열기/저장/내보내기, 그래프/계산기 조작 및 센서 실시간 조회는 Windows에서 PASCO Capstone을 실행해 연동합니다.

## 무엇을 할 수 있나요?

`.cap` 파일 추출, 23종 그래프 피팅, 계산기 수식, 실시간 센서 기록, 물리 보고서 생성... **그 외 Capstone으로 할 수 있는 모든 것**을 AI 대화 한 줄로 끝냅니다.

| 작업 | 제공 기능 |
| :--- | :--- |
| 실험 파일 분석 | `.cap` 설정·데이터셋·회차·단위·저장 그래프를 추출하고, CSV의 strict ISO 8601 벽시계 시간축·원점·단위를 안전하게 파싱합니다. |
| 수치·스펙트럼 분석 | `capstone_analyze_data` 및 회귀·비교 도구를 통해 `.cap`/`.csv` 직접 분석, OLS·가중·다항·지수·정현파(위상차) 피팅, Hann/직사각 창 FFT 전력 스펙트럼, 수치 미·적분(`dy/dx`, `∫y dx`) 및 Cook's distance 진단을 수행합니다. |
| Capstone 앱 조작 | 창·컨트롤 조회, 스크린샷, 안전 모달/업데이트 팝업 가드, Windows 11 파일 열기/저장/CSV 내보내기를 지원합니다. |
| 그래프·디스플레이·계산기 | 그래프(축·23종 피팅·`Copy Display` 클립보드 소유권 검증), 페이지/표/Digits/Scope/FFT 배치 및 계산기(`CalcEntryWidget`) 수식·단위 등록을 지원합니다. |
| 센서·기록 | 로컬 CDP(`127.0.0.1:9222`) 기반 센서·측정량 읽기, 샘플링 속도·타이머 조건·수동 표본 요청을 지원합니다. (물리 850/550 장비 제어는 실장비 검증 필요) |
| 물리 실험·보고서 | 광전효과·편광(Malus 법칙)·RLC·강제진동·단열기체·단일/이중 슬릿 회절·RC 회로·기주공명 FFT·운동량 보존·뉴턴 제2법칙(10종)을 분석하고 Markdown·HTML 보고서를 생성합니다. |

## 시작하기

### 1. 사전 준비

[uv](https://docs.astral.sh/uv/)와 MCP 호환 AI 클라이언트가 필요합니다. (`uvx`가 Python 3.12+ 환경을 자동으로 내려받으므로 별도 저장소 클론이 필요 없습니다.)

실시간 데스크톱 앱 제어를 사용하려면 Windows에 PASCO Capstone이 설치되어 있어야 합니다. 기본 탐색 경로는 다음과 같으며, 다른 경로에 설치한 경우 환경 변수 `CAPSTONE_EXECUTABLE`에 절대 `.exe` 경로를 지정할 수 있습니다.

```text
C:/Program Files/PASCO scientific/Capstone/Capstone.exe
```

### 2. AI 클라이언트에 연결 (PyPI 권장)

Claude Desktop, Cursor, Antigravity 등 MCP 호환 클라이언트의 설정(`mcpServers`)에 다음 항목을 추가하세요. PyPI 패키지(`capstone-mcp`)를 `uvx`로 바로 실행합니다.

```json
{
  "mcpServers": {
    "capstone": {
      "command": "uvx",
      "args": ["capstone-mcp"]
    }
  }
}
```

설정을 적용하거나 클라이언트를 다시 시작한 뒤 `capstone_file_datasets`, `capstone_analyze_data`, `capstone_manage_graph` 등 23개 도구가 표시되는지 확인하세요. 클라이언트가 `stdio` 프로세스를 직접 띄우므로 별도 터미널을 열어 둘 필요가 없습니다.

<details>
<summary><strong>Capstone 설치 경로를 직접 지정하려면 (<code>CAPSTONE_EXECUTABLE</code>)</strong></summary>

기본 설치 경로가 아닌 곳에 PASCO Capstone이 설치되어 있다면 설정에 `env`를 추가하세요.

```json
{
  "mcpServers": {
    "capstone": {
      "command": "uvx",
      "args": ["capstone-mcp"],
      "env": {
        "CAPSTONE_EXECUTABLE": "D:/Apps/PASCO/Capstone/Capstone.exe"
      }
    }
  }
}
```

</details>

<details>
<summary><strong>Streamable HTTP 모드로 연결하기</strong></summary>

터미널에서 HTTP 서버를 실행합니다.

```powershell
uvx --from capstone-mcp capstone-mcp-http
```

클라이언트에 `http://127.0.0.1:8766/mcp` 주소를 등록하고 실행 터미널을 유지하세요. 서버는 로컬 루프백(`127.0.0.1`)에서만 수신합니다. 자세한 옵션은 [사용 가이드](docs/usage.md#http-연결)를 참고하세요.

</details>

<details>
<summary><strong>로컬 소스(개발자용)에서 실행하기</strong></summary>

저장소를 내려받고 의존성을 설치한 뒤 `--directory`로 연결할 수도 있습니다.

```powershell
git clone https://github.com/ji5zi5/pasco-capstone-mcp.git
cd pasco-capstone-mcp
uv sync --python 3.12
```

```json
{
  "mcpServers": {
    "capstone": {
      "command": "uv",
      "args": [
        "--directory", "C:/Projects/pasco-capstone-mcp",
        "run", "--no-sync", "capstone-mcp"
      ]
    }
  }
}
```

</details>

### 3. 첫 작업 요청

AI 클라이언트의 채팅창에서 로컬 경로를 지정해 요청하세요.

> `C:/Experiments/momentum.cap`에 어떤 데이터가 있는지 보여 줘. 각 데이터셋의 이름, 단위 정보, 샘플 수를 정리해 줘.

앱을 조작하려면 먼저 Capstone에서 실험을 열고 “실행 중인 Capstone에 연결해서 현재 창을 확인해 줘”라고 요청하세요.

## 이렇게 요청하세요

- **저장된 실험** — “이 파일의 회차와 단위를 확인하고, 시간과 속도가 함께 기록된 회차의 처음 20개 표본을 보여 줘.”
- **그래프** — “저장된 두 번째 그래프에서 축, 회차, 피팅 계수를 읽어 줘.” 열린 그래프 변경 시에는 현재 창을 먼저 관찰한 뒤 네이티브 피팅 상태를 재확인합니다.
- **저장 전 내보내기** — “열린 실험을 새 파일 `C:/Experiments/current.csv`로 내보내고 처음 20행을 보여 줘.”
- **편광·회절 분석** — “측정한 각도(`deg`)와 광량 배열로 말뤼스 법칙(`cos²θ`) 피팅을 수행하고 HTML 보고서를 만들어 줘.”
- **실시간 센서** — “현재 연결된 힘 센서의 측정값과 단위를 확인해 줘.” 실시간 조회에는 같은 Capstone 프로세스의 로컬 디버깅 포트가 필요합니다. [설정 방법](docs/usage.md#실시간-조회)

## 알아두기

- UI 조작 시 Capstone 창이 앞으로 나올 수 있으므로 잠금이 해제된 데스크톱에서 사용하세요. 백그라운드 실행 중인 MCP 프로세스 lock을 피하려면 CLI 테스트/실행 시 `uv run --no-sync` 옵션을 권장합니다.
- 저장·내보내기는 기존 파일을 절대 덮어쓰지 않습니다. CSV는 화면 표시 정밀도를 따르므로 저장된 원본 수치가 필요하면 `.cap` 파일에서 추출하세요.
- 저장 그래프는 파일에서 읽고, 미저장 그래프는 `Copy Display` 클립보드 소유자·세대를 검증해 지원 형식을 복원합니다.
- Capstone `2.13.4` + Windows 11 기준으로 무센서 실기 E2E 검증을 마쳤으나, `.PageView` 내부 Table/Digits 커스텀 렌더링과 물리 850/550 하드웨어 연동은 UIA 노출 및 장비 미보유 한계에 따라 제한·미검증 상태로 남습니다.

도구별 호출 스키마, 실시간 조회 설정, 오류 코드는 **[상세 사용 가이드](docs/usage.md)**에서 확인할 수 있습니다.

## 개발 및 검증

```powershell
uv run --no-sync ruff check src tests
uv run --no-sync basedpyright src
uv run --no-sync pytest -q
```

## 개인정보 보호정책 (Privacy Policy)

`capstone-mcp`는 사용자 PC에서 100% 로컬로 실행되며 외부 서버로 원격 분석·실험 파일·화면 데이터를 전송하지 않습니다. 자세한 내용은 [PRIVACY.md](PRIVACY.md)를 참고하세요.
