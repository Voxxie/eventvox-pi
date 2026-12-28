// De agent (pi/agent.py) tegen een echte Chromium met debugpoort, zoals op de Pi:
// window.WebKiosk alleen op de scanterminal, de staat in getStatus(), opdrachten één keer per id (herstarten en
// bijwerken als proef), instellingen per versie, diagnose één keer, Zoek mij en een gevraagde browserherstart.
//   node --test tests/agent.test.mjs                    (Playwright met Chromium, Python 3)
//   FRONTEND=/pad/naar/eventvox-frontend node --test …  ook tegen de echte scanterminal van EventVOX
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { appendFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, symlinkSync, writeFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { createServer as createNetServer } from 'node:net';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { after, before, test } from 'node:test';
import { fileURLToPath } from 'node:url';

const { chromium } = createRequire(import.meta.url)('playwright');
const AGENT = fileURLToPath(new URL('../pi/agent.py', import.meta.url));
const PORT = 9300 + Math.floor(Math.random() * 500);
// De wekker van de bonprinter (in het echt 8787)
const WOKEN_WAIT = 15500; // the agent counts a bon as woken up to 15 s after a wake-up call
// Testpoorten onder 32768: daarboven deelt Linux poorten uit aan uitgaande verbindingen (ip_local_port_range), en dan
// kan een verbinding van de agent of Chromium de poort bezet houden als de nagebootste printer opnieuw luistert
const WAKE = 20000 + Math.floor(Math.random() * 6000);
// Een netwerkprinter (in het echt poort 9100) op 127.0.0.1
const NETP = 26000 + Math.floor(Math.random() * 6000);
// De webpagina van een netwerkprinter (in het echt poort 80)
const HTTPP = 14000 + Math.floor(Math.random() * 6000);
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
async function until(fn, ms = 8000) {
    const end = Date.now() + ms;
    for (;;) {
        const v = await fn();
        if (v) return v;
        if (Date.now() > end) throw new Error('timeout: ' + fn);
        await wait(100);
    }
}

let browser, agent, stateDir, server, base, agentOut = '';
const hits = [];
before(async () => {
    // Een kleine "scanterminal" en een andere pagina op een eigen poort
    server = createServer((req, res) => {
        hits.push(req.url);
        res.setHeader('content-type', 'text/html');
        res.end(req.url.startsWith('/scanterminal') ? '<!doctype html><title>terminal</title><p>scanterminal</p>' : '<!doctype html><p>iets anders</p>');
    });
    await new Promise((r) => server.listen(0, '127.0.0.1', r));
    base = `http://127.0.0.1:${server.address().port}`;
    browser = await chromium.launch({ args: [`--remote-debugging-port=${PORT}`, '--autoplay-policy=no-user-gesture-required'] });
    stateDir = mkdtempSync(join(tmpdir(), 'evx-pi-'));
    mkdirSync(join(stateDir, 'home'));
    mkdirSync(join(stateDir, 'rpic'));
    mkdirSync(join(stateDir, 'units'));
    // Een nagebootst /sys: netwerk en DMI van de echte, plus een USB-printer achter lp0 (de fabrikant zet de test)
    const sys = join(stateDir, 'sys');
    mkdirSync(join(sys, 'class', 'usbmisc', 'lp0'), { recursive: true });
    mkdirSync(join(sys, 'devices', 'usb1', '1-1', '1-1:1.0'), { recursive: true });
    for (const d of ['net', 'dmi']) if (existsSync(`/sys/class/${d}`)) symlinkSync(`/sys/class/${d}`, join(sys, 'class', d));
    symlinkSync(join(sys, 'devices', 'usb1', '1-1', '1-1:1.0'), join(sys, 'class', 'usbmisc', 'lp0', 'device'));
    usbPrinter('0519', 'Star', 'TSP143IIIU');
    writeFileSync(join(stateDir, 'arp'), 'IP address       HW type     Flags       HW address            Mask     Device\n127.0.0.1        0x1         0x2         00:11:62:AA:BB:CC     *        eth0\n');
    agent = spawn('python3', [AGENT], {
        env: { ...process.env, EVX_PI_CDP: `http://127.0.0.1:${PORT}`, EVX_PI_STATE: stateDir, EVX_PI_DRYRUN: '1', EVX_PI_TICK: '0.3',
            // Wifi: wifi.py zonder sudo, met een nagebootste nmcli
            EVX_PI_WIFI: fileURLToPath(new URL('../pi/wifi.py', import.meta.url)), EVX_PI_SSH: fileURLToPath(new URL('../pi/ssh.py', import.meta.url)), EVX_PI_SSH_HOME: join(stateDir, 'home'),
            // NFC: nummers uit een bestand in plaats van een lezer; onderhoud: een bestand in plaats van systemctl
            EVX_PI_NFC_FAKE: join(stateDir, 'nfc'), EVX_PI_SYSTEMCTL: fileURLToPath(new URL('./fake-systemctl', import.meta.url)), FAKE_SYSTEMCTL: join(stateDir, 'units'), NMCLI: fileURLToPath(new URL('./fake-nmcli', import.meta.url)), FAKE_NM: stateDir,
            EVX_PI_ROOT_FAIL: join(stateDir, 'root-fail'),
            // De bonprinter: een bestand in plaats van /dev/usb/lp0 (er pas als de test hem "aansluit")
            EVX_PI_PRINTER: join(stateDir, 'lp0'), EVX_PI_PRINTER_DIR: stateDir, EVX_PI_WAKE_PORT: String(WAKE), EVX_PI_SYSFS: join(stateDir, 'sys'),
            // Netwerkprinters zoeken: alleen 127.0.0.1 op NETP (in het echt de /24 op 9100), zoals in het echt alleen bij het
            // aanzetten en op verzoek (scan_printers); het MAC-adres uit een eigen ARP-tabel
            EVX_PI_SCAN_HOSTS: '127.0.0.1', EVX_PI_SCAN_PORT: String(NETP), EVX_PI_HTTP_PORT: String(HTTPP), EVX_PI_NET_CHECK: '0.5', EVX_PI_NOT_RECEIPT: '1', EVX_PI_ARP: join(stateDir, 'arp'),
            EVX_PI_RPI_CONNECT: fileURLToPath(new URL('./fake-rpi-connect', import.meta.url)), FAKE_RPIC: join(stateDir, 'rpic'),
            EVX_PI_PAGE_MATCH: '^http://127\\.0\\.0\\.1:\\d+/scanterminal' },
    });
    agent.stdout.on('data', (d) => { agentOut += d; });
    agent.stderr.on('data', (d) => { agentOut += d; });
});
after(async () => {
    agent?.kill();
    await browser?.close();
    server?.close();
});

async function terminalPage() {
    const page = await browser.newPage();
    await page.goto(`${base}/scanterminal/?serial=abc`);
    await page.waitForFunction(() => typeof window.WebKiosk?.getStatus === 'function', null, { timeout: 20000 });
    return page;
}
const status = (page) => page.evaluate(() => JSON.parse(window.WebKiosk.getStatus()));

test('window.WebKiosk on the scanterminal with the Pi\'s state; not on another page', async () => {
    const page = await terminalPage();
    const s = await status(page);
    assert.equal(s.app, 'pi');
    assert.equal(s.version, '0.0.0-dev');
    assert.equal(s.channel, 'stable');
    assert.ok(Number.isInteger(s.uptime_s));
    assert.equal(typeof s.pi, 'object');
    assert.equal(s.wifi_version, '', 'wifi_version (empty) tells EventVOX this version takes wifi networks');
    assert.equal(await page.evaluate(() => window.WebKiosk.nfcAvailable()), false);
    // getNetwork: uplink and cable as in the status (the scanterminal shows a cable icon on the cable)
    const net = JSON.parse(await page.evaluate(() => window.WebKiosk.getNetwork()));
    assert.deepEqual(Object.keys(net).sort(), ['ethernet', 'uplink']);
    assert.equal(net.uplink, s.uplink ?? null);
    // Rust sinds de laatste toets (voor 's nachts herladen)
    await page.keyboard.press('a');
    assert.ok(await page.evaluate(() => window.__evxPiIdleSeconds()) < 2);
    // After a reload it is there again, before the page's own scripts
    await page.reload();
    await page.waitForFunction(() => typeof window.WebKiosk?.command === 'function');
    const other = await browser.newPage();
    await other.goto(`${base}/elders`);
    await wait(800);
    assert.equal(await other.evaluate(() => typeof window.WebKiosk), 'undefined');
    await other.close();
    await page.close();
});

test('a command runs once per id and is reported done; reboot and update (dry run); settings once per version', async () => {
    const page = await terminalPage();
    await page.evaluate(() => window.WebKiosk.command(JSON.stringify({ id: 7, command: 'reboot' })));
    await until(async () => (await status(page)).command_done === 7);
    await page.evaluate(() => window.WebKiosk.command(JSON.stringify({ id: 7, command: 'reboot' })));
    await page.evaluate(() => window.WebKiosk.command(JSON.stringify({ id: 8, command: 'update' })));
    await until(async () => (await status(page)).command_done === 8);
    // Only EventVOX-Pi (no Linux, no reboot of the Pi): its own root action
    await page.evaluate(() => window.WebKiosk.command(JSON.stringify({ id: 9, command: 'update_app' })));
    // Maintenance at once with the command, not only when the next round sees the update running
    await page.getByText('De terminal wordt bijgewerkt').waitFor({ timeout: 700 });
    await wait(1500);
    assert.deepEqual(readFileSync(join(stateDir, 'dryrun-actions'), 'utf8').trim().split('\n'), ['reboot', 'update', 'update-app']);
    // A half-updated Pi whose root helper does not know update-app yet: then everything (that repairs it)
    writeFileSync(join(stateDir, 'root-fail'), 'update-app\n');
    await page.evaluate(() => window.WebKiosk.command(JSON.stringify({ id: 10, command: 'update_app' })));
    await wait(1500);
    assert.deepEqual(readFileSync(join(stateDir, 'dryrun-actions'), 'utf8').trim().split('\n'), ['reboot', 'update', 'update-app', 'update-app', 'update']);
    rmSync(join(stateDir, 'root-fail'));
    // Settings: what a Pi uses; the rest (NFC, volume) is not for a Pi
    await page.evaluate(() => window.WebKiosk.applySettings(JSON.stringify({ version: 3, values: { update_channel: 'beta', volume_lock: 60, nightly_hour: 5 } })));
    await until(async () => (await status(page)).settings_version === 3);
    assert.equal((await status(page)).channel, 'beta');
    const saved = JSON.parse(readFileSync(join(stateDir, 'state.json'), 'utf8'));
    assert.deepEqual(saved.settings, { update_channel: 'beta', nightly_hour: 5 });
    await page.close();
});

test('wifi networks from EventVOX: set once per version (wifi.py with a fake nmcli), reported in the status', async () => {
    const page = await terminalPage();
    const wifi = { version: 'aaaaaaaaaaaaaaaa', networks: [{ ssid: 'EventVOX-Scan', security: 'WPA', password: 'scan-wachtwoord-1', hidden: false, priority: 50 }] };
    await page.evaluate((w) => window.WebKiosk.setWifiProfiles(JSON.stringify(w)), wifi);
    await until(async () => (await status(page)).wifi_version === 'aaaaaaaaaaaaaaaa');
    const s = await status(page);
    assert.match(s.wifi_result, /1 ingesteld \(EventVOX-Scan\)/);
    assert.doesNotMatch(JSON.stringify(s), /scan-wachtwoord/, 'the password in the status');
    assert.doesNotMatch(readFileSync(join(stateDir, 'log.txt'), 'utf8'), /scan-wachtwoord/, 'the password in the log');
    // The same version again: nothing
    const before = readFileSync(join(stateDir, 'calls'), 'utf8');
    await page.evaluate((w) => window.WebKiosk.setWifiProfiles(JSON.stringify(w)), wifi);
    await wait(800);
    assert.equal(readFileSync(join(stateDir, 'calls'), 'utf8'), before, 'applied twice');
    await page.close();
});

test('SSH keys from EventVOX: in authorized_keys once per version, reported in the status', async () => {
    const page = await terminalPage();
    assert.equal((await status(page)).ssh_version, '', 'ssh_version (empty) tells EventVOX this Pi takes SSH keys');
    const ssh = { version: 'bbbbbbbbbbbbbbbb', keys: ['ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIGFoHZFVa9sx/pABql+KY2/5u+XxycAQKk+P814wP5jo eventvox:Hans'] };
    await page.evaluate((k) => window.WebKiosk.setSshKeys(JSON.stringify(k)), ssh);
    await until(async () => (await status(page)).ssh_version === 'bbbbbbbbbbbbbbbb');
    assert.match((await status(page)).ssh_result, /1 sleutel \(Hans\)/);
    assert.match(readFileSync(join(stateDir, 'home', '.ssh', 'authorized_keys'), 'utf8'), /eventvox:Hans/);
    await page.close();
});

test('an NFC reader without keyboard mode (PC/SC): the number is typed with Enter, once while the card lies there', async () => {
    const page = await terminalPage();
    // Zoals de scanterminal: losse keydown-events op document (geen invoerveld)
    await page.evaluate(() => {
        window.__typed = [];
        let buf = '';
        document.addEventListener('keydown', (e) => {
            if (e.key === 'Enter') { window.__typed.push(buf); buf = ''; } else if (e.key.length === 1) buf += e.key;
        });
    });
    appendFileSync(join(stateDir, 'nfc'), '04A1B2C3\n04A1B2C3\n');
    await until(() => page.evaluate(() => window.__typed.length >= 1));
    await wait(600);
    assert.deepEqual(await page.evaluate(() => window.__typed), ['04A1B2C3'], 'typed twice while the card lay there');
    await wait(1300);
    appendFileSync(join(stateDir, 'nfc'), '04A1B2C3\n');
    await until(() => page.evaluate(() => window.__typed.length === 2));
    assert.doesNotMatch(readFileSync(join(stateDir, 'log.txt'), 'utf8'), /04A1B2C3/, 'the number in the log');
    await page.close();
});

test('maintenance: on the screen while updating (the oneshot service is "activating"), gone afterwards', async () => {
    const page = await terminalPage();
    const unit = join(stateDir, 'units', 'eventvox-pi-update.service');
    writeFileSync(unit, 'activating\n');
    await page.getByText('De terminal wordt bijgewerkt').waitFor({ timeout: 8000 });
    // Also after a reload
    await page.reload();
    await page.getByText('De terminal wordt bijgewerkt').waitFor({ timeout: 8000 });
    // systemctl does not answer (a busy Pi), or says "not running" once or twice: the screen stays (never gone in between)
    await page.evaluate(() => {
        window.__gone = false;
        new MutationObserver((list) => list.forEach((m) => m.removedNodes.forEach((n) => {
            if (n.nodeType === 1 && n.hasAttribute('data-evx-maintenance')) window.__gone = true;
        }))).observe(document.documentElement, { childList: true });
    });
    writeFileSync(join(stateDir, 'units', 'fail'), '');
    await wait(1500);
    rmSync(join(stateDir, 'units', 'fail'));
    writeFileSync(unit, 'inactive\n');
    await wait(350);
    writeFileSync(unit, 'activating\n');
    await wait(1000);
    assert.equal(await page.evaluate(() => window.__gone), false, 'maintenance flickered away');
    writeFileSync(unit, 'inactive\n');
    await page.getByText('De terminal wordt bijgewerkt').waitFor({ state: 'detached', timeout: 8000 });
    // Only EventVOX-Pi: its own service, the same screen
    const app = join(stateDir, 'units', 'eventvox-pi-update-app.service');
    writeFileSync(app, 'activating\n');
    await page.getByText('De terminal wordt bijgewerkt').waitFor({ timeout: 8000 });
    writeFileSync(app, 'inactive\n');
    await page.getByText('De terminal wordt bijgewerkt').waitFor({ state: 'detached', timeout: 8000 });
    await page.close();
});

test('diagnosis: the log goes with getStatus once', async () => {
    const page = await terminalPage();
    await page.evaluate(() => window.WebKiosk.requestDiagnostics());
    const log = await until(() => page.evaluate(() => JSON.parse(window.WebKiosk.getStatus()).log));
    assert.match(log, /Diagnose gevraagd door EventVOX/);
    assert.match(log, /--- Pi:/);
    assert.equal((await status(page)).log, undefined, 'the log twice');
    await page.close();
});

test('Zoek mij: a flashing screen that a key stops; reload', async () => {
    const page = await terminalPage();
    await page.evaluate(() => window.WebKiosk.command(JSON.stringify({ id: 12, command: 'locate' })));
    await page.getByText('Hier ben ik!').waitFor({ timeout: 8000 });
    await page.keyboard.press('a');
    await page.getByText('Hier ben ik!').waitFor({ state: 'detached' });
    await page.evaluate(() => { window.__before = 1; });
    await page.evaluate(() => window.WebKiosk.command(JSON.stringify({ id: 13, command: 'reload' })));
    await until(() => page.evaluate(() => window.__before === undefined).catch(() => false));
    await page.close();
});

test('the real scanterminal of EventVOX hands the Pi\'s state and a command over (FRONTEND)', { skip: !process.env.FRONTEND && 'FRONTEND niet gezet' }, async () => {
    const { startFrontend } = await import(join(process.env.FRONTEND, 'tests/browser/harness.mjs'));
    const frontend = await startFrontend();
    const beats = [];
    const sent = [];
    let command = { id: 14, command: 'update' };
    const context = await browser.newContext();
    await context.addInitScript(() => {
        localStorage.setItem('eventvox.terminal.token', 'terminal-token');
    });
    const T = 'dddddddd-1111-4111-8111-111111111111';
    const CP = 'dddddddd-3333-4333-8333-333333333333';
    await context.route(/^https:\/\/api\.eventvox\.nl\//, async (route) => {
        const url = new URL(route.request().url());
        sent.push(`${route.request().method()} ${url.pathname} ${route.request().postData() ?? ''}`);
        if (url.pathname === '/terminal/heartbeat') {
            const body = JSON.parse(route.request().postData() || '{}');
            beats.push(body);
            if (command && body.kiosk_status?.command_done === command.id) command = null;
            return route.fulfill({ json: { terminal_uuid: 'dddddddd-2222-4222-8222-222222222222', status: 'active', heartbeat_seconds: 60,
                server_time: new Date().toISOString(), name: 'Pi bij de ingang', mode: 'kiosk', tenant_uuid: T, tenant_name: 'Stichting Testdorp',
                checkpoint: { checkpoint_uuid: CP, name: 'Hoofdingang', is_active: true, result_seconds: 4, progress_days: null },
                checkpoint_changed_at: null, checkpoints: [], message: null, message_html: null, kiosk_command: command } });
        }
        return route.fulfill({ status: 404, json: { error: 'Not found' } });
    });
    const page = await context.newPage();
    await page.goto(`${frontend.url}/scanterminal/?serial=abc`);
    try {
        await until(() => beats.some((b) => b.kiosk_status?.command_done === 14), 15000);
        assert.ok(beats.some((b) => b.kiosk_status?.app === 'pi' && b.kiosk_status?.pi), 'no Pi state in the heartbeat');
        assert.equal(command, null, 'the command was not reported done');
        assert.ok(readFileSync(join(stateDir, 'dryrun-actions'), 'utf8').includes('update'));
        // A card on a PC/SC reader: typed into the real scanterminal, which scans it
        appendFileSync(join(stateDir, 'nfc'), '04C0FFEE\n');
        await until(() => sent.some((x) => x.includes('04C0FFEE')), 10000);
    } finally {
        await context.close();
        frontend.stop();
    }
});

