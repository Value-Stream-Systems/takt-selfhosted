// What identifies a handheld to the API: the paired device and the worker signed in on it.
// Set by the Takt Android app: it keeps the device token in the Android Keystore
// and delivers scans from the built-in scanner without needing a focused field.
type Native = { deviceToken(): string; deviceName(): string; unpair(): void };
declare global {
  interface Window {
    TaktNative?: Native;
    taktScan?: (text: string) => void;
  }
}

export const TOKEN_KEY = 'takt-device-token';
export const SESSION_KEY = 'takt-wh-session';
export const BADGE_KEY = 'takt-wh-badge';

export const deviceToken = () => window.TaktNative?.deviceToken() || localStorage.getItem(TOKEN_KEY) || '';

export function deviceHeaders(): Record<string, string> {
  const token = deviceToken();
  const session = sessionStorage.getItem(SESSION_KEY) ?? '';
  return { ...(token ? { 'X-Takt-Device': token } : {}), ...(session ? { 'X-Takt-Worker': session } : {}) };
}
