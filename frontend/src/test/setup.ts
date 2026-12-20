import '@testing-library/jest-dom/vitest'

// Mock ResizeObserver for Recharts in jsdom
class ResizeObserverMock {
  observe() {}
  unobserve() {}
  disconnect() {}
}

globalThis.ResizeObserver = ResizeObserverMock
Element.prototype.scrollIntoView = () => {}
