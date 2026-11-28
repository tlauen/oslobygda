const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {JSDOM} = require('jsdom');
const root = path.join(__dirname, '..');
const script = fs.readFileSync(path.join(root, 'medlemsregister/fast/medlemsliste.js'), 'utf8');
const html = fs.readFileSync(path.join(root, 'medlemsregister/malar/index.html'), 'utf8').replace(/{%[\s\S]*?%}|{{[\s\S]*?}}/g, '');
const members = Array.from({length:31}, (_,i) => ({id:i+1, fornamn:`Medlem ${String(i+1).padStart(2,'0')}`, etternamn:'Test', email:`member${i+1}@example.test`, membership_type:i%2?'kul':'vanleg', payment_status:i%2?'betalt':'ikkje betalt', total_paid_ore:0}));
const tick = () => new Promise(resolve => setTimeout(resolve, 0));
async function start(data=members, fail=false, savedPageSize) {
  const dom = new JSDOM(html, {url:'https://example.test/', runScripts:'outside-only'});
  const {window:w} = dom;
  w.Request = Request; w.Headers = Headers;
  w.HTMLElement.prototype.scrollIntoView = () => {};
  w.HTMLDialogElement.prototype.showModal = function() { this.open = true; };
  w.HTMLDialogElement.prototype.close = function() { this.open = false; };
  w.localStorage.setItem('bygdelista-kolonner',JSON.stringify({epost:false}));
  if (savedPageSize !== undefined) w.localStorage.setItem('bygdelista-sidestorleik', savedPageSize);
  const calls=[];
  w.fetch = async (url, options={}) => {
    calls.push([url,options]);
    const summary=String(url).endsWith('/api/medlemsoversikt');
    return {ok:!fail, status:fail?500:200, json:async () => fail?{error:'Prøv igjen seinare'}:summary?{medlemsbetalingsar:2026,antall_medlemer_totalt:data.length,totalt_innbetalt_ore:0}:data};
  };
  w.eval(script); await tick(); await tick();
  return {w,dom,calls,d:w.document};
}
test('Søk, filter, sortering og sideinndeling verkar saman på heile medlemsutvalet', async () => {
  const {w,d} = await start();
  assert.equal(d.querySelectorAll('#medlem-liste tr').length,31);
  const size = d.getElementById('medlem-sidestorleik');
  size.value = '25';
  size.dispatchEvent(new w.Event('change'));
  assert.equal(d.querySelectorAll('#medlem-liste tr').length,25);
  assert.equal(d.getElementById('medlem-sidetal').textContent,'Side 1 av 2');
  d.getElementById('medlem-neste').click();
  assert.equal(d.querySelectorAll('#medlem-liste tr').length,6);
  const query=d.getElementById('medlem-soketekst'); query.value='member31@'; query.dispatchEvent(new w.Event('input'));
  assert.equal(d.querySelectorAll('#medlem-liste tr').length,1);
  assert.equal(d.getElementById('medlem-forre').disabled,true);
  d.getElementById('medlem-status').value='Betalt'; d.getElementById('medlem-status').dispatchEvent(new w.Event('change'));
  assert.equal(d.getElementById('medlem-ingen').hidden,false);
  d.getElementById('medlem-nullstill').click();
  assert.equal(query.value,''); assert.equal(d.querySelectorAll('#medlem-liste tr').length,25);
  d.getElementById('medlem-sortering').value='desc'; d.getElementById('medlem-sortering').dispatchEvent(new w.Event('change'));
  assert.match(d.querySelector('#medlem-liste tr').textContent,/Medlem 31/);
  assert.equal(d.querySelector('#medlem-liste td[data-col="epost"]').classList.contains('kolonne-skjult'),true);
  w.close();
});
test('Detaljar er trygt formaterte, og statusen kan ikkje endrast ved eit klikk i lista', async () => {
  const {w,d,calls} = await start([{...members[0],fornamn:'<img src=x onerror=alert(1)>'}]);
  d.querySelector('.medlem-lenkje').click();
  assert.equal(d.getElementById('medlem-detalj').open,true);
  assert.equal(d.querySelector('#medlem-detalj img'),null);
  assert.match(d.getElementById('medlem-detalj-tittel').textContent,/<img/);
  assert.equal(d.querySelector('[data-action="toggle-payment"]'),null);
  assert.equal(calls.some(([,o]) => o.method==='PUT'),false);
  w.close();
});
test('Medlemsnamn kan ikkje opprette HTML-attributt i handlingsknappen', async () => {
  const name = 'Test" onmouseover="window.injected=1" x="';
  const {w,d} = await start([{...members[0],fornamn:name}]);
  const button = d.querySelector('.aksjonar-meny-knapp');
  assert.equal(button.getAttribute('onmouseover'), null);
  assert.equal(button.getAttribute('aria-label'), `Handlingar for ${name} Test`);
  button.dispatchEvent(new w.MouseEvent('mouseover'));
  assert.equal(w.injected, undefined);
  w.close();
});
test('API-feil blir viste som feil, ikkje som ei tom medlemsliste', async () => {
  const {w,d} = await start([],true);
  assert.match(d.getElementById('status').textContent,/Prøv igjen seinare/);
  assert.notEqual(d.getElementById('medlem-treff').textContent,'Ingen treff');
  w.close();
});

