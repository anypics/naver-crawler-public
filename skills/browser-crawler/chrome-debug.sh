#!/usr/bin/env bash
# 디버깅 포트로 크롬 띄우기 (macOS)
#   bash chrome-debug.sh [URL]
# 전용 프로필(~/ChromeDebug)을 씁니다. Chrome 136+ 는 기본 프로필로 원격 디버깅을 거부하기 때문입니다.
# 이 창에서 한 번만 로그인해 두면 다음부터 세션이 유지됩니다.
set -euo pipefail

PORT="${CRAWLER_PORT:-9222}"
PROFILE="${CRAWLER_PROFILE:-$HOME/ChromeDebug}"
CHROME="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

if [ ! -x "$CHROME" ]; then
  echo "크롬을 찾지 못했습니다: $CHROME" >&2
  exit 1
fi

if curl -s -m 2 "http://127.0.0.1:${PORT}/json/version" >/dev/null 2>&1; then
  echo "이미 포트 ${PORT} 로 열려 있습니다."
  curl -s "http://127.0.0.1:${PORT}/json/version"
  exit 0
fi

mkdir -p "$PROFILE"
"$CHROME" \
  --remote-debugging-port="$PORT" \
  --user-data-dir="$PROFILE" \
  --no-first-run \
  --no-default-browser-check \
  "${1:-}" >/dev/null 2>&1 &

for _ in $(seq 1 30); do
  sleep 0.5
  if curl -s -m 2 "http://127.0.0.1:${PORT}/json/version" >/dev/null 2>&1; then
    echo "크롬이 디버깅 포트 ${PORT} 로 열렸습니다. (프로필: ${PROFILE})"
    exit 0
  fi
done

echo "크롬은 실행했지만 포트 ${PORT} 가 열리지 않았습니다." >&2
exit 1
