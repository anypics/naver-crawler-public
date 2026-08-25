#!/usr/bin/env python3
"""
네이버 블로그 검색 수집 — 키워드로 블로그 글과 댓글을 모은다.

  python3 run.py <sources.json> [--stage all|search|visit|views] [--limit N]

카페와 다른 점 세 가지
  1. 로그인이 필요 없다 (공개 콘텐츠)
  2. 기간이 **검색 주소에 들어간다** — 페이지를 끝까지 훑을 필요가 없다
  3. 노이즈가 '스친 언급'이 아니라 **업체·협찬 홍보글**이다. 그래서 글유형을 가른다
"""
import json, os, re, subprocess, sys, tempfile, urllib.parse
from datetime import date, datetime, timedelta

# 🔴 윈도우 한글 로케일에서는 파이프로 넘어가는 출력이 cp949 로 인코딩된다.
#    stderr 는 깨진 채로나마 나오지만(backslashreplace), stdout 은 strict 라 그냥 죽는다.
#    죽는 자리가 하필 **맨 마지막 결과 JSON** 이다 — 대장 사유에 '—' 가 한 번이라도
#    적히면(카페의 '100페이지 상한 — …') 그 뒤로는 수집을 다 끝내 놓고 요약을 찍다가
#    UnicodeEncodeError 로 종료 1 을 낸다. 성공한 실행이 실패로 보인다.
#    맥은 로케일이 UTF-8 이라 드러나지 않는다. 출력을 UTF-8 로 고정한다.
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8")
    except Exception:
        pass

sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "_shared"))
import ledger

ENGINE = os.path.expanduser("~/.claude/skills/browser-crawler/crawler.js")
SEARCH = ("https://search.naver.com/search.naver?ssc=tab.blog.all&query={q}"
          "&nso=so%3Add%2Cp%3Afrom{f}to{t}&start={s}")

def log(*a): print(*a, file=sys.stderr, flush=True)
def expand(p): return os.path.expanduser(p) if p else p
def today(): return date.today()

def crawler(cmd, cfg, timeout=1800):
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False); path = f.name
    try:
        try:
            r = subprocess.run(["node", ENGINE, cmd, "@" + path],
                               capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"{cmd} 가 {timeout}초 안에 끝나지 않았습니다 (크롬이 멈췄을 수 있습니다)")
        except FileNotFoundError:
            # 새 PC 에서 가장 먼저 걸리는 자리다. 파이썬 기본 오류는 'node' 만 말하고
            # 무엇을 해야 하는지는 말하지 않는다.
            raise RuntimeError("node 를 찾지 못했습니다 — Node.js 를 설치한 뒤 터미널을 새로 여세요"
                               " (설치-윈도우.md 참고)")
        out = r.stdout.strip()
        if not out:
            raise RuntimeError(f"{cmd} 출력 없음: {r.stderr.strip()[:300]}")
        res = json.loads(out[out.index("{"):])
        # 엔진이 실패를 알렸는데 '결과 없음'으로 착각하면 조용한 미수집이 된다
        if res.get("ok") is False:
            raise RuntimeError(f"{cmd} 실패: {res.get('error')} — {str(res.get('message'))[:200]}")
        return res
    finally:
        os.unlink(path)

def parse_since(spec):
    if not spec:
        return today() - timedelta(days=180)
    m = re.fullmatch(r"(\d+)\s*개월", str(spec).strip())
    if m: return today() - timedelta(days=int(m.group(1)) * 30)
    m = re.fullmatch(r"(\d+)\s*일", str(spec).strip())
    if m: return today() - timedelta(days=int(m.group(1)))
    m = re.fullmatch(r"(\d{4})[-.](\d{1,2})[-.](\d{1,2})\.?", str(spec).strip())
    if m: return date(*map(int, m.groups()))
    raise SystemExit(f"since 형식을 모르겠습니다: {spec} (예: '6개월', '90일', '2026-02-23')")