test('Årssatsar bruker eitt vanleg skjema; avslutting krev stadfesting og CSRF', async () => {
  const source = fs.readFileSync(path.join(root, 'medlemsregister/malar/kontingent.html'), 'utf8')
    .replace(/{%[\s\S]*?%}|{{[\s\S]*?}}/g, '');
  const dom = new JSDOM(source, {url: 'https://example.test/kontingent', runScripts: 'outside-only'});
  const {window: w} = dom;
  const d = w.document;
  d.querySelector('meta[name="csrf-token"]').content = 'test-csrf';
  const calls = [];
  let year = 2026;
  w.fetch = async (url, options) => {
    calls.push([url, options]);
    if (options.method === 'POST') year = 2027;
    return {ok: true, json: async () => ({medlemsbetalingsar: year, message: 'Medlemsåret er avslutta.'})};
  };
  w.eval(fs.readFileSync(path.join(root, 'medlemsregister/fast/kontingent-innstillingar.js'), 'utf8'));
  await tick();
  await tick();
  const close = d.getElementById('btn-lukk-medlemsar');
  assert.equal(close.disabled, false);
  d.getElementById('kontingent-innstillingar').dispatchEvent(new w.Event('submit', {cancelable: true}));
  assert.equal(calls.filter(([, options]) => options.method).length, 0);
  w.confirm = () => false;
  close.click();
  await tick();
  assert.equal(calls.filter(([, options]) => options.method).length, 0);
  w.confirm = () => true;
  w.prompt = () => '2026';
  close.click();
  await tick();
  await tick();
  const write = calls.find(([, options]) => options.method === 'POST');
  assert.equal(write[1].headers['X-CSRF-Token'], 'test-csrf');
  assert.deepEqual(JSON.parse(write[1].body), {bekreft_ar: 2026});
  assert.match(close.textContent, /2027/);
  assert.equal(close.disabled, false);
  w.prompt = () => '2027';
  w.fetch = async () => ({ok: false, json: async () => ({error: 'Året kunne ikkje avsluttast'})});
  close.click();
  await tick();
  assert.match(d.getElementById('kontingent-status').textContent, /kunne ikkje avsluttast/);
  assert.equal(close.disabled, false);
  w.close();
});

