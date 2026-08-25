#!/usr/bin/env node
/**
 * Session-Attached Semantic Crawler — crawler.js
 *
 * 철학: 차단을 우회하지 않는다. 사용자가 평소 쓰는 진짜 크롬(로그인 세션·쿠키·지문 그대로)에
 *       CDP 로 "붙어서" 사람처럼 읽는다. 그래서 차단당할 이유 자체가 없다.
 *
 * 명령
 *   node crawler.js doctor
 *   node crawler.js open    [@config.json | '{json}']
 *   node crawler.js harvest [@config.json | '{json}' | -]   # 원문 수집 → 파일
 *   node crawler.js save    [@rows.json  | '{json}' | -]    # 구조화 데이터 → xlsx/csv/json
 *
 * 표준출력은 항상 JSON 한 덩어리. 사람이 읽는 로그는 stderr 로만 나간다.
 */

'use strict';

const fs = require('fs');
const os = require('os');
const path = require('path');
const { execFile, spawn } = require('child_process');

const DEFAULT_PORT = 9222;
const DEFAULT_PROFILE = path.join(os.homedir(), 'ChromeDebug');
const CHROME_MAC = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';

/**
 * 크롬이 어디 있는지는 OS 마다 다르다. 윈도우는 설치 방식(전체 사용자 / 내 계정)에 따라
 * 세 자리 중 하나에 깔린다 — 하나만 박아두면 "크롬이 없다"는 거짓 오류가 난다.
 * 크롬이 없으면 같은 엔진인 엣지로도 돌아간다(회사 PC 에는 엣지만 있는 경우가 있다).
 */
function chromeCandidates() {
  if (process.platform === 'win32') {
    const pf = process.env['ProgramFiles'] || 'C:\\Program Files';
    const pf86 = process.env['ProgramFiles(x86)'] || 'C:\\Program Files (x86)';
    const local = process.env['LOCALAPPDATA'] || path.join(os.homedir(), 'AppData', 'Local');
    const j = (base, ...rest) => path.join(base, ...rest);
    return [
      j(local, 'Google', 'Chrome', 'Application', 'chrome.exe'),
      j(pf, 'Google', 'Chrome', 'Application', 'chrome.exe'),
      j(pf86, 'Google', 'Chrome', 'Application', 'chrome.exe'),
      j(pf86, 'Microsoft', 'Edge', 'Application', 'msedge.exe'),
      j(pf, 'Microsoft', 'Edge', 'Application', 'msedge.exe'),
    ];
  }
  if (process.platform === 'darwin') {
    return [CHROME_MAC, '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge'];
  }
  return ['/usr/bin/google-chrome', '/usr/bin/chromium', '/usr/bin/chromium-browser'];
}

function findChrome() {
  for (const c of chromeCandidates()) {
    try { if (fs.existsSync(c)) return c; } catch {}
  }
  return null;
}

/* ------------------------------------------------------------------ 유틸 */

const log = (...a) => process.stderr.write(a.join(' ') + '\n');
const out = (obj) => process.stdout.write(JSON.stringify(obj, null, 2) + '\n');
const fail = (obj) => { out({ ok: false, ...obj }); process.exit(1); };

const rand = (min, max) => Math.floor(min + Math.random() * (max - min));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function expand(p) {
  if (!p) return p;
  return p.startsWith('~') ? path.join(os.homedir(), p.slice(1)) : p;
}

function stamp() {
  const d = new Date();
  const p = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}-${p(d.getHours())}${p(d.getMinutes())}${p(d.getSeconds())}`;
}

function readStdin() {
  try { return fs.readFileSync(0, 'utf8'); } catch { return ''; }
}

/** 설정 인자 파싱: '@파일경로' | '-'(stdin) | '{...}'(인라인 JSON) | 없음 */
function parseConfigArg(arg) {
  if (!arg || arg === '{}') return {};
  let raw = arg;
  if (arg === '-') raw = readStdin();
  else if (arg.startsWith('@')) raw = fs.readFileSync(expand(arg.slice(1)), 'utf8');
  try {
    return JSON.parse(raw);
  } catch (e) {
    fail({ error: 'CONFIG_PARSE_ERROR', message: `설정 JSON 을 읽지 못했습니다: ${e.message}` });
  }
}

/* -------------------------------------------------- 크롬 디버깅 포트 점검 */

const macLaunchCmd = (port, profile) =>
  `"${CHROME_MAC}" --remote-debugging-port=${port} --user-data-dir="${profile}"`;

const winLaunchCmd = (port, profile) => {
  const exe = process.platform === 'win32' ? (findChrome() || 'chrome.exe') : 'chrome.exe';
  return `"${exe}" --remote-debugging-port=${port} --user-data-dir="${profile}"`;
};

function launchGuide(port, profile) {
  return {
    macos: macLaunchCmd(port, profile),
    windows: winLaunchCmd(port, profile),
    note:
      'Chrome 136 이후로는 기본 프로필로 원격 디버깅이 거부됩니다. 위처럼 전용 프로필(--user-data-dir)로 띄우고, ' +
      '그 창에서 네이버 등에 한 번만 로그인해 두면 이후에는 세션이 계속 유지됩니다.',
    helper: process.platform === 'win32'
      ? `powershell -ExecutionPolicy Bypass -File "${path.join(__dirname, 'chrome-debug.ps1')}"`
      : `bash ${path.join(__dirname, 'chrome-debug.sh')}`,
  };
}

async function probePort(port) {
  const url = `http://127.0.0.1:${port}/json/version`;
  const ctl = new AbortController();
  const t = setTimeout(() => ctl.abort(), 2500);
  try {
    const res = await fetch(url, { signal: ctl.signal });
    if (!res.ok) return { open: false, status: res.status };
    return { open: true, version: await res.json() };
  } catch (e) {
    return { open: false, reason: e.name === 'AbortError' ? 'timeout' : e.message };
  } finally {
    clearTimeout(t);
  }
}

