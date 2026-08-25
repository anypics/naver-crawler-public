---
name: browser-crawler
description: 사용자가 쓰는 진짜 크롬 세션에 CDP(9222)로 붙어서, 로그인이 필요하거나 차단이 심한 사이트(네이버 카페·블로그·쇼핑·뉴스·경쟁사 페이지)의 화면을 사람처럼 읽어 엑셀/CSV/JSON 으로 정리하는 스킬. 헤드리스 브라우저를 새로 띄우지 않으므로 안티봇에 걸릴 이유 자체가 없다. 트리거 — "네이버 카페 글 목록 뽑아줘", "로그인해야 보이는 페이지 긁어줘", "카페/블로그 글 제목·작성자·날짜 엑셀로", "크롬 세션 그대로 크롤링", "차단되는 사이트 수집", "browser-crawler", "세션 연동 크롤러". 공개 웹 검색·기사 읽기는 이 스킬이 아니라 WebFetch·insane-search 를 쓴다.
allowed-tools: Bash, Read, Write, AskUserQuestion
---

# Session-Attached Semantic Crawler

**철학** — 차단을 우회하려 애쓰지 않는다. 사용자가 평소 쓰는 크롬(로그인 세션·수년 치 쿠키·실제 지문)에 그대로 붙어서 읽는다. 그러면 차단당할 이유가 없다.
**파싱 원칙** — `div.item > span.price` 같은 CSS 선택자에 기대지 않는다. 스크립트는 **화면에 보이는 생 텍스트**를 통째로 떠 오고, 구조화는 **너(Claude)가 읽어서** 한다. 그래서 사이트 구조가 바뀌어도 안 깨진다.

## 위치

```
~/.claude/skills/browser-crawler/
├── crawler.js        # CDP 연결·수집·저장 (Node)
├── chrome-debug.sh   # 디버깅 모드 크롬 실행 (macOS)
├── package.json
└── node_modules/
```
아래 표기 `$S` = `~/.claude/skills/browser-crawler`

## 실행 순서 (이 순서를 지킨다)

### 0) 점검
```bash
node $S/crawler.js doctor
```
`cdpPort.open: false` 면 1번으로.
`logins.naver: false` 면 **로그인부터** 시킨다 — 회원 전용 카페 글은 로그인 없이는 본문·댓글이 통째로 안 보인다. 45개 돌려보고 나서 알면 늦다.

### 1) 크롬을 디버깅 모드로 연다
```bash
node $S/crawler.js open '{"url":"https://www.naver.com"}'
```
- 전용 프로필 `~/ChromeDebug` 로 새 창이 뜬다. **Chrome 136+ 는 기본 프로필로 원격 디버깅을 거부**하기 때문에 전용 프로필이 필수다.
- 그 창에서 **사용자가 직접 한 번 로그인**한다. 이후로는 세션이 계속 유지되므로 다시 로그인할 필요가 없다.
- 이미 열려 있으면 `already: true` 만 돌려주고 아무것도 건드리지 않는다.

### 2) 수집(harvest) — 화면 원문을 파일로 뜬다
```bash
node $S/crawler.js harvest '{
  "url": "https://cafe.naver.com/xxx",
  "pages": 3,
  "next": {"text": "다음"},
  "screenshot": true,
  "outDir": "~/projects/active/<프로젝트>/crawl"
}'
```
설정 키

| 키 | 뜻 | 기본값 |
|---|---|---|
| `url` | 시작 주소 (필수) | — |
| `pages` | 몇 페이지까지 | `1` |
| `next` | 다음 페이지 방법 — `{"text":"다음"}` · `{"selector":"a.next"}` · `{"urlTemplate":"...&page={n}","start":1}` | 없음 |
| `scroll` | 점진적 스크롤 여부 | `true` |
| `wait` | 스크롤 후 추가 대기(ms) | `2000` |
| `delay` | 페이지 사이 랜덤 지연 `[최소,최대]`ms | `[1500,3500]` |
| `html` | 정리된 HTML 도 저장 | `false` |
| `screenshot` / `fullPage` | 화면 캡처 | `false` |
| `maxChars` | 페이지당 텍스트 상한 | `200000` |
| `outDir` | 저장 폴더 | `$TMPDIR/browser-crawler` |
| `keepTab` | 끝나고 탭을 남길지 | `false` |

