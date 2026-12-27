// Optional integration test. Requires Chrome, playwright-core, and sweat mcp --setup.
const { chromium } = require('playwright-core');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { once } = require('node:events');
const { createInterface } = require('node:readline');
const { execFileSync, spawn } = require('node:child_process');

const cwd = fs.mkdtempSync(path.join(os.tmpdir(), 'sweat-panel-'));
const opts = {cwd, env: {...process.env, SWEAT_HISTORY: 'off'}};
const python = process.env.PYTHON || (process.platform === 'win32' ? 'python' : 'python3');
const kit = path.resolve(__dirname, '../sweat');
const file = process.platform === 'win32' ? 'numbers.swt.exe' : 'numbers.swt';

function commit(code, artifact = 'new') {
  const cmd = [kit, 'code', '--root', cwd, '--file', file, '--write', '--commit', artifact];
  const receipt = JSON.parse(execFileSync(python, cmd, {...opts, input: code + '\nsw.test()\n'}));
  assert.equal(receipt.status, 'saved');
  assert.equal(receipt.result.passed, 2);
  return receipt;
}

async function values(page, quantity, total) {
  await page.waitForFunction(([q,t]) => {
    const [count,price] = document.querySelectorAll('output');
    return count?.value === String(q) && price?.value === String(t);
  }, [quantity,total], {timeout: 3500});
  assert.equal(await page.locator('input').inputValue(), String(quantity));
}

async function main() {
  let browser, server;
  try {
    const created = commit("sw.new('panel')");
    server = spawn(python, [kit, 'serve', file, '--panel'], {...opts, stdio: ['ignore','pipe','inherit']});
    const lines = createInterface({input: server.stdout});
    const [line] = await Promise.race([
      once(lines,'line'),
      once(server,'exit').then(() => { throw Error('Could not start panel'); }),
    ]);
    const {host,port} = JSON.parse(line);
    assert.equal(host, '127.0.0.1');
    browser = await chromium.launch({channel: 'chrome'});
    const pages = await Promise.all([browser.newPage(), browser.newPage()]);
    const errors = [];
    await Promise.all(pages.map(async (p,i) => {
      p.on('pageerror', err => errors.push(err.message));
      await p.setViewportSize({width: i ? 360 : 1180, height: 800});
      await p.goto('http://' + host + ':' + port + '/', {timeout:5000});
      await values(p, 3, 21);
      assert.equal(await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    }));
    await pages[0].locator('input').press('ArrowRight');
    await Promise.all(pages.map(p => values(p, 4, 28)));
    const changed = commit([
      "sw.set('calc.price',11)",
      "sw.put('calc.three','case',1,3,'0300000000000000',33,'0300000021000000')",
      "sw.put('calc.reset','case',2,1,'040000001c000000',11,'010000000b000000')",
    ].join('\n'), created.artifact);
    for(const p of pages){
      await values(p, 4, 44);
      assert.match(await p.locator('footer').innerText(), new RegExp(changed.revision.slice(0,12)));
    }
    await pages[1].locator('button').click();
    await Promise.all(pages.map(p => values(p, 1, 11)));
    assert.deepEqual(errors, []);
    console.log('Both tabs followed 21 → 28 → 44 → 11 with one live price edit and no page reload.');
  } finally {
    if(browser) await browser.close();
    if(server && server.exitCode === null && server.signalCode === null) {
      const stopped = once(server,'exit');
      server.kill('SIGINT');
      await stopped;
    }
    fs.rmSync(cwd, {force:true, recursive:true});
  }
}
main().catch(e => { console.error(e); process.exitCode = 1; });