/* --------------------------------------------------------- 브라우저 연결 */

function requirePlaywright() {
  try {
    return require('playwright-core');
  } catch {
    fail({
      error: 'DEPENDENCY_MISSING',
      message: 'playwright-core 가 설치돼 있지 않습니다.',
      fix: `cd ${__dirname} && npm install`,
    });
  }
}

async function connect(port) {
  const probe = await probePort(port);
  if (!probe.open) {
    fail({
      error: 'CDP_PORT_CLOSED',
      message: `크롬이 디버깅 포트 ${port} 로 열려 있지 않습니다. 아래 명령으로 먼저 크롬을 켜 주세요.`,
      launch: launchGuide(port, DEFAULT_PROFILE),
      detail: probe.reason || probe.status,
    });
  }
  const { chromium } = requirePlaywright();
  const browser = await chromium.connectOverCDP(`http://127.0.0.1:${port}`);
  const context = browser.contexts()[0] || (await browser.newContext());
  return { browser, context, version: probe.version };
}

/* --------------------------------------------- 사람처럼 굴기 (human-like) */

async function humanScroll(page, opts = {}) {
  // 목적은 lazy-load 트리거이지 정독이 아니다. 뷰포트 단위로 크게 내리고 왕복은 루프당 1회로 줄인다.
  const maxLoops = opts.maxLoops ?? 30;
  let prev = null;
  let stagnant = 0;
  for (let i = 0; i < maxLoops; i++) {
    const state = await page
      .evaluate(() => {
        window.scrollBy({ top: Math.round(window.innerHeight * (0.7 + Math.random() * 0.5)) });
        return { y: window.scrollY + window.innerHeight, h: document.body.scrollHeight };
      })
      .catch(() => null);
    if (!state) break;
    if (state.y >= state.h - 8) break;
    if (prev && Math.abs(state.y - prev.y) < 4 && state.h === prev.h) {
      if (++stagnant >= 2) break;
    } else {
      stagnant = 0;
    }
    prev = state;
    await sleep(rand(120, 280));
  }
  await sleep(rand(150, 300));
}

async function humanPause(delay) {
  const [lo, hi] = Array.isArray(delay) ? delay : [1500, 3500];
  await sleep(rand(lo, hi));
}

/* ------------------------------------------------------------ 데이터 추출 */

const EXTRACT_FN = `(wantHtml) => {
  const drop = 'script,style,noscript,template,svg';
  const title = document.title || '';
  const text = document.body ? document.body.innerText : '';
  const links = [];
  const seen = new Set();
  document.querySelectorAll('a[href]').forEach((a) => {
    const href = a.href;
    const label = (a.innerText || a.getAttribute('title') || '').replace(/\\s+/g, ' ').trim();
    if (!href || href.startsWith('javascript:')) return;
    const key = label + '|' + href;
    if (seen.has(key)) return;
    seen.add(key);
    links.push({ text: label, href });
  });
  const tables = [];
  document.querySelectorAll('table').forEach((t) => {
    const rows = [...t.querySelectorAll('tr')].map((tr) =>
      [...tr.querySelectorAll('th,td')].map((c) => (c.innerText || '').replace(/\\s+/g, ' ').trim())
    ).filter((r) => r.some((c) => c));
    if (rows.length > 1) tables.push(rows);
  });
  let html = '';
  if (wantHtml) {                       // 기본은 false — 수 MB 문자열을 만들어 CDP로 실어 나르지 않는다
    const clone = document.body ? document.body.cloneNode(true) : null;
    if (clone) clone.querySelectorAll(drop).forEach((n) => n.remove());
    html = clone ? clone.innerHTML : '';
  }
  return { title, text, links, tables, html };
}`;

/** 메인 프레임 + 의미 있는 iframe(네이버 카페 #cafe_main 등)까지 훑는다 */
async function extractAll(page, wantHtml) {
  const blocks = [];
  const frames = page.frames();
  for (const frame of frames) {
    let data;
    try {
      data = await frame.evaluate('(' + EXTRACT_FN + ')(' + JSON.stringify(!!wantHtml) + ')');
    } catch {
      continue; // cross-origin 등 접근 불가 프레임은 건너뛴다
    }
    const text = (data.text || '').trim();
    const isMain = frame === page.mainFrame();
    if (!isMain && text.length < 40 && data.tables.length === 0) continue;
    blocks.push({
      frame: isMain ? 'main' : frame.name() || frame.url(),
      url: frame.url(),
      title: data.title,
      text,
      links: data.links,
      tables: data.tables,
      html: wantHtml ? data.html : undefined,
    });
  }
  return blocks;
}

/* ------------------------------------------------- 액션 (클릭·입력·엔터) */

/**
 * 대상 지정 방법 — 문자열이면 CSS 선택자, 앞에 `text:` 를 붙이면 화면 글자로 찾는다.
 * 객체면 { selector | text | placeholder | role+name | label } 중 하나.
 * 메인 프레임에서 못 찾으면 iframe 까지 뒤진다.
 */
function buildLocator(scope, target) {
  if (typeof target === 'string') {
    return target.startsWith('text:')
      ? scope.getByText(target.slice(5).trim(), { exact: false })
      : scope.locator(target);
  }
  if (target.selector) return scope.locator(target.selector);
  if (target.text) return scope.getByText(target.text, { exact: false });
  if (target.placeholder) return scope.getByPlaceholder(target.placeholder);
  if (target.label) return scope.getByLabel(target.label);
  if (target.role) return scope.getByRole(target.role, target.name ? { name: target.name } : {});
  return null;
}