def post_date(s):
    """
    '2026. 5. 28. 2:51' → date.
    최근 글은 '22분 전'·'1시간 전'·'어제' 처럼 **상대 시간**으로 나온다. 그것도 날짜로 바꾼다.
    (검색 주소에 이미 기간이 걸려 있어 범위 밖 글은 애초에 안 나오지만, 정렬·집계에 쓰려면 날짜가 필요하다)
    """
    t = str(s or "").strip()
    m = re.search(r"(\d{4})\.\s*(\d{1,2})\.\s*(\d{1,2})", t)
    if m:
        return date(*map(int, m.groups()))
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", t)
    if m:
        return date(*map(int, m.groups()))
    if re.search(r"(분|시간|초) ?전", t):
        return today()
    if "어제" in t:
        return today() - timedelta(days=1)
    m = re.match(r"(\d+)\s*일 ?전", t)
    if m:
        return today() - timedelta(days=int(m.group(1)))
    m = re.match(r"(\d+)\s*주 ?전", t)
    if m:
        return today() - timedelta(weeks=int(m.group(1)))
    m = re.match(r"(\d+)\s*개월 ?전", t)
    if m:
        return today() - timedelta(days=int(m.group(1)) * 30)
    return None

# ------------------------------------------------------------------- 검색

def _search_window(keyword, since, until, pages, out_dir):
    """한 기간 구간을 훑는다. (내부용)"""
    q = urllib.parse.quote(keyword)
    f, t = since.strftime("%Y%m%d"), until.strftime("%Y%m%d")
    seen, rows = set(), []
    exhausted = False
    for i in range(pages):
        start = 1 if i == 0 else len(seen) + 1
        url = SEARCH.format(q=q, f=f, t=t, s=start)
        r = crawler("harvest", {"url": url, "outDir": out_dir,
                                "wait": 2500 if i == 0 else 1500, "scroll": i == 0})
        if not r.get("pages"):
            break
        links = json.load(open(r["pages"][0]["files"]["links"], encoding="utf-8"))
        # 🔴 첫 쪽이 비면 '그 구간에 글이 없다'와 '아직 안 떴다'가 구별되지 않는다.
        #    (카페에서 실제로 당한 사고 — 검색 결과가 뜨기 전에 읽은 껍데기를 0건으로 삼아
        #     "5개월간 언급 없음"이라 결론짓고 대장에 완결로 적었다. 실제로는 244건이었다.)
        #    구간 단위로 도는 블로그에서는 한 구간이 통째로 사라진다. 더 기다려 다시 본다.
        if i == 0 and not links:
            for wait in (6000, 12000):
                log(f"    {since}~{until} 첫 쪽이 비었다 — {wait//1000}초 더 기다려 다시 본다")
                r = crawler("harvest", {"url": url, "outDir": out_dir,
                                        "wait": wait, "scroll": True})
                if not r.get("pages"):
                    break
                links = json.load(open(r["pages"][0]["files"]["links"], encoding="utf-8"))
                if links:
                    break
        new_n = 0
        for l in links:
            m = re.search(r"blog\.naver\.com/([^/?]+)/(\d+)", l["href"])
            if not m:
                continue
            key = (m.group(1), m.group(2))
            if key in seen:
                continue
            seen.add(key)
            new_n += 1
            title = re.sub(r"\s*새 창 열림\s*$", "", l["text"]).strip()
            rows.append({"블로그ID": m.group(1), "글번호": m.group(2), "제목": title,
                         "링크": f"https://blog.naver.com/{m.group(1)}/{m.group(2)}",
                         "키워드": keyword})
        if new_n == 0:
            exhausted = True
            break
    return rows, exhausted

def search(keyword, since, until, pages, out_dir, split_days=30):
    """
    🔴 네이버 블로그 검색은 **약 1,000건에서 결과를 끊는다.**
    최신순이라 상한에 걸리면 **오래된 구간이 통째로 잘리는데**, 신규가 0이 되므로
    '결과 끝'처럼 보인다. (2026-08-23 실측: 'A브랜드' 6개월 검색이 1,015건에서 멈췄고
     2~3월이 통째로 비었다. 기간을 2/24~4/30 으로 좁히자 1쪽에서만 59건이 새로 나왔다)

    그래서 기간을 쪼개서 훑는다. 각 구간이 상한 아래로 내려가면 잘림이 없다.
    """
    from datetime import timedelta
    rows, incomplete_windows = [], []
    seen = set()
    cur = since
    while cur < until:
        end = min(cur + timedelta(days=split_days), until)
        w, done = _search_window(keyword, cur, end, pages, out_dir)
        fresh = [r for r in w if (r["블로그ID"], r["글번호"]) not in seen]
        for r in fresh:
            seen.add((r["블로그ID"], r["글번호"]))
        rows += fresh
        flag = "" if done else "  ⚠️ 상한"
        if not done:
            incomplete_windows.append(f"{cur}~{end}")
        log(f"    {cur}~{end}  신규 {len(fresh):4}건 (누적 {len(rows)}){flag}")
        cur = end
    if incomplete_windows:
        log(f"    ⚠️ '{keyword}' — 다음 구간이 상한에 걸렸습니다: {', '.join(incomplete_windows)}"
            f" · split_days 를 줄이세요")
    return rows, not incomplete_windows