산출물: `<outDir>/harvest-<시각>/page-01.txt` · `page-01.links.json` · (`.tables.json` · `.html` · `.png`) · `manifest.json`
표준출력에는 페이지별 요약 + `preview` 600자가 JSON 으로 나온다.

### 2-1) 액션 — 검색창 입력·클릭·더보기가 필요할 때

주소만으로 안 되는 화면(사이트 안 검색, 탭 전환, "더보기" 버튼)은 `actions` 로 사람처럼 조작한 뒤 수집한다.

```bash
node $S/crawler.js harvest @/tmp/cfg.json
```
```json
{
  "url": "https://cafe.naver.com/gosnc",
  "actions": [
    {"do": "wait", "ms": 3000},
    {"do": "type", "target": "input#topLayerQueryInput", "text": "검색어", "enter": true},
    {"do": "wait", "ms": 4000}
  ],
  "pages": 3,
  "next": {"urlTemplate": "...&page={n}"},
  "outDir": "~/projects/active/<프로젝트>/crawl"
}
```

| `do` | 뜻 | 함께 쓰는 키 |
|---|---|---|
| `goto` | 주소 이동 (`url` 없이 액션만으로 시작해도 된다) | `url` |
| `click` / `hover` | 누르기 / 올려놓기 | `target` |
| `type` | 한 글자씩 사람처럼 입력 | `target` · `text` · `enter`(입력 후 엔터) · `clear`(기본 true) |
| `press` | 키 입력 | `key` (기본 `Enter`) |
| `select` | 드롭다운 선택 | `target` · `value` |
| `waitFor` | 요소가 나타날 때까지 대기 | `target` · `timeout` |
| `wait` | 그냥 기다리기 | `ms` |
| `scroll` | 인간형 스크롤 1회 | — |

- `target` 은 **CSS 선택자 문자열**이거나, 앞에 `text:` 를 붙여 화면 글자로 찾는다(`"text:다음"`). 객체로 `{"placeholder":"검색"}` · `{"role":"link","name":"다음"}` · `{"label":"제목"}` 도 된다.
- **iframe 안까지 뒤진다.** 그리고 여러 개가 걸리면 **눈에 보이는 것**을 고른다(숨은 검색창을 잡는 사고 방지).
- 모든 단계는 `after` 로 뒤 여유를 줄 수 있고, `optional: true` 면 실패해도 건너뛴다.
- 실패하면 그 자리에서 멈추고 **어느 단계에서 왜 실패했는지** `actions` 로그로 알려준다.
- 페이지마다 반복할 조작(더보기 클릭 등)은 `actions` 말고 **`pageActions`** 에 넣는다.

**주소를 모를 때 쓰는 방법** — 사이트 검색창에 직접 입력하고, 출력의 `actions[].url` 에 찍힌 **바뀐 주소를 그대로 `urlTemplate` 로 재활용**한다. 파라미터를 추측하는 것보다 빠르고 정확하다.

### 2-2) 방문(visit) — 글 본문과 **댓글**을 가져온다

목록에서 얻은 링크들을 하나씩 들어가 **본문 + 댓글**을 구조화해 뽑는다. 목록만으로는 알 수 없는 "사람들이 뭐라고 했는지"가 여기 있다.

```bash
node $S/crawler.js visit @/tmp/visit.json
```
```json
{
  "urls": ["https://cafe.naver.com/f-e/cafes/10447428/articles/167452"],
  "urlsFile": "~/…/rows.json",
  "outDir": "~/projects/active/<프로젝트>/crawl",
  "wait": 2500,
  "delay": [1200, 2400],
  "limit": 0
}
```