/** 여러 개가 걸리면 **눈에 보이는 것**을 고른다 (숨은 검색창을 잡는 사고 방지) */
async function pickVisible(locator) {
  const n = await locator.count().catch(() => 0);
  if (n === 0) return null;
  for (let i = 0; i < Math.min(n, 12); i++) {
    const el = locator.nth(i);
    if (await el.isVisible().catch(() => false)) return el;
  }
  return locator.first();
}

async function resolveLocator(page, target, timeout = 8000) {
  const deadline = Date.now() + timeout;
  do {
    for (const frame of [page.mainFrame(), ...page.frames().filter((f) => f !== page.mainFrame())]) {
      const l = buildLocator(frame, target);
      if (!l) continue;
      const hit = await pickVisible(l);
      if (hit) return hit;
    }
    await sleep(400);
  } while (Date.now() < deadline);
  return null;
}

/** 사람처럼 한 글자씩 친다 */
async function humanType(locator, text) {
  await locator.click({ timeout: 8000 });
  await sleep(rand(200, 500));
  for (const ch of text) {
    await locator.press(ch === ' ' ? 'Space' : ch, { delay: 0 }).catch(async () => {
      await locator.type(ch, { delay: 0 });
    });
    await sleep(rand(55, 145));
  }
}

/**
 * 액션 목록 실행. 각 단계는 { "do": "..." } 형태.
 *   click / type / press / wait / waitFor / scroll / goto / select / hover
 */
async function runActions(page, actions) {
  const logs = [];
  for (const [i, a] of (actions || []).entries()) {
    const step = { step: i + 1, do: a.do, ok: true };
    try {
      switch (a.do) {
        case 'goto':
          await page.goto(a.url, { waitUntil: 'domcontentloaded', timeout: a.timeout ?? 45000 });
          break;
        case 'wait':
          await sleep(a.ms ?? 1000);
          break;
        case 'scroll':
          await humanScroll(page);
          break;
        case 'press':
          await page.keyboard.press(a.key || 'Enter');
          await page.waitForLoadState('domcontentloaded', { timeout: 20000 }).catch(() => {});
          break;
        case 'waitFor': {
          const l = await resolveLocator(page, a.target, a.timeout ?? 15000);
          if (!l) throw new Error('대상을 찾지 못했습니다');
          break;
        }
        case 'hover':
        case 'click': {
          const l = await resolveLocator(page, a.target, a.timeout ?? 10000);
          if (!l) throw new Error('대상을 찾지 못했습니다');
          await l.scrollIntoViewIfNeeded().catch(() => {});
          await sleep(rand(250, 700));
          if (a.do === 'hover') await l.hover({ timeout: 8000 });
          else {
            await l.click({ timeout: 10000 });
            await page.waitForLoadState('domcontentloaded', { timeout: 20000 }).catch(() => {});
          }
          break;
        }
        case 'select': {
          const l = await resolveLocator(page, a.target, a.timeout ?? 10000);
          if (!l) throw new Error('대상을 찾지 못했습니다');
          await l.selectOption(a.value);
          break;
        }
        case 'type': {
          const l = await resolveLocator(page, a.target, a.timeout ?? 10000);
          if (!l) throw new Error('대상을 찾지 못했습니다');
          if (a.clear !== false) await l.fill('').catch(() => {});
          await humanType(l, String(a.text ?? ''));
          if (a.enter) {
            await sleep(rand(250, 600));
            await page.keyboard.press('Enter');
            await page.waitForLoadState('domcontentloaded', { timeout: 20000 }).catch(() => {});
          }
          break;
        }
        default:
          throw new Error(`알 수 없는 액션: ${a.do}`);
      }
      await sleep(a.after ?? rand(400, 900));
    } catch (e) {
      step.ok = false;
      step.error = e.message;
      logs.push({ ...step, url: page.url() });
      if (a.optional) continue;
      const err = new Error(`액션 ${i + 1}(${a.do}) 실패: ${e.message}`);
      err.actionLog = logs;
      throw err;
    }
    step.url = page.url();
    logs.push(step);
  }
  return logs;
}

/* ---------------------------------------------------------- 페이지네이션 */

async function goNext(page, next, pageIndex) {
  if (!next) return false;

  if (next.urlTemplate) {
    const start = next.start ?? 1;
    const n = start + pageIndex + 1; // pageIndex 는 0-base 현재 페이지 → 다음 페이지 번호
    const url = next.urlTemplate.replace(/\{n\}/g, String(n));
    await page.goto(url, { waitUntil: 'domcontentloaded', timeout: next.timeout ?? 30000 });
    return true;
  }

  const locator = await resolveLocator(page, next.selector || { text: next.text }, next.timeout ?? 8000);
  if (!locator) return false;

  const before = page.url();
  await locator.scrollIntoViewIfNeeded().catch(() => {});
  await sleep(rand(300, 900));
  try {
    await locator.click({ timeout: 10000 });
  } catch {
    return false;                       // 클릭 실패를 성공이라 하면 같은 페이지를 다시 수확한다
  }
  await page.waitForLoadState('domcontentloaded', { timeout: 20000 }).catch(() => {});
  await sleep(1200);
  return page.url() !== before;
}

/* ------------------------------------------------------------ 명령: open */