test('the real scanterminal with a printer_name fetches a bon, the Pi prints it and the answer goes back (FRONTEND)', { skip: !process.env.FRONTEND && 'FRONTEND niet gezet' }, async () => {
    const { startFrontend } = await import(join(process.env.FRONTEND, 'tests/browser/harness.mjs'));
    const frontend = await startFrontend();
    const lp = join(stateDir, 'lp0');
    writeFileSync(lp, '');
    const JOB = 'dddddddd-9999-4999-8999-999999999999';
    let fetched = 0;
    const answers = [];
    const context = await browser.newContext();
    await context.addInitScript(() => { localStorage.setItem('eventvox.terminal.token', 'terminal-token'); });
    await context.route(/^https:\/\/api\.eventvox\.nl\//, async (route) => {
        const url = new URL(route.request().url());
        if (url.pathname === '/terminal/heartbeat') {
            return route.fulfill({ json: { terminal_uuid: 'dddddddd-2222-4222-8222-222222222222', status: 'active', heartbeat_seconds: 60,
                server_time: new Date().toISOString(), name: 'Pi bar', mode: 'kiosk', tenant_uuid: 'dddddddd-1111-4111-8111-111111111111',
                tenant_name: 'Stichting Testdorp', checkpoint: null, checkpoint_changed_at: null, checkpoints: [], message: null, message_html: null,
                printer_name: 'Bonprinter bar' } });
        }
        if (url.pathname === '/terminal/print' && route.request().method() === 'GET') {
            fetched++;
            return route.fulfill({ json: { jobs: fetched === 1 ? [{ job_uuid: JOB, document: BON(base), width_mm: 80 }] : [] } });
        }
        if (url.pathname === `/terminal/print/${JOB}`) {
            answers.push(JSON.parse(route.request().postData()));
            return route.fulfill({ json: { ok: true } });
        }
        return route.fulfill({ status: 404, json: { error: 'Not found' } });
    });
    const page = await context.newPage();
    await page.goto(`${frontend.url}/scanterminal/?serial=abc`);
    try {
        await until(() => answers.length === 1, 20000);
        assert.deepEqual(answers, [{ ok: true }]);
        assert.equal(parseStar(readFileSync(lp)).cuts.length, 2);
    } finally {
        await context.close();
        frontend.stop();
        rmSync(lp);
    }
});

