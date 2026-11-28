const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {JSDOM} = require('jsdom');
const script = fs.readFileSync(path.join(__dirname, '../lutar/kalender.js'), 'utf8');

test('Framsida erstattar avslutta kort med skjulte framtidige kort utan nytt bygg', () => {
  const cards = [1, 2, 3, 4].map(day => `
    <div data-event-uid="event-${day}" data-event-start="2027-01-0${day}T21:00"
      data-event-end="2027-01-0${day}T23:00" ${day === 4 ? 'hidden' : ''}>Dag ${day}</div>
  `).join('');
  const dom = new JSDOM(`<div data-calendar-live="preview" data-calendar-limit="3">${cards}</div>`, {runScripts:'outside-only'});
  const {window:w} = dom;
  let now = '2027-01-01T19:00:00Z';
  const RealDate = Date;
  w.Date = class extends RealDate {
    constructor(...args) { super(...(args.length ? args : [now])); }
  };
  let update;
  w.setInterval = fn => { update = fn; };
  w.eval(script);
  const ids = () => [...w.document.querySelectorAll('[data-event-uid]')].map(card => card.dataset.eventUid);
  assert.deepEqual(ids(), ['event-1', 'event-2', 'event-3']);
  now = '2027-01-02T19:00:00Z';
  update();
  assert.deepEqual(ids(), ['event-2', 'event-3', 'event-4']);
  assert.equal(w.document.querySelector('[hidden]'), null);
  now = '2027-01-05T19:00:00Z';
  w.dispatchEvent(new w.Event('pageshow'));
  assert.deepEqual(ids(), []);
  assert.match(w.document.body.textContent, /Ingen komande tilskipingar/);
  w.close();
});
