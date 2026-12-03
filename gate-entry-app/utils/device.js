// utils/device.js - is this a mobile phone? (audit point 5, Dec 2026)
// Same rule as the server (bisleri-backend/app/utils/device.py). Phones get: no
// Excel/PDF downloads, sign-out after 30 idle minutes, no text selection.
// Tablets and computers are not phones. The native app (if ever built) counts as a phone.
import { Platform } from 'react-native';

const PHONE_UA = /Mobi|iPhone|iPod|Android.+Mobile|Windows Phone|BlackBerry|Opera Mini|IEMobile/i;
export const PHONE_DOWNLOAD_MSG = 'Downloads are not available on mobile phones. Please use a computer.';
export const PHONE_IDLE_MINUTES = 30;

export function isPhone() {
  if (Platform.OS !== 'web') return true;
  try { return PHONE_UA.test((typeof navigator !== 'undefined' && navigator.userAgent) || ''); } catch (e) { return false; }
}
