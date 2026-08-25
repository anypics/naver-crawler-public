"""
데이터 카탈로그 — "무엇을 이미 갖고 있는가"를 한 곳에서 본다.

수집은 한 번 하고 끝나는 일이 아니다. 몇 달 뒤 다른 분석에 다시 쓰이고,
추가 수집이 붙는다. 그런데 지금까지는 결과가 업무 폴더마다 흩어져 있고
스키마도 문서화돼 있지 않아, 다시 열었을 때 무엇이 들었는지 파일을 뜯어봐야 했다.

이 모듈은 두 가지를 만든다.
  1. 데이터셋마다 `README.md`  — 사람이 읽는 요약 + 필드 스키마 + 수집 대장
  2. 전체 `catalog.json` / `데이터카탈로그.md` — 다른 분석·다른 도구가 읽는 색인

개인정보는 담지 않는다. 필드 **이름과 채움률**만 적고 값은 옮기지 않는다.
(닉네임·댓글 본문은 카탈로그로 새어나갈 이유가 없다.)
"""
import json, os, glob, collections
from datetime import date

DATA_FILES = ("articles.jsonl", "comments.jsonl", "posts.jsonl")


def _read(path, cap=None):
    if not os.path.exists(path):
        return []
    out = []
    with open(path, encoding="utf-8") as f:
        for i, l in enumerate(f):
            if cap and i >= cap:
                break
            if l.strip():
                out.append(json.loads(l))
    return out


def _schema(rows):
    """필드 이름 · 채움률만. 값은 담지 않는다."""
    if not rows:
        return []
    cnt = collections.Counter()
    for r in rows:
        for k, v in r.items():
            if v not in ("", None, []):
                cnt[k] += 1
    order = list(dict.fromkeys(k for r in rows[:50] for k in r))
    return [{"필드": k, "채움률": f"{round(100 * cnt[k] / len(rows))}%"} for k in order]


def describe(base):
    """데이터셋 하나를 훑어 요약한다. sources.json 이 있는 폴더가 데이터셋이다."""
    src = os.path.join(base, "sources.json")
    if not os.path.exists(src):
        return None
    cfg = json.load(open(src, encoding="utf-8"))
    data = os.path.join(base, "data")
    info = {
        "이름": cfg.get("name") or os.path.basename(base),
        "경로": base,
        "설명": cfg.get("설명", ""),
        "대상": "카페" if cfg.get("cafes") else "블로그",
        "출처": [c.get("name", c.get("id")) for c in cfg.get("cafes", [])] or ["네이버 블로그 검색"],
        "검색어": cfg.get("keywords", []),
        "요청기간": cfg.get("since", ""),
        "파일": [],
        "대장": [],
        "미완결": [],
        "마지막갱신": "",
    }
    for fn in DATA_FILES:
        p = os.path.join(data, fn)
        if not os.path.exists(p):
            continue
        rows = _read(p)
        if not rows:
            continue                       # 빈 파일은 색인에 올리지 않는다 (빈 표만 남는다)
        info["파일"].append({
            "파일": f"data/{fn}",
            "건수": len(rows),
            "크기": f"{os.path.getsize(p) // 1024:,}KB",
            "스키마": _schema(rows),
        })
        m = date.fromtimestamp(os.path.getmtime(p)).isoformat()
        info["마지막갱신"] = max(info["마지막갱신"], m)

    led = os.path.join(data, "ledger.jsonl")
    if os.path.exists(led):
        rows = _read(led)
        latest = {}
        for e in rows:
            k = (e.get("대상", ""), e.get("키워드", ""))
            if k not in latest or e.get("끝", "") > latest[k].get("끝", ""):
                latest[k] = e
        for (t, kw), e in sorted(latest.items()):
            rec = {"대상": t, "검색어": kw, "받은기간": f"{e.get('시작')}~{e.get('끝')}",
                   "글": e.get("글", 0), "완결": bool(e.get("완결")), "사유": e.get("사유", "")}
            info["대장"].append(rec)
            if not rec["완결"]:
                info["미완결"].append(f"{kw} — {rec['사유']}")

    # 방문(본문 확보) 진척
    for fn in ("articles.jsonl", "posts.jsonl"):
        p = os.path.join(data, fn)
        if os.path.exists(p):
            rows = _read(p)
            v = sum(1 for r in rows if r.get("방문일"))
            info["본문확보"] = f"{v}/{len(rows)}"
            break
    return info