# ------------------------------------------------------ 글유형 (업체/협찬)

AD_TEXT = r"협찬|제공받|원고료|소정의|체험단|광고 ?포함|유료 ?광고|무상 ?제공|서포터[즈스]"
BIZ_TEXT = r"견적\s*문의|상담\s*문의|시공\s*문의|카카오톡\s*채널|사업자등록|실내건축면허|전화\s*문의|무료\s*견적"

def classify_post(rec, cfg, post_counts=None):
    """
    블로그의 노이즈는 **업체·협찬 홍보글**이다. 버리지 않고 라벨만 붙인다.
    소비자 반응을 보려면 '실사용자'만, 브랜드 노출을 보려면 전체를 본다.
    """
    body = (rec.get("본문") or "") + " " + rec.get("제목", "")
    bid = rec.get("블로그ID", "").lower()
    brands = [b.lower() for b in (cfg.get("brandBlogIds") or [])]

    # 같은 블로그가 여러 글을 올렸으면 업체일 공산이 크다.
    # 실사용자는 보통 자기 집 한 번 시공하고 1~2건 쓴다. 본문이 없는 검색 단계에서 유일하게 쓸 수 있는 신호다.
    n = (post_counts or {}).get(rec.get("블로그ID", ""), 1)
    thr = cfg.get("bizPostThreshold", 3)

    if any(b and b in bid for b in brands):
        rec["글유형"] = "자사·대리점"
    elif re.search(AD_TEXT, body):
        rec["글유형"] = "협찬·광고"
    elif re.search(BIZ_TEXT, body):
        rec["글유형"] = "업체 홍보"
    elif n >= thr:
        rec["글유형"] = "업체 의심"
        rec["판단근거"] = f"같은 블로그 글 {n}건"
    else:
        rec["글유형"] = "실사용자"

    pat = (cfg.get("relevance") or {}).get("pattern")
    if pat:
        scope = rec.get("제목", "") if (cfg.get("relevance") or {}).get("scope") == "제목" else body
        rec["관련성"] = "높음" if re.search(pat, scope) else "미확인"
    else:
        rec["관련성"] = "높음"
    return rec

# ------------------------------------------------------------- 저장소·뷰

def read_jsonl(p):
    return [json.loads(l) for l in open(p, encoding="utf-8")] if os.path.exists(p) else []

def write_jsonl(p, rows):
    """정본을 먼저 비우고 쓰면 도중에 죽었을 때 누적분이 통째로 깨진다. 임시파일 → 원자적 교체."""
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, p)

def merge(existing, incoming, key):
    by = {key(r): r for r in existing}; added = 0
    for r in incoming:
        k = key(r)
        if k in by:
            if by[k].get("수동수정") == "Y":
                continue
            # 0·False 도 '값 있음'으로 보면 읽기 실패 레코드가 정상 수치를 0 으로 덮는다
            by[k].update({a: b for a, b in r.items()
                          if b not in (None, "") and not (b == 0 and by[k].get(a))})
        else:
            by[k] = r; added += 1
    return list(by.values()), added