async function cmdOpen(cfg) {
  const port = cfg.port ?? DEFAULT_PORT;
  const profile = expand(cfg.profile || DEFAULT_PROFILE);
  const probe = await probePort(port);
  if (probe.open) {
    return out({ ok: true, already: true, port, version: probe.version, profile });
  }
  const chrome = findChrome();
  if (!chrome) {
    return fail({
      error: 'CHROME_NOT_FOUND',
      message: '크롬(또는 엣지)을 찾지 못했습니다.',
      looked: chromeCandidates(),
      launch: launchGuide(port, profile),
    });
  }
  fs.mkdirSync(profile, { recursive: true });
  const args = [
    `--remote-debugging-port=${port}`,
    `--user-data-dir=${profile}`,
    '--no-first-run',
    '--no-default-browser-check',
  ];
  if (cfg.url) args.push(cfg.url);
  const child = spawn(chrome, args, { detached: true, stdio: 'ignore' });
  child.unref();

  for (let i = 0; i < 30; i++) {
    await sleep(500);
    const p = await probePort(port);
    if (p.open) {
      return out({
        ok: true,
        launched: true,
        port,
        profile,
        version: p.version,
        browser: chrome,
        hint: '이 창은 전용 프로필입니다. 처음 한 번만 사이트에 로그인해 두면 다음부터 세션이 유지됩니다.',
      });
    }
  }
  fail({ error: 'LAUNCH_TIMEOUT', message: '크롬은 띄웠지만 디버깅 포트가 열리지 않았습니다.', launch: launchGuide(port, profile) });
}

/* ---------------------------------------------------------- 명령: doctor */

async function cmdDoctor() {
  const port = DEFAULT_PORT;
  const probe = await probePort(port);
  let pw = null;
  try { pw = require('playwright-core/package.json').version; } catch {}
  let xl = null;
  try { xl = require('xlsx/package.json').version; } catch {}

  const report = {
    ok: probe.open && !!pw && !!xl,
    node: process.version,
    platform: process.platform,
    chromeBinary: findChrome(),   // 윈도우는 설치 위치가 여러 곳이라 실제로 찾아본 것을 적는다
    debugProfile: fs.existsSync(DEFAULT_PROFILE) ? DEFAULT_PROFILE : null,
    cdpPort: { port, open: probe.open, browser: probe.open ? probe.version.Browser : null },
    deps: { 'playwright-core': pw, xlsx: xl },
  };
  if (!pw || !xl) report.fixDeps = `cd ${__dirname} && npm install`;
  if (!probe.open) report.launch = launchGuide(port, DEFAULT_PROFILE);

  // 포트가 열려 있으면 로그인 상태까지 본다 — 45개 돌려보고 나서 아는 것보다 낫다
  if (probe.open && pw) {
    try {
      const { chromium } = require('playwright-core');
      const browser = await chromium.connectOverCDP(`http://127.0.0.1:${port}`);
      const ctx = browser.contexts()[0];
      const cookies = ctx ? await ctx.cookies() : [];
      const has = (name, domain) =>
        cookies.some((c) => c.name === name && c.domain.includes(domain));
      report.logins = {
        naver: has('NID_AUT', 'naver.com') && has('NID_SES', 'naver.com'),
      };
      report.openTabs = ctx ? ctx.pages().length : 0;
      await browser.close().catch(() => {});
    } catch (e) {
      report.logins = { error: e.message };
    }
    if (report.logins && report.logins.naver === false) {
      report.loginHint =
        '네이버에 로그인돼 있지 않습니다. ~/ChromeDebug 창에서 직접 로그인해 주세요. ' +
        '회원 전용 카페 글은 로그인 + 카페 가입이 있어야 본문·댓글이 보입니다.';
    }
  }
  out(report);
}

/* --------------------------------------------------------- 명령: harvest */

