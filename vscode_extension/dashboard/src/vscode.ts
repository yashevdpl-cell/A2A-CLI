import type { OutgoingMessage } from './types';

interface VsCodeApi {
  postMessage(message: unknown): void;
  getState<T = unknown>(): T | undefined;
  setState<T = unknown>(newState: T): void;
}

declare global {
  interface Window {
    acquireVsCodeApi?: () => VsCodeApi;
  }
}

let cachedApi: VsCodeApi | null = null;

function getApi(): VsCodeApi {
  if (cachedApi) return cachedApi;
  if (typeof window !== 'undefined' && typeof window.acquireVsCodeApi === 'function') {
    cachedApi = window.acquireVsCodeApi();
    return cachedApi;
  }
  // Safe fallback for isolated Vitest / browser previews outside VS Code Webview.
  let memoryState: unknown = undefined;
  cachedApi = {
    postMessage: () => {},
    getState: <T,>() => memoryState as T | undefined,
    setState: <T,>(s: T) => {
      memoryState = s;
    },
  };
  return cachedApi;
}

export function postToExtension(message: OutgoingMessage): void {
  getApi().postMessage(message);
}

export function getWebviewState<T>(): T | undefined {
  return getApi().getState<T>();
}

export function setWebviewState<T>(state: T): void {
  getApi().setState(state);
}

export function resetCachedVsCodeApiForTest(): void {
  cachedApi = null;
}
