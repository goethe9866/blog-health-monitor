#!/usr/bin/env python3
"""블로그 헬스체크 모니터 (표준 라이브러리만 사용).

공개 블로그 3곳(푸룻푸룻 리빙 노트 · K-Beauty Spec Notes · 이므쓰 머니노트)의
핵심 공개 엔드포인트만 점검한다.

- 모든 필수 점검이 통과하면 exit 0
- 하나라도 실패하면 GitHub Issue 알림을 생성/갱신한 뒤 exit 1
- 알림 이슈가 열려 있는 상태에서 모두 통과하면 복구 코멘트를 남기고 이슈를 닫는다

환경 변수
  GITHUB_TOKEN       : 이슈 읽기/쓰기용 토큰 (Actions 기본 토큰)
  GITHUB_REPOSITORY  : "owner/repo" (예: goethe9866/blog-health-monitor)
  GITHUB_STEP_SUMMARY: Actions 작업 요약 파일 경로 (선택)
  GITHUB_SERVER_URL  : Actions 서버 URL (선택, 기본 https://github.com)
  DRY_RUN            : 1/true 이면 이슈 API 호출 없이 점검만 수행

실행 예
  python3 monitor.py            # 정상 실행 (Actions)
  python3 monitor.py --dry-run  # 로컬 점검용 — GitHub Issue API 호출 안 함
"""

import datetime
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

KST = datetime.timezone(datetime.timedelta(hours=9))