test('Scherm opfrissen: colours over the whole page; a key stops it and does not reach the page', async () => {
    const page = await terminalPage();
    await page.evaluate(() => { window.__keys = []; document.addEventListener('keydown', (e) => window.__keys.push(e.key)); });
    await page.evaluate(() => window.WebKiosk.command(JSON.stringify({ id: 15, command: 'refresh_screen' })));
    await page.locator('[data-evx-refresh]').waitFor({ timeout: 8000 });
    const first = await page.locator('[data-evx-refresh]').evaluate((el) => getComputedStyle(el).backgroundColor);
    await page.waitForFunction((c) => getComputedStyle(document.querySelector('[data-evx-refresh]')).backgroundColor !== c, first, { timeout: 4000 });
    await page.keyboard.press('a');
    await page.locator('[data-evx-refresh]').waitFor({ state: 'detached', timeout: 4000 });
    assert.deepEqual(await page.evaluate(() => window.__keys), [], 'the key that stopped it reached the page');
    await page.close();
});

test('Raspberry Pi Connect from EventVOX: a sign-in link in the status until approved, then signed in; sign out', async () => {
    const page = await terminalPage();
    await until(async () => (await status(page)).connect?.installed === true);
    assert.equal((await status(page)).connect.signed_in, false);
    await page.evaluate(() => window.WebKiosk.command(JSON.stringify({ id: 16, command: 'connect_signin' })));
    await until(async () => (await status(page)).connect?.verify_url === 'https://connect.raspberrypi.com/verify/ABCD-1234');
    assert.ok((await status(page)).connect.verify_until);
    writeFileSync(join(stateDir, 'rpic', 'approved'), '');
    await until(async () => (await status(page)).connect?.signed_in === true && !(await status(page)).connect.verify_url);
    assert.ok(!readFileSync(join(stateDir, 'log.txt'), 'utf8').includes('verify/'), 'the link is not in the log');
    await page.evaluate(() => window.WebKiosk.command(JSON.stringify({ id: 17, command: 'connect_signout' })));
    await until(async () => (await status(page)).connect?.signed_in === false);
    await page.close();
});

