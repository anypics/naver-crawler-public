"""
층화 가중 — 표본이 고르지 않을 때 비율을 바로잡는다.

표본을 등간격으로 뽑아도 실전에서는 고르지 않게 된다.
(실측 2026-08-23: 청크 방문이 앞에서 잘라 오래된 구간만 받았고, 보충 방문 뒤에도
 2025년 하반기는 방문율 80~100%인데 최근 4개월은 20%로 남았다.)

이 상태에서 "댓글에 무슨 말이 많이 나오나"를 그냥 세면, 실제로는
**과다 표집된 구간의 말**이 많이 나온다. 게시판도 마찬가지다 — '인테리어사진 모음'은
방문율 63%인데 '(업체가 쓴)시공후기'는 17%다. 성격이 전혀 다른 두 게시판을 섞어 세면
비율이 표본 설계를 반영할 뿐 시장을 반영하지 않는다.

그래서 **게시판 × 월** 을 층(stratum)으로 잡고, 각 층의 (전체 ÷ 방문) 을 가중치로 준다.
"""
import re, collections

def _ym(s):
    m = re.match(r"(\d{4})\.(\d{1,2})\.", s or "")
    return f"{m.group(1)}-{int(m.group(2)):02d}" if m else "기타"


def weights(articles, by_month=True):
    """
    글 목록으로 층별 가중치를 만든다. 반환: {글번호: 가중치}
    방문하지 않은 글은 가중치가 없다(0이 아니라 키 자체가 없다).
    """
    def key(a):
        return (a.get("게시판", "?"), _ym(a.get("작성일", "")) if by_month else "")

    total = collections.Counter()
    seen = collections.Counter()
    for a in articles:
        k = key(a)
        total[k] += 1
        if a.get("방문일"):
            seen[k] += 1

    w = {}
    for a in articles:
        if not a.get("방문일"):
            continue
        k = key(a)
        w[a["글번호"]] = total[k] / seen[k] if seen[k] else 0.0
    return w


def summary(articles, by_month=True):
    """층별 표집률을 사람이 읽는 표로. 가중치가 큰 층이 곧 '적게 본 곳'이다."""
    def key(a):
        return (a.get("게시판", "?"), _ym(a.get("작성일", "")) if by_month else "")
    total, seen = collections.Counter(), collections.Counter()
    for a in articles:
        k = key(a); total[k] += 1
        if a.get("방문일"): seen[k] += 1
    rows = []
    for k in sorted(total, key=lambda x: -total[x]):
        rows.append({"게시판": k[0], "월": k[1], "전체": total[k], "방문": seen[k],
                     "표집률": round(100 * seen[k] / total[k]),
                     "가중치": round(total[k] / seen[k], 1) if seen[k] else None})
    return rows


def wcount(items, w, key_fn=lambda x: x.get("글번호"), pred=lambda x: True):
    """가중 집계. 반환: (가중합, 원시건수). 가중치 없는 항목은 버린다."""
    ws = raw = 0.0
    for it in items:
        if not pred(it):
            continue
        g = w.get(key_fn(it))
        if g is None:
            continue
        ws += g; raw += 1
    return ws, int(raw)