# 일반 점검에는 브라우저형 UA를 쓴다 (데이터센터 UA·봇 표기는 Blogger 쪽 429를 부르기 쉬움).
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
# Blogger 의 robots.txt 는 Googlebot UA 에만 200으로 응답하고 일반 UA에는 404를 준다.
GOOGLEBOT_USER_AGENT = (
    "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"
)
HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,text/plain;q=0.8,*/*;q=0.7",
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
}

TIMEOUT = 20          # 초
PAUSE_BETWEEN = 0.4   # 점검 사이 짧은 간격 (연속 요청 완화)
MAX_ATTEMPTS = 3      # 429 · 5xx · 네트워크 오류 시 최대 시도 횟수
# 실패 회차별 백오프 대기(초): 1차 실패 → 2차 실패 → (3차는 마지막 시도)
RETRY_DELAYS = {
    "429": (8, 15),
    "5xx": (5, 10),
    "network": (5, 10),
    "404": (5, 10),   # retry_404 체크(Blogger)용: 엣지에서 이따금 오는 404 대응
}

ALERT_TITLE = "[Alert] 블로그 헬스체크 이상 감지"
ALERT_PREFIX = "[Alert] 블로그 헬스체크"

# 점검 항목 정의. required=False 인 항목은 경고(WARN)만 기록하고 실패로 치지 않는다.
CHECKS = [
    {
        "id": 1,
        "name": "푸룻푸룻 홈",
        "url": "https://purutliving.blogspot.com/",
        "required": True,
        "must_contain": ["ca-pub-5972186959037232"],
        "retry_404": True,
    },
    {
        "id": 2,
        "name": "푸룻푸룻 robots.txt",
        "url": "https://purutliving.blogspot.com/robots.txt",
        "required": True,
        "must_contain": ["Sitemap:"],
        "user_agent": GOOGLEBOT_USER_AGENT,
        "retry_404": True,
    },
    {
        "id": 3,
        "name": "푸룻푸룻 ads.txt",
        "url": "https://purutliving.blogspot.com/ads.txt",
        "required": True,
        "must_contain": ["pub-5972186959037232"],
        "retry_404": True,
    },
    {
        "id": 4,
        "name": "푸룻푸룻 sitemap.xml",
        "url": "https://purutliving.blogspot.com/sitemap.xml",
        "required": True,
        "must_contain": [],
        "retry_404": True,
    },
    {
        "id": 5,
        "name": "K-Beauty Spec Notes 홈",
        "url": "https://seouleditkbeauty.blogspot.com/",
        "required": True,
        "must_contain": ["ca-pub-5972186959037232"],
        "must_not_contain": ["ca-pub-7648572823239002"],
        "title_contains": "K-Beauty Spec Notes",
        "retry_404": True,
    },
    {
        "id": 6,
        "name": "K-Beauty Spec Notes robots.txt",
        "url": "https://seouleditkbeauty.blogspot.com/robots.txt",
        "required": True,
        "must_contain": ["Sitemap:"],
        "user_agent": GOOGLEBOT_USER_AGENT,
        "retry_404": True,
    },
    {
        "id": 7,
        "name": "K-Beauty Spec Notes ads.txt",
        "url": "https://seouleditkbeauty.blogspot.com/ads.txt",
        "required": True,
        "must_contain": ["pub-5972186959037232"],
        "retry_404": True,
    },
    {
        "id": 8,
        "name": "K-Beauty Spec Notes sitemap.xml",
        "url": "https://seouleditkbeauty.blogspot.com/sitemap.xml",
        "required": True,
        "must_contain": [],
        "retry_404": True,
    },
    {
        "id": 9,
        "name": "이므쓰 머니노트 홈",
        "url": "https://aespa3535.tistory.com/",
        "required": True,
        "must_contain": ["이므쓰 머니노트", "ca-pub-5972186959037232"],
    },
    {
        "id": 10,
        "name": "이므쓰 머니노트 소개 페이지",
        "url": "https://aespa3535.tistory.com/page/about",
        "required": True,
        "must_contain": [],
    },
    {
        "id": 11,
        "name": "이므쓰 머니노트 개인정보 페이지",
        "url": "https://aespa3535.tistory.com/page/privacy",
        "required": True,
        "must_contain": [],
    },
    {
        "id": 12,
        "name": "이므쓰 머니노트 문의 페이지",
        "url": "https://aespa3535.tistory.com/page/contact",
        "required": True,
        "must_contain": [],
    },
    {
        "id": 13,
        "name": "GitHub Pages 허브 (선택)",
        "url": "https://goethe9866.github.io/",
        "required": False,
        "must_contain": [],
    },
]

TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)


# ---------------------------------------------------------------------------
# HTTP 점검
# ---------------------------------------------------------------------------

def fetch(url, user_agent=None, retry_404=False):
    """URL을 가져온다. 429(요청 제한)·일시적 5xx·타임아웃·네트워크 오류는
    백오프를 두고 최대 MAX_ATTEMPTS회까지 재시도한다.
    retry_404=True 인 점검(Blogger)은 엣지에서 이따금 오는 404도 재시도한다.
    (그 밖의 4xx는 재시도 안 함)

    반환: (status_code 또는 None, body_text, error_message 또는 None)
    """
    headers = dict(HEADERS)
    if user_agent:
        headers["User-Agent"] = user_agent

    last_code, last_body, last_err = None, "", None

    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                raw = resp.read()
                charset = resp.headers.get_content_charset() or "utf-8"
                body = raw.decode(charset, "replace")
                return resp.status, body, None
        except urllib.error.HTTPError as exc:
            last_code = exc.code
            last_body = ""
            try:
                last_body = exc.read().decode("utf-8", "replace")
            except Exception:
                pass
            last_err = "HTTP %d" % exc.code
            if exc.code == 429:
                kind = "429"
            elif exc.code >= 500:
                kind = "5xx"
            elif exc.code == 404 and retry_404:
                kind = "404"
            else:
                return last_code, last_body, last_err
            if attempt < MAX_ATTEMPTS:
                delay = RETRY_DELAYS[kind][min(attempt - 1, len(RETRY_DELAYS[kind]) - 1)]
                print("  ↻ HTTP %d — %d초 후 재시도 (%d/%d)" % (exc.code, delay, attempt, MAX_ATTEMPTS))
                time.sleep(delay)
                continue
            return last_code, last_body, last_err
        except Exception as exc:  # URLError, timeout, ConnectionReset ...
            last_err = "%s: %s" % (type(exc).__name__, exc)
            last_code, last_body = None, ""
            if attempt < MAX_ATTEMPTS:
                delay = RETRY_DELAYS["network"][min(attempt - 1, len(RETRY_DELAYS["network"]) - 1)]
                print("  ↻ %s — %d초 후 재시도 (%d/%d)" % (last_err[:120], delay, attempt, MAX_ATTEMPTS))
                time.sleep(delay)
                continue
            return None, "", last_err

    return last_code, last_body, last_err


def evaluate(check, code, body, err):
    """점검 결과를 판정한다.

    반환: (state, detail) — state 는 "OK" | "FAIL" | "WARN"
    """
    problems = []

    if code is None:
        return ("FAIL" if check["required"] else "WARN",
                "요청 실패 — %s" % (err or "no response"))

    # Blogger가 GitHub Actions 같은 데이터센터 IP에 429(요청 제한)를 주는 경우가
    # 잦다. 재시도 후에도 429면 사이트 다운이 아니라 모니터 쪽 제한으로 보고
    # 경고만 남긴다. 실제 다운(404·5xx·연결 실패)은 그대로 FAIL이다.
    if code == 429 and check.get("retry_404"):
        return "WARN", "HTTP 429 요청 제한 — 모니터 IP 제한 가능성, 실패로 치지 않음"

    if code != 200:
        problems.append("HTTP %s (200 기대)" % code)

    if code == 200:
        for needle in check.get("must_contain", []):
            if needle not in body:
                problems.append("`%s` 없음" % needle)

        for needle in check.get("must_not_contain", []):
            if needle in body:
                problems.append("`%s` 발견 (있으면 안 됨)" % needle)

        if check.get("title_contains"):
            m = TITLE_RE.search(body)
            title = re.sub(r"\s+", " ", m.group(1)).strip() if m else ""
            if check["title_contains"] not in title:
                problems.append("<title>에 `%s` 없음" % check["title_contains"])

    if problems:
        detail = " · ".join(problems)
        if check["required"]:
            return "FAIL", detail
        return "WARN", detail + " — 선택 항목, 실패로 치지 않음"

    size_kb = len(body.encode("utf-8", "ignore")) / 1024.0
    extra = ""
    if check.get("must_contain"):
        extra = " · 필수 문구 %d개 확인" % len(check["must_contain"])
    if not check["required"]:
        return "WARN", "HTTP 200 · %.1f KB · 선택 항목(허브 미배포 가능)" % size_kb
    return "OK", "HTTP 200 · %.1f KB%s" % (size_kb, extra)


def run_checks():
    results = []
    for check in CHECKS:
        code, body, err = fetch(
            check["url"],
            user_agent=check.get("user_agent"),
            retry_404=bool(check.get("retry_404")),
        )
        state, detail = evaluate(check, code, body, err)
        results.append({
            "check": check,
            "state": state,
            "code": code,
            "detail": detail,
        })
        print("[%s] #%d %s — %s" % (state, check["id"], check["name"], detail))
        time.sleep(PAUSE_BETWEEN)
    return results


# ---------------------------------------------------------------------------
# GitHub Issues 알림
# ---------------------------------------------------------------------------

def gh_env():
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    repo = os.environ.get("GITHUB_REPOSITORY")
    server = (os.environ.get("GITHUB_SERVER_URL") or "https://github.com").rstrip("/")
    return token, repo, server


def gh_api(method, path, payload=None, allow_404=False):
    """GitHub REST API 호출. 자격 증명이 없으면 None."""
    token, repo, _ = gh_env()
    if not token or not repo:
        return None
    url = "https://api.github.com/repos/%s%s" % (repo, path)
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": "Bearer %s" % token,
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": USER_AGENT,
        "Content-Type": "application/json",
    })
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "replace")[:300]
        except Exception:
            pass
        print("GitHub API 오류: %s %s -> HTTP %s %s" % (method, path, exc.code, detail))
        if allow_404 and exc.code == 404:
            return None
        raise


def find_open_alert_issues():
    issues = gh_api("GET", "/issues?state=open&per_page=100&sort=created&direction=asc") or []
    found = []
    for item in issues:
        if "pull_request" in item:
            continue
        title = item.get("title") or ""
        if title.startswith(ALERT_PREFIX):
            found.append(item)
    return found


def issue_url(number):
    _, repo, server = gh_env()
    if not repo:
        return ""
    return "%s/%s/issues/%d" % (server, repo, number)


def failure_list_md(results):
    lines = []
    for r in results:
        if r["state"] == "FAIL":
            c = r["check"]
            lines.append("- **#%d %s** — `%s` — %s" % (c["id"], c["name"], c["url"], r["detail"]))
    return "\n".join(lines)


def alert_issue_body(results, stamp, run_url):
    failures = [r for r in results if r["state"] == "FAIL"]
    lines = [
        "## 🚨 블로그 헬스체크 이상 감지",
        "",
        "**감지 시각 (KST):** %s" % stamp,
        "",
        "필수 점검 %d개 중 **%d개 실패**:" % (
            sum(1 for r in results if r["check"]["required"]), len(failures)),
        "",
        failure_list_md(results) or "- (없음)",
        "",
    ]
    if run_url:
        lines += ["실행 로그: %s" % run_url, ""]
    lines += [
        "---",
        "이 이슈는 `blog-health-monitor` 워크플로가 자동으로 생성합니다. "
        "모든 필수 점검이 복구되면 자동으로 복구 코멘트가 달리고 이 이슈가 닫힙니다.",
    ]
    return "\n".join(lines)


def failure_comment(results, stamp, run_url):
    lines = [
        "### 🔁 재감지 — %s (KST)" % stamp,
        "",
        "실패 항목:",
        failure_list_md(results) or "- (없음)",
    ]
    if run_url:
        lines += ["", "실행 로그: %s" % run_url]
    return "\n".join(lines)


def recovery_comment(stamp, run_url):
    lines = [
        "### ✅ 복구 확인 — %s (KST)" % stamp,
        "",
        "필수 점검이 모두 통과했습니다. 이 이슈를 닫습니다.",
    ]
    if run_url:
        lines += ["", "실행 로그: %s" % run_url]
    return "\n".join(lines)


def handle_alerts(results, stamp, run_url, dry_run=False):
    """알림 이슈 생성/갱신/복구 처리. 반환: 사람이 읽을 처리 결과 문자열."""
    if dry_run:
        return "dry-run — GitHub Issue API 호출 생략"

    token, repo, _ = gh_env()
    if not token or not repo:
        return "GitHub 자격 증명 없음 — 이슈 알림 건너뜀 (로컬 실행)"

    failures = [r for r in results if r["state"] == "FAIL"]

    try:
        open_issues = find_open_alert_issues()
    except Exception as exc:
        print("알림 이슈 조회 실패: %s" % exc)
        return "알림 이슈 조회 실패"

    if failures:
        if open_issues:
            number = open_issues[0]["number"]
            gh_api("POST", "/issues/%d/comments" % number, {
                "body": failure_comment(results, stamp, run_url),
            })
            return "기존 알림 이슈 #%d에 실패 코멘트 추가 — %s" % (number, issue_url(number))

        issue = gh_api("POST", "/issues", {
            "title": ALERT_TITLE,
            "body": alert_issue_body(results, stamp, run_url),
        })
        number = issue.get("number") if issue else None
        return "새 알림 이슈 #%s 생성 — %s" % (number, issue_url(number) if number else "")

    # 실패 없음 → 열린 알림 이슈가 있으면 복구 코멘트 후 닫기
    closed = []
    for item in open_issues:
        number = item["number"]
        gh_api("POST", "/issues/%d/comments" % number, {
            "body": recovery_comment(stamp, run_url),
        })
        gh_api("PATCH", "/issues/%d" % number, {
            "state": "closed",
            "state_reason": "completed",
        })
        closed.append(number)
    if closed:
        return "복구 확인 — 알림 이슈 %s 복구 코멘트 후 닫음" % ", ".join("#%d" % n for n in closed)
    return "열린 알림 이슈 없음 (변경 없음)"


# ---------------------------------------------------------------------------
# 작업 요약 (GITHUB_STEP_SUMMARY)
# ---------------------------------------------------------------------------

def build_summary(results, stamp, alert_note, run_url):
    ok = sum(1 for r in results if r["state"] == "OK")
    fail = sum(1 for r in results if r["state"] == "FAIL")
    warn = sum(1 for r in results if r["state"] == "WARN")
    req_total = sum(1 for r in results if r["check"]["required"])

    if fail:
        headline = "❌ 이상 감지 — 필수 %d개 중 %d개 실패" % (req_total, fail)
    else:
        headline = "✅ 전체 정상 — 필수 %d/%d 통과" % (req_total, req_total)
    if warn:
        headline += " · 경고 %d" % warn

    badge = {"OK": "✅ OK", "FAIL": "❌ FAIL", "WARN": "⚠️ WARN"}

    lines = [
        "## 🩺 블로그 헬스체크 — %s (KST)" % stamp,
        "",
        "**%s**" % headline,
        "",
        "| # | 점검 항목 | URL | 상태 | HTTP | 상세 |",
        "|---|---|---|---|---|---|",
    ]
    for r in results:
        c = r["check"]
        code = r["code"] if r["code"] is not None else "—"
        detail = (r["detail"] or "").replace("|", "\\|").replace("\n", " ")
        lines.append("| %d | %s | <%s> | %s | %s | %s |" % (
            c["id"], c["name"], c["url"], badge[r["state"]], code, detail))

    lines += [
        "",
        "- 알림 처리: %s" % alert_note,
    ]
    if run_url:
        lines += ["- 실행 로그: %s" % run_url]
    lines += [
        "- 점검 방식: 공개 엔드포인트만 GET (로그인·개인정보·판매 데이터 없음)",
        "",
    ]
    return "\n".join(lines)


def write_step_summary(markdown):
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        print("(GITHUB_STEP_SUMMARY 미설정 — 요약 파일 생략)")
        return
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(markdown + "\n")


def run_url():
    server = os.environ.get("GITHUB_SERVER_URL")
    repo = os.environ.get("GITHUB_REPOSITORY")
    rid = os.environ.get("GITHUB_RUN_ID")
    if server and repo and rid:
        return "%s/%s/actions/runs/%s" % (server.rstrip("/"), repo, rid)
    return ""


def main():
    dry_run = (
        "--dry-run" in sys.argv[1:]
        or os.environ.get("DRY_RUN", "").strip().lower() in ("1", "true", "yes")
    )
    now = datetime.datetime.now(KST)
    stamp = now.strftime("%Y-%m-%d %H:%M:%S")
    url = run_url()

    print("=== 블로그 헬스체크 시작: %s KST%s ===" % (stamp, " (dry-run)" if dry_run else ""))
    results = run_checks()

    failures = [r for r in results if r["state"] == "FAIL"]
    try:
        alert_note = handle_alerts(results, stamp, url, dry_run=dry_run)
    except Exception as exc:  # 알림 API 장애가 있어도 요약은 남긴다
        alert_note = "알림 처리 오류: %s: %s" % (type(exc).__name__, exc)
        print(alert_note)

    summary = build_summary(results, stamp, alert_note, url)
    write_step_summary(summary)

    print("")
    print(summary)
    print("")

    if failures:
        print("실패 %d건 — exit 1" % len(failures))
        return 1
    print("모든 필수 점검 통과 — exit 0")
    return 0


if __name__ == "__main__":
    sys.exit(main())