// Star Graphic Mode (printer.py) terug naar regels: hoeveel regels, de breedste regel, waar gesneden wordt, zwarte punten
// Welke USB-printer er achter lp0 hangt (fabrikantcode, zoals in /sys)
function usbPrinter(vendor, manufacturer, product) {
    const dir = join(stateDir, 'sys', 'devices', 'usb1', '1-1');
    writeFileSync(join(dir, 'idVendor'), vendor + '\n');
    writeFileSync(join(dir, 'manufacturer'), manufacturer + '\n');
    writeFileSync(join(dir, 'product'), product + '\n');
}

// ESC/POS (printer.escpos) terug naar regels: zoals parseStar
function parseEscpos(buf) {
    const out = { init: false, rows: 0, widest: 0, cuts: [], black: 0, cutEnd: null };
    let i = 0;
    while (i < buf.length) {
        if (buf[i] === 0x1b && buf[i + 1] === 0x40) { out.init = true; i += 2; }
        else if (buf[i] === 0x1d && buf[i + 1] === 0x76 && buf[i + 2] === 0x30) {
            const w = buf[i + 4] + buf[i + 5] * 256;
            const h = buf[i + 6] + buf[i + 7] * 256;
            assert.ok(h <= 128, `strook van ${h} regels`);
            for (let k = 0; k < w * h; k++) for (let b = buf[i + 8 + k]; b; b &= b - 1) out.black++;
            out.widest = Math.max(out.widest, w);
            out.rows += h;
            i += 8 + w * h;
        } else if (buf[i] === 0x1b && buf[i + 1] === 0x4a) { out.rows += buf[i + 2]; i += 3; }
        else if (buf[i] === 0x1d && buf[i + 1] === 0x56) {
            const kind = String.fromCharCode(buf[i + 2]);
            i += 4;
            if (i >= buf.length) out.cutEnd = kind;
            else out.cuts.push(out.rows);
        } else {
            throw new Error(`onbekende byte ${buf[i]} op ${i}`);
        }
    }
    return out;
}

function parseStar(buf) {
    const ESC = 0x1b;
    const out = { header: [], rows: 0, widest: 0, cuts: [], black: 0, end: false };
    let i = 0;
    const param = () => { const start = i; while (buf[i] !== 0) i++; const v = buf.subarray(start, i).toString(); i++; return v; };
    while (i < buf.length) {
        if (buf[i] === 0x62) {
            const n = buf[i + 1] + buf[i + 2] * 256;
            for (let k = 0; k < n; k++) for (let b = buf[i + 3 + k]; b; b &= b - 1) out.black++;
            out.widest = Math.max(out.widest, n);
            out.rows++;
            i += 3 + n;
        } else if (buf[i] === ESC && buf[i + 1] === 0x0c && buf[i + 2] === 0) {
            out.cuts.push(out.rows);
            i += 3;
        } else if (buf[i] === ESC && buf[i + 1] === 0x2a && buf[i + 2] === 0x72) {
            const cmd = String.fromCharCode(buf[i + 3]);
            i += 4;
            if (cmd === 'Y') out.rows += Number(param());
            else if (cmd === 'B') out.end = true;
            else if ('PEF'.includes(cmd)) out.header.push(cmd + param());
            else out.header.push(cmd);
        } else {
            throw new Error(`onbekende byte ${buf[i]} op ${i}`);
        }
    }
    return out;
}

