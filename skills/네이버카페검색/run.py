#!/usr/bin/env python3
"""
네이버 카페 검색 수집 — 카페 여러 곳 × 키워드 여러 개를 돌며 글과 댓글을 모은다.

엔진은 browser-crawler 스킬(crawler.js)이다. 이 파일은 그것을 순서대로 부르고,
중복을 걸러 누적하고, 사람이 볼 엑셀을 다시 만드는 오케스트레이터다.

  python3 run.py <sources.json> [--stage all|search|visit|views] [--limit N]

3층 원칙
  raw/   받은 그대로. 손대지 않는다 (증거)
  data/  누적 정본 JSONL. 기본키로 중복을 막는다
  views/ 언제든 다시 만드는 엑셀. 지워도 된다
"""
import json, os, re, subprocess, sys, tempfile, urllib.parse
from datetime import date, datetime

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
import speaker

SKILL = os.path.expanduser("~/.claude/skills/browser-crawler/crawler.js")
SEARCH_URL = ("https://cafe.naver.com/f-e/cafes/{clubid}/menus/{menu}"
              "?viewType=L&ta=ARTICLE_COMMENT&page={{n}}&q={q}")

def log(*a): print(*a, file=sys.stderr, flush=True)
def expand(p): return os.path.expanduser(p)
def stamp(): return datetime.now().strftime("%Y%m%d-%H%M%S")
def today(): return datetime.now().strftime("%Y-%m-%d")

def parse_since(spec):
    """'6개월' · '90일' · '2026-02-23' 을 날짜로. 없으면 None."""
    if not spec:
        return None
    from datetime import date, timedelta
    m = re.fullmatch(r"(\d+)\s*개월", str(spec).strip())
    if m:
        return date.today() - timedelta(days=int(m.group(1)) * 30)
    m = re.fullmatch(r"(\d+)\s*일", str(spec).strip())
    if m:
        return date.today() - timedelta(days=int(m.group(1)))
    m = re.fullmatch(r"(\d{4})[-.](\d{1,2})[-.](\d{1,2})\.?", str(spec).strip())
    if m:
        return date(*map(int, m.groups()))
    raise SystemExit(f"since 형식을 모르겠습니다: {spec} (예: '6개월', '90일', '2026-02-23')")

def row_date(s):
    """카페 목록의 작성일. '2026.08.19.' 는 그 날, '16:29' 는 오늘."""
    from datetime import date
    m = re.match(r"(\d{4})\.(\d{1,2})\.(\d{1,2})", str(s or ""))
    return date(*map(int, m.groups())) if m else date.today()

