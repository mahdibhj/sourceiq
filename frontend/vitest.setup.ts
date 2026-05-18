import "@testing-library/jest-dom/vitest";

// jsdom has no ResizeObserver — @xyflow/react (graph and canvas views) needs one to render.
class ResizeObserverStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}
(globalThis as unknown as { ResizeObserver: typeof ResizeObserverStub }).ResizeObserver = ResizeObserverStub;
