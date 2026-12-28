# blog-health-monitor

![Health Check](https://github.com/goethe9866/blog-health-monitor/actions/workflows/health-check.yml/badge.svg)

공개 블로그 3곳의 핵심 공개 엔드포인트를 **매일 자동 점검**하는 GitHub Actions 모니터입니다.
이상이 생기면 이 저장소에 이슈로 알리고, 모두 복구되면 자동으로 복구 코멘트를 남기고 이슈를 닫습니다.

- 푸룻푸룻 리빙 노트 — https://purutliving.blogspot.com/
- K-Beauty Spec Notes — https://seouleditkbeauty.blogspot.com/
- 이므쓰 머니노트 — https://aespa3535.tistory.com/

## 점검 항목

| # | 점검 항목 | URL | 기대 조건 |
|---|---|---|---|
| 1 | 푸룻푸룻 홈 | `https://purutliving.blogspot.com/` | HTTP 200, `ca-pub-5972186959037232` 포함 |
| 2 | 푸룻푸룻 robots.txt | `https://purutliving.blogspot.com/robots.txt` | HTTP 200, `Sitemap:` 포함 |
| 3 | 푸룻푸룻 ads.txt | `https://purutliving.blogspot.com/ads.txt` | HTTP 200, `pub-5972186959037232` 포함 |
| 4 | 푸룻푸룻 sitemap.xml | `https://purutliving.blogspot.com/sitemap.xml` | HTTP 200 |
| 5 | K-Beauty Spec Notes 홈 | `https://seouleditkbeauty.blogspot.com/` | HTTP 200, `ca-pub-5972186959037232` 포함, `ca-pub-7648572823239002` 미포함, `<title>`에 `K-Beauty Spec Notes` |
| 6 | K-Beauty Spec Notes robots.txt | `https://seouleditkbeauty.blogspot.com/robots.txt` | HTTP 200, `Sitemap:` 포함 |
| 7 | K-Beauty Spec Notes ads.txt | `https://seouleditkbeauty.blogspot.com/ads.txt` | HTTP 200, `pub-5972186959037232` 포함 |
| 8 | K-Beauty Spec Notes sitemap.xml | `https://seouleditkbeauty.blogspot.com/sitemap.xml` | HTTP 200 |
| 9 | 이므쓰 머니노트 홈 | `https://aespa3535.tistory.com/` | HTTP 200, `이므쓰 머니노트` · `ca-pub-5972186959037232` 포함 |
| 10 | 이므쓰 머니노트 소개 | `https://aespa3535.tistory.com/page/about` | HTTP 200 |
| 11 | 이므쓰 머니노트 개인정보 | `https://aespa3535.tistory.com/page/privacy` | HTTP 200 |
| 12 | 이므쓰 머니노트 문의 | `https://aespa3535.tistory.com/page/contact` | HTTP 200 |
| 13 | GitHub Pages 허브 (선택) | `https://goethe9866.github.io/` | 200이면 OK, 아니면 WARN만 기록(실패 아님) |

- 공개 URL만 GET으로 확인합니다. 로그인·쿠키·개인정보·판매 데이터는 쓰지 않습니다.
- 아마존·토스 등 데이터센터 IP를 차단하는 엔드포인트는 점검하지 않습니다(오탐 방지).
- 일반 점검은 브라우저형 UA(Chrome)로 요청합니다. Blogger의 `robots.txt`는 Googlebot UA에만 200을 주고 일반 UA에는 404를 주므로, `robots.txt` 점검(#2·#6)만 `Googlebot` UA(`Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)`)로 요청합니다.
- 429(요청 제한)·일시적 5xx·타임아웃·네트워크 오류는 백오프를 두고 최대 3회까지 재시도합니다 (429: 8초→15초, 5xx·네트워크: 5초→10초). Blogger(blogspot.com) 점검 #1~#8은 엣지에서 이따금 오는 404도 5초→10초 뒤 재시도합니다. 그 밖의 4xx는 재시도하지 않습니다.

## 실행 일정

- **매일 09:00 KST** — `cron: '0 0 * * *'` (UTC 00:00)
- 수동 실행: Actions 탭 → **Health Check** → *Run workflow*, 또는 아래 명령

```bash
gh workflow run health-check.yml -R goethe9866/blog-health-monitor
```

## 로컬에서 점검하기 (dry-run)

```bash
python3 monitor.py --dry-run   # 또는 DRY_RUN=1 python3 monitor.py
```

이 모드는 공개 URL 점검과 요약 출력만 하고 **GitHub Issue API는 호출하지 않습니다**.
필수 12개가 모두 통과하면 exit 0, 실패가 있으면 exit 1입니다.

## 알림 규칙

- 이슈 제목 규칙: **`[Alert] 블로그 헬스체크 이상 감지`**
- 필수 점검 중 하나라도 실패하면
  - 열린 알림 이슈가 있으면 → 실패 항목과 KST 시각을 담은 코멘트를 추가
  - 없으면 → 실패 항목과 KST 시각을 담은 새 이슈를 생성
  - 워크플로는 **exit 1** 로 끝나 빨간 실행 상태로도 표시됩니다.
- 모든 필수 점검이 통과하면
  - 열린 알림 이슈가 있으면 → 복구 코멘트를 남기고 이슈를 **닫습니다**
  - 없으면 → 아무것도 하지 않고 **exit 0**
- 매 실행마다 점검 결과 표를 Actions의 **Job Summary**(`GITHUB_STEP_SUMMARY`)에 남깁니다.

## 구성

| 파일 | 역할 |
|---|---|
| `monitor.py` | 점검·판정·이슈 알림·요약 생성 (파이썬 3 표준 라이브러리만 사용, 추가 설치 없음) |
| `.github/workflows/health-check.yml` | 매일 09:00 KST 예약 + 수동 실행 워크플로 |

## 참고

- 공개 저장소에서 실행되는 Actions라 분(分) 사용량이 무료입니다.
- GitHub은 공개 저장소에서 60일 동안 저장소 활동이 없으면 예약 워크플로를 자동 비활성화하므로,
  알림이 오지 않는지 Actions 탭에서 가끔 확인하거나 수동 실행으로 활동을 남겨 주세요.
