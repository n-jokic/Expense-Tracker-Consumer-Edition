import '@testing-library/jest-dom/vitest';

// jsdom has no layout, so it does not have these two.
Element.prototype.scrollIntoView = () => {};
globalThis.ResizeObserver = class {
  observe() {}
  unobserve() {}
  disconnect() {}
};