| 키 | 뜻 | 기본값 |
|---|---|---|
| `urls` | 방문할 주소 배열 | — |
| `urlsFile` | 주소가 든 JSON 파일. 배열이거나 `{rows:[{링크:…}]}` 형태(= `save` 에 넘기던 그 파일) | — |
| `comments` | 댓글 수집 | `true` |
| `body` | 본문 전문 포함 | `true` |
| `expand` | "이전 댓글 더보기" 자동 클릭 | `true` |
| `retries` | 본문이 비었을 때 더 기다렸다 다시 볼 횟수 | `1` |
| `limit` | 앞에서 N개만 (시험용) | 전부 |
| `delay` | 글 사이 랜덤 지연 | `[1500,3500]` |

산출물 — `<outDir>/visit-<시각>/`
- `articles.json` — 글번호 · 상태 · 제목 · 작성자 · 작성일 · 조회수 · 댓글수 · 링크 · 본문
- `comments.json` — **댓글 한 줄이 한 행**: 글번호 · 글제목 · 글작성일 · 댓글순번 · 대댓글 · 작성자 · 내용 · 작성일 · 글쓴이 · 링크
- `manifest.json` — 요청/읽힘/댓글 수, `skipped`(읽지 못한 글과 이유)

**이 두 파일은 이미 표 형태라 `save` 에 그대로 넘기면 된다.** 다시 파싱하지 않는다.

🛑 **`skipped` 를 반드시 보고한다.** 회원 전용 글은 비로그인이면 본문 iframe 이 아예 안 뜨고, 그때 `상태` 열이 `읽기 실패(로그인 필요?)` 로 찍힌다. 조용히 빈 행으로 넘어가면 "댓글이 없는 글"과 구분되지 않는다.

**한 파일에 여러 시트로 저장** — 글 목록과 댓글을 한 엑셀에 담을 때:
```json
{ "outputPath": "~/Downloads/결과.xlsx",
  "sheets": [ {"name": "글", "rows": [...]}, {"name": "댓글", "rows": [...]} ] }
```

### 3) 구조화 — **너가 읽고 매핑한다**
`page-NN.txt`(필요하면 `.links.json`, 스크린샷)를 읽고, 사용자가 말한 스키마(제목·작성자·작성일·조회수·가격 등)에 맞춰 행 배열을 만든다.
- 텍스트가 크면 `Read` 의 `offset`/`limit` 로 나눠 읽는다. 통째로 밀어 넣지 않는다.
- **없는 값을 지어내지 않는다.** 화면에 없으면 빈 칸으로 둔다.
- 링크가 필요한 항목(글 URL 등)은 `links.json` 에서 제목으로 맞춰 붙인다.

### 4) 저장(save)
행이 많으므로 **인라인 JSON 대신 파일로 넘긴다.**
```bash
cat > /tmp/rows.json <<'EOF'
{ "rows": [{"제목":"...","작성자":"...","작성일":"2026-08-22","링크":"https://..."}],
  "columns": ["제목","작성자","작성일","링크"],
  "outputPath": "~/projects/active/<프로젝트>/cafe.xlsx",
  "sheetName": "카페글" }
EOF
node $S/crawler.js save @/tmp/rows.json
```
`format` 은 `xlsx`(기본) · `csv`(엑셀용 BOM 포함) · `json`. 열 너비는 한글 폭을 감안해 자동으로 맞춰지고 첫 행에는 필터가 걸린다.

### 5) 보고
행 수 · 열 · 저장 경로 · 못 채운 칸을 요약해 알린다. 페이지 이동에 실패했으면 `manifest.json` 의 `note` 를 그대로 전한다.

## 지켜야 할 것

