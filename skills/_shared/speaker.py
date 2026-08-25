"""
발화자 유형 분리 — 누가 말했는지 모르면 무엇을 말했는지도 못 읽는다.

2026-08-23 사고: "○○가 강하다고 하면 거짓말입니다" 를 소비자의 내구성 열위 증언으로
보고서에 인용했는데, 작성자가 `○○대장ㅣ업체` 꼴의 닉네임 — 경쟁 제품을 파는 시공업체였다.
(닉네임은 실제 값 대신 형태만 적는다. 이 도구의 규칙을 코드 주석이 먼저 지킨다)
같은 계정이 "A브랜드 특정제품", "B브랜드" 을 반복 추천한다.
내구성 언급 34건 중 16건(47%)이 업체 신호 닉네임이었다.

닉네임만으로는 부족하므로(업자가 늘 밝히지 않는다) 세 축을 함께 본다.
확정이 아니라 **의심 등급**을 매기고, 판단은 사람이 한다.
"""
import re
from collections import Counter

# 닉네임에 직접 드러나는 신호
NICK_BIZ = re.compile(r"업체|시공|목수|공사|인테리어|대장|마루쟁이|본사|대리점|쇼룸|디자인|스튜디오"
                      r"|마루$|마루[ㅣ|·\s]|^.{0,6}마루")
# 본문·댓글에 드러나는 영업 신호
TEXT_BIZ = re.compile(r"견적|상담|문의주|연락주|카톡|카카오톡\s*채널|쪽지주|010[-\s]?\d{3,4}[-\s]?\d{4}"
                      r"|무료\s*방문|현장\s*방문|시공\s*가능|저희\s*(?:가|는|업체|팀)|본사에\s*전화")
AD_TEXT = re.compile(r"협찬|제공받|원고료|소정의|체험단|파트너스|제휴\s*활동|수수료를\s*받")

def classify_speakers(comments, key="작성자", text="내용",
                      heavy=10, brand_hint=None):
    """
    댓글 목록에서 작성자별 유형을 판정해 {작성자: {유형, 근거, 댓글수}} 를 돌려준다.

    heavy      — 이 수 이상 댓글을 달면 '다작'으로 본다 (일반 소비자는 한두 스레드에 머문다)
    brand_hint — 이 브랜드를 파는 사람인지 볼 때 쓰는 경쟁사 정규식 (선택)
    """
    cnt = Counter(c.get(key, "") for c in comments)
    by = {}
    for name, n in cnt.items():
        if not name:
            continue
        rows = [c for c in comments if c.get(key) == name]
        blob = " ".join(c.get(text, "") for c in rows)
        reasons = []
        if NICK_BIZ.search(name):
            reasons.append("닉네임에 업체 표시")
        if TEXT_BIZ.search(blob):
            reasons.append("영업 문구·연락처")
        if AD_TEXT.search(blob):
            reasons.append("협찬·제휴 고지")
        if n >= heavy:
            reasons.append(f"다작 {n}건")
        if brand_hint and len(re.findall(brand_hint, blob)) >= 3:
            reasons.append("경쟁 브랜드 반복 언급")

        if not reasons:
            kind = "일반"
        elif "닉네임에 업체 표시" in reasons or "영업 문구·연락처" in reasons:
            kind = "업체"
        elif "협찬·제휴 고지" in reasons:
            kind = "협찬·스팸"
        else:
            kind = "업체 의심"
        by[name] = {"유형": kind, "근거": " · ".join(reasons), "댓글수": n}
    return by

def apply(comments, speakers, key="작성자"):
    """판정 결과를 각 댓글에 붙인다."""
    for c in comments:
        s = speakers.get(c.get(key, ""), {})
        c["발화자유형"] = s.get("유형", "일반")
        if s.get("근거"):
            c["발화자근거"] = s["근거"]
    return comments

def summary(speakers, comments):
    """유형별 발화자 수·댓글 수. 보고 시 이 표를 반드시 함께 낸다."""
    out = {}
    for name, s in speakers.items():
        k = s["유형"]
        d = out.setdefault(k, {"발화자": 0, "댓글": 0})
        d["발화자"] += 1
        d["댓글"] += s["댓글수"]
    return out

