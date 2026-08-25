"""
수집 대장 — "무엇을 어느 기간까지 받았는가"를 남긴다.

이게 없으면 두 가지 사고가 반복된다 (2026-08-23 실제로 겪음):
  1. 이미 받은 글을 매번 다시 방문한다 (네이버 부담을 스스로 배로 늘림)
  2. 요청한 기간을 다 못 받고도 "다 됐다"고 보고한다

대장은 데이터 폴더(`<outDir>/data/ledger.jsonl`)에 쌓인다. 코드가 아니라 데이터다.
"""
import json, os
from datetime import date, datetime, timedelta

def path_for(base):
    return os.path.join(base, "data", "ledger.jsonl")

def read(base):
    p = path_for(base)
    if not os.path.exists(p):
        return []
    with open(p, encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]

def append(base, entry):
    p = path_for(base)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    entry.setdefault("기록일", str(date.today()))
    with open(p, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry

def covered_until(base, 대상, 키워드):
    """이 대상·키워드를 **완결로** 어디까지 받았는가. 없으면 None."""
    done = [e for e in read(base)
            if e.get("대상") == 대상 and e.get("키워드") == 키워드 and e.get("완결")]
    if not done:
        return None
    return max(e["끝"] for e in done)

def plan(base, 대상, 키워드, since, until, overlap_days=3):
    """
    실제로 받아야 할 구간을 계산한다.
    이미 받은 구간이 있으면 그 다음날부터. 경계 누락을 막으려 며칠 겹쳐 받는다.
    """
    prev = covered_until(base, 대상, 키워드)
    if not prev:
        return since, until, "최초 수집"
    prev_d = datetime.strptime(prev, "%Y-%m-%d").date()
    start = max(since, prev_d - timedelta(days=overlap_days))
    if start >= until:
        return None, None, f"이미 {prev} 까지 받았습니다 — 받을 구간이 없습니다"
    return start, until, f"{prev} 까지 받았으므로 {start} 부터 (겹침 {overlap_days}일)"

def summarize(base):
    """대장을 사람이 읽는 표로."""
    rows = read(base)
    out = {}
    for e in rows:
        k = (e.get("대상", ""), e.get("키워드", ""))
        cur = out.get(k)
        if not cur or e.get("끝", "") > cur.get("끝", ""):
            out[k] = e
    return [{"대상": k[0], "키워드": k[1], "받은 기간": f"{v.get('시작')}~{v.get('끝')}",
             "글": v.get("글", 0), "완결": "예" if v.get("완결") else f"아니오({v.get('사유','')})",
             "수집일": v.get("기록일", "")}
            for k, v in sorted(out.items())]