async function cmdHarvest(cfg) {
  if (!cfg.url && !(cfg.actions || []).some((a) => a.do === 'goto')) {
    fail({ error: 'URL_REQUIRED', message: 'url 이 지정되지 않았습니다. (actions 의 goto 로 시작해도 됩니다)' });
  }
  const port = cfg.port ?? DEFAULT_PORT;
  const pages = Math.max(1, cfg.pages ?? 1);
  const wantHtml = !!cfg.html;
  const maxChars = cfg.maxChars ?? 200000;
  const outDir = expand(cfg.outDir || path.join(os.tmpdir(), 'browser-crawler'));
  const runDir = path.join(outDir, `harvest-${stamp()}`);
  fs.mkdirSync(runDir, { recursive: true });

  const { browser, context } = await connect(port);
  let page = null;
  const collected = [];
  let actionLog = [];
  let error = null;

  try {
    page = await context.newPage(); // 사용자가 보던 탭은 건드리지 않는다
    await page.setViewportSize({ width: cfg.width ?? 1440, height: cfg.height ?? 900 }).catch(() => {});
    if (cfg.url) await page.goto(cfg.url, { waitUntil: 'domcontentloaded', timeout: cfg.timeout ?? 45000 });

    // 수집 전에 할 일 — 검색창 입력, 로그인 후 이동, 탭 클릭 등
    if (cfg.actions) actionLog = await runActions(page, cfg.actions);

    for (let i = 0; i < pages; i++) {
      // 페이지마다 반복할 액션 (더보기 클릭 등)
      if (cfg.pageActions) actionLog = actionLog.concat(await runActions(page, cfg.pageActions));

      if (cfg.scroll !== false) await humanScroll(page);
      await sleep(cfg.wait ?? 2000);

      const blocks = await extractAll(page, wantHtml);
      const merged = blocks.map((b) => b.text).filter(Boolean).join('\n\n----- [frame] -----\n\n');
      const clipped = merged.length > maxChars;
      const textBody = clipped ? merged.slice(0, maxChars) : merged;

      const base = `page-${String(i + 1).padStart(2, '0')}`;
      const files = {};

      files.text = path.join(runDir, `${base}.txt`);
      fs.writeFileSync(files.text, textBody, 'utf8');

      const links = blocks.flatMap((b) => b.links);
      files.links = path.join(runDir, `${base}.links.json`);
      fs.writeFileSync(files.links, JSON.stringify(links, null, 2), 'utf8');

      const tables = blocks.flatMap((b) => b.tables);
      if (tables.length) {
        files.tables = path.join(runDir, `${base}.tables.json`);
        fs.writeFileSync(files.tables, JSON.stringify(tables, null, 2), 'utf8');
      }
      if (wantHtml) {
        files.html = path.join(runDir, `${base}.html`);
        fs.writeFileSync(files.html, blocks.map((b) => b.html || '').join('\n<!-- frame -->\n'), 'utf8');
      }
      if (cfg.screenshot) {
        files.screenshot = path.join(runDir, `${base}.png`);
        await page.screenshot({ path: files.screenshot, fullPage: !!cfg.fullPage }).catch(() => {});
      }

      collected.push({
        page: i + 1,
        url: page.url(),
        title: (blocks[0] && blocks[0].title) || '',
        frames: blocks.length,
        textLength: merged.length,
        clipped,
        linkCount: links.length,
        tableCount: tables.length,
        files,
        preview: textBody.slice(0, 600),
      });

      if (i < pages - 1) {
        await humanPause(cfg.delay);
        const moved = await goNext(page, cfg.next, i);
        if (!moved) {
          collected[collected.length - 1].note = '다음 페이지로 이동하지 못해 여기서 멈췄습니다.';
          break;
        }
      }
    }
  } catch (e) {
    error = e.message;
    if (e.actionLog) actionLog = actionLog.concat(e.actionLog);
  } finally {
    // 붙어 있던 크롬은 절대 닫지 않는다. 우리가 연 탭만 닫고 연결만 끊는다.
    if (page && !cfg.keepTab) await page.close().catch(() => {});
    if (browser) await browser.close().catch(() => {});
  }

  const manifest = {
    ok: !error,
    error,
    url: cfg.url || null,
    runDir,
    actions: actionLog.length ? actionLog : undefined,
    pages: collected,
    savedAt: new Date().toISOString(),
  };
  fs.writeFileSync(path.join(runDir, 'manifest.json'), JSON.stringify(manifest, null, 2), 'utf8');
  out(manifest);
  if (error) process.exit(1);
}

/* ------------------------------------------------- 글 본문·댓글 추출기 */

/**
 * 여기만 선택자에 의존한다. 댓글은 "누가·언제·무슨 말"이 행으로 떨어져야 쓸모가 있어서,
 * 통짜 텍스트로 뽑으면 사람도 다시 갈라야 하기 때문이다. 구조가 바뀌면 이 상수만 고친다.
 * 지금 지원: 네이버 카페 신형(li.CommentItem). 다른 사이트면 null 을 돌려주고 본문 텍스트로 떨어진다.
 */
const COMMENT_FN = `(() => {
  const items = [...document.querySelectorAll('li.CommentItem')];
  if (!items.length) return null;
  const t = (el) => (el ? el.innerText.replace(/\\s+/g, ' ').trim() : '');
  return items.map((li, i) => {
    const textEl = li.querySelector('.text_comment') || li.querySelector('.comment_text_view');
    const sticker = li.querySelector('.comment_sticker_link, .CommentItemSticker');
    const body = textEl ? textEl.innerText.replace(/\\n{2,}/g, '\\n').trim() : '';
    return {
      순번: i + 1,
      작성자: t(li.querySelector('.comment_nickname')),
      내용: body || (sticker ? '(스티커)' : ''),
      작성일: t(li.querySelector('.comment_info_date')),
      대댓글: li.classList.contains('CommentItem--reply'),
      글쓴이: !!li.querySelector('.comment_badge_writer'),
    };
  });
})()`;

const ARTICLE_FN = `(() => {
  const t = (s) => { const e = document.querySelector(s); return e ? e.innerText.replace(/\\s+/g, ' ').trim() : ''; };
  const bodyEl = document.querySelector('.article_viewer') || document.querySelector('.se-main-container');
  return {
    제목: t('.title_text'),
    작성자: t('.nickname'),
    작성일: t('.date'),
    조회수: t('.count').replace(/^조회\\s*/, ''),
    본문: bodyEl ? bodyEl.innerText.replace(/\\n{3,}/g, '\\n\\n').trim() : '',
  };
})()`;

/** 네이버 블로그 — 본문. 카페와 DOM 이 완전히 다르므로 따로 둔다. */
const BLOG_ARTICLE_FN = `(() => {
  const t = (s) => { const e = document.querySelector(s); return e ? e.innerText.replace(/\\s+/g, ' ').trim() : ''; };
  const body = document.querySelector('.se-main-container') || document.querySelector('#postViewArea');
  return {
    제목: t('.se-title-text') || t('.pcol1') || t('.htitle'),
    작성자: t('.nick') || t('.blog_author') || t('.link_name'),
    작성일: t('.se_publishDate') || t('.blog2_container .date') || t('.date') || t('.pcol2')
      || ((document.querySelector('meta[property="og:regDate"]') || {}).content || '')
      || ((document.querySelector('meta[property="article:published_time"]') || {}).content || '').slice(0, 10),
    조회수: '',
    공감수: (t('.area_sympathy').match(/\\d[\\d,]*/) || [''])[0],
    본문: body ? body.innerText.replace(/\\n{3,}/g, '\\n\\n').trim() : '',
  };
})()`;