- 🛑 **사용자가 보던 탭을 건드리지 않는다.** 항상 새 탭을 열고, 끝나면 그 탭만 닫는다. 크롬 창 자체는 절대 닫지 않는다.
- 🛑 포트가 안 열려 있으면 **몰래 재기동하지 말고** 1번 명령을 안내한다. 강제 재기동은 로그인 세션을 날린다.
- 🛑 로그인·캡차·본인확인은 **사용자가 직접** 한다. 화면에 캡차가 뜨면 멈추고 알린다.
- 🔒 수집물은 개인 보관용이다. 회원 명단·연락처 등 개인정보는 요청된 산출물 밖으로 옮기지 않는다.
- 페이지 수가 많으면(10+) 먼저 1페이지만 떠서 스키마를 확정한 뒤 전체를 돌린다.

## 댓글 추출에 대해

`visit` 의 댓글 추출은 **이 스킬에서 유일하게 선택자에 의존하는 곳**이다(`li.CommentItem` · `.comment_nickname` · `.text_comment` · `.comment_info_date`). 댓글은 "누가·언제·무슨 말"이 행으로 떨어져야 쓸모가 있는데, 통짜 텍스트로 뽑으면 결국 사람이 다시 갈라야 하기 때문이다. 네이버 카페가 구조를 바꾸면 `crawler.js` 의 `COMMENT_FN` 상수만 고치면 된다. 다른 사이트에서는 `null` 을 돌려주고 본문 텍스트로 떨어진다.

## 사용 예시

- "네이버 카페 [주소] 글 제목·작성자·작성일 3페이지까지 모아서 cafe.xlsx 로 저장해 줘"
- "로그인해야 보이는 이 페이지 표 그대로 엑셀로 떠 줘"
- "쇼핑 검색 결과 상품명·가격·판매처 5페이지 수집해서 csv 로"

## 네이버 카페 실전 메모 (2026-08 실측)

카페는 **신형 프론트엔드(`/f-e/...`)로 넘어갔다.** 구형 주소는 대부분 빈 화면이나 404 를 준다.

| 하려는 것 | 주소 | 비고 |
|---|---|---|
| 카페 메인 | `https://cafe.naver.com/<카페ID>` | 여기서 `clubid` 를 얻는다 |
| 전체글 목록 | `https://cafe.naver.com/f-e/cafes/<clubid>/menus/0?viewType=L&page={n}` | 구형 `ArticleList.nhn` 은 여기로 리다이렉트됨 |
| 카페 내 검색 | `https://cafe.naver.com/f-e/cafes/<clubid>/menus/0?viewType=L&ta=ARTICLE_COMMENT&page={n}&q=<URL인코딩 검색어>` | ⚠️ 구형 `ArticleSearchList.nhn` 은 **빈 화면**을 준다 |
| 특정 게시판 | 위 주소의 `menus/0` 에서 `0` 을 게시판 menuid 로 바꾼다 | menuid 는 좌측 메뉴 링크에서 확인 |
| 글 본문 | `https://cafe.naver.com/f-e/cafes/<clubid>/articles/<articleid>` | 목록의 링크가 이 형태다 |

- `ta=ARTICLE_COMMENT` 는 **글+댓글** 검색이다. 제목만 찾으려면 카페 검색창에서 옵션을 바꾼 뒤 주소창을 그대로 복사해 쓴다.
- **clubid 를 모를 때** — 카페 메인을 `harvest` 한 뒤 `page-01.links.json` 에서 `/f-e/cafes/(\d+)/` 를 찾으면 나온다.
- **검색 주소를 모를 때** — 추측하지 말고 `actions` 로 카페 검색창(`input#topLayerQueryInput`)에 직접 입력한다. 출력의 `actions[].url` 에 찍힌 주소를 `urlTemplate` 로 재활용하면 된다. 신형 파라미터가 계속 바뀐다.

**본문은 iframe 안에 있다.** `harvest` 는 프레임을 모두 훑으므로 `frames: 2` 로 나오면 정상이다. `frames: 1` 이고 텍스트가 짧으면 주소가 틀린 것이다.

**목록 표는 `page-NN.tables.json` 에 이미 잡혀 있다.** 머리글은 `['제목','작성자','작성일','조회수']`(검색 결과는 첫 열이 글번호). 텍스트 파일을 눈으로 파싱하지 말고 이 표를 쓴다. 다만 화면 부스러기가 붙어 있으니 정제한다.

