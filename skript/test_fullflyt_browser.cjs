// Ekte Flask-app og SQLite; alle eksterne kall er blokkerte eller simulerte.
const {chromium} = require('playwright');
const {spawn} = require('node:child_process');
const {once} = require('node:events');
const readline = require('node:readline');
const path = require('node:path');
const assert = require('node:assert/strict');

async function startServer() {
  const child = spawn(process.env.FULLFLYT_PYTHON || 'python3',
    [path.join(__dirname, 'fullflyt_testserver.py')], {stdio:['ignore','pipe','pipe']});
  let stderr = '';
  child.stderr.on('data', chunk => { stderr += chunk; });
  const lines = readline.createInterface({input: child.stdout});
  const timer = setTimeout(() => child.kill(), 20000);
  try {
    const result = await Promise.race([
      once(lines, 'line').then(([line]) => JSON.parse(line)),
      once(child, 'exit').then(() => { throw new Error('Testserveren stoppa: ' + stderr); }),
    ]);
    return {...result, child};
  } catch (error) {
    child.kill();
    throw error;
  } finally {
    clearTimeout(timer);
    lines.close();
  }
}

async function run(browser, viewport) {
  const server = await startServer();
  const context = await browser.newContext({viewport});
  const errors = [];
  try {
    await context.route('**/*', async route => {
      const url = route.request().url();
      if (url === server.origin + '/bli-medlem/status' &&
          route.request().method() === 'POST' &&
          new URLSearchParams(route.request().postData()).get('action') === 'pay') {
        // Kontroller appens verkelege HTTPS-redirect, og erstatt berre leverandørsida.
        // Slik følgjer nettlesaren ingen ekstern redirect ut på nettet.
        const response = await route.fetch({maxRedirects:0});
        assert.equal(response.status(), 303);
        assert.equal(response.headers().location, 'https://vipps.example.test/payment');
        return route.fulfill({response, headers:{...response.headers(),
          location:server.origin + '/__test/payment'}});
      }
      return new URL(url).origin === server.origin ? route.continue() : route.abort();
    });
    const page = await context.newPage();
    page.setDefaultTimeout(10000);
    page.on('pageerror', error => errors.push(error.message));
    const state = async () => {
      const response = await context.request.get(server.origin + '/__test/state',
        {headers:{'X-Test-Capability':server.capability}});
      assert.equal(response.status(), 200);
      return response.json();
    };

    await page.goto(server.origin + '/mi-side/logg-inn');
    await page.locator('[name=email]').fill('first@example.org');
    await page.getByRole('button', {name:'Send innloggingskode', exact:true}).click();
    await page.locator('[name=code]').fill((await state()).codes.login);
    await page.getByRole('button', {name:'Logg inn', exact:true}).click();
    await page.waitForURL(server.origin + '/mi-side');
    await page.locator('[name=phone]').fill('88888888');
    await page.getByRole('button', {name:'Lagre opplysningane', exact:true}).click();
    await page.reload();
    assert.equal(await page.locator('[name=phone]').inputValue(), '88888888');
    const exported = await context.request.get(server.origin + '/mi-side/last-ned');
    const own = await exported.json();
    assert.equal(own.phone, '88888888');
    assert.equal(own.email, 'first@example.org');
    assert.equal(JSON.stringify(own).includes('second@example.org'), false);
    assert.equal((await context.request.get(server.origin + '/api/members',
      {headers:{Accept:'application/json'}})).status(), 401);
    await page.getByRole('button', {name:'Logg ut', exact:true}).click();

    await page.goto(server.origin + '/bli-medlem');
    for (const [name, value] of Object.entries({fornamn:'Nettlesar',etternamn:'Test',
      email:'browser@example.test',phone:'99999999',adresse:'Testvegen 1',
      postnummer:'0001',poststad:'Oslo',amount:'100'})) {
      await page.locator(`[name=${name}]`).fill(value);
    }
    await page.locator('[name=terms]').check();
    await page.getByRole('button', {name:/Gå vidare til betaling/}).click();
    await page.locator('[name=code]').fill((await state()).codes.signup);
    await page.getByRole('button', {name:'Stadfest e-post',exact:true}).click();
    await page.getByRole('button', {name:/Betal med Vipps/}).click();
    await page.waitForURL(server.origin + '/__test/payment');
    await page.goto(server.origin + '/bli-medlem/status');
    await page.getByRole('button', {name:'Kontroller betalinga',exact:true}).click();
    await page.getByRole('heading', {name:'Velkomen i Oslobygda!'}).waitFor();
    let result = await state();
    assert.equal(result.payments, 1);
    assert.equal(result.new_members, 1);
    assert.equal(result.provider_creates, 1);
    await page.reload();
    assert.equal((await state()).payments, 1);

    await page.goto(server.origin + '/login');
    await page.locator('[name=username]').fill('styret');
    await page.locator('[name=password]').fill('a sufficiently long test password');
    await page.locator('[name=code]').fill((await state()).board_code);
    await page.getByRole('button', {name:'Logg inn',exact:true}).click();
    await page.waitForURL(server.origin + '/');
    await page.goto(server.origin + '/okonomi?year=2026&del=registrer');
    const form = page.locator('#post-form[data-steg-klar]');
    await form.waitFor();
    const next = () => form.locator('.skjemasteg-knappar > button').nth(1).click();
    await form.locator('[name=purpose]').selectOption('expense');
    await form.locator('[name=expense_paid]').selectOption('private');
    await next();
    await form.locator('[name=day]').fill('2026-11-26');
    await form.locator('[name=amount]').fill('350');
    await form.locator('[name=party]').fill('Testperson');
    await next();
    await form.locator('[name=public_text]').fill('Fullflyt test');
    await form.locator('[name=evidence_note]').fill('Fiktiv kvittering');
    await next();
    await page.locator('#bokfor-post').click();
    await page.waitForLoadState('networkidle');
    assert.equal((await state()).journals, 1, 'Bokføringa skal faktisk vere lagra i SQLite');
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);
    assert.deepEqual(errors, []);
    console.log(`Full Flask-flyt ${viewport.width}px: medlemskode, profil, eksport, innmelding, betaling og bokføring OK`);
  } finally {
    await context.close();
    const exited = once(server.child, 'exit');
    server.child.kill();
    await exited;
  }
}

(async () => {
  const browser = await chromium.launch({headless:true});
  try {
    for (const viewport of [{width:1365,height:900}, {width:390,height:844}]) {
      await run(browser, viewport);
    }
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