/** 네이버 블로그 — 댓글(u_cbox). 펼친 뒤에야 DOM 에 들어온다. */
const BLOG_COMMENT_FN = `(() => {
  const items = [...document.querySelectorAll('.u_cbox_comment')];
  if (!items.length) return null;
  const t = (el) => (el ? el.innerText.replace(/\\s+/g, ' ').trim() : '');
  return items.map((li, i) => {
    const d = li.querySelector('.u_cbox_date');
    return {
      순번: i + 1,
      작성자: t(li.querySelector('.u_cbox_nick')),
      내용: t(li.querySelector('.u_cbox_contents') || li.querySelector('.u_cbox_text')),
      작성일: (d && (d.getAttribute('data-value') || d.innerText.trim())) || '',
      대댓글: /u_cbox_reply|re_comment/.test(li.className),
      글쓴이: !!li.querySelector('.u_cbox_owner, .u_cbox_name_group .u_cbox_ico_bloger'),
    };
  }).map((c) => {
    // 스티커·사진만 단 댓글은 글자가 없다. 버리면 '댓글수'와 수집 건수가 어긋나 보인다.
    if (!c.내용 && (c.작성일 || c.작성자)) c.내용 = '(스티커·사진)';
    return c;
  }).filter((c) => c.작성자 || c.내용);
})()`;

/** 댓글이 접혀 있으면 펼친다 (많은 글에서만 나타난다) */
async function expandComments(page, max = 10, kind) {
  // 사이트를 갈라서 **남의 셀렉터를 아예 시도하지 않는다.**
  // 실측(2026-08-23): 카페 글에서 블로그 전용 토글을 찾느라 글마다 2.2초를 버렸다.
  const isBlog = kind ? kind === 'blog' : /blog\.naver\.com/.test(page.url());

  if (isBlog) {
    const hasComments = async () => {
      for (const f of page.frames()) {
        const n = await f.evaluate(() => document.querySelectorAll('.u_cbox_comment').length).catch(() => 0);
        if (n) return true;
      }
      return false;
    };
    if (await hasComments()) return 0;
    for (const sel of ['a.btn_comment', '._cmtList']) {
      const l = await resolveLocator(page, sel, 700);
      if (!l) continue;
      await l.click({ timeout: 5000 }).catch(() => {});
      for (let w = 0; w < 12; w++) {          // 눌렀으면 나타날 때까지 기다린다
        await sleep(500);
        if (await hasComments()) return 1;
      }
    }
    return 0;
  }

  // 카페: '이전 댓글 더보기'만. 대개 없으므로 탐색 시간을 짧게 잡는다.
  let opened = 0;
  for (let i = 0; i < max; i++) {
    const l = await resolveLocator(page, { text: '이전 댓글 더보기' }, 250);
    if (!l) return opened;
    await l.click({ timeout: 5000 }).catch(() => {});
    opened++;
    await sleep(rand(700, 1400));
  }
  // 상한까지 눌렀는데도 더 있으면 조용히 누락된다 — 호출부가 알 수 있게 표시
  return max === opened ? -1 : opened;
}

/**
 * 프레임을 가리지 않고 평가한다 — 카페 본문은 iframe 안에 있다.
 * ⚠️ 메인 프레임이 껍데기 값(빈 제목 + 엉뚱한 숫자)을 돌려주는 일이 있어서,
 *    "쓸 만한 결과인가"를 호출한 쪽이 직접 판정하게 한다.
 */
async function evalAnyFrame(page, fn, isGood) {
  const ok = isGood || ((r) => (Array.isArray(r) ? r.length > 0 : !!r));
  let fallback = null;
  for (const frame of [page.mainFrame(), ...page.frames().filter((f) => f !== page.mainFrame())]) {
    const r = await frame.evaluate(fn).catch(() => null);
    if (r && ok(r)) return r;
    if (r && !fallback) fallback = r;
  }
  return fallback;
}

/* ----------------------------------------------------------- 명령: visit */

