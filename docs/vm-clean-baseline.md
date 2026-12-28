# 이슈 #3: 단일 체험 VM의 clean 기준 상태

이 문서는 [이슈 #3](https://github.com/taehyeon-git/one-click/issues/3)의 VM 준비·사설 화면 연결·초기 상태 복원 확인 절차입니다. VM 디스크나 스냅샷 파일을 배포하는 문서가 아닙니다. 실제 VM과 `clean` 스냅샷은 VMware 호스트에 보관합니다.

## 확인한 기준 환경

| 항목 | 기준 |
| --- | --- |
| 하이퍼바이저 | VMware Workstation Pro 25.0.1 |
| 호스트 | Windows 11 Home |
| 게스트 | 체험 전용 Windows 11 |
| 네트워크 | 게스트는 VMnet1 호스트 전용망, VMware VNC는 호스트 loopback |
| 스냅샷 | 이름이 정확히 `clean`인 초기 상태 하나 |

VM의 실제 폴더, 게스트 IP, VNC 암호, VM 암호화 암호는 각 호스트에만 보관합니다. 이 값들을 이 문서, 이슈 댓글, 커밋이나 테스트 결과에 기록하지 않습니다. 호스트에서 서비스가 실행 중인 동안에는 기존 참가자의 연결과 상태를 먼저 확인합니다.

```text
참가자 브라우저 → 인증된 화면 중계 → Windows 호스트의 전용 VNC
                                              ↳ 체험 전용 VMware VM
Windows 호스트 ↔ VMnet1 호스트 전용망 ↔ 게스트의 연습 화면
```

VNC는 `127.0.0.1:5903`에서만 수신합니다. 게스트 연습 화면은 호스트 전용망에서만 접근하고, VNC·게스트 서비스 포트를 공인망에 직접 열지 않습니다.

## clean 생성 전 확인

1. 체험 전용 VM만 선택하고, 게스트에는 가짜 문서와 연습 계정 등 합성 데이터만 둡니다. 실제 개인 파일·비밀번호를 넣지 않습니다.
2. Virtual Network Editor에서 VMnet1의 종류가 호스트 전용망인지 확인하고, 게스트 첫 네트워크를 그 VMnet으로 둡니다. 공유 폴더를 제거하고 복사·붙여넣기·드래그 앤 드롭·HGFS 호스트 연동을 끕니다.
3. VNC 설정의 수신 주소가 loopback인지, 암호가 설정되어 있는지, 전용 포트가 다른 VM과 겹치지 않는지 확인합니다.
4. 게스트에서 연습 화면을 열고 초기 파일 상태가 보이는지 확인합니다.
5. 참가자가 접속 중이지 않을 때 Workstation의 **VM → Snapshot → Snapshot Manager**에서 기존 `clean` 여부를 확인합니다. 이미 있으면 덮어쓰지 않습니다.
6. 새 기준 상태가 필요한 경우 Workstation에서 체험 VM의 스냅샷 이름을 정확히 `clean`으로 저장합니다. 켜진 상태의 초기 화면을 재현하려면 메모리 포함 옵션도 확인합니다.

이 환경의 암호화된 VM에서 `vmrun snapshot` 자동 생성은 성공을 확인하지 못했습니다. 기준 스냅샷은 Workstation UI에서 만들고 검증합니다. 이 문서와 PR은 자동 생성을 완료했다고 주장하지 않습니다.

## 읽기 전용 사전 점검

Windows 호스트에서 저장소 루트로 이동한 뒤 실행합니다. VMX 경로는 로컬 터미널에만 입력합니다.

```powershell
$vmx = Read-Host '체험 VM의 .vmx 전체 경로'
& .\vm-agent\Test-CleanVmBaseline.ps1 -VmxPath $vmx
```

도우미는 VMX의 지정 VMnet 이름, loopback VNC, 네 가지 호스트 연동 차단, 공유 폴더 부재, VNC 암호 설정 여부를 확인합니다. 같은 이름의 `.vmsd`에서 `clean` 표기도 확인합니다. 암호값이나 VMX 내용을 출력하지 않고 VM을 변경하지 않습니다. 다른 VMnet 또는 전용 VNC 포트를 사용하는 팀원은 `-HostOnlyVnet`, `-VncPort`를 자신의 로컬 값으로 지정할 수 있습니다. **VMnet의 실제 호스트 전용 모드는 Virtual Network Editor에서 별도로 확인해야 합니다.**

`.vmsd`는 **메타데이터**이므로 이 검사만으로 스냅샷이 실제로 복원된다고 증명할 수 없습니다. Workstation의 Snapshot Manager와 다음 수동 복원 시험이 최종 확인입니다.

## 완료 확인

1. Virtual Network Editor에서 해당 VMnet의 호스트 전용 모드를 확인합니다. 호스트에서 VNC 리스너가 loopback 한 곳에만 있는지 확인하고, 사설 경로에서 VM 화면·마우스·키보드 입력을 시험합니다. 다른 연구 VM의 포트·암호를 재사용하지 않습니다.
2. Snapshot Manager에 `clean`이 정확히 하나 보이는지 확인합니다.
3. 연습 화면의 가짜 파일 상태 하나를 바꾼 뒤, 참가자가 없을 때 **체험 VM만** `clean`으로 수동 복원합니다.
4. 같은 초기 화면과 가짜 파일의 초기 상태가 다시 나타나는지 확인합니다. 다른 연구 VM이나 호스트 파일은 건드리지 않습니다.
5. VMware 설정·Tools 설치·스냅샷 변경 후에는 사전 점검을 다시 실행합니다. 차단 설정이 빠져 있으면 서비스 운영 전에 VM을 정상 종료하고 설정을 보완합니다.

검증 기록에는 날짜, 사용한 Workstation 버전, 성공/실패, 초기 화면·가짜 파일 재현 여부만 남깁니다. VMX 경로, 게스트 IP, 암호, 스냅샷 바이너리, 실제 입력값은 제외합니다.

도우미의 합성 설정 테스트:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\vm-agent\tests\test_clean_vm_baseline.ps1
```

이 기준 상태의 이름은 `clean`입니다. 호스트 에이전트가 다른 스냅샷 이름을 사용한다면, 실제 복원 대상과 검증 기록을 별도로 맞춰야 합니다.