def write_readme(base):
    """데이터셋 폴더에 사람이 읽는 README.md 를 쓴다."""
    info = describe(base)
    if not info:
        return None
    L = [f"# {info['이름']}", ""]
    if info["설명"]:
        L += [info["설명"], ""]
    L += ["| 항목 | 값 |", "|---|---|",
          f"| 대상 | {info['대상']} — {', '.join(info['출처'])} |",
          f"| 검색어 | {', '.join(info['검색어'])} |",
          f"| 요청 기간 | {info['요청기간']} |",
          f"| 본문 확보 | {info.get('본문확보', '-')} |",
          f"| 마지막 갱신 | {info['마지막갱신']} |", ""]

    if info["미완결"]:
        L += ["> ⚠️ **아직 다 못 받은 구간이 있습니다**", ""]
        L += [f"> - {x}" for x in info["미완결"]] + [""]

    L += ["## 수집 대장", "",
          "| 대상 | 검색어 | 받은 기간 | 글 | 완결 |", "|---|---|---|---|---|"]
    for r in info["대장"]:
        L.append(f"| {r['대상']} | {r['검색어']} | {r['받은기간']} | {r['글']:,} | "
                 f"{'예' if r['완결'] else '아니오 — ' + r['사유']} |")
    L += ["",
          "다음 달에 다시 돌리면 **여기 적힌 구간은 건너뛰고** 그 이후만 받습니다",
          "(경계 누락을 막으려 3일 겹쳐 받습니다). 전부 다시 받으려면 `sources.json` 에 `\"refetch\": true`.",
          ""]

    L += ["## 파일과 스키마", ""]
    for f in info["파일"]:
        L += [f"### `{f['파일']}` — {f['건수']:,}행 ({f['크기']})", "",
              "| 필드 | 채움률 |", "|---|---|"]
        L += [f"| {c['필드']} | {c['채움률']} |" for c in f["스키마"]]
        L += [""]

    L += ["## 이 자료를 다른 분석에 쓰려면", "",
          "```python",
          "import json",
          # 경로는 슬래시로 적는다 — 윈도우 역슬래시를 그대로 박으면 '\\U' 가 이스케이프로
          # 해석돼 예시 코드가 문법 오류가 된다. encoding 을 빼면 한글이 cp949 로 읽혀 깨진다.
          f"rows = [json.loads(l) for l in open(r'{(os.path.join(base, 'data', info['파일'][0]['파일'].split('/')[-1]) if info['파일'] else '').replace(chr(92), '/')}', encoding='utf-8')]",
          "```", "",
          "- `data/*.jsonl` 이 **정본**입니다. 한 줄에 한 건, 기본키로 중복을 막아 누적됩니다.",
          "- `raw/` 는 수집 당시 원본이라 건드리지 않습니다. `views/` 는 언제든 다시 만들 수 있는 파생물입니다.",
          "- 업체글·협찬글도 **지우지 않고 라벨만** 붙여 남깁니다. 소비자 분석에선 걸러내고, 시장 분석에선 그게 원본입니다.",
          ""]
    out = os.path.join(base, "README.md")
    open(out, "w", encoding="utf-8").write("\n".join(L))
    return out


def discover(roots):
    """sources.json 과 data/ 를 함께 가진 폴더를 데이터셋으로 본다."""
    found = []
    for root in roots:
        root = os.path.expanduser(root)
        for src in glob.glob(os.path.join(root, "**", "sources.json"), recursive=True):
            base = os.path.dirname(src)
            if os.path.isdir(os.path.join(base, "data")):
                found.append(base)
    return sorted(set(found))


def build(roots, out_dir):
    """전체 색인을 만든다 — catalog.json(기계용) + 데이터카탈로그.md(사람용)."""
    sets = [describe(b) for b in discover(roots)]
    sets = [s for s in sets if s]
    for s in sets:
        write_readme(s["경로"])

    os.makedirs(out_dir, exist_ok=True)
    jpath = os.path.join(out_dir, "catalog.json")
    json.dump({"갱신일": str(date.today()), "데이터셋": sets},
              open(jpath, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    total = sum(f["건수"] for s in sets for f in s["파일"])
    L = ["# 네이버 수집 데이터 카탈로그", "",
         f"갱신 {date.today()} · 데이터셋 {len(sets)}개 · 총 {total:,}행", "",
         "다른 분석에 그대로 쓰라고 만든 색인입니다. 각 데이터셋 폴더의 `README.md` 에 스키마가 있고,",
         "`catalog.json` 은 같은 내용을 기계가 읽는 형태로 담고 있습니다.", "",
         "| 데이터셋 | 대상 | 검색어 | 건수 | 본문확보 | 받은 기간 | 갱신 |",
         "|---|---|---|---|---|---|---|"]
    for s in sets:
        span = ", ".join(sorted({r["받은기간"] for r in s["대장"]})) or "-"
        cnt = sum(f["건수"] for f in s["파일"])
        L.append(f"| [{s['이름']}]({s['경로']}/README.md) | {s['대상']} | "
                 f"{', '.join(s['검색어'])[:40]} | {cnt:,} | {s.get('본문확보','-')} | {span} | {s['마지막갱신']} |")
    incomplete = [(s["이름"], x) for s in sets for x in s["미완결"]]
    if incomplete:
        L += ["", "## 아직 다 못 받은 구간", "",
              "여기 적힌 것은 **수집이 끝나지 않은** 구간입니다. 이 상태로 집계하면 없는 것을 없다고 착각합니다.", ""]
        L += [f"- **{n}** — {x}" for n, x in incomplete]
    L += ["", "## 재수집 규칙", "",
          "- 같은 `sources.json` 으로 다시 돌리면 **대장에 완결로 적힌 구간은 건너뜁니다** (겹침 3일).",
          "- 이미 본문을 받은 글은 `방문일` 이 있어 다시 방문하지 않습니다.",
          "- 처음부터 다시 받으려면 `sources.json` 에 `\"refetch\": true` 를 넣습니다.",
          "- 대장은 `data/ledger.jsonl` 입니다. 코드가 아니라 데이터라 손으로 고칠 수 있습니다.", ""]
    mpath = os.path.join(out_dir, "데이터카탈로그.md")
    open(mpath, "w", encoding="utf-8").write("\n".join(L))
    return jpath, mpath


if __name__ == "__main__":
    import sys
    roots = sys.argv[1:] or ["~/projects/active"]
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    j, m = build(roots, os.path.dirname(here))
    print(m)