def build_views(base, cfg, posts, cmts, since, until):
    import collections
    views = os.path.join(base, "views"); os.makedirs(views, exist_ok=True)
    xlsx = os.path.join(views, f"{cfg.get('name','수집결과')}.xlsx")
    real = [p for p in posts if p.get("글유형") == "실사용자" and p.get("관련성") != "미확인"]
    biz = [p for p in posts if p.get("글유형") != "실사용자"]
    qmin = cfg.get("quoteMinChars", 30)
    quotable = [c for c in cmts if len(c.get("내용", "")) >= qmin and c.get("내용") != "(스티커·사진)"]
    kinds = collections.Counter(p.get("글유형", "") for p in posts)

    summary = [
        {"항목": "검색어", "값": ", ".join(cfg["keywords"])},
        {"항목": "기간", "값": f"{since} ~ {until}"},
        {"항목": "수집 글", "값": len(posts)},
        {"항목": "실사용자 글", "값": len(real)},
        {"항목": "업체·협찬 글", "값": len(biz)},
        {"항목": "댓글", "값": len(cmts) if cmts else "수집 안 함(블로그 댓글은 스팸이 많아 기본 제외)"},
        {"항목": "본문 확보", "값": sum(1 for p in posts if p.get("본문"))},
        {"항목": "본문 평균 길이", "값": (str(round(sum(len(p.get("본문","")) for p in posts if p.get("본문")) /
                                       max(1, sum(1 for p in posts if p.get("본문"))))) + "자")},
        {"항목": f"인용 후보({qmin}자 이상)", "값": len(quotable)},
        {"항목": "글유형 분포", "값": ", ".join(f"{k} {v}" for k, v in kinds.most_common())},
        {"항목": "마지막 갱신", "값": str(today())},
    ]
    # 업체 블로그별 포스팅 수 — 어느 대리점·시공사가 활발한지가 곧 시장 활동 지표다
    biz_rank = [{"블로그ID": k, "글수": v,
                 "유형": next((p.get("글유형") for p in biz if p.get("블로그ID") == k), ""),
                 "대표 제목": next((p.get("제목", "") for p in biz if p.get("블로그ID") == k), "")}
                for k, v in collections.Counter(p.get("블로그ID", "") for p in biz).most_common()]
    sheets = [{"name": "요약", "rows": summary},
              {"name": "실사용자 글", "rows": real},
              {"name": "업체·협찬 글", "rows": biz},
              {"name": "업체 활동순위", "rows": biz_rank},
              {"name": "댓글", "rows": cmts}]
    if quotable:
        sheets.append({"name": "인용후보", "rows": quotable})
    return crawler("save", {"outputPath": xlsx, "sheets": [s for s in sheets if s["rows"]]})

# -------------------------------------------------------------------- main