# ---------------------------------------------------------------- 업자 추정 순위

def vendor_ranking(comments, articles, brand_pattern=None, top=30):
    """
    "카페를 돌아다니며 남의 글에 답글 다는 사람" 을 뽑는다.

    🔴 댓글 수로 줄을 세우면 안 된다. 실측(2026-08-23, 셀프인테리어 카페):
       1위 '뜨용' 은 댓글 128건이었지만 **자기 후기 글 5개에 달린 질문에 답한 글쓴이**였다.
       업자로 오인하면 형·대표에게 잘못된 경쟁자 명단을 주게 된다.

    업자의 진짜 표식은 **넓이(breadth)** 다 — 남의 글 여러 개에 나타난다.
      · 참여글 수         ← 가장 강한 신호
      · 남의 글 비율      ← 자기 글에만 답하면 소비자다
      · 브랜드 언급 종수  ← 여러 브랜드를 비교·평가하면 파는 쪽이다
      · 영업 문구·닉네임  ← 기존 5축 판정
    """
    import collections
    author = {a.get("글번호"): a.get("작성자", "") for a in articles}
    prof = collections.defaultdict(lambda: {
        "댓글": 0, "글": set(), "남의글": 0, "글자": 0, "브랜드": collections.Counter()})
    for c in comments:
        n = c.get("작성자") or "?"
        d = prof[n]
        d["댓글"] += 1
        d["글"].add(c.get("글번호"))
        d["글자"] += len(c.get("내용", "") or "")
        if author.get(c.get("글번호")) != n:
            d["남의글"] += 1
        if brand_pattern:
            for b, pat in brand_pattern.items():
                if re.search(pat, c.get("내용", "") or ""):
                    d["브랜드"][b] += 1
    # 넓이만으로는 '아는 게 많은 소비자' 와 업자가 안 갈린다.
    # 실측: 어느 계정 은 24개 글에 댓글을 달았지만 전부 "저희집은 B브랜드으로 깔았는데" —
    # 자기 집 이야기다. 업자는 남의 집을 판정한다.
    MINE = re.compile(r"저희\s*집|우리\s*집|제\s*집|저희는|깔았는데|시공했는데|살고\s*있|이사\s*[와오]|입주했")
    TRADE = re.compile(r"하시면\s*됩니다|하셔야|방문해\s*보|문의\s*주|상담|견적|평당|자재비|시공팀|현장에서|"
                       r"저희\s*업체|대리점|기사님이|작업하시|보수\s*가능|출장")
    mine = collections.Counter(); trade = collections.Counter()
    for c in comments:
        n = c.get("작성자") or "?"
        t = c.get("내용", "") or ""
        if MINE.search(t):
            mine[n] += 1
        if TRADE.search(t):
            trade[n] += 1

    sp = classify_speakers(comments, brand_hint=None)
    rows = []
    for n, v in prof.items():
        if not n or n == "?":
            continue                       # 닉네임이 안 잡힌 행은 집계에서 뺀다
        glo = len(v["글"])
        if glo < 3:
            continue                       # 글 3개 미만이면 '돌아다닌다'고 볼 수 없다
        타 = v["남의글"] / v["댓글"]
        자기얘기 = mine[n] / v["댓글"]
        업무말 = trade[n] / v["댓글"]
        점수 = glo * 타 * (1 + 0.5 * len(v["브랜드"])) * (1 + 업무말) * (1 - min(0.7, 자기얘기))
        rows.append({
            "닉네임": n, "참여글": glo, "댓글": v["댓글"],
            "남의글비율": round(100 * 타), "평균길이": v["글자"] // max(1, v["댓글"]),
            "브랜드종수": len(v["브랜드"]),
            "브랜드": dict(v["브랜드"].most_common()),
            "자기집%": round(100 * 자기얘기), "업무말%": round(100 * 업무말),
            "5축판정": (sp.get(n) or {}).get("유형", "일반"),
            "근거": (sp.get(n) or {}).get("근거", ""),
            "업자점수": round(점수, 1),
        })
    rows.sort(key=lambda r: -r["업자점수"])
    return rows[:top] if top else rows
