# 출처 및 배포 자료

## 시나리오와 화면 자료

- 이야기·대사·가상 논문·안내 화면·앱 아이콘은 이 ONECLICK 체험을 위해 제작한 자료다.
- 포함된 체험 소품은 윤재하와 한서윤의 가상 논문 [`release/props/report.txt`](../release/props/report.txt)와 별도 [`RansomwareDemo.exe`](../release/RansomwareDemo.exe)다. 운영 시 `gamestart.exe`까지 세 파일을 같은 바탕화면에 둔다. 잠금은 EXE의 메모리 안에서만 연출하고 원본 파일을 수정하지 않는다. 입력 유출 활동의 준비물은 운영자가 별도로 마련한다.
- `src/art/poster.png`는 사용자가 프로젝트 제작 과정에 제공한 ONECLICK 포스터다.
- `src/art/night.png`, `alert.png`, `dawn.png`는 프로젝트 제작 과정에서 생성한 배경 일러스트다. 제작 프롬프트는 같은 폴더의 `ART.md`, `ALERT.md`, `DAWN.md`에 있다.
- `src/capsule-art.svg`와 `src/art/OneClick.ico`는 프로젝트 내 제작 자료다.
- `src/sound.js`는 브라우저 Web Audio로 효과음을 합성한다. 음원 파일을 외부에서 가져오지 않는다.
- 문서의 화면 예시는 합성 이야기와 테스트 선택만 표시한 로컬 HTML 캡처다.

## 외부 라이브러리

EXE는 Microsoft WebView2 SDK `1.0.3537.50`의 Core·WinForms·x64 Loader를 내장한다. SDK의 원문 라이선스는 [WebView2-LICENSE.txt](../release/WebView2-LICENSE.txt)에 포함한다. 다운로드 위치와 검증 해시는 [빌드 스크립트](../src/launcher.ps1)에 고정되어 있다.

Windows의 .NET Framework와 Microsoft Edge WebView2 Runtime은 실행 환경에 설치되어 있어야 한다. 해당 런타임 설치 프로그램은 이 폴더에 포함하지 않는다.

Playwright와 greenlet은 브라우저 테스트용 의존성으로, EXE에 포함하지 않는다.

## 교육 자료의 출처

장면의 자료 카드 원문 URL과 설명은 [story.json](../src/story.json)의 `sources` 배열과 [전체 대본](script.md)에 있다. 내장 요약은 오프라인으로 읽고 원문 링크는 사용자가 직접 연다. 통계의 조사 대상과 분모, 모의 연출의 구분은 각 자료 카드에 표시되어 있다.


마지막 예방·대응 화면은 자료 카드 04~08과 10의 내용을 바탕으로 구성했다. 계정 복구 절차는 [미국 FTC](https://consumer.ftc.gov/articles/how-recover-your-hacked-email-or-social-media-account), 백업과 복구 원칙은 [영국 NCSC](https://www.ncsc.gov.uk/guidance/mitigating-malware-and-ransomware-attacks), 국내 상담 번호는 [한국인터넷진흥원 118](https://www.kisa.or.kr/cyberhelper118)에서 확인할 수 있다.
