# BASSWIESN 6.0.0 · 🇰🇷 한국어

[🌐 지원 언어 28개](../../README.md#languages) · [English](../../README.md) · [GitHub](https://github.com/Zimbo88/BASSWIESN/releases/tag/v6.0.0)

**내일 아침에는 스피커의 1번 버튼만 눌러 좋아하는 방송을 들어 보세요.** 오늘 미리 휴대폰 브라우저에서 BASSWIESN을 열고 Bose SoundTouch 본체의 여섯 개 버튼에 자주 듣는 방송국을 저장해 두면 됩니다. 휴대폰에 별도 앱을 설치할 필요가 없어요.

BASSWIESN은 Bose와 무관한 독립 프로젝트입니다. 집에 있는 Raspberry Pi나 Linux 컴퓨터에 설치해 사용합니다. 음악을 듣는 동안 이 기기는 켜 두세요. 휴대폰 브라우저는 닫아도 됩니다.

<p align="center">
  <a href="../screenshots/rooms.png"><img src="../screenshots/rooms.png" width="74%" alt="방 세 개를 보여 주는 예시 화면"></a>
  <a href="../screenshots/remote.png"><img src="../screenshots/remote.png" width="20%" alt="방송국 여섯 곳을 저장한 휴대폰 리모컨"></a>
</p>

## 이렇게 사용해 보세요

- **Easy:** 휴대폰을 리모컨처럼 사용해 방을 선택하고 방송국을 바꾸거나 음량을 조절하세요.
- **Multiroom:** 주방과 거실의 스피커를 한 그룹으로 묶어 두 곳에서 같은 방송을 들어 보세요. 그룹을 만든 뒤에는 각 방의 음량을 다시 확인하세요.
- **본체 화면:** 지원하는 모델에서는 곡 제목, 가수 이름, 시계 등 화면에 표시할 정보를 선택할 수 있습니다.
- **내 음악:** 집에 있는 네트워크 저장장치(NAS)에 음악이 있나요? **Standard → 미디어/NAS**에서 [DLNA](../DLNA_GUIDE.md) 라이브러리를 켜고 미디어 서버를 연결하세요. 방송국 목록에 곡을 하나씩 추가하면 라이브러리가 켜져 있는 동안 Easy에서도 재생할 수 있습니다. 파일은 NAS에 그대로 남습니다.

## 처음 설치할 때

휴대폰, 스피커, 컴퓨터를 같은 홈 네트워크에 연결하세요. 설치하거나 인터넷 라디오를 들으려면 인터넷 연결이 필요합니다.

**[이미 설치했나요?](../../SETUP_READ_HERE.md#updating-an-existing-installation)** 두 번째 인스턴스를 실행하지 마세요. 기존 서비스를 중지하고 `.env` + `data/` 항목을 백업한 후 안내에 따라 업그레이드하세요.

<details>
<summary>Raspberry Pi 또는 컴퓨터에 설치하기: 준비 사항과 명령어</summary>

Linux (ARM64 / x86-64) · Raspberry Pi / PC · Docker Engine + Docker Compose v2 · 디스크 여유 공간 2 GiB 이상 · Bash, curl, tar, sha256sum

서버와 라디오를 같은 사설 네트워크에 연결하세요. 포트를 인터넷에 공개하지 마세요. 패키지를 내려받고 Docker 이미지를 만들려면 인터넷 연결이 필요합니다. 아래 명령 전체를 Bash에 붙여 넣으세요. 압축을 풀기 전에 파일을 검증하며, 실험용 업데이트 서비스는 꺼진 상태로 유지됩니다.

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

</details>

<details>
<summary>내 스피커도 설정할 수 있나요?</summary>

주요 설정을 변경하려면 모델과 펌웨어 버전이 다음 조건과 정확히 일치해야 합니다. SoundTouch 20/30 (SCM, SM2) · SoundTouch Portable (SCM) · `27.0.6.46330.5043500`. 확인되지 않은 조합은 정보 조회만 가능합니다.

</details>

## 첫 방송국 저장하기

1. 휴대폰 브라우저에 BASSWIESN을 설치한 기기의 주소를 입력하세요. 예: `http://192.168.1.50:1328`. 예시에 나온 IP 주소를 스피커가 아닌 Raspberry Pi나 컴퓨터의 IP 주소로 바꾸세요.
2. 초기 설정 화면에서 검색을 시작하고 원하는 방의 스피커가 맞는지 확인하세요.
3. 지원하는 모델에서는 화면 표시와 시작 로고를 변경하는 두 항목이 미리 선택되어 있습니다. 선택한 모든 스피커에서 기존 펌웨어와 이전에 적용한 변경 사항을 그대로 두려면 **패치 없음** 옵션을 선택하세요.
4. 어떤 설정이 바뀌는지 미리 확인한 뒤 진행하세요. 스피커가 다시 시작되면 기기별로 확인 결과를 살펴보세요.
5. **Easy**에서 음량을 확인하고 방송을 들어 보세요. 마음에 드는 방송국은 아직 사용하지 않는 버튼에 저장하세요.

**소리가 안 들리나요?** 방을 제대로 선택했는지, 음소거가 켜져 있는지 확인하고 다른 방송국도 틀어 보세요. 스피커가 목록에 없으면 네트워크 연결을 확인한 뒤 다시 검색하세요. **?** 버튼을 누르면 현재 화면의 도움말이 열립니다.

**LAB:** [AirPlay 2](../airplay-timed-runtime.md) 기능은 정해진 시간 동안만 시험할 수 있습니다. 스피커가 상시 수신기로 바뀌지는 않습니다. 브라우저에서 업데이트를 설치하는 기능도 아직 시험 단계입니다.

[변경 사항](../../CHANGELOG.md) · [설정 안내](../../SETUP_READ_HERE.md) · [MIT](../../LICENSE)
