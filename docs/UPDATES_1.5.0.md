# 1.5.0 배포 및 업데이트

배포 저장소: https://github.com/ScrmapsUtills/Scrmaps_Helper

## 사용자

처음 설치할 때는 GitHub Releases에서 Windows Setup 또는 Mac CPU에 맞는 DMG를 받습니다. Mac은 앱을 Applications 폴더로 옮겨 실행하세요. 두 Mac 배포본 모두 Python, OCR 모델, 내장 브라우저를 포함합니다.

설정의 `프로그램 시작 시 새 버전 자동 확인`이 기본으로 켜져 있습니다. 설정의 `업데이트 확인` 버튼으로 직접 확인할 수도 있습니다. 새 버전이 나오면 화면 위에 설치 버튼을 표시합니다. 정식 배포본만 확인하며 동일 버전, 이전 버전, 시험판은 설치하지 않습니다.

`업데이트 설치 및 재시작`을 누르면 설치 파일을 다운로드하고 GitHub가 제공한 SHA-256 및 크기를 검사합니다. 검증이 실패하면 설치하지 않으며 이전 다운로드 파일도 덮어쓰지 않습니다. 다운로드 중 앱을 닫으면 중단합니다. 게임 중 새 버전이 발견되어도 앱을 강제로 종료하지 않습니다.

다운로드와 설치 기록: Windows `%LOCALAPPDATA%/SCRMapsHelper/updates`, Mac `~/Library/Application Support/SCRMapsHelper/updates`.

Windows는 앱이 정상 종료된 뒤 별도 Windows 도우미가 Setup을 실행합니다. 설치본에 포함된 Python과 DLL을 업데이트 도우미에 사용하지 않으므로 파일 잠금을 피합니다. 설치가 끝나면 다시 실행합니다.

Mac은 다운로드된 DMG를 읽기 전용으로 열고 앱의 번들 식별자와 코드 서명 구조를 검사합니다. 쓰기 가능한 설치 위치의 앱을 교체하고, 이전 번들을 `SCRMapsHelper.app.previous-<번호>`로 남깁니다. DMG 안에서 직접 실행하거나 읽기 전용 위치에서 실행한 앱은 자동 교체하지 않습니다. 설치된 앱을 쓰기 가능한 Applications 폴더에서 실행하거나 내려받은 DMG로 직접 교체하세요.

현재 빌드는 Apple Developer ID 서명/공증이 없는 배포본입니다. Mac의 보안 설정과 입력 모니터링/손쉬운 사용 권한 확인이 필요할 수 있습니다. 자동 업데이트는 Gatekeeper를 해제하거나 격리 속성을 지우지 않습니다. 실제 StarCraft 로그인과 렉 상황의 키 입력 검증은 별도입니다.

## 제작자

1. `core.APP_VERSION`과 `installer.nsi` 버전을 함께 올립니다.
2. `main`에 올리면 Windows Setup, Apple Silicon 및 Intel DMG를 만듭니다.
3. 각 Mac에서 앱 자체 OCR/WebEngine 검사, Windows 설치 후 자체 검사가 모두 통과해야 정식 Release가 생성됩니다.
4. 정식 Release에 첨부된 설치 파일의 GitHub asset digest를 앱이 검사합니다. 오래된 Release에 digest가 없으면 자동 설치하지 않습니다.
5. 이미 존재하는 버전은 덮어쓰지 않습니다. 수정 후 다시 배포할 때 버전을 올립니다.

Windows 로컬 빌드에서는 `build_installed.py`로 설치된 오프라인 런타임의 모든 파일을 설치 매니페스트와 대조한 후 재사용할 수 있습니다. 개인 AppData 폴더는 패키징하지 않습니다. GitHub 빌드는 기존 `build_offline.py`의 고정된 공개 의존성으로 재현합니다.