async function cmdVisit(cfg) {
  let urls = cfg.urls || [];
  if (cfg.urlsFile) {
    const raw = JSON.parse(fs.readFileSync(expand(cfg.urlsFile), 'utf8'));
    const list = Array.isArray(raw) ? raw : raw.rows || [];
    urls = list.map((x) => (typeof x === 'string' ? x : x.링크 || x.url || x.href)).filter(Boolean);
  }
  urls = [...new Set(urls)];
  if (cfg.limit) urls = urls.slice(0, cfg.limit);
  if (!urls.length) {
    fail({ error: 'URLS_REQUIRED', message: '방문할 urls 가 비어 있습니다. (urls 배열 또는 urlsFile)' });
  }

  const port = cfg.port ?? DEFAULT_PORT;
  const outDir = expand(cfg.outDir || path.join(os.tmpdir(), 'browser-crawler'));
  const runDir = path.join(outDir, `visit-${stamp()}`);
  fs.mkdirSync(runDir, { recursive: true });

  const { browser, context } = await connect(port);
  let page = null;
  const articles = [];
  const flat = [];
  const failures = [];
  const skipped = [];
  let error = null;
  let consecutiveBlocked = 0;
  // 중간에 죽어도 여기까지는 남는다 (SIGKILL 은 finally 를 타지 않는다)
  const partA = path.join(runDir, 'articles.partial.jsonl');
  const partC = path.join(runDir, 'comments.partial.jsonl');

  try {
    page = await context.newPage();
    await page.setViewportSize({ width: cfg.width ?? 1440, height: cfg.height ?? 900 }).catch(() => {});

    for (const [i, url] of urls.entries()) {
      const no = (url.match(/\/articles\/(\d+)/) || [])[1]
        || (url.match(/blog\.naver\.com\/[^/?]+\/(\d+)/) || [])[1]
        || String(i + 1);
      try {
        // 연속으로 많이 돌면 iframe 이 늦게 뜨는 일이 있다. 한 번 비면 더 기다렸다 다시 본다.
        let meta = {};
        let comments = [];
        const isBlog = /blog\.naver\.com/.test(url);
        const tries = (cfg.retries ?? 1) + 1;
        for (let t = 0; t < tries; t++) {
          await page.goto(url, { waitUntil: 'domcontentloaded', timeout: cfg.timeout ?? 45000 });
          // 본문이 뜨면 바로 진행한다. 고정 대기는 준비된 페이지에서도 전액을 잔다.
          // (본문은 iframe 안이라 page.waitForSelector 로는 안 보여서 프레임을 폴링한다)
          {
            const cap = (cfg.wait ?? 3000) * (t + 1);
            const sel = isBlog ? '.se-main-container, #postViewArea' : '.article_viewer, .se-main-container';
            const t0 = Date.now();
            while (Date.now() - t0 < cap) {
              const ready = await evalAnyFrame(
                page, `!!document.querySelector('${sel}')`, (r) => r === true
              );
              if (ready === true) break;
              await sleep(150);
            }
            await sleep(rand(250, 500));   // 뜬 직후 렌더 여유
          }
          if (cfg.scroll !== false) await humanScroll(page);
          if (cfg.expand !== false) await expandComments(page, 10, isBlog ? 'blog' : 'cafe');

          const AFN = isBlog ? BLOG_ARTICLE_FN : ARTICLE_FN;
          const CFN = isBlog ? BLOG_COMMENT_FN : COMMENT_FN;
          meta = (await evalAnyFrame(page, AFN, (r) => !!(r.제목 || r.본문))) || {};
          comments = cfg.comments === false ? [] : (await evalAnyFrame(page, CFN)) || [];
          if (meta.제목 || meta.본문 || comments.length) break;
          if (t < tries - 1) {
            // 회원 전용·삭제 글은 몇 번을 더 가도 안 열린다. 재시도 비용만 든다.
            const gated = await evalAnyFrame(
              page,
              `document.body && /카페 가입|로그인이 필요|삭제되었거나|권한이 없/.test(document.body.innerText)`,
              (r) => r === true
            );
            if (gated) break;
            log(`     ${no} 비어서 재시도 (${t + 2}/${tries})`);
            // 빈 응답은 "천천히 하라"는 신호다. 즉시 다시 두드리지 않는다.
            await sleep(rand(15000, 30000));
          }
        }

        // 제목·본문·댓글이 모두 없으면 본문 iframe 이 안 뜬 것 — 회원 전용이거나 삭제된 글이다
        const blocked = !meta.제목 && !meta.본문 && comments.length === 0;
        if (blocked) skipped.push({ url, 글번호: no, reason: '본문 없음 — 회원 전용(로그인 필요)이거나 삭제된 글' });

        const rec = {
          글번호: no,
          상태: blocked ? '읽기 실패(로그인 필요?)' : '정상',
          제목: meta.제목 || '',
          작성자: meta.작성자 || '',
          작성일: meta.작성일 || '',
          조회수: meta.조회수 || '',
          공감수: meta.공감수 || '',
          댓글수: comments.length,
          링크: url,
        };
        if (cfg.body !== false) rec.본문 = meta.본문 || '';
        articles.push(rec);

        for (const c of comments) {
          flat.push({
            글번호: no,
            글제목: rec.제목,
            글작성일: rec.작성일,
            댓글순번: c.순번,
            대댓글: c.대댓글 ? 'Y' : '',
            작성자: c.작성자,
            내용: c.내용,
            작성일: c.작성일,
            글쓴이: c.글쓴이 ? 'Y' : '',
            링크: url,
          });
        }
        // 건마다 즉시 기록 — 배치 전체 유실을 막는다
        fs.appendFileSync(partA, JSON.stringify(rec) + '\n', 'utf8');
        for (const c of flat.slice(flat.length - comments.length)) {
          fs.appendFileSync(partC, JSON.stringify(c) + '\n', 'utf8');
        }

        // 빈 응답이 연달아 나면 네이버가 속도를 늦추라는 뜻이다. 계속 두드리지 않는다.
        consecutiveBlocked = blocked ? consecutiveBlocked + 1 : 0;
        if (consecutiveBlocked >= (cfg.blockedStreakStop ?? 5)) {
          error = `SOFT_BLOCK: 연속 ${consecutiveBlocked}건이 빈 응답입니다. 수집을 멈춥니다 — `
            + `로그인·가입 상태를 확인하고 30분 뒤 이어서 돌리세요 (받은 것은 보존됩니다).`;
          log('  ⚠️ ' + error);
          break;
        }

        if (cfg.screenshot) {
          await page.screenshot({ path: path.join(runDir, `${no}.png`) }).catch(() => {});
        }
        log(`  [${i + 1}/${urls.length}] ${no} ${blocked ? '읽기 실패(로그인 필요?)' : `댓글 ${comments.length}개 — ${(rec.제목 || '').slice(0, 30)}`}`);
      } catch (e) {
        failures.push({ url, error: e.message });
        log(`  [${i + 1}/${urls.length}] ${no} 실패: ${e.message}`);
      }
      if (i < urls.length - 1) await humanPause(cfg.delay);
    }
  } catch (e) {
    error = e.message;
  } finally {
    if (page && !cfg.keepTab) await page.close().catch(() => {});
    if (browser) await browser.close().catch(() => {});
  }

  const files = {
    articles: path.join(runDir, 'articles.json'),
    comments: path.join(runDir, 'comments.json'),
  };
  fs.writeFileSync(files.articles, JSON.stringify(articles, null, 2), 'utf8');
  fs.writeFileSync(files.comments, JSON.stringify(flat, null, 2), 'utf8');

  const manifest = {
    ok: !error,
    error,
    runDir,
    files,
    requested: urls.length,
    visited: articles.length,
    readable: articles.length - skipped.length,
    commentCount: flat.length,
    skipped,
    failures,
    savedAt: new Date().toISOString(),
    preview: flat.slice(0, 3),
  };
  fs.writeFileSync(path.join(runDir, 'manifest.json'), JSON.stringify(manifest, null, 2), 'utf8');
  out(manifest);
  if (error) process.exit(1);
}

