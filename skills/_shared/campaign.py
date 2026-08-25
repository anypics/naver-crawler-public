"""
캠페인 분석 — 업체글을 노이즈가 아니라 **경쟁 인텔리전스**로 읽는다.

업체·대리점 블로그는 광고지만, 바로 그래서 값어치가 있다.
누가 · 언제 · 무슨 제품을 · 어떤 말로 밀고 있는지가 그대로 드러난다.
소비자 반응(무엇을 느끼나)과 시장 활동(무엇을 하고 있나)은 다른 질문이고,
후자의 답은 업체글에만 있다.

쓰는 법:
    import campaign
    rep = campaign.analyze(posts, brands=BRANDS, appeals=APPEALS)
"""
import re, collections
from datetime import date

# 제품 라인·소구점은 브랜드마다 다르므로 호출부에서 넘긴다. 여기 있는 건 기본값.
DEFAULT_APPEALS = {
    "원목·천연": r"원목|천연|자연스러|우드",
    "내구성": r"내구|찍힘|스크래치|긁힘|눌림",
    "친환경·건강": r"친환경|새집증후군|포름알데히드|HB ?마크|무독",
    "시공품질·보증": r"시공\s*품질|A/S|AS|하자보수|보증|무상",
    "생활방수·내수": r"생활방수|내수|방수|물에\s*강",
    "온돌·난방": r"온돌|난방|열전도|바닥난방",
    "가격·프로모션": r"할인|이벤트|특가|프로모션|증정|무료\s*견적",
}
CAMPAIGN_SIGNAL = {
    "신제품·출시": r"신제품|출시|런칭|새로\s*나온|NEW\b|리뉴얼",
    "콜라보": r"콜라보|컬래버|협업|with\s+\w",
    "이벤트·프로모션": r"이벤트|프로모션|특가|할인|증정|사은품",
    "비교 콘텐츠": r"\bvs\b|VS|비교|대결|차이가|어떤\s*게\s*좋",
}


def strip_boilerplate(posts, min_share=0.4, min_len=12):
    """
    업체 블로그는 글마다 같은 푸터를 붙인다.
    (실측: 어느 업체 계정은 66건 전부에 "취급 브랜드 : A사, B사, C사, D사…" 라는
     취급 품목 나열을 넣는다. 이걸 세면 '경쟁 병치 85건' 같은 허수가 나온다.)

    같은 블로그의 글 중 min_share 이상에서 반복되는 줄을 보일러플레이트로 보고 지운다.
    원본은 건드리지 않고 `본문_정제` 필드를 새로 만든다.
    """
    import collections
    by_blog = collections.defaultdict(list)
    for p in posts:
        by_blog[p.get("블로그ID", "")].append(p)

    stripped = 0
    for bid, rows in by_blog.items():
        if len(rows) < 3:
            for p in rows:
                p["본문_정제"] = p.get("본문") or ""
            continue
        cnt = collections.Counter()
        for p in rows:
            for line in set((p.get("본문") or "").split("\n")):
                line = line.strip()
                if len(line) >= min_len:
                    cnt[line] += 1
        boiler = {l for l, n in cnt.items() if n >= len(rows) * min_share}
        for p in rows:
            keep = [l for l in (p.get("본문") or "").split("\n") if l.strip() not in boiler]
            p["본문_정제"] = "\n".join(keep)
            stripped += len(boiler)
    return posts


def fit_date_from_logno(posts_with_date):
    """
    네이버 블로그 글번호(logNo)는 시간에 따라 증가한다.
    작성일을 아는 글로 선형 근사를 만들어, **방문하지 않은 글의 작성월을 추정**한다.
    (실측 2026-08: 413건으로 적합 시 오차 중앙값 1.2일 · 90분위 3일 — 월 단위 집계에 충분)
    본문 방문 없이 경쟁사 캠페인 추이를 보려면 이게 필요하다.
    """
    from datetime import date
    d = [(int(p["글번호"]), date.fromisoformat(p["작성일자"]).toordinal())
         for p in posts_with_date if p.get("작성일자") and str(p.get("글번호", "")).isdigit()]
    if len(d) < 30:
        return None
    xs = [x for x, _ in d]; ys = [y for _, y in d]
    n = len(xs); mx = sum(xs) / n; my = sum(ys) / n
    den = sum((x - mx) ** 2 for x in xs)
    if not den:
        return None
    b = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den
    return {"a": my - b * mx, "b": b}

