'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { execFileSync, spawnSync } = require('node:child_process');

const root = path.join(__dirname, '..');
const read = relative => fs.readFileSync(path.join(root, relative), 'utf8');

test('first check refreshes platform products; reuse-active check reads without downloading', () => {
  const check = read('lib/check.js');
  assert.match(
    check,
    /const corrAll = reuseActiveScope\s*\?\s*await readCorrWithoutDownload\(erpId, shopName\)\s*:\s*await readAllCorrespondence\(erpId, shopName\)/
  );
  assert.doesNotMatch(check, /skipDownload/);
});

test('check and standalone CLI use the same platform download implementation', () => {
  const correspondence = read('lib/correspondence.js');
  const downloader = read('lib/ops/download-products.js');
  const cli = read('cli.js');

  assert.match(correspondence, /require\('\.\/ops\/download-products'\)/);
  assert.match(correspondence, /await downloadProducts\(erpId, shopName\)/);
  assert.match(cli, /require\('\.\/lib\/ops\/download-products'\)/);
  assert.match(downloader, /async function downloadPlatformProducts\(/);
  assert.match(downloader, /async function downloadProducts\(/);
  assert.doesNotMatch(downloader, /DOWNLOAD_TTL|DOWNLOAD_MARKER/);
});

test('reuse-active check no longer needs --skip-download; old flag gives a clear error', () => {
  const cli = path.join(root, 'cli.js');
  const help = execFileSync(process.execPath, [cli, '--help'], { encoding: 'utf8' });

  assert.match(help, /check --shop <店铺> --reuse-active/);
  assert.match(help, /download-products --shop <店铺>/);
  assert.doesNotMatch(help, /--skip-download/);

  const result = spawnSync(
    process.execPath,
    [cli, 'check', '--shop', '测试店', '--reuse-active', '--skip-download'],
    { encoding: 'utf8' }
  );
  assert.equal(result.status, 1);
  assert.match(result.stderr, /download-products/);
});