/** A black PNG of 40 x 16 pixels (as the logo of a bon: a data: URL in the bon itself) */
const BLACK_PNG = 'iVBORw0KGgoAAAANSUhEUgAAACgAAAAQCAAAAABBvGJxAAAAD0lEQVR4nGNgGAWjYPAAAAKQAAEY2THUAAAAAElFTkSuQmCC';

const BON = (base) => `<!doctype html><html><head><style>
    @page { size: 80mm auto; margin: 0; } body { margin: 0; padding: 3mm; width: 80mm; font: 12px sans-serif; }
    .own { break-before: page; } .box { height: 8mm; background: #000; }
    @media screen { body { background: #000; } .toolbar { display: block; height: 50mm; background: #000; } }
    @media print { .toolbar { display: none; } }
</style></head><body><div class="toolbar"></div><h1>Stichting Testdorp</h1><p>Kassabon</p>
    <div class="own"><div class="box"></div><p>Ticket 1 van 2</p></div><div class="own"><div class="box"></div><p>Ticket 2 van 2</p></div>
    <img src="${base}/track-img"><script>fetch('${base}/track-script'); document.body.innerHTML += '<div style="height:500mm"></div>';</script>
</body></html>`;

async function printBon(page, job) {
    return page.evaluate((j) => new Promise((resolve) => {
        window.addEventListener('webkiosk-print', (e) => { if (e.detail.id === j.id) resolve(e.detail); });
        window.WebKiosk.print(JSON.stringify(j));
    }), job);
}

test('a kassabon prints on a USB printer as Star raster (and ESC/POS for an Epson): drawn without scripts or network, cut per ticket; no printer: a clear error', async () => {
    const page = await terminalPage();
    const lp = join(stateDir, 'lp0');
    assert.equal(await page.evaluate(() => window.WebKiosk.hasPrinter()), false);
    const before = (await status(page)).printer;
    assert.equal(before.connected, false);
    const printedBefore = before.printed;
    // Not connected: the kassa hears why
    assert.deepEqual(await printBon(page, { id: 'job-1', document: BON(base), width_mm: 80 }), { id: 'job-1', ok: false, error: 'Geen printer aangesloten' });
    assert.equal((await status(page)).printer.error, 'Geen printer aangesloten');

    writeFileSync(lp, '');
    await until(async () => page.evaluate(() => window.WebKiosk.hasPrinter()));
    hits.length = 0;
    const started = Date.now();
    assert.deepEqual(await printBon(page, { id: 'job-2', document: BON(base), width_mm: 80 }), { id: 'job-2', ok: true });
    const took = Date.now() - started;
    const star = parseStar(readFileSync(lp));
    assert.deepEqual(star.header, ['R', 'A', 'P0', 'F13', 'E13']);
    assert.ok(star.end, 'raster off at the end (cut)');
    assert.ok(star.widest <= 72 && star.widest > 60, `576 dots wide: widest line ${star.widest} bytes`);
    // Print view: no screen styles (black background, toolbar), the script did not run (no 500 mm block)
    const mm = star.rows / 8;
    assert.ok(mm > 30 && mm < 90, `${mm} mm long`);
    assert.ok(star.black < star.rows * 576 * 0.45, `mostly white: the screen style (black) was not used: ${star.black} of ${star.rows * 576}`);
    // Cut before each ticket (two .own), the second after the first
    assert.equal(star.cuts.length, 2);
    assert.ok(star.cuts[0] > 8 * 10 && star.cuts[1] > star.cuts[0] + 8 * 8, `cuts at ${star.cuts}`);
    assert.deepEqual(hits.filter((h) => h.startsWith('/track')), [], 'nothing fetched from the network');
    const s = (await status(page)).printer;
    assert.equal(s.connected, true);
    assert.equal(s.printed, printedBefore + 1);
    assert.equal(s.error, undefined);
    assert.match(s.last_printed_at, /^\d{4}-\d\d-\d\dT/);
    // 58 mm: narrower
    assert.deepEqual(await printBon(page, { id: 'job-3', document: BON(base), width_mm: 58 }), { id: 'job-3', ok: true });
    assert.ok(parseStar(readFileSync(lp)).widest <= 48);
    // Nonsense: no answer for an id that is not one, a clear error for an empty bon
    assert.deepEqual(await printBon(page, { id: 'job-4', document: ' ', width_mm: 80 }), { id: 'job-4', ok: false, error: 'Ongeldige bon' });
    // The scanterminal's page stays the only page tab (the print tabs are closed)
    await wait(300);
    const tabs = JSON.parse(await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).text()).filter((t) => t.type === 'page');
    assert.ok(!tabs.some((t) => t.url === 'about:blank'), 'a print tab was left open');
    // Nothing of the bon in the log, only how it went (language, USB or network, how much black)
    assert.doesNotMatch(readFileSync(join(stateDir, 'log.txt'), 'utf8'), /Testdorp|Ticket/);
    assert.match(readFileSync(join(stateDir, 'log.txt'), 'utf8'), /Bon geprint \(\d+ mm, Star, USB, \d+% zwart, opgehaald zonder wekker, tekenen \d+,\d s, versturen \d+,\d s\)/);
    console.log(`bon getekend en omgezet in ${took} ms`);

    // The wekker: with a printer the kassa can wake the Pi on the local network; the scanterminal hears it at once
    await until(async () => (await status(page)).printer.wake_port === WAKE || (await fetch(`http://127.0.0.1:${WAKE}/wake`, { method: 'OPTIONS' }).then(() => true, () => false)));
    const ps = (await status(page)).printer;
    if (ps.wake_ip) {
        assert.equal(ps.wake_port, WAKE);
        assert.match(ps.wake_ip, /^(10\.|172\.(1[6-9]|2\d|3[01])\.|192\.168\.)/);
    }
    await page.evaluate(() => { window.__wakes = 0; window.addEventListener('webkiosk-print-wake', () => { window.__wakes++; }); });
    const pre = await fetch(`http://127.0.0.1:${WAKE}/wake`, { method: 'OPTIONS' });
    assert.equal(pre.status, 204);
    assert.equal(pre.headers.get('access-control-allow-private-network'), 'true');
    assert.equal(pre.headers.get('access-control-allow-origin'), '*');
    assert.equal(await page.evaluate(() => window.__wakes), 0, 'a preflight does not wake');
    assert.equal((await fetch(`http://127.0.0.1:${WAKE}/wake`, { method: 'POST' })).status, 204);
    await until(async () => (await page.evaluate(() => window.__wakes)) === 1);
    // At most a few times per second: a burst wakes once
    await wait(400);
    await Promise.all([1, 2, 3, 4, 5].map(() => fetch(`http://127.0.0.1:${WAKE}/wake`)));
    await wait(300);
    assert.equal(await page.evaluate(() => window.__wakes), 2);
    // https://ip:8787/wake (Safari, Firefox: no http from an https page): the TLS handshake itself is the wake-up
    // call; the Pi has no certificate and closes, the browser's error is ignored
    await wait(400);
    const tls = await import('node:tls');
    const tlsErr = await new Promise((res) => {
        const s = tls.connect({ host: '127.0.0.1', port: WAKE, rejectUnauthorized: false, servername: 'evx.invalid' });
        s.on('secureConnect', () => { s.destroy(); res(null); });
        s.on('error', (e) => res(e));
        s.on('close', () => res(new Error('closed')));
    });
    assert.ok(tlsErr, 'no TLS answer');
    await until(async () => (await page.evaluate(() => window.__wakes)) === 3);
    // A plain connection that sends nothing does not wake and does not hang the wekker
    const idle = (await import('node:net')).connect(WAKE, '127.0.0.1');
    await wait(400);
    assert.equal((await fetch(`http://127.0.0.1:${WAKE}/wake`, { method: 'POST' })).status, 204);
    await until(async () => (await page.evaluate(() => window.__wakes)) === 4);
    idle.destroy();
    assert.equal((await fetch(`http://127.0.0.1:${WAKE}/print`)).status, 404, 'only /wake');
    assert.doesNotMatch(readFileSync(join(stateDir, 'log.txt'), 'utf8'), /wake\b/i);

    // An Epson (or another ESC/POS printer) on USB: the same bon as GS v 0, cut per ticket (GS V 66, partial)
    usbPrinter('04b8', 'EPSON', 'TM-T20III');
    await until(async () => (await status(page)).printer.model === 'EPSON TM-T20III');
    assert.deepEqual(await printBon(page, { id: 'job-5', document: BON(base), width_mm: 80 }), { id: 'job-5', ok: true });
    const pos = parseEscpos(readFileSync(lp));
    assert.ok(pos.init, 'ESC @ first');
    assert.equal(pos.widest, 72, '576 dots wide');
    assert.ok(pos.rows / 8 > 30 && pos.rows / 8 < 90, `${pos.rows / 8} mm long`);
    assert.equal(pos.cuts.length, 2);
    assert.ok(pos.cuts[0] > 8 * 10 && pos.cuts[1] > pos.cuts[0] + 8 * 8, `cuts at ${pos.cuts}`);
    assert.equal(pos.cutEnd, 'B', 'partial cut at the end');
    // Just as much black as the Star bon of the same document (the same drawing)
    assert.ok(Math.abs(pos.black - star.black) < star.black * 0.02, `black ${pos.black} vs ${star.black}`);
    usbPrinter('0519', 'Star', 'TSP143IIIU');
    rmSync(lp);
    await page.close();
});