| 원본 셀 | 정제 |
|---|---|
| `제목 댓글수 [23]` · `... 새 게시글 있음` | 제목에서 떼어내 `댓글수` 열로 |
| `윤슬Yunseul 멤버등급 : 신입회원` | `작성자` / `등급` 두 열로 분리 |
| 작성일이 `16:29` | **오늘 글**이다. `2026.08.19.` 형식과 섞여 나온다 |
| 조회수 `2.1만` | 1만 이상은 축약된다. 정확한 값이 필요하면 글을 열어야 한다 |

**링크 붙이기** — `page-NN.links.json` 에서 `/articles/` 가 든 항목만 고르고, `댓글수 [n]` 으로 시작하는 링크는 버린다(같은 글의 댓글 앵커다). 제목의 공백을 제거해 앞 15자로 맞추면 매칭률이 100% 에 가깝다.

**로그인 여부로 결과가 달라진다.** 비로그인은 페이지당 15건, 로그인은 50건이고 회원공개 글이 추가로 보인다. 건수가 적게 나오면 `crawler.js doctor` 의 `logins.naver` 를 먼저 본다.

**회원 전용 글은 비로그인이면 본문 iframe 이 아예 안 뜬다.** 화면에는 카페 껍데기와 「카페 가입하기」 버튼만 남는다(2026-08 실측 — 대기를 8초로 늘려도 같다. 로딩이 아니라 권한 문제다). `visit` 이 `상태: 읽기 실패(로그인 필요?)` 로 찍으면 대기 시간을 늘리지 말고 **로그인·카페 가입 여부**를 확인한다.

⚠️ **프레임 고르기 함정** — 카페 글 페이지는 메인 프레임도 `.count` 같은 선택자에 **엉뚱한 값**(예: `1`)을 물려준다. "값이 하나라도 있으면 그 프레임"으로 고르면 껍데기를 집고 본문 iframe 을 놓친다. `evalAnyFrame` 은 그래서 **쓸 만한 결과인지 판정하는 함수를 받는다**(글은 `제목 또는 본문`이 있어야 인정).

## 막힐 때

| 증상 | 원인·처방 |
|---|---|
| `CDP_PORT_CLOSED` | 크롬이 디버깅 모드가 아님 → `crawler.js open` 또는 `bash $S/chrome-debug.sh` |
| 포트는 열렸는데 로그인 안 된 상태 | `~/ChromeDebug` 는 **별도 프로필**이다. 그 창에서 한 번 로그인한다 |
| 텍스트가 거의 안 잡힘 | 본문이 iframe 안(네이버 카페 구버전)이면 이미 프레임까지 훑는다. 그래도 비면 `"screenshot": true` 로 눈으로 확인 |
| 다음 페이지로 안 넘어감 | `next` 를 `urlTemplate` 방식으로 바꾼다(주소창의 페이지 파라미터를 그대로 쓴다) |
| 액션이 `대상을 찾지 못했습니다` | 선택자가 틀렸거나 아직 안 뜬 것이다. 앞에 `{"do":"wait","ms":3000}` 를 넣거나 `text:` 방식으로 바꾼다 |
| 다음 페이지가 `이동하지 못해 멈췄습니다` | 그 사이트에 "다음" 글자가 없을 수 있다(번호만 있는 경우). `urlTemplate` 로 바꾼다 |
| "다음"을 눌렀는데 10페이지씩 건너뜀 | 네이버 금융처럼 "다음"이 **묶음 이동**인 사이트다. `urlTemplate` 로 한 장씩 넘긴다 |
| `visit` 결과에 `상태: 읽기 실패` 가 많음 | 대기 시간 문제가 아니다. `doctor` 로 `logins.naver` 확인 → 로그인·카페 가입 |
| 제목은 비었는데 댓글은 나옴 | 프레임을 잘못 고른 것. `evalAnyFrame` 판정 함수를 확인한다 |
| `DEPENDENCY_MISSING` | `cd $S && npm install` |
