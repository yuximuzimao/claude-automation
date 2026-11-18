'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { getPreviewDetails } = require('../lib/preview-match');

const accessoryFile = path.join(__dirname, '../data/products/hee/accessories.json');
const fixtureCode = 'fixture-with-accessories';
const fixture = JSON.stringify({
  rules: {
    [fixtureCode]: {
      accessories: [
        { erpName: 'HEE悦希印花礼盒（天地盖）白色', qty: 1 },
        { erpName: 'HEE悦希印花礼袋-白', qty: 1 },
        { erpName: 'HEE悦希雪梨纸', qty: 2 },
      ],
    },
  },
});

const readFileSync = fs.readFileSync;
let accessoryRead;
test.before(() => {
  accessoryRead = test.mock.method(fs, 'readFileSync', (file, ...args) =>
    file === accessoryFile ? fixture : readFileSync(file, ...args)
  );
});
test.after(() => accessoryRead.mock.restore());

test('preview combines AI recognition and injected accessories in the final detail table', () => {
  const details = getPreviewDetails({
    platformCode: fixtureCode,
    recognition: {
      items: [{ name: '基础商品', qty: 1 }],
    },
  }, 'hee');

  assert.match(details.finalRows, /基础商品/);
  assert.match(details.finalRows, /HEE悦希印花礼盒（天地盖）白色/);
  assert.match(details.finalRows, /HEE悦希印花礼袋-白/);
  assert.match(details.finalRows, /HEE悦希雪梨纸/);
  assert.match(details.finalRows, /class="recognition-row"/);
  assert.match(details.finalRows, /class="accessory-row"/);
  assert.equal(details.recognitionItems.length, 1);
  assert.deepEqual(details.accessoryItems, [
    { name: 'HEE悦希印花礼盒（天地盖）白色', qty: 1 },
    { name: 'HEE悦希印花礼袋-白', qty: 1 },
    { name: 'HEE悦希雪梨纸', qty: 2 },
  ]);
});

test('preview final detail contains only AI recognition when the SKU has no accessory rule', () => {
  const details = getPreviewDetails({
    platformCode: 'no-accessory-rule',
    recognition: {
      items: [{ name: '基础商品', qty: 2 }],
    },
  }, 'hee');

  assert.match(details.finalRows, /基础商品/);
  assert.doesNotMatch(details.finalRows, /accessory-row/);
  assert.equal(details.accessoryItems.length, 0);
});