def crawler(cmd, cfg, timeout=1800):
    """crawler.js 를 부른다. 설정은 임시파일로 넘긴다(인자 길이 제한 회피)."""
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False)
        path = f.name
    try:
        try:
            r = subprocess.run(["node", SKILL, cmd, "@" + path],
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
        if res.get("ok") is False:
            raise RuntimeError(f"{cmd} 실패: {res.get('error')} — {str(res.get('message'))[:200]}")
        return res
    finally:
        os.unlink(path)

# ---------------------------------------------------------------- 준비 점검

def preflight():
    d = crawler("doctor", {})
    if not d["cdpPort"]["open"]:
        sys.exit("크롬이 디버깅 모드가 아닙니다. 먼저: node %s open '{}'" % SKILL)
    if d.get("logins", {}).get("naver") is False:
        sys.exit("네이버에 로그인돼 있지 않습니다. ~/ChromeDebug 창에서 로그인해 주세요.\n"
                 "회원 전용 글은 로그인 없이는 본문·댓글이 통째로 안 보입니다.")
    return d

def detect_clubid(cafe_id, out_dir):
    """카페 주소만으로 clubid 를 찾는다. 가입 여부도 함께 본다."""
    r = crawler("harvest", {"url": f"https://cafe.naver.com/{cafe_id}",
                            "outDir": out_dir, "wait": 2500, "scroll": False})
    p = r["pages"][0]
    links = json.load(open(p["files"]["links"], encoding="utf-8"))
    ids = {}
    for l in links:
        m = re.search(r"/(?:f-e|ca-fe)/cafes/(\d+)/", l["href"])
        if m:
            ids[m.group(1)] = ids.get(m.group(1), 0) + 1
    text = open(p["files"]["text"], encoding="utf-8").read()
    if not ids:
        return None, None, "clubid 를 찾지 못했습니다 (주소 확인 필요)"
    clubid = max(ids, key=ids.get)
    joined = "카페 가입하기" not in text
    return clubid, joined, None

# ------------------------------------------------------------------- 검색

CLEAN_COMMENT = re.compile(r"\s*댓글수\s*\[(\d+)\]")
CLEAN_NEW = re.compile(r"\s*새 게시글 있음")
GRADE = re.compile(r"(.+?)\s*멤버등급\s*:\s*(.+)$")

def parse_search_page(files):
    """검색 결과 표 + 링크를 글 레코드로 만든다."""
    try:
        tables = json.load(open(files["tables"], encoding="utf-8"))
    except (KeyError, FileNotFoundError):
        return []
    big = max(tables, key=len)
    links = [l for l in json.load(open(files["links"], encoding="utf-8"))
             if "/articles/" in l["href"] and not l["text"].startswith("댓글수")]
    norm = lambda s: re.sub(r"\s+", "", s)

    def find_link(title):
        n = norm(title)
        for a in links:
            an = norm(a["text"])
            if an and (n.startswith(an[:15]) or an.startswith(n[:15])):
                return a["href"].split("?")[0]
        return ""

    rows = []
    for r in big[1:]:
        if len(r) < 5:
            continue
        no, title, writer, date, views = r[:5]
        if not re.fullmatch(r"\d+", str(no).strip()):
            continue  # 검색 결과는 첫 열이 글번호다. 아니면 목록 화면이므로 건너뛴다
        m = CLEAN_COMMENT.search(title)
        comments = int(m.group(1)) if m else 0
        title = CLEAN_NEW.sub("", CLEAN_COMMENT.sub("", title)).strip()
        grade = ""
        wm = GRADE.match(writer)
        if wm:
            writer, grade = wm.group(1).strip(), wm.group(2).strip()
        rows.append({"글번호": str(no).strip(), "제목": title, "작성자": writer, "등급": grade,
                     "작성일": date, "조회수": views, "댓글수": comments, "링크": find_link(title)})
    return rows

def search(cafe, clubid, keyword, pages, out_dir, since=None, menu="0", menu_name=""):
    """
    검색 결과는 **최신순**이다. 그래서 기간(since)이 주어지면
    그보다 오래된 글이 나오는 순간 더 넘길 이유가 없다 — 거기서 멈춘다.
    """
    q = urllib.parse.quote(keyword)
    tpl = SEARCH_URL.format(clubid=clubid, q=q, menu=menu)
    rows = []
    cov = {"완결": True, "도달": None, "사유": ""}
    for n in range(1, pages + 1):
        # 검색 결과는 고정 표라 스크롤이 필요 없다 (페이지당 2~4초 절약)
        url = tpl.replace("{n}", str(n))
        r = crawler("harvest", {"url": url, "outDir": out_dir, "wait": 2500, "scroll": False})
        page_rows = parse_search_page(r["pages"][0]["files"]) if r.get("pages") else []
        # 🔴 1페이지가 0건인 것은 '없다'와 '아직 안 떴다'가 구별되지 않는다.
        #    실측(2026-08-24): 검색 결과가 뜨기 전에 읽어 539자짜리 껍데기를 받았고,
        #    그걸 0건으로 삼아 대장에 '완결'로 적었다. "5개월간 언급 없음" 이라는
        #    틀린 결론이 나오고 다음 달 증분 수집도 그 구간을 건너뛴다.
        #    그래서 1페이지가 비면 더 기다려 다시 본다. 그래도 비면 진짜 없는 것이다.
        if n == 1 and not page_rows:
            for wait in (6000, 12000):
                log(f"    1페이지가 비었다 — {wait//1000}초 더 기다려 다시 본다")
                r = crawler("harvest", {"url": url, "outDir": out_dir,
                                        "wait": wait, "scroll": False})
                page_rows = parse_search_page(r["pages"][0]["files"]) if r.get("pages") else []
                if page_rows:
                    break
            if not page_rows:
                cov["사유"] = "1페이지가 세 번 다 비었다 — 검색 결과가 정말 없거나 화면이 안 떴다"
                log(f"    ⚠️ '{keyword}' — {cov['사유']}")
        if not page_rows:
            break
        for row in page_rows:
            row.update({"카페": cafe["name"], "카페ID": cafe["id"], "clubid": clubid,
                        "키워드": keyword, "게시판": menu_name or ("전체" if menu == "0" else menu)})
        rows += page_rows
        if since:
            oldest = min(row_date(x["작성일"]) for x in page_rows)
            cov["도달"] = str(oldest)
            if oldest < since:
                log(f"    {n}페이지에서 {oldest} 까지 내려가 멈춤 (기준 {since})")
                break
    else:
        # 페이지 상한에 먼저 걸렸다 — 요청한 기간을 다 못 봤다는 뜻이다. 조용히 넘기지 않는다.
        # 🔴 이걸 대장에 '완결'로 적으면, 다음 달 증분 수집이 못 받은 구간을 받았다고 착각한다.
        if since and rows:
            oldest = min(row_date(x["작성일"]) for x in rows)
            if oldest > since:
                cov["완결"] = False
                cov["사유"] = f"{pages}페이지 상한 — {oldest} 까지만 ({(oldest - since).days}일 미수집)"
                log(f"    ⚠️ '{keyword}' — {pages}페이지 상한에 걸려 {oldest} 까지만 봤습니다 "
                    f"(요청 기준 {since}, {(oldest - since).days}일 미수집). pages 를 늘리세요")
    if since:
        rows = [x for x in rows if row_date(x["작성일"]) >= since]
    return rows, cov

# ---------------------------------------------------------------- 관련성

def relevance(rec, rel, comment_text=""):
    """
    로그인하면 카페 검색이 **본문·댓글에 스쳐 언급된 글까지** 물어온다.
    (실측: 행사 이름으로 검색했더니 무관한 연주회 글이 나왔다 — 누군가 댓글에 언급해서다.)

    2026-08-23 — 제목 게이트를 해체했다. 제목에 없다고 무관한 글이 아니다.
    검색이 물어온 이상 어딘가에는 있고, 그 '어딘가'가 오히려 분석 대상이다:
      · 제목 언급 = 그 브랜드가 글의 주제 (리뷰·비교·질문)
      · 본문 언급 = 견적서·시공 내역에 섞여 나온 것 (실제 채택 증거)
      · 댓글 언급 = 남의 글에 누군가 추천·경고한 것 (구전)
    그래서 버리지 않고 `언급위치` 를 남긴다. 방문 전(본문·댓글이 없을 때)에만 '미확인'이다.
    """
    if not rel or not rel.get("pattern"):
        rec["관련성"] = "높음"
        rec["언급위치"] = "-"
        return rec
    pat = rel.get("pattern")
    where = []
    if re.search(pat, rec.get("제목", "") or ""):
        where.append("제목")
    if re.search(pat, rec.get("본문", "") or ""):
        where.append("본문")
    if comment_text and re.search(pat, comment_text):
        where.append("댓글")
    rec["언급위치"] = "+".join(where) if where else ("미방문" if not rec.get("방문일") else "없음")
    # 방문 전에는 제목으로만 판정할 수밖에 없다. 방문 후에는 세 곳 중 하나면 관련 있다.
    rec["관련성"] = "높음" if where else ("미확인" if not rec.get("방문일") else "언급없음")
    return rec

# ------------------------------------------------------------------- 분류

def classify(rec, rules):
    """sources.json 의 규칙으로 라벨을 붙인다. 규칙이 없으면 아무것도 하지 않는다."""
    if not rules:
        return rec
    for col, spec in rules.items():
        if col == "_연도별":
            continue
        for label, pattern in spec.items():
            if re.search(pattern, rec.get("제목", "") + " " + rec.get("본문", "")):
                rec[col] = label
                break
        rec.setdefault(col, "기타")
    year_map = rules.get("_연도별")
    if year_map:
        for col, mapping in year_map.items():
            y = (rec.get("작성일") or "")[:4]
            rec[col] = mapping.get(y, "")
    return rec

# ------------------------------------------------------------- 누적 저장소

def read_jsonl(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]

def write_jsonl(path, rows):
    """정본을 먼저 비우고 쓰면 도중에 죽었을 때 누적분이 깨진다. 임시파일 → 원자적 교체."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)

def merge(existing, incoming, key):
    """기본키로 병합. 사람이 손댄 값(수동수정=Y)은 덮어쓰지 않는다."""
    by = {key(r): r for r in existing}
    added = 0
    for r in incoming:
        k = key(r)
        if k in by:
            if by[k].get("수동수정") == "Y":
                continue
            # 0·False 를 '값 있음'으로 보면 읽기 실패 레코드가 정상 댓글수를 0 으로 덮는다
            by[k].update({a: b for a, b in r.items()
                          if b not in (None, "") and not (b == 0 and by[k].get(a))})
        else:
            by[k] = r
            added += 1
    return list(by.values()), added

# --------------------------------------------------------------------- 뷰

def build_views(base, cfg, arts, cmts):
    views = os.path.join(base, "views")
    os.makedirs(views, exist_ok=True)
    name = cfg.get("name", "수집결과")
    xlsx = os.path.join(views, f"{name}.xlsx")

    quote_min = cfg.get("quoteMinChars", 40)
    quotable = [c for c in cmts if len(c.get("내용", "")) >= quote_min and not c.get("대댓글")]

    summary = [
        {"항목": "수집 대상 카페", "값": ", ".join(c["name"] for c in cfg["cafes"])},
        {"항목": "검색어", "값": ", ".join(cfg["keywords"])},
        {"항목": "글(키워드 언급 확인)", "값": sum(1 for a in arts if a.get("관련성") == "높음")},
        {"항목": "글(미방문)", "값": sum(1 for a in arts if a.get("관련성") == "미확인")},
        {"항목": "글(방문했으나 언급 없음)", "값": sum(1 for a in arts if a.get("관련성") == "언급없음")},
        {"항목": "댓글", "값": len(cmts)},
        {"항목": f"인용 후보({quote_min}자 이상)", "값": len(quotable)},
        {"항목": "마지막 갱신", "값": today()},
    ]
    cls = cfg.get("classify") or {}
    cols = [c for c in cls if not c.startswith("_")] + list((cls.get("_연도별") or {}).keys())
    for col in cols:
        cnt = {}
        for a in [x for x in arts if x.get("관련성") != "미확인"]:
            cnt[a.get(col, "")] = cnt.get(a.get(col, ""), 0) + 1
        summary.append({"항목": f"[{col}] 분포",
                        "값": ", ".join(f"{k} {v}" for k, v in sorted(cnt.items(), key=lambda x: -x[1]) if k)})

    # 언급위치 = 그 브랜드가 어디서 말해졌는가. 제목이면 주제, 본문이면 채택 증거, 댓글이면 구전.
    loc = {}
    for a in arts:
        loc[a.get("언급위치", "-")] = loc.get(a.get("언급위치", "-"), 0) + 1
    summary.append({"항목": "언급 위치 분포",
                    "값": " · ".join(f"{k} {v}" for k, v in sorted(loc.items(), key=lambda x: -x[1]) if k)})

    hi = [a for a in arts if a.get("관련성") == "높음"]
    lo = [a for a in arts if a.get("관련성") != "높음"]
    sp = speaker.classify_speakers(cmts, brand_hint=cfg.get("competitorPattern"))
    speaker.apply(cmts, sp)
    spk_rows = [{"발화자": n, "유형": v["유형"], "댓글수": v["댓글수"], "판정 근거": v["근거"]}
                for n, v in sorted(sp.items(), key=lambda x: -x[1]["댓글수"])]
    spk_sum = speaker.summary(sp, cmts)
    summary.append({"항목": "발화자 유형",
                    "값": " · ".join(f"{k} {v['발화자']}명/{v['댓글']}건" for k, v in
                                     sorted(spk_sum.items(), key=lambda x: -x[1]["댓글"]))})
    sheets = [{"name": "요약", "rows": summary},
              {"name": "발화자", "rows": spk_rows},
              {"name": "글", "rows": hi},
              {"name": "댓글", "rows": cmts}]
    for tag, label in (("제목", "글-제목언급"), ("본문", "글-본문언급"), ("댓글", "글-댓글언급")):
        rows = [a for a in hi if tag in (a.get("언급위치") or "")]
        if rows:
            sheets.append({"name": label, "rows": rows})
    if lo:
        sheets.append({"name": "언급 미확인", "rows": lo})
    if quotable:
        sheets.append({"name": "인용후보", "rows": quotable})
    r = crawler("save", {"outputPath": xlsx, "sheets": [s for s in sheets if s["rows"]]})
    return r

# -------------------------------------------------------------------- main

def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    src_path = expand(sys.argv[1])
    stage = "all"
    limit = 0
    for i, a in enumerate(sys.argv[2:]):
        if a in ("--stage", "--limit") and i + 3 >= len(sys.argv):
            sys.exit(f"{a} 뒤에 값이 없습니다 (예: --stage search · --limit 100)")
        if a == "--stage":
            stage = sys.argv[i + 3]
        if a == "--limit":
            limit = int(sys.argv[i + 3])

    cfg = json.load(open(src_path, encoding="utf-8"))
    since = parse_since(cfg.get("since"))
    base = expand(cfg.get("outDir") or os.path.dirname(src_path))
    raw = os.path.join(base, "raw", f"{today()}")
    data = os.path.join(base, "data")
    os.makedirs(raw, exist_ok=True)

    art_path = os.path.join(data, "articles.jsonl")
    cmt_path = os.path.join(data, "comments.jsonl")
    arts = read_jsonl(art_path)
    cmts = read_jsonl(cmt_path)
    log(f"기존 누적: 글 {len(arts)} · 댓글 {len(cmts)}")

    if stage in ("all", "search"):
        preflight()
        if since:
            log(f"기간 제한: {since} 이후 글만 (최대 {cfg.get('pages', 30)}페이지까지 훑음)")
        found = []
        covs, skipped = {}, []
        for cafe in cfg["cafes"]:
            clubid = cafe.get("clubid")
            if not clubid:
                clubid, joined, err = detect_clubid(cafe["id"], raw)
                if err:
                    log(f"⚠️  {cafe['name']}: {err}")
                    continue
                cafe["clubid"] = clubid
                log(f"  {cafe['name']} clubid={clubid} 가입={'예' if joined else '아니오(회원 전용 글 못 읽음)'}")
            for kw in cfg["keywords"]:
                # 이미 받은 구간은 다시 훑지 않는다. 카페 검색은 최신순이라
                # '어디까지 내려갈지'만 바꾸면 증분 수집이 된다.
                kw_since, why = since, "기간 제한 없음"
                if since and not cfg.get("refetch"):
                    kw_since, _u, why = ledger.plan(base, f"cafe:{cafe['id']}", kw,
                                                    since, date.today())
                    if kw_since is None:
                        log(f"  [{cafe['name']}] '{kw}' 건너뜀 — {why}")
                        skipped.append((cafe["name"], kw, why))
                        continue
                    if kw_since != since:
                        log(f"  [{cafe['name']}] '{kw}' — {why}")
                # 🔴 카페 검색은 **약 100페이지(1,500건)에서 끊긴다.** 그 너머 페이지는
                #    1페이지 내용을 되돌려준다(실측 2026-08-23: 110쪽부터 글번호가 1쪽과 동일).
                #    URL 로는 기간·범위를 못 준다 — 「1년」·「제목만」은 주소에 실리지 않는
                #    SPA 내부 상태다(period·dateFrom·sd·ta 전부 무시된다).
                #    유일한 우회로가 **게시판 분할**이다. 게시판마다 상한이 새로 적용된다.
                menus = cafe.get("menus") or [{"id": "0", "name": "전체"}]
                rows, cov = [], {"완결": True, "도달": None, "사유": ""}
                for mn in menus:
                    mr, mc = search(cafe, clubid, kw, cfg.get("pages", 3 if not since else 30),
                                    raw, kw_since, str(mn.get("id", "0")), mn.get("name", ""))
                    if len(menus) > 1:
                        log(f"    · {mn.get('name','')} → {len(mr)}건"
                            + (f"  ⚠️ {mc['사유']}" if not mc["완결"] else ""))
                    rows += mr
                    if not mc["완결"]:
                        cov["완결"] = False
                        cov["사유"] = (cov["사유"] + f" / {mn.get('name','')}: {mc['사유']}").strip(" /")
                log(f"  [{cafe['name']}] '{kw}' → {len(rows)}건 (게시판 {len(menus)}곳)")
                covs[(cafe["id"], kw)] = (cov, kw_since)
                found += rows
        # 같은 글이 여러 키워드에 걸린다. 키워드는 모아서 한 칸에 적는다
        by = {}
        for r in found:
            k = (r["clubid"], r["글번호"])
            if k in by:
                kws = set(by[k]["키워드"].split(", ")) | {r["키워드"]}
                by[k]["키워드"] = ", ".join(sorted(kws))
            else:
                by[k] = r
        found = [relevance(classify(r, cfg.get("classify")), cfg.get("relevance")) for r in by.values()]
        json.dump(found, open(os.path.join(raw, "search.json"), "w", encoding="utf-8"),
                  ensure_ascii=False, indent=1)
        for r in found:
            r["수집일"] = today()
        arts, added = merge(arts, found, lambda x: (x["clubid"], x["글번호"]))
        write_jsonl(art_path, arts)
        for cafe in cfg["cafes"]:
            for kw in cfg["keywords"]:
                if (cafe["id"], kw) not in covs:
                    continue                      # 이번엔 받을 게 없어 건너뛴 조합
                cov, kw_since = covs[(cafe["id"], kw)]
                ledger.append(base, {"대상": f"cafe:{cafe['id']}", "키워드": kw,
                                     "시작": str(kw_since) if kw_since else "전체",
                                     "끝": today(),
                                     "글": sum(1 for r in found if kw in r.get("키워드", "")),
                                     "완결": cov["완결"], "사유": cov["사유"]})
        hi = sum(1 for r in found if r.get("관련성") == "높음")
        log(f"검색 결과 {len(found)}건 (중복 제거 후) · 신규 {added}건 · 관련성 높음 {hi}건 / 미확인 {len(found)-hi}건")

    if stage in ("all", "visit"):
        preflight()
        # 방문 완료를 '댓글이 있는가'로 판정하면 댓글 0개 글을 매번 다시 방문한다
        # 반복해서 실패하는 글이 있다. 삭제됐거나 권한이 걸린 개별 글이다.
        # (실측 2026-08-23: 1,070건 중 106건이 그랬고 92%가 6개월 전 글이었다.
        #  같은 실행에서 최근 글은 정상 수집됐으니 소프트블록이 아니다.)
        # 매 실행마다 다시 두드리면 네이버 부담만 늘고 회로차단기가 헛돈다.
        max_try = cfg.get("maxVisitTry", 2)
        todo = [a for a in arts if a.get("링크") and not a.get("방문일")
                and a.get("방문시도", 0) < max_try
                and (cfg.get("visitAll") or a.get("관련성") != "미확인")]
        give_up = [a for a in arts if not a.get("방문일") and a.get("방문시도", 0) >= max_try]
        if give_up:
            log(f"  접근 불가로 제외 {len(give_up)}건 (삭제·권한 글로 보임 — {max_try}회 실패). "
                f"다시 시도하려면 sources.json 에 maxVisitTry 를 올리세요")
        # 표본 방문 — 증상어 검색처럼 결과가 수천 건이면 전량 방문은 현실적이지 않다.
        # 앞에서 N건만 자르면 최신 구간만 보게 되므로, 글번호(시간 단조증가)로 정렬해 등간격으로 뽑는다.
        sample = cfg.get("samplePerKeyword")
        if sample:
            import collections as _s
            grouped = _s.defaultdict(list)
            for x in todo:
                grouped[x.get("키워드", "")].append(x)
            picked = []
            for kw, rows in grouped.items():
                n = sample.get(kw, sample.get("*", 0)) if isinstance(sample, dict) else int(sample)
                if not n or n >= len(rows):
                    picked += rows
                    continue
                rows.sort(key=lambda x: int(re.sub(r"\D", "", str(x.get("글번호", "0"))) or 0))
                step = len(rows) / n
                picked += [rows[min(len(rows) - 1, int(i * step))] for i in range(n)]
            log("표본 추출 — 키워드별 등간격: " +
                ", ".join(f"{k} {min(len(v), (sample.get(k, sample.get('*', 0)) if isinstance(sample, dict) else int(sample)))}/{len(v)}"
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
        # visitAll 이면 '미확인'도 방문한다. 그런데 로그는 늘 '제외했다'고 찍고 있었다 —
        # 실제 동작과 다른 로그는 멀쩡한 실행을 고장으로 보이게 만든다.
        skip_low = 0 if cfg.get("visitAll") else sum(1 for a in arts if a.get("관련성") == "미확인")
        log(f"방문 대상 {len(todo)}건 (이미 받은 글 제외" +
            (f", 관련성 미확인 {skip_low}건 제외 — 전부 보려면 sources.json 에 visitAll:true)"
             if skip_low else ", 미확인 글 포함)" if cfg.get("visitAll") else ")"))
        if todo:
            # 🔴 타임아웃은 건수에 비례해야 한다 (2026-08-25 실측).
            #    1,848건을 한 번에 넘겼더니 고정 1800초에 걸려 죽었고, 30분간 받은 것이
            #    통째로 버려졌다 — 호출 하나가 실패하면 결과 파일을 못 읽기 때문이다.
            #    글당 6초(실측)에 넉넉히 2배를 잡고, 최소 30분은 보장한다.
            vt = max(1800, len(todo) * 12 + 300)
            r = crawler("visit", {"urls": [a["링크"] for a in todo], "outDir": raw,
                                  "wait": 2500, "delay": [1200, 2400]}, timeout=vt)
            va = json.load(open(r["files"]["articles"], encoding="utf-8"))
            vc = json.load(open(r["files"]["comments"], encoding="utf-8"))
            # 🔴 요청한 링크와 돌아온 글번호가 어긋나는 일이 있다 (2026-08-25 실측).
            #    업체가 같은 글을 두 번 올리면 검색 결과 한 행에 A 의 글번호와 B 의 링크가
            #    섞여 들어온다. 링크로 방문하니 엔진은 B 를 정상으로 돌려주는데 정본의
            #    기본키는 A 라 어디에도 안 붙고 조용히 사라졌다 — 그런데도 로그는
            #    '읽기 실패 0건' 이었다. 45건 중 1건이 그렇게 샜다.
            #    링크는 우리가 지정한 값이니 링크를 기준으로 번호를 정본에 맞춘다.
            asked_by_link = {a.get("링크"): a for a in todo if a.get("링크")}
            remap = {}
            for v in va:
                want = asked_by_link.get(v.get("링크"))
                if want and str(v.get("글번호")) != str(want.get("글번호")):
                    remap[str(v.get("글번호"))] = str(want.get("글번호"))
                    v["글번호"] = want["글번호"]
            for c in vc:
                if str(c.get("글번호")) in remap:
                    c["글번호"] = remap[str(c.get("글번호"))]
            meta = {a["글번호"]: a for a in arts}
            for a in va:
                m = meta.get(a["글번호"], {})
                a.update({k: v for k, v in m.items() if k in ("카페", "카페ID", "clubid", "키워드", "수집일")})
                classify(a, cfg.get("classify"))
            for c in vc:
                m = meta.get(c["글번호"], {})
                c.update({k: m.get(k, "") for k in ("카페", "clubid")})
                for col in (cfg.get("classify") or {}):
                    if not col.startswith("_"):
                        c[col] = m.get(col, "")
            for a in va:
                if a.get("상태") == "정상":
                    a["방문일"] = str(today())
            # 실패한 글은 방문일을 남기지 않되, 시도 횟수는 센다.
            # 🔴 '받아온 글번호' 로 세면 안 된다 — 위처럼 번호가 어긋나면 요청한 글은
            #    영영 안 세어져 회로차단기(maxVisitTry)가 돌지 않고 매번 다시 두드린다.
            #    우리가 요청한 글번호로 센다.
            asked = {a["글번호"] for a in todo}
            got = {a["글번호"] for a in va}
            unreturned = asked - got
            for a in arts:
                if a["글번호"] in asked and not a.get("방문일"):
                    a["방문시도"] = a.get("방문시도", 0) + 1
            good = [a for a in va if a.get("상태") == "정상"]
            dropped = len(va) - len(good)
            arts, _ = merge(arts, good, lambda x: (x.get("clubid", ""), x["글번호"]))
            cmts, addc = merge(cmts, vc, lambda x: (x["글번호"], x["댓글순번"]))
            # 🔴 누가 말했는지 모르면 무엇을 말했는지도 못 읽는다.
            #    (2026-08-23: 경쟁 시공업체의 영업 화법을 소비자 증언으로 보고서에 인용한 사고)
            sp = speaker.classify_speakers(cmts, brand_hint=cfg.get("competitorPattern"))
            speaker.apply(cmts, sp)
            write_jsonl(art_path, arts)
            write_jsonl(cmt_path, cmts)
            log(f"댓글 신규 {addc}건 · 읽기 실패 {len(r.get('skipped', []))}건"
                + (f" · 빈 응답으로 정본 제외 {dropped}건" if dropped else "")
                + (f" · 글번호 어긋나 링크 기준으로 맞춤 {len(remap)}건" if remap else "")
                + (f" · 요청했으나 안 돌아옴 {len(unreturned)}건" if unreturned else ""))
            if unreturned:
                log("  ⚠️ 요청했으나 그 번호로 돌아오지 않은 글: "
                    + ", ".join(sorted(unreturned)[:10]))
            if r.get("skipped"):
                log("  ⚠️ 읽지 못한 글: " + ", ".join(s["글번호"] for s in r["skipped"][:10]))

    if stage in ("all", "views"):
        # 분류 규칙이 바뀌었을 수 있으니 라벨을 다시 입힌다 (사람이 손댄 행은 건드리지 않는다)
        label_cols = [c for c in (cfg.get("classify") or {}) if not c.startswith("_")]
        label_cols += [c for m in (cfg.get("classify") or {}).get("_연도별", {}) for c in [m]]
        cmt_text = {}
        for c in cmts:
            cmt_text.setdefault(c.get("글번호"), []).append(c.get("내용", "") or "")
        for a in arts:
            if a.get("수동수정") == "Y":
                continue
            for c in label_cols:
                a.pop(c, None)
            classify(a, cfg.get("classify"))
            relevance(a, cfg.get("relevance"), " ".join(cmt_text.get(a.get("글번호"), "")))
        meta = {a["글번호"]: a for a in arts}
        for c in cmts:
            m = meta.get(c["글번호"])
            if m and c.get("수동수정") != "Y":
                for col in label_cols:
                    c[col] = m.get(col, "")
        write_jsonl(art_path, arts)
        write_jsonl(cmt_path, cmts)
        res = build_views(base, cfg, arts, cmts)
        import collections as _c
        stats = {"글": len(arts), "댓글": len(cmts),
                 "관련성": dict(_c.Counter(a.get("관련성", "") for a in arts).most_common()),
                 "방문완료": sum(1 for a in arts if a.get("방문일")),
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

    print(json.dumps({"ok": True, "base": base, "articles": len(arts), "comments": len(cmts),
                      "미방문": sum(1 for a in arts if a.get("링크") and not a.get("방문일")
                                   and a.get("관련성") != "미확인"),
                      "대장": ledger.summarize(base)}, ensure_ascii=False))

if __name__ == "__main__":
    main()