test('Namnet opnar detaljar; den namngjevne handlingsmenyen verkar også frå ikonet', async () => {
  const {w, d, calls} = await start([members[0]]);
  assert.equal(d.querySelectorAll('[data-action="detail"]').length, 1);
  assert.equal(d.querySelector('th[data-col="fødselsdato"]').textContent, 'Fødd');
  assert.equal(d.querySelector('.aksjonar-meny-prikker'), null);
  const button = d.querySelector('.aksjonar-meny-knapp');
  const menu = d.getElementById(button.getAttribute('aria-controls'));
  assert.match(button.textContent, /Handlingar/);
  button.getBoundingClientRect = () => ({top: 700, bottom: 744, right: 980});
  menu.getBoundingClientRect = () => ({width: 180, height: 188});
  button.querySelector('path').dispatchEvent(new w.MouseEvent('click', {bubbles: true}));
  assert.equal(menu.hidden, false);
  assert.equal(button.getAttribute('aria-expanded'), 'true');
  assert.ok(parseFloat(menu.style.top) + 188 < 700, 'Menyen må få plass over knappen nær botnen');
  assert.ok(parseFloat(menu.style.left) >= 8);
  assert.ok(parseFloat(menu.style.left) + 180 <= w.innerWidth - 8);
  d.dispatchEvent(new w.KeyboardEvent('keydown', {key: 'Escape', bubbles: true}));
  assert.equal(menu.hidden, true);
  assert.equal(d.activeElement, button);
  button.querySelector('span').click();
  assert.equal(menu.hidden, false);
  d.body.click();
  assert.equal(menu.hidden, true);
  d.querySelector('.medlem-lenkje').click();
  assert.equal(d.getElementById('medlem-detalj').open, true);
  d.getElementById('medlem-detalj-lukk').click();
  button.click();
  menu.querySelector('[data-action="edit"]').click();
  await tick();
  assert.equal(d.getElementById('modal-dekke').getAttribute('aria-hidden'), 'false');
  assert.equal(d.getElementById('modal-dekke').style.display, 'flex');
  assert.equal(d.getElementById('medlem-id').value, '1');
  assert.equal(calls.some(([, options]) => ['POST', 'PUT', 'DELETE'].includes(options.method)), false);
  w.close();
});

test('Standard viser alle under 50 og 25 frå 50; eigne val blir hugsa', async () => {
  const dataset = count => Array.from({length: count}, (_, index) => ({
    ...members[index % members.length],
    id: index + 1,
    fornamn: `Medlem ${String(index + 1).padStart(2, '0')}`,
  }));
  for (const [count, expected] of [[0, 0], [49, 49], [50, 25], [51, 25]]) {
    const {w, d} = await start(dataset(count));
    assert.equal(d.querySelectorAll('#medlem-liste tr').length, expected);
    assert.equal(d.getElementById('medlem-sidestorleik').value, 'auto');
    assert.equal(d.getElementById('medlem-sidetal').textContent, count === 50 ? 'Side 1 av 2' : count > 50 ? 'Side 1 av 3' : 'Side 1 av 1');
    // 50 medlemmar gir nøyaktig to sider, utan ei tom ekstraside.
    if (count === 50) assert.equal(d.getElementById('medlem-sidetal').textContent, 'Side 1 av 2');
    w.close();
  }
  const {w, d} = await start(dataset(51));
  d.getElementById('medlem-neste').click();
  const size = d.getElementById('medlem-sidestorleik');
  size.value = '50';
  size.dispatchEvent(new w.Event('change'));
  assert.equal(d.querySelectorAll('#medlem-liste tr').length, 50);
  assert.equal(d.getElementById('medlem-sidetal').textContent, 'Side 1 av 2');
  assert.equal(w.localStorage.getItem('bygdelista-sidestorleik'), '50');
  size.value = 'all';
  size.dispatchEvent(new w.Event('change'));
  assert.equal(d.querySelectorAll('#medlem-liste tr').length, 51);
  assert.equal(d.getElementById('medlem-neste').disabled, true);
  assert.equal(w.localStorage.getItem('bygdelista-sidestorleik'), 'all');
  w.close();
  const restored = await start(members, false, '25');
  assert.equal(restored.d.querySelectorAll('#medlem-liste tr').length, 25);
  restored.w.close();
  const invalid = await start(members, false, '0');
  assert.equal(invalid.d.querySelectorAll('#medlem-liste tr').length, 31);
  assert.equal(invalid.d.getElementById('medlem-sidestorleik').value, 'auto');
  invalid.w.close();
});