def estimate_month(logno, fit):
    """글번호 → 'YYYY-MM' 추정. fit 이 없으면 None."""
    from datetime import date
    if not fit or not str(logno).isdigit():
        return None
    o = int(fit["a"] + fit["b"] * int(logno))
    try:
        return date.fromordinal(int(o)).strftime("%Y-%m")
    except (ValueError, OverflowError):
        return None

def month(p, field="작성일자", fit=None):
    d = p.get(field) or ""
    if len(d) >= 7:
        return d[:7]
    return estimate_month(p.get("글번호"), fit) or "?"   # 방문 안 한 글은 글번호로 추정

def _hit(p, pat, body=True):
    # 정제본이 있으면 그것을 쓴다 (푸터·해시태그 반복 제거본)
    src = p.get("본문_정제") if p.get("본문_정제") is not None else (p.get("본문") or "")
    t = p.get("제목", "") + (" " + src if body else "")
    return bool(re.search(pat, t.replace(" ", "")) or re.search(pat, t))

def analyze(posts, brands, appeals=None, products=None, biz_only=True, **kwargs):
    """
    posts    — 글 레코드 목록 (제목·본문·작성일자·블로그ID·글유형)
    brands   — {"A브랜드": r"A\\s*마루", "B브랜드": r"B", ...}
    appeals  — 소구점 정규식 사전 (없으면 기본값)
    products — {"그린165": r"그린\\s*165", ...} 제품 라인
    """
    appeals = appeals or DEFAULT_APPEALS
    rows = [p for p in posts if (not biz_only or p.get("글유형") != "실사용자")]
    strip_boilerplate(rows)   # 업체 푸터가 경쟁 병치로 둔갑하는 것을 막는다

    out = {"대상글수": len(rows)}

    # 1) 브랜드 × 월별 게시량 — 캠페인이 언제 시작·종료했는가
    fit = kwargs.get("fit")
    tl = collections.defaultdict(lambda: collections.Counter())
    for p in rows:
        m = month(p, fit=fit)
        for b, pat in brands.items():
            if _hit(p, pat):
                tl[b][m] += 1
    months = sorted({m for c in tl.values() for m in c if m != "?"})
    out["월별_브랜드_게시량"] = {"월": months,
                              "브랜드": {b: [tl[b].get(m, 0) for m in months] for b in brands}}

    # 2) 발신원 집중도 — 한 업체가 주도하는가, 넓게 퍼졌는가
    conc = {}
    for b, pat in brands.items():
        ids = collections.Counter(p.get("블로그ID", "") for p in rows if _hit(p, pat))
        tot = sum(ids.values())
        top = ids.most_common(5)
        conc[b] = {"총글": tot, "발신 블로그 수": len(ids),
                   "상위3 점유율": round(sum(n for _, n in ids.most_common(3)) / tot * 100) if tot else 0,
                   "상위": [{"블로그ID": k, "글수": n} for k, n in top]}
    out["발신원_집중도"] = conc

    # 3) 소구점 — 브랜드마다 어떤 말로 파는가
    ap = {}
    for b, pat in brands.items():
        sub = [p for p in rows if _hit(p, pat)]
        if not sub:
            continue
        ap[b] = {k: round(sum(1 for p in sub if _hit(p, v)) / len(sub) * 100)
                 for k, v in appeals.items()}
    out["소구점_비중%"] = ap

    # 4) 캠페인 신호 — 신제품·콜라보·이벤트·비교 콘텐츠
    sig = {}
    for k, pat in CAMPAIGN_SIGNAL.items():
        hits = [p for p in rows if _hit(p, pat)]
        sig[k] = {"건수": len(hits),
                  "예": [{"제목": p.get("제목", "")[:60], "블로그ID": p.get("블로그ID", ""),
                          "작성일": p.get("작성일자", "")} for p in hits[:5]]}
    out["캠페인_신호"] = sig

    # 5) 비교 매트릭스 — 한 글에 같이 등장한 브랜드 쌍 (누가 누구와 저울에 오르나)
    pair = collections.Counter()
    for p in rows:
        hit = [b for b, pat in brands.items() if _hit(p, pat)]
        for i in range(len(hit)):
            for j in range(i + 1, len(hit)):
                pair[tuple(sorted((hit[i], hit[j])))] += 1
    out["브랜드_병치"] = [{"쌍": " ↔ ".join(k), "글수": n} for k, n in pair.most_common(12)]

    # 6) 제품 라인 추이
    if products:
        pl = {}
        for k, pat in products.items():
            per = collections.Counter(month(p, fit=fit) for p in rows if _hit(p, pat))
            if sum(per.values()):
                pl[k] = {"총": sum(per.values()), "월별": {m: per.get(m, 0) for m in months}}
        out["제품라인"] = dict(sorted(pl.items(), key=lambda x: -x[1]["총"]))

    return out