def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    src = expand(sys.argv[1]); stage = "all"; limit = 0
    for i, a in enumerate(sys.argv[2:]):
        if a in ("--stage", "--limit") and i + 3 >= len(sys.argv):
            sys.exit(f"{a} 뒤에 값이 없습니다 (예: --stage search · --limit 100)")
        if a == "--stage": stage = sys.argv[i + 3]
        if a == "--limit": limit = int(sys.argv[i + 3])

    cfg = json.load(open(src, encoding="utf-8"))
    base = expand(cfg.get("outDir") or os.path.dirname(src))
    since = parse_since(cfg.get("since"))
    until = parse_since(cfg["until"]) if cfg.get("until") else today()
    raw = os.path.join(base, "raw", str(today())); os.makedirs(raw, exist_ok=True)
    ppath = os.path.join(base, "data", "posts.jsonl")
    cpath = os.path.join(base, "data", "comments.jsonl")
    posts, cmts = read_jsonl(ppath), read_jsonl(cpath)
    log(f"기존 누적: 글 {len(posts)} · 댓글 {len(cmts)}")

    if stage in ("all", "search"):
        log(f"기간 {since} ~ {until} (검색 주소에 직접 넣음 — 페이지를 다 훑지 않아도 된다)")
        found = []
        incomplete = []
        planned = {}
        for kw in cfg["keywords"]:
            # 이미 완결로 받은 구간은 건너뛴다. 경계 누락을 막으려 3일 겹쳐 받는다.
            kw_since, kw_until, why = (since, until, "최초 수집")
            if not cfg.get("refetch"):
                kw_since, kw_until, why = ledger.plan(base, "blog", kw, since, until)
                if kw_since is None:
                    log(f"  '{kw}' 건너뜀 — {why}")
                    continue
                if kw_since != since:
                    log(f"  '{kw}' — {why}")
            log(f"  '{kw}' 검색 ({kw_since} ~ {kw_until})")
            kw_rows, kw_done = search(kw, kw_since, kw_until, cfg.get("pages", 10), raw,
                                       cfg.get("splitDays", 30))
            found += kw_rows
            planned[kw] = (kw_since, kw_until)
            incomplete += [] if kw_done else [kw]
        by = {}
        for r in found:
            k = (r["블로그ID"], r["글번호"])
            if k in by:
                by[k]["키워드"] = ", ".join(sorted(set(by[k]["키워드"].split(", ")) | {r["키워드"]}))
            else:
                by[k] = r
        import collections as _c
        counts = _c.Counter(r["블로그ID"] for r in by.values())
        found = [classify_post(r, cfg, counts) for r in by.values()]
        for r in found:
            r["수집일"] = str(today())
        json.dump(found, open(os.path.join(raw, "search.json"), "w", encoding="utf-8"),
                  ensure_ascii=False, indent=1)
        posts, added = merge(posts, found, lambda x: (x["블로그ID"], x["글번호"]))
        write_jsonl(ppath, posts)
        hi = sum(1 for r in found if r.get("관련성") == "높음")
        log(f"검색 {len(found)}건 (중복 제거) · 신규 {added}건 · 관련성 높음 {hi}건")
        for kw in cfg["keywords"]:
            if kw not in planned:
                continue                          # 이번엔 받을 구간이 없어 건너뛴 키워드
            kw_since, kw_until = planned[kw]
            ledger.append(base, {"대상": "blog", "키워드": kw,
                                 "시작": str(kw_since), "끝": str(kw_until),
                                 "글": sum(1 for r in found if kw in r.get("키워드", "")),
                                 "완결": kw not in incomplete,
                                 "사유": "" if kw not in incomplete else f"{cfg.get('pages',10)}쪽 상한"})

    if stage in ("all", "visit"):
        # 🔴 방문 완료를 '댓글이 있는가'로 판정하면, 댓글을 안 받는 블로그는 매번 전량 재방문한다
        #    (2026-08-23 실측: 189건을 이미 받아두고도 194건을 다시 방문할 상태였다)
        # 업체·협찬글도 **시장 신호**다 — 어느 대리점이 활발한지, 무슨 제품을 미는지, 협찬 규모가 어떤지.
        # 그래서 글유형은 **라벨일 뿐 수집 제외 기준이 아니다.** 특정 유형만 보고 싶으면 visitTypes 로 좁힌다.
        only = cfg.get("visitTypes")
        todo = [p for p in posts
                if not p.get("방문일") and p.get("관련성") != "미확인"
                and (not only or p.get("글유형") in only)]
        # 표본 방문 — 전량은 시간이 너무 들고, 앞에서 N건만 자르면 **최신 구간만** 보게 된다.
        # (실측: B브랜드은 8월에 게시량이 5.7배로 뛴다. 최신 40건만 보면 그 캠페인만 보인다.)
        # 글번호(logNo)는 시간에 단조증가하므로, 정렬해 등간격으로 뽑으면 기간에 고르게 퍼진다.
        sample = cfg.get("samplePerKeyword")
        if sample:
            import collections as _k
            grouped = _k.defaultdict(list)
            for p_ in todo:
                grouped[p_.get("키워드", "")].append(p_)
            picked = []
            for kw, rows in grouped.items():
                n = sample.get(kw, sample.get("*", 0)) if isinstance(sample, dict) else int(sample)
                if not n or n >= len(rows):
                    picked += rows
                    continue
                rows.sort(key=lambda x: str(x.get("글번호", "")))
                step = len(rows) / n
                picked += [rows[min(len(rows) - 1, int(i * step))] for i in range(n)]
            log(f"표본 추출 — 키워드별 등간격: " +
                ", ".join(f"{k} {len([x for x in picked if x.get('키워드')==k])}/{len(v)}"
                          for k, v in grouped.items()))
            todo = picked
        if limit:
            # 🔴 표본을 뽑아놓고 앞에서 N개를 자르면 표본이 깨진다.
            #    (실측 2026-08-23: 청크 방문이 매 라운드 앞 100개만 가져가는 바람에
            #     880건을 전부 오래된 구간에서만 받았다. '인테리어 질문' 게시판 842건이
            #     통째로 빠졌고, 그 사실을 게시판별 집계를 내보고서야 알았다.)
            #    자를 때도 등간격으로 자른다.
            if limit < len(todo):
                todo = [todo[int(i * len(todo) / limit)] for i in range(limit)]
            else:
                todo = todo[:limit]
        import collections as _k
        log(f"방문 대상 {len(todo)}건 — " +
            ", ".join(f"{k} {v}" for k, v in _k.Counter(p.get("글유형","") for p in todo).most_common()))
        if todo:
            # 블로그는 반응이 **본문**에 있다. 댓글은 스팸(쿠팡 파트너스 등)이 많아 기본은 끈다.
            want_cmt = bool(cfg.get("comments", False))
            r = crawler("visit", {"urls": [p["링크"] for p in todo], "outDir": raw,
                                  "wait": 3000, "delay": [1200, 2400],
                                  "comments": want_cmt, "expand": want_cmt})
            va = json.load(open(r["files"]["articles"], encoding="utf-8"))
            vc = json.load(open(r["files"]["comments"], encoding="utf-8"))
            meta = {p["글번호"]: p for p in posts}
            import collections as _c
            counts_all = _c.Counter(p["블로그ID"] for p in posts)
            out_of_range = 0
            for a in va:
                m = meta.get(a["글번호"], {})
                a.update({k: v for k, v in m.items() if k in ("블로그ID", "키워드", "수집일", "링크")})
                d = post_date(a.get("작성일"))
                a["작성일자"] = str(d) if d else ""
                if d and not (since <= d <= until):
                    a["기간밖"] = "Y"; out_of_range += 1
                classify_post(a, cfg, counts_all)
            for c in vc:
                m = meta.get(c["글번호"], {})
                for k in ("블로그ID", "글유형", "관련성"):
                    c[k] = m.get(k, "")
            for a in va:
                a["방문일"] = str(today())
            # 빈 껍데기(본문·제목 없음)가 기존 정상 레코드를 덮어쓰지 않게 걸러낸다
            good = [a for a in va if (a.get("본문") or a.get("제목"))]
            dropped = len(va) - len(good)
            posts, _ = merge(posts, good, lambda x: (x.get("블로그ID", ""), x["글번호"]))
            cmts, addc = merge(cmts, vc, lambda x: (x["글번호"], x["댓글순번"]))
            write_jsonl(ppath, posts); write_jsonl(cpath, cmts)
            log(f"댓글 신규 {addc}건 · 읽기 실패 {len(r.get('skipped', []))}건"
                + (f" · 빈 응답으로 제외 {dropped}건" if dropped else "")
                + (f" · ⚠️ 기간 밖 글 {out_of_range}건(라벨만 붙임)" if out_of_range else ""))

    if stage in ("all", "views"):
        import collections as _c
        counts_v = _c.Counter(p.get("블로그ID", "") for p in posts)
        for p in posts:
            if p.get("수동수정") != "Y":
                classify_post(p, cfg, counts_v)
        write_jsonl(ppath, posts)
        res = build_views(base, cfg, posts, cmts, since, until)
        # LLM 이 xlsx 를 못 읽는다. 통계를 따로 남겨 jsonl 통독을 막는다.
        import collections as _c
        stats = {"글": len(posts), "본문확보": sum(1 for p in posts if p.get("본문")),
                 "글유형": dict(_c.Counter(p.get("글유형", "") for p in posts).most_common()),
                 "관련성": dict(_c.Counter(p.get("관련성", "") for p in posts).most_common()),
                 "기간": f"{since}~{until}", "댓글": len(cmts),
                 "대장": ledger.summarize(base)}
        json.dump(stats, open(os.path.join(base, "views", "summary.json"), "w", encoding="utf-8"),
                  ensure_ascii=False, indent=1)
        log("엑셀: " + res["outputPath"])

    # 수집이 끝나면 이 데이터셋의 README 를 다시 쓴다 — 무엇이 들었는지,
    # 어디까지 받았는지, 다음엔 어디부터 받으면 되는지가 폴더 안에 남는다.
    try:
        import catalog
        catalog.write_readme(base)
    except Exception as e:
        log(f"(카탈로그 갱신 건너뜀: {e})")

    print(json.dumps({"ok": True, "base": base, "posts": len(posts), "comments": len(cmts),
                      "본문확보": sum(1 for p in posts if p.get("본문")),
                      "미방문": sum(1 for p in posts if not p.get("방문일") and p.get("관련성") != "미확인"),
                      "대장": ledger.summarize(base)}, ensure_ascii=False))

if __name__ == "__main__":
    main()