/* ------------------------------------------------------------ 명령: save */

function autoWidths(rows, columns) {
  return columns.map((c) => {
    const cells = [c, ...rows.map((r) => (r[c] == null ? '' : String(r[c])))];
    // 한글은 폭을 약 1.8배로 계산
    const w = Math.max(...cells.map((s) => {
      const han = (s.match(/[\u1100-\u11FF\u3130-\u318F\uAC00-\uD7AF]/g) || []).length;
      return s.length + han * 0.8;
    }));
    return { wch: Math.min(Math.max(Math.ceil(w) + 2, 8), 60) };
  });
}

function buildSheet(XLSX, rows, columns) {
  const cols = columns && columns.length ? columns : [...new Set(rows.flatMap((r) => Object.keys(r)))];
  const ws = XLSX.utils.json_to_sheet(rows, { header: cols });
  ws['!cols'] = autoWidths(rows, cols);
  ws['!autofilter'] = {
    ref: XLSX.utils.encode_range({ s: { r: 0, c: 0 }, e: { r: rows.length, c: cols.length - 1 } }),
  };
  return { ws, cols };
}

/** 여러 시트를 한 파일로: { sheets: [{name, rows, columns}], outputPath } */
function cmdSaveSheets(cfg) {
  let XLSX;
  try { XLSX = require('xlsx'); } catch {
    fail({ error: 'DEPENDENCY_MISSING', message: 'xlsx 미설치', fix: `cd ${__dirname} && npm install` });
  }
  const outputPath = expand(cfg.outputPath || `result-${stamp()}.xlsx`);
  fs.mkdirSync(path.dirname(path.resolve(outputPath)), { recursive: true });
  const wb = XLSX.utils.book_new();
  const summary = [];
  for (const sh of cfg.sheets) {
    const rows = sh.rows || [];
    if (!rows.length) continue;
    const { ws, cols } = buildSheet(XLSX, rows, sh.columns);
    XLSX.utils.book_append_sheet(wb, ws, (sh.name || '시트').slice(0, 31));
    summary.push({ sheet: sh.name, rowCount: rows.length, columns: cols });
  }
  if (!summary.length) fail({ error: 'ROWS_REQUIRED', message: '모든 시트가 비어 있습니다.' });
  XLSX.writeFile(wb, outputPath);
  out({ ok: true, outputPath, format: 'xlsx', sheets: summary });
}

function cmdSave(cfg) {
  if (Array.isArray(cfg.sheets)) return cmdSaveSheets(cfg);
  const rows = cfg.rows;
  if (!Array.isArray(rows) || rows.length === 0) {
    fail({ error: 'ROWS_REQUIRED', message: 'rows(배열)가 비어 있습니다.' });
  }
  const outputPath = expand(cfg.outputPath || `result-${stamp()}.xlsx`);
  const format = (cfg.format || path.extname(outputPath).replace('.', '') || 'xlsx').toLowerCase();
  fs.mkdirSync(path.dirname(path.resolve(outputPath)), { recursive: true });

  const columns = cfg.columns && cfg.columns.length
    ? cfg.columns
    : [...new Set(rows.flatMap((r) => Object.keys(r)))];

  if (format === 'json') {
    fs.writeFileSync(outputPath, JSON.stringify(rows, null, 2), 'utf8');
    return out({ ok: true, outputPath, format, rowCount: rows.length, columns });
  }

  let XLSX;
  try { XLSX = require('xlsx'); } catch {
    fail({ error: 'DEPENDENCY_MISSING', message: 'xlsx 미설치', fix: `cd ${__dirname} && npm install` });
  }

  const { ws } = buildSheet(XLSX, rows, columns);

  if (format === 'csv') {
    // 엑셀에서 한글 깨지지 않도록 BOM 을 붙인다
    fs.writeFileSync(outputPath, '\uFEFF' + XLSX.utils.sheet_to_csv(ws), 'utf8');
  } else {
    const wb = XLSX.utils.book_new();
    XLSX.utils.book_append_sheet(wb, ws, (cfg.sheetName || '결과').slice(0, 31));
    XLSX.writeFile(wb, outputPath);
  }
  out({ ok: true, outputPath, format, rowCount: rows.length, columns });
}

/* ------------------------------------------------------------------ main */

async function main() {
  const [cmd, ...rest] = process.argv.slice(2);
  const cfg = parseConfigArg(rest[0]);
  switch (cmd) {
    case 'doctor': return cmdDoctor();
    case 'open': return cmdOpen(cfg);
    case 'harvest': return cmdHarvest(cfg);
    case 'visit': return cmdVisit(cfg);
    case 'save': return cmdSave(cfg);
    default:
      return fail({
        error: 'UNKNOWN_COMMAND',
        message: `알 수 없는 명령: ${cmd || '(없음)'}`,
        usage: ['doctor', 'open <cfg>', 'harvest <cfg>', 'visit <cfg>', 'save <cfg>'],
      });
  }
}

main().catch((e) => fail({ error: 'UNEXPECTED', message: e.message, stack: e.stack }));
