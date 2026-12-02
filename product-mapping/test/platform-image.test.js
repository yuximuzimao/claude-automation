'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const { readVisiblePlatformImageSrc } = require('../lib/ops/platform-image');

function element({ width = 100, height = 100, src = '', currentSrc = '', vue = null } = {}) {
  return {
    src,
    currentSrc,
    __vue__: vue,
    getBoundingClientRect: () => ({ width, height }),
  };
}

function cell(images = [], components = []) {
  return {
    querySelectorAll(selector) {
      if (selector === 'img') return images;
      if (selector === '.el-image') return components;
      return [];
    },
  };
}

test('skips a hidden first image and selects the visible platform image', () => {
  const hiddenWrongImage = element({ width: 0, height: 0, src: 'https://img.example/wrong.jpg' });
  const visiblePlatformImage = element({ src: 'https://img.example/platform.jpg' });

  assert.equal(
    readVisiblePlatformImageSrc(cell([hiddenWrongImage, visiblePlatformImage])),
    'https://img.example/platform.jpg'
  );
});

test('continues past visible images without a usable URL', () => {
  const emptyImage = element({ src: 'data:image/gif;base64,placeholder' });
  const platformImage = element({ currentSrc: 'https://img.example/current.jpg' });

  assert.equal(
    readVisiblePlatformImageSrc(cell([emptyImage, platformImage])),
    'https://img.example/current.jpg'
  );
});

test('uses src on the same visible image when currentSrc is a placeholder', () => {
  const original = 'https://img.example/original.jpg';
  const image = element({ currentSrc: 'data:image/gif;base64,placeholder', src: original });
  assert.equal(readVisiblePlatformImageSrc(cell([image])), original);
});

test('uses the visible Element UI component source when its image has no usable source', () => {
  const hiddenImage = element({ width: 0, height: 0, src: 'https://img.example/hidden.jpg' });
  const componentVm = { $parent: { src: 'https://img.example/vue-source.jpg' } };
  const visibleComponent = element({ vue: componentVm });

  assert.equal(
    readVisiblePlatformImageSrc(cell([hiddenImage], [visibleComponent])),
    'https://img.example/vue-source.jpg'
  );
});

test('does not use a hidden Element UI component as an image fallback', () => {
  const hiddenComponent = element({
    width: 0,
    height: 0,
    vue: { src: 'https://img.example/hidden-vue-source.jpg' },
  });

  assert.equal(readVisiblePlatformImageSrc(cell([], [hiddenComponent])), '');
});

test('the same self-contained reader works when serialized into a browser expression', () => {
  const browserReader = vm.runInNewContext('(' + readVisiblePlatformImageSrc.toString() + ')');
  const hidden = element({ width: 0, height: 0, src: 'https://img.example/hidden.jpg' });
  const visible = element({ src: 'https://img.example/visible.jpg' });

  assert.equal(browserReader(cell([hidden, visible])), 'https://img.example/visible.jpg');
});

test('both ERP image-reading paths use the shared visible-image reader', () => {
  const tableRowsSource = fs.readFileSync(require.resolve('../lib/ops/read-table-rows'), 'utf8');
  const correspondenceSource = fs.readFileSync(require.resolve('../lib/correspondence'), 'utf8');

  assert.match(tableRowsSource, /readVisiblePlatformImageSrc\(tds\[/);
  assert.match(tableRowsSource, /PLATFORM_IMG_TD_IDX/);
  assert.match(correspondenceSource, /readVisiblePlatformImageSrc\(tds\[3\]\)/);
  assert.equal((correspondenceSource.match(/readVisiblePlatformImageSrc\(tds\[3\]\)/g) || []).length, 2);
  assert.doesNotMatch(tableRowsSource, /querySelector\(["']img["']\)/);
  assert.doesNotMatch(correspondenceSource, /querySelector\(["']img["']\)/);
});
