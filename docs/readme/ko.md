# BASSWIESN 6.0.0 · 🇰🇷 한국어

[🌐 지원 언어 28개](../../README.md#languages) · [English](../../README.md) · [GitHub](https://github.com/Zimbo88/BASSWIESN/releases/tag/v6.0.0)

휴대폰이나 컴퓨터로 Bose SoundTouch 라디오를 제어하세요. BASSWIESN은 홈 네트워크에서 실행됩니다. 서버는 계속 켜 두어야 하지만 브라우저는 닫아도 됩니다. 이 프로젝트는 Bose와 독립적으로 운영됩니다.

## 새로 설치하기

Linux (ARM64 / x86-64) · Raspberry Pi / PC · Docker Engine + Docker Compose v2 · ≥ 2 GiB · Bash, curl, tar, sha256sum

서버와 라디오를 같은 사설 네트워크에 연결하세요. 포트를 인터넷에 공개하지 마세요. 패키지를 내려받고 Docker 이미지를 만들려면 인터넷 연결이 필요합니다. 아래 명령 전체를 Bash에 붙여 넣으세요. 압축을 풀기 전에 파일을 검증하며, 실험용 업데이트 서비스는 꺼진 상태로 유지됩니다.

**[이미 설치했나요?](../../SETUP_READ_HERE.md#updating-an-existing-installation)** 두 번째 인스턴스를 실행하지 마세요. 기존 서비스를 중지하고 `.env` + `data/` 항목을 백업한 후 안내에 따라 업그레이드하세요.

```bash
(
set -eu
release=https://github.com/Zimbo88/BASSWIESN/releases/download/v6.0.0
archive=basswiesn-docker-release-6.0.0.tar.gz
mkdir "$HOME/basswiesn-6.0.0"
cd "$HOME/basswiesn-6.0.0"
curl -fL --retry 3 -o "$archive" "$release/$archive"
curl -fL --retry 3 -o SHA256SUMS "$release/SHA256SUMS"
sha256sum -c SHA256SUMS
tar -xzf "$archive"
cd basswiesn-release
./install.sh --no-updater
)
```

## 첫 번째 라디오 설정하기

1. 시작이 완료되면 브라우저에서 `http://192.168.1.50:1328` 같은 주소를 여세요. 예시의 IP는 라디오가 아닌 서버의 주소로 바꾸세요.
2. 초기 설정에서 직접 검색을 시작하고 방과 기기 프로필을 확인하세요. 중요한 변경에는 정확한 일치가 필요합니다: SoundTouch 20/30 (SCM, SM2) · SoundTouch Portable (SCM) · `27.0.6.46330.5043500`. 확인되지 않은 조합은 읽기 전용입니다.
3. 화면 구성과 시작 로고 변경은 선택 사항이지만 호환 기기에서는 기본으로 선택됩니다. 현재 펌웨어를 유지하려면 두 항목을 모두 해제하세요. 이전에 적용한 변경 사항은 그대로 남습니다.
4. 미리보기를 검토하고 승인한 후 각 라디오의 확인 결과를 기다리세요. 명령을 보낸 것만으로는 변경이 완료됐다고 볼 수 없습니다.

## 음악 듣기

**Easy:** 리모컨에서 방을 선택하고 볼륨을 확인한 후 방송국을 재생하세요. 프리셋 버튼 여섯 개에 방송국을 지정하거나 Multiroom으로 방을 묶을 수 있습니다. 그룹을 만든 뒤에는 볼륨을 다시 확인하세요.

**Standard → 미디어/NAS:** [DLNA](../DLNA_GUIDE.md) 라이브러리를 켜고 미디어 서버를 연결한 뒤 곡을 방송국 목록에 추가하세요. 라이브러리가 켜져 있으면 Easy에서도 이 목록에서 곡을 재생할 수 있습니다. 파일은 NAS에 그대로 남습니다.

**LAB:** [AirPlay 2](../airplay-timed-runtime.md) 기능은 시간제한이 있는 테스트용이며 상시 수신기로 동작하지 않습니다. 브라우저에서 업데이트를 설치하는 기능도 실험 단계입니다.

라디오가 보이지 않으면 네트워크를 확인하고 다시 검색하세요. 소리가 나지 않으면 먼저 볼륨과 입력 소스를 확인하세요. **?** 버튼을 누르면 현재 화면의 도움말이 열립니다.

[변경 사항](../../CHANGELOG.md) · [Setup](../../SETUP_READ_HERE.md) · [MIT](../../LICENSE)
