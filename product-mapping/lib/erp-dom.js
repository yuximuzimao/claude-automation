'use strict';

function isVisible(element) {
  const { width, height } = element.getBoundingClientRect();
  return width > 0 && height > 0 && getComputedStyle(element).visibility !== 'hidden';
}

function isActiveLoadingMask(mask) {
  if (!isVisible(mask)) return false;
  return !(mask.classList.contains('el-loading-fade-leave-active') && getComputedStyle(mask).opacity === '0');
}

module.exports = { isVisible, isActiveLoadingMask };
