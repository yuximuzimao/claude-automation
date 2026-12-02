'use strict';

/**
 * Read the platform SKU image from its own image cell.
 * The browser page may contain hidden Element UI image nodes before the
 * visible one, so never trust the first matching selector.
 *
 * This function is serialized into CDP page expressions; keep it
 * self-contained and free of Node-side dependencies.
 */
function readVisiblePlatformImageSrc(cell) {
  if (!cell || typeof cell.querySelectorAll !== 'function') return '';

  function isVisible(element) {
    if (!element || typeof element.getBoundingClientRect !== 'function') return false;
    const rect = element.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  }

  const images = cell.querySelectorAll('img');
  for (let i = 0; i < images.length; i++) {
    const image = images[i];
    if (!isVisible(image)) continue;
    for (const src of [image.currentSrc, image.src]) {
      if (typeof src === 'string' && /^https?:\/\//i.test(src)) return src;
    }
  }

  // Element UI may expose the real lazy-loaded URL on its Vue component
  // before the inner <img> has a usable source.
  const components = cell.querySelectorAll('.el-image');
  for (let i = 0; i < components.length; i++) {
    const component = components[i];
    if (!isVisible(component)) continue;

    let vm = component.__vue__;
    let remaining = 6;
    while (vm && !vm.src && remaining-- > 0) vm = vm.$parent;

    const src = vm && typeof vm.src === 'string' ? vm.src : '';
    if (/^https?:\/\//i.test(src)) return src;
  }

  return '';
}

module.exports = { readVisiblePlatformImageSrc };
