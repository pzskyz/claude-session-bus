// Kiểm trang Đội trong Chrome thật qua CDP (không phụ thuộc thư viện ngoài; Node ≥ 22 có WebSocket sẵn).
// Dùng: node browser_check.js <baseURL> <cookieValue> <chromePath> ; in JSON kết quả, thoát 0 nếu đạt.
'use strict';
const { spawn } = require('child_process');
const fs = require('fs'), os = require('os'), path = require('path');
const [base, cookie, chrome, mode] = process.argv.slice(2);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
(async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'csb-bc-'));
  // stderr của Chrome được giữ lại để lượt đỏ 'không kết nối được Chrome' nói được nguyên nhân (không còn stdio: 'ignore').
  const ch = spawn(chrome, ['--headless=new', '--no-sandbox', '--disable-gpu', '--remote-debugging-port=0', `--user-data-dir=${dir}`, 'about:blank'], { stdio: ['ignore', 'ignore', 'pipe'], detached: true });
  let chromeErr = ''; let port = 0; let portResolve; const portKnown = new Promise((res) => { portResolve = res; });
  ch.stderr.on('data', (d) => {
    if (chromeErr.length < 1500) { chromeErr += d.toString(); }
    const m = /DevTools listening on ws:\/\/[^:\/]+:(\d+)\//.exec(d.toString());   // cổng THẬT Chrome đang lắng nghe
    if (m && !port) { port = Number(m[1]); portResolve(port); }
  });
  const result = { ok: false, checks: {} };
  const cleanup = () => { try { process.kill(-ch.pid, 'SIGKILL'); } catch (e) { /* đã thoát */ } try { fs.rmSync(dir, { recursive: true, force: true }); } catch (e) { /* bỏ qua */ } };
  try {
    let target;
    await Promise.race([portKnown, sleep(15000)]);
    for (let i = 0; i < 160 && !target && port; i++) {
      try { target = (await (await fetch(`http://127.0.0.1:${port}/json`)).json()).find((t) => t.type === 'page'); } catch (e) { await sleep(250); }
    }
    if (!target) { result.checks.chrome_err = chromeErr.slice(0, 600); throw new Error('không kết nối được Chrome (xem checks.chrome_err)'); }
    const ws = new WebSocket(target.webSocketDebuggerUrl);
    await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
    let id = 0; const pending = new Map(); const problems = [];
    ws.onmessage = (m) => {
      const d = JSON.parse(m.data);
      if (d.id && pending.has(d.id)) { pending.get(d.id)(d); pending.delete(d.id); }
      if (d.method === 'Runtime.exceptionThrown') { problems.push('exception: ' + JSON.stringify(d.params.exceptionDetails.text)); }
      if (d.method === 'Log.entryAdded' && d.params.entry.level === 'error') { problems.push('log: ' + d.params.entry.text); }
    };
    const send = (method, params = {}) => new Promise((res) => { const i = ++id; pending.set(i, res); ws.send(JSON.stringify({ id: i, method, params })); });
    const ev = async (expr) => (await send('Runtime.evaluate', { expression: expr, returnByValue: true })).result.result.value;
    await send('Network.enable'); await send('Page.enable'); await send('Runtime.enable'); await send('Log.enable');
    await send('Network.setCookie', { name: 'csb', value: cookie, url: base });
    if (mode === 'shot') {   // chụp ảnh: /team và /tasks, máy tính + điện thoại; đường dẫn gốc lấy từ SHOT_DIR
      const out = process.env.SHOT_DIR;
      const snap = async (url, name, w, h, mobile) => {
        await send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: 1, mobile });
        await send('Page.navigate', { url: base + url }); await sleep(2200);
        const r = await send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: false });
        fs.writeFileSync(path.join(out, name), Buffer.from(r.result.data, 'base64'));
      };
      await snap('/team', 'v3-team-desktop.png', 1280, 760, false);
      await snap('/team', 'v3-team-mobile.png', 390, 800, true);
      await snap('/tasks', 'v3-tasks-desktop.png', 1280, 760, false);
      await snap('/tasks?st=all&sort=elapsed&dir=desc', 'v3-tasks-sorted.png', 1280, 760, false);
      result.ok = true; cleanup(); console.log(JSON.stringify(result)); process.exit(0);
    }
    if (mode === 'tasks') {
      await send('Page.navigate', { url: base + '/tasks?st=all' });
      await sleep(1500);
      result.checks.rows_all = await ev("document.querySelectorAll('#tasks-wrap tbody tr').length");
      await ev("window.__marker=document.getElementById('tasks-wrap'); window.__nav=performance.now(); 1");
      await ev("(function(){var f=document.getElementById('tasksf').elements.text; f.value='T-7'; f.dispatchEvent(new Event('input',{bubbles:true})); return 1;})()");
      await sleep(1200);
      result.checks.rows_filtered = await ev("document.querySelectorAll('#tasks-wrap tbody tr').length");
      result.checks.same_page = await ev("window.__marker === document.getElementById('tasks-wrap') && performance.now() > window.__nav");
      result.checks.url = await ev('location.search');
      // B1 batman: yêu cầu cũ (chậm) tới SAU yêu cầu mới không được ghi đè bảng/URL: làm chậm yêu cầu đầu bằng fetch giả
      await ev("(function(){var real=window.fetch;window.fetch=function(u,o){var slow=String(u).indexOf('text=T-8')>=0;return real(u,o).then(function(r){return slow?new Promise(function(res){setTimeout(function(){res(r);},1500);}):r;});};return 1;})()");
      await ev("(function(){var f=document.getElementById('tasksf').elements.text; f.value='T-8'; f.dispatchEvent(new Event('input',{bubbles:true}));})()");
      await sleep(600);
      await ev("(function(){var f=document.getElementById('tasksf').elements.text; f.value='T-7'; f.dispatchEvent(new Event('input',{bubbles:true}));})()");
      await sleep(2600);
      result.checks.race_url = await ev('location.search');
      result.checks.race_rows = await ev("document.querySelectorAll('#tasks-wrap tbody tr').length");
      await ev("document.querySelector('#tasks-wrap a[data-sort]').click(); 1");
      await sleep(1200);
      result.checks.url_sorted = await ev('location.search');
      result.checks.problems = problems;
      result.ok = /text=T-7/.test(result.checks.race_url) && !/T-8/.test(result.checks.race_url) && result.checks.race_rows === 1 && result.checks.rows_all > 1 && result.checks.rows_filtered === 1 && result.checks.same_page === true && /text=T-7/.test(result.checks.url) && /sort=/.test(result.checks.url_sorted) && /text=T-7/.test(result.checks.url_sorted) && problems.length === 0;
      cleanup(); console.log(JSON.stringify(result)); process.exit(result.ok ? 0 : 1);
    }
    await send('Page.navigate', { url: base + '/team' });
    await sleep(1500);
    result.checks.rows_before = await ev("document.querySelectorAll('#rows tr').length");
    // 1) đồng hồ chạy từng giây: ép mốc t0 lùi đúng 1 giờ rồi chờ tick kế tiếp
    await ev("(function(){var t=document.querySelector('.tick[data-mode=dur]'); t.setAttribute('data-t0', String(Math.floor(Date.now()/1000)-3600)); window.__t=t; return 1;})()");
    await sleep(1600);
    result.checks.tick_text = await ev("window.__t.textContent");
    // 2) poll cập nhật: sau ≤7 s dòng trạng thái ghi 'cập nhật tự động · <giờ>' và dòng bảng được dựng lại bằng JS
    await ev("window.__marker=document.querySelector('#rows tr'); 1");
    await sleep(6500);
    result.checks.live_note = await ev("document.getElementById('live').textContent");
    result.checks.rows_replaced = await ev("window.__marker !== document.querySelector('#rows tr')");
    result.checks.title = await ev('document.title');
    result.checks.scripts = await ev("Array.from(document.scripts).map(function(s){return s.src.replace(location.origin,'')+'|'+(s.textContent.length)}).join(',')");
    result.checks.problems = problems;
    result.ok = result.checks.tick_text === '1 giờ 00 phút' && /cập nhật tự động · /.test(result.checks.live_note) && result.checks.rows_replaced === true && problems.length === 0 && result.checks.rows_before > 0;
  } catch (e) { result.error = String(e); }
  cleanup();
  console.log(JSON.stringify(result));
  process.exit(result.ok ? 0 : 1);
})();
