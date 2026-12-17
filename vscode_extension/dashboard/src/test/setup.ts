import '@testing-library/jest-dom/vitest';
import { cleanup } from '@testing-library/react';
import { afterEach, beforeEach } from 'vitest';
import { resetCachedVsCodeApiForTest } from '../vscode';

function createMemoryStorage(): Storage {
  const store = new Map<string, string>();
  return {
    get length() {
      return store.size;
    },
    clear() {
      store.clear();
    },
    getItem(key: string) {
      return store.has(key) ? store.get(key)! : null;
    },
    key(index: number) {
      return Array.from(store.keys())[index] ?? null;
    },
    removeItem(key: string) {
      store.delete(key);
    },
    setItem(key: string, value: string) {
      store.set(key, String(value));
    },
  };
}

const memStorage = createMemoryStorage();
Object.defineProperty(window, 'localStorage', { value: memStorage, configurable: true });
Object.defineProperty(globalThis, 'localStorage', { value: memStorage, configurable: true });

beforeEach(() => {
  memStorage.clear();
});

afterEach(() => {
  cleanup();
  resetCachedVsCodeApiForTest();
  memStorage.clear();
});