test('every printer the Pi finds is reported (USB by serial number, the network by MAC address); a bon goes to the printer EventVOX names, in its language and cut', async () => {
    const page = await terminalPage();
    const lp = join(stateDir, 'lp0');
    const dir = join(stateDir, 'sys', 'devices', 'usb1', '1-1');
    writeFileSync(join(dir, 'idProduct'), '0003\n');
    writeFileSync(join(dir, 'serial'), 'STAR 1234/x\n');
    writeFileSync(lp, '');
    const usb = await until(async () => (await status(page)).printers?.find((p) => p.kind === 'usb' && p.connected));
    assert.deepEqual(usb, { uid: 'usb:0519:0003:STAR1234x', kind: 'usb', model: 'Star TSP143IIIU', device: lp, connected: true });

    // A network printer (ESC/POS on port 9100) turns up. Not searched for until EventVOX turns printer_scan on for this
    // terminal; then found by the scan, its MAC address from the ARP table. The Pi asks it how it is (DLE EOT 1, 2, 4):
    // it answers like an Epson (paper out when paperOut); those connections are no bon
    const got = [];
    let paperOut = false;
    // A Star printer sends its status (ASB) by itself: starAfter is what it says when the bon is in
    let starAfter = null;
    const net = createNetServer({ allowHalfOpen: true }, (c) => {
        const parts = [];
        let asking = null;
        c.on('data', (d) => {
            if (asking === null) asking = d[0] === 0x10 && d[1] === 0x04 ? 'escpos' : d[0] === 0x1b && d[1] === 0x06 && d[2] === 0x01 ? 'star' : false;
            if (!asking) return parts.push(d);
            // After a Star bon the Pi asks like a Star (ESC ACK SOH): then the ASB
            if (asking === 'star') return c.write(Buffer.from([0x23, 0x86, 0, 0, 0, paperOut ? 0x08 : 0, 0, 0, 0]));
            for (let i = 0; i + 2 < d.length; i += 3) c.write(Buffer.from([d[i + 2] === 4 && paperOut ? 0x72 : 0x12]));
        });
        c.on('end', () => {
            if (parts.length) got.push(Buffer.concat(parts));
            c.end(parts.length && starAfter ? starAfter : undefined);
        });
        c.on('error', () => {});
    });
    // First an office printer (an MFP) on the same port: it takes the connection but does not answer the status
    // question. Never reported (a bon would be pages of nonsense); its web page names an MFP, so it gets no bytes at
    // all (on 9100 a status question is a print job too: an MFP wakes up and calibrates its scanner)
    const office = [];
    const officeSrv = createNetServer((c) => { c.on('data', (d) => office.push(d)); c.on('error', () => {}); });
    await new Promise((r) => officeSrv.listen(NETP, '127.0.0.1', r));
    const officeWeb = createServer((req, res) => res.end('<html><head><title>HP LaserJet Pro MFP M428fdw</title></head></html>'));
    await new Promise((r) => officeWeb.listen(HTTPP, '127.0.0.1', r));
    await wait(2500);
    assert.ok(!(await status(page)).printers.some((p) => p.kind === 'network'), 'no searching by default');
    await page.evaluate(() => window.WebKiosk.applySettings(JSON.stringify({ version: 50, values: { printer_scan: true } })));
    await until(() => /Geen bonprinter op 127\.0\.0\.1:\d+ \(kantoorprinter, niets gestuurd\)/.test(readFileSync(join(stateDir, 'log.txt'), 'utf8')), 10000);
    assert.ok(!(await status(page)).printers.some((p) => p.kind === 'network'), 'an office printer is no bon printer');
    assert.deepEqual(office, [], 'nothing sent to the office printer, not even a status question');
    await new Promise((r) => officeWeb.close(r));
    // Another one without such a web page: it gets only status questions
    await page.evaluate(() => window.WebKiosk.command(JSON.stringify({ id: 18, command: 'scan_printers' })));
    await until(() => office.length > 0, 10000);
    assert.ok(!(await status(page)).printers.some((p) => p.kind === 'network'), 'still no bon printer');
    assert.ok(office.every((d) => [[0x10, 0x04, 0x01], [0x1b, 0x06, 0x01]].some((q) => Buffer.from(q).equals(d))), 'only status questions');
    await new Promise((r) => officeSrv.close(r));
    await new Promise((r) => net.listen(NETP, '127.0.0.1', r));
    // Not searched again by itself (only at the start and on request)
    await wait(2500);
    assert.ok(!(await status(page)).printers.some((p) => p.kind === 'network'), 'no search again by itself');
    // On request from EventVOX: searched at once
    await page.evaluate(() => window.WebKiosk.command(JSON.stringify({ id: 19, command: 'scan_printers' })));
    const np = await until(async () => (await status(page)).printers?.find((p) => p.kind === 'network'), 10000);
    assert.deepEqual(np, { uid: 'net:00:11:62:aa:bb:cc', kind: 'network', model: `Netwerkprinter 127.0.0.1:${NETP}`, address: '127.0.0.1', device: `127.0.0.1:${NETP}`, connected: true });
    assert.match(readFileSync(join(stateDir, 'log.txt'), 'utf8'), /Netwerkprinter gevonden/);

    // EventVOX names the printer and how: full cut on the network printer, Star without cutting on USB
    assert.deepEqual(await printBon(page, { id: 'job-n1', document: BON(base), width_mm: 80, printer: { uid: np.uid, device: '/etc/passwd', lang: 'escpos', cut: 'full' } }), { id: 'job-n1', ok: true });
    await until(() => got.length === 1);
    const pos = parseEscpos(got[0]);
    assert.ok(pos.init && pos.cuts.length === 2, 'ESC/POS, cut per ticket');
    assert.equal(pos.cutEnd, 'A', 'full cut at the end');
    // The cash drawer: alone (ESC p 0, 50/500 ms), and before a bon; the Pi tells EventVOX it can (printer.drawer)
    assert.equal((await status(page)).printer.drawer, true, 'the Pi can open a cash drawer');
    assert.deepEqual(await printBon(page, { id: 'job-d1', document: null, drawer: true, width_mm: 80, printer: { uid: np.uid, lang: 'escpos', cut: 'full' } }), { id: 'job-d1', ok: true });
    await until(() => got.length === 2);
    assert.deepEqual([...got[1]], [0x1b, 0x70, 0x00, 0x19, 0xfa], 'only the drawer kick');
    assert.deepEqual(await printBon(page, { id: 'job-d2', document: BON(base), drawer: true, width_mm: 80, printer: { uid: np.uid, lang: 'escpos', cut: 'full' } }), { id: 'job-d2', ok: true });
    await until(() => got.length === 3);
    assert.deepEqual([...got[2].subarray(0, 5)], [0x1b, 0x70, 0x00, 0x19, 0xfa], 'the drawer first');
    assert.ok(parseEscpos(got[2].subarray(5)).init, 'then the bon');
    assert.deepEqual(await printBon(page, { id: 'job-d3', document: null, width_mm: 80, printer: { uid: np.uid, lang: 'escpos' } }),
        { id: 'job-d3', ok: false, error: 'Ongeldige bon' }, 'no document without the drawer');
    // Star on the network: after the bon the printer says how it is; paper out (or the cover open) is no "printed"
    starAfter = Buffer.from([0x23, 0x86, 0, 0, 0, 0x08, 0, 0, 0]);
    assert.deepEqual(await printBon(page, { id: 'job-s1', document: BON(base), width_mm: 80, printer: { uid: np.uid, lang: 'star', cut: 'full' } }),
        { id: 'job-s1', ok: false, error: 'Papier op (de bon is misschien niet of niet helemaal geprint)' });
    starAfter = Buffer.from([0x23, 0x86, 0, 0, 0, 0, 0, 0, 0]);
    // Right after a wake-up call from a kassa: the log says so (that is how a slow bon is explained)
    assert.equal((await fetch(`http://127.0.0.1:${WAKE}/wake`, { method: 'POST' })).status, 204);
    assert.deepEqual(await printBon(page, { id: 'job-s2', document: BON(base), width_mm: 80, printer: { uid: np.uid, lang: 'star', cut: 'full' } }), { id: 'job-s2', ok: true });
    assert.equal(parseStar(got.at(-1)).header[0], 'R', 'Star raster on the network');
    assert.match(readFileSync(join(stateDir, 'log.txt'), 'utf8'), /Bon geprint \(\d+ mm, Star, netwerk, \d+% zwart, gewekt door de kassa, tekenen \d+,\d s, versturen \d+,\d s\)/);
    // Counted per day: woken (by the wekker, or the scanterminal woken over the direct line: job.woken) or not
    const counts = async () => { const p = (await status(page)).printer; return [p.woken ?? 0, p.polled ?? 0, p.counted_on]; };
    const [w0, p0] = await counts();
    await wait(WOKEN_WAIT);
    assert.deepEqual(await printBon(page, { id: 'job-s3', document: BON(base), width_mm: 80, woken: true, printer: { uid: np.uid, lang: 'star', cut: 'full' } }), { id: 'job-s3', ok: true });
    assert.deepEqual(await printBon(page, { id: 'job-s4', document: BON(base), width_mm: 80, printer: { uid: np.uid, lang: 'star', cut: 'full' } }), { id: 'job-s4', ok: true });
    const today = new Date();
    const day = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, '0')}-${String(today.getDate()).padStart(2, '0')}`;
    assert.deepEqual(await counts(), [w0 + 1, p0 + 1, day]);
    assert.ok(w0 >= 1, 'the bon after the wekker counted as woken');
    starAfter = null;
    got.length = 1;
    // Paper out: the printer says so when asked, without a bon; the kassa hears it through EventVOX
    paperOut = true;
    await until(async () => (await status(page)).printers?.find((p) => p.uid === np.uid)?.error === 'Papier op', 10000);
    assert.equal((await status(page)).printers.find((p) => p.uid === np.uid).connected, true, 'still connected');
    assert.match(readFileSync(join(stateDir, 'log.txt'), 'utf8'), /Netwerkprinter meldt: Papier op/);
    paperOut = false;
    await until(async () => !(await status(page)).printers?.find((p) => p.uid === np.uid)?.error, 10000);
    rmSync(lp);
    writeFileSync(lp, '');
    assert.deepEqual(await printBon(page, { id: 'job-n2', document: BON(base), width_mm: 80, printer: { uid: usb.uid, lang: 'star', cut: 'none' } }), { id: 'job-n2', ok: true });
    assert.deepEqual(parseStar(readFileSync(lp)).header, ['R', 'A', 'P0', 'F0', 'E0'], 'Star, no cutting');
    rmSync(lp);
    writeFileSync(lp, '');
    assert.deepEqual(await printBon(page, { id: 'job-d4', drawer: true, width_mm: 80, printer: { uid: usb.uid, lang: 'star' } }), { id: 'job-d4', ok: true });
    assert.deepEqual([...readFileSync(lp)], [0x07], 'Star: BEL opens the drawer');
    assert.equal(got.length, 1, 'nothing more on the network printer');
    // A printer this Pi does not know: never a device EventVOX names
    assert.deepEqual(await printBon(page, { id: 'job-n3', document: BON(base), width_mm: 80, printer: { uid: 'net:aa:aa:aa:aa:aa:aa', device: '/etc/passwd' } }),
        { id: 'job-n3', ok: false, error: 'Deze Pi ziet de printer niet (meer)' });
    // A bon for the printer of before 0.0.25 (legacy): the first printer the Pi sees
    rmSync(lp);
    writeFileSync(lp, '');
    assert.deepEqual(await printBon(page, { id: 'job-n4', document: BON(base), width_mm: 80, printer: { uid: 'legacy:00000000-0000-4000-8000-000000000000', lang: 'auto', cut: 'partial' } }), { id: 'job-n4', ok: true });
    assert.deepEqual(parseStar(readFileSync(lp)).header, ['R', 'A', 'P0', 'F13', 'E13'], 'Star by its USB maker, partial cut');

    // The network printer goes away: reported as not reachable, and a bon for it says so
    await new Promise((r) => net.close(r));
    await until(async () => (await status(page)).printers?.find((p) => p.uid === np.uid && !p.connected), 10000);
    assert.equal((await status(page)).printers.find((p) => p.uid === np.uid).error, 'Netwerkprinter niet bereikbaar');
    assert.deepEqual(await printBon(page, { id: 'job-n5', document: BON(base), width_mm: 80, printer: { uid: np.uid, lang: 'escpos', cut: 'full' } }),
        { id: 'job-n5', ok: false, error: 'Netwerkprinter niet bereikbaar' });
    // Turned off again: what the search found is forgotten
    await new Promise((r) => net.listen(NETP, '127.0.0.1', r));
    await until(async () => (await status(page)).printers?.find((p) => p.uid === np.uid && p.connected), 10000);
    await page.evaluate(() => window.WebKiosk.applySettings(JSON.stringify({ version: 51, values: {} })));
    await until(async () => !(await status(page)).printers.some((p) => p.kind === 'network'), 10000);
    await new Promise((r) => net.close(r));
    rmSync(join(dir, 'idProduct'));
    rmSync(join(dir, 'serial'));
    rmSync(lp);
    await page.close();
});

test('a restart asked by EventVOX closes Chromium (kiosk.sh starts it again)', async () => {
    const page = await terminalPage();
    await page.evaluate(() => window.WebKiosk.command(JSON.stringify({ id: 20, command: 'restart' })));
    await until(() => !browser.isConnected(), 8000);
    assert.ok(existsSync(join(stateDir, 'restart-requested')), 'not marked as asked (would count as a crash)');
    assert.match(agentOut, /Browser herstarten: opdracht uit EventVOX/);
});

// Playwright houdt elk tabblad zichtbaar; de kiosk niet: daar is het tabblad van de bon (op de achtergrond) verborgen. Dus
// hier Chromium zelf, zoals kiosk.sh hem start, en render() van de agent tegen dat verborgen tabblad (0.0.28 en 0.0.29 bleven
// hangen op img.decode(): "Runtime.evaluate: geen antwoord", de bon werd niet geprint)
test('a kassabon is drawn in a hidden background tab, as in the real kiosk (no Playwright)', async () => {
    const port = PORT + 600;
    const profile = mkdtempSync(join(tmpdir(), 'evx-pi-kiosk-'));
    const kiosk = spawn(chromium.executablePath(), ['--headless=new', '--kiosk', '--no-first-run', '--no-sandbox',
        `--user-data-dir=${profile}`, `--remote-debugging-port=${port}`, `${base}/scanterminal/?serial=abc`], { stdio: 'ignore' });
    try {
        for (let i = 0; i < 100; i++) {
            try { await (await fetch(`http://127.0.0.1:${port}/json/version`)).json(); break; } catch { await new Promise((r) => setTimeout(r, 200)); }
        }
        const script = `
import importlib.util, json, os, sys
sys.path.insert(0, os.path.dirname(sys.argv[1]))
spec = importlib.util.spec_from_file_location('agent', sys.argv[1]); agent = importlib.util.module_from_spec(spec); spec.loader.exec_module(agent)
bits, height, cuts = agent.Agent.render(None, sys.stdin.read(), 80, 576)
print(json.dumps({'height': height, 'bytes': len(bits), 'black': sum(bin(b).count('1') for b in bits), 'cuts': len(cuts)}))`;
        const render = (doc) => new Promise((resolve, reject) => {
            const py = spawn('python3', ['-c', script, AGENT], { env: { ...process.env, EVX_PI_CDP: `http://127.0.0.1:${port}` } });
            let text = '', err = '';
            py.stdout.on('data', (d) => { text += d; });
            py.stderr.on('data', (d) => { err += d; });
            py.on('close', (code) => (code === 0 ? resolve(JSON.parse(text)) : reject(new Error(err.slice(-400)))));
            py.stdin.end(doc);
        });
        const out = await render(BON(base));
        assert.ok(out.height > 200, `hoogte ${out.height}`);
        assert.equal(out.bytes, (576 / 8) * out.height);
        assert.ok(out.black > 1000, `zwarte punten ${out.black}`);
        assert.equal(out.cuts, 2);
        // The logo of the bon is a data: URL in the bon itself (EventVOX makes it small and grey): it is drawn, while
        // everything from outside stays blocked (up to 0.0.x setBlockedURLs '*' blocked data: too: a bon without logo)
        hits.length = 0;
        const logo = await render(`<!doctype html><html><head><style>body { margin: 0; } img { display: block; width: 300px; height: 120px; }</style></head>
            <body><img src="data:image/png;base64,${BLACK_PNG}"><img src="${base}/track-logo"></body></html>`);
        assert.ok(logo.black > 50000, `het logo staat op de bon: zwarte punten ${logo.black}`);
        assert.deepEqual(hits.filter((h) => h.startsWith('/track')), [], 'still nothing from the network');
    } finally {
        const gone = new Promise((r) => kiosk.once('exit', r));
        kiosk.kill();
        await gone;
        // Opruimen mag mislukken: hulpprocessen van Chromium schrijven soms nog even na (ENOTEMPTY); het is maar /tmp
        try { rmSync(profile, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 }); } catch { /* laat staan */ }
    }
});