def to_sheets(rep, brands):
    """엑셀 시트로 낼 수 있는 표 목록으로 편다."""
    sheets = []
    mm = rep["월별_브랜드_게시량"]
    sheets.append(("브랜드 월별 게시량",
                   [dict({"브랜드": b}, **{m: v for m, v in zip(mm["월"], vals)})
                    for b, vals in mm["브랜드"].items()]))
    sheets.append(("발신원 집중도",
                   [{"브랜드": b, "총글": d["총글"], "발신 블로그": d["발신 블로그 수"],
                     "상위3 점유율%": d["상위3 점유율"],
                     "주도 블로그": ", ".join(f"{x['블로그ID']}({x['글수']})" for x in d["상위"][:3])}
                    for b, d in rep["발신원_집중도"].items()]))
    sheets.append(("소구점 비중",
                   [dict({"브랜드": b}, **v) for b, v in rep["소구점_비중%"].items()]))
    sheets.append(("브랜드 병치", rep["브랜드_병치"]))
    camp = []
    for k, d in rep["캠페인_신호"].items():
        for e in d["예"]:
            camp.append({"신호": k, **e})
    sheets.append(("캠페인 신호", camp))
    return [(n, r) for n, r in sheets if r]

def strip_hashtags(posts, field="본문", out="본문_해시태그제외"):
    """
    해시태그는 **메시지가 아니라 색인용 꼬리표**다. 어휘 분석에 섞으면 브랜드의 화법이 아니라
    태그 세트가 특징어로 잡힌다.

    (2026-08-23 실측: B브랜드 표본의 특징어 상위 12개 중 9개 — 홈데코·온라인집들이·마케터·
     오늘의집·랜선집들이 — 가 전부 정확히 29% 로 같았다. 공식 블로그가 글마다 붙이는 고정
     해시태그 블록이었다. '마케팅 대행사가 템플릿을 대량 배포했다'로 읽을 뻔했다.)

    본문은 지우지 않고 별도 필드로 남긴다 — 태그 자체도 채널 전략의 자료이기 때문이다.
    반환값은 (제거한 글 수, 발견한 해시태그 총 개수).
    """
    tag = re.compile(r"#[0-9A-Za-z가-힣_]+")
    touched = total = 0
    for p in posts:
        src = p.get(field) or ""
        tags = tag.findall(src)
        if tags:
            touched += 1
            total += len(tags)
            p["해시태그"] = " ".join(tags)
        p[out] = tag.sub(" ", src)
    return touched, total
