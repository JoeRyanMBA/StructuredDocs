/**
 * Composable for inactivity-based session timeout handling.
 *
 * - Shows a warning after INACTIVITY_TIMEOUT_MS of no user activity.
 * - Auto-logs out WARNING_BEFORE_MS after the warning if no action is taken.
 * - Any user activity (mouse, keyboard, touch, scroll) resets the inactivity timer.
 * - Access tokens are refreshed by the API layer; refresh failures surface through auth:logout.
 * - extendSession() refreshes the token and resets all timers.
 * - Listens for the global 'auth:logout' event dispatched by API interceptors so
 *   token-refresh failures also surface as the modal rather than a raw page redirect.
 */
import { ref } from 'vue';
import axios from 'axios';
import { store } from '@/store';
import router from '@/router';
import { API_BASE, apiRequest } from '@/api/base.js';

const INACTIVITY_TIMEOUT_MS  = 30 * 60 * 1000; // 30 min idle → show warning
const WARNING_BEFORE_MS      =  5 * 60 * 1000; // 5 min grace after warning
const EXPIRED_GRACE_MS       = 30 * 1000;       // 30 s grace when token already expired

// Module-level state so a single watcher runs regardless of how many
// components call useSessionTimeout().
const showWarning = ref(false);
const secondsRemaining = ref(0);
const sessionExpired = ref(false); // true when triggered by token expiry / API failure
const extensionPending = ref(false);
const extensionError = ref('');

let warningTimer        = null;
let expiryTimer         = null;
let countdownInterval   = null;
let activityAttached    = false;
let expiredListenerAdded = false; // guard against double-registration

const ACTIVITY_EVENTS = ['mousemove', 'keydown', 'mousedown', 'touchstart', 'scroll'];

function getTokenExpiry(token) {
  try {
    const payload = JSON.parse(atob(token.split('.')[1]));
    return typeof payload.exp === 'number' ? payload.exp * 1000 : null;
  } catch {
    return null;
  }
}

function clearTimers() {
  clearTimeout(warningTimer);
  clearTimeout(expiryTimer);
  clearInterval(countdownInterval);
  warningTimer = expiryTimer = countdownInterval = null;
}

function startCountdown(ms) {
  clearInterval(countdownInterval);
  secondsRemaining.value = Math.max(0, Math.floor(ms / 1000));
  countdownInterval = setInterval(() => {
    if (secondsRemaining.value > 0) {
      secondsRemaining.value--;
    } else {
      clearInterval(countdownInterval);
    }
  }, 1000);
}

async function performLogout() {
  clearTimers();
  detachActivityListeners();
  let revocation = Promise.resolve();
  if (localStorage.getItem('access_token') || localStorage.getItem('refresh_token')) {
    try {
      revocation = Promise.resolve(
        apiRequest('/api/users/logout', { method: 'POST' })
      ).catch(error => {
        console.error('Unable to clear server-side session:', error);
      });
    } catch (error) {
      console.error('Unable to clear server-side session:', error);
    }
  }
  showWarning.value = false;
  sessionExpired.value = false;
  extensionPending.value = false;
  extensionError.value = '';
  store.setUser(null);
  localStorage.removeItem('access_token');
  localStorage.removeItem('refresh_token');
  localStorage.removeItem('isAuthenticated');
  delete axios.defaults.headers.common['Authorization'];
  router.push('/login');

  await revocation;
}

/**
 * Show the warning modal then auto-logout after gracePeriodMs.
 * expired=true switches the modal title to "Session Expired".
 */
function showWarningThenLogout(gracePeriodMs, expired = false) {
  if (showWarning.value) return;
  clearTimeout(expiryTimer);
  clearInterval(countdownInterval);
  sessionExpired.value = expired;
  extensionPending.value = false;
  extensionError.value = '';
  showWarning.value = true;
  startCountdown(gracePeriodMs);
  expiryTimer = setTimeout(() => {
    performLogout();
  }, gracePeriodMs);
}

/** Schedule the inactivity warning + auto-logout timers from NOW. */
function scheduleInactivityTimers() {
  clearTimeout(warningTimer);
  clearTimeout(expiryTimer);
  clearInterval(countdownInterval);

  warningTimer = setTimeout(() => {
    showWarningThenLogout(WARNING_BEFORE_MS);
  }, INACTIVITY_TIMEOUT_MS);
}

/** Called on every user activity event; resets the inactivity clock. */
function onActivity() {
  if (showWarning.value) return;
  scheduleInactivityTimers();
}

function attachActivityListeners() {
  if (activityAttached) return;
  ACTIVITY_EVENTS.forEach(e => document.addEventListener(e, onActivity, { passive: true }));
  activityAttached = true;
}

function detachActivityListeners() {
  if (!activityAttached) return;
  ACTIVITY_EVENTS.forEach(e => document.removeEventListener(e, onActivity));
  activityAttached = false;
}

function startWatcher() {
  clearTimers();
  detachActivityListeners();

  const token = localStorage.getItem('access_token');
  if (!token) return;

  // Register global event listener for API-interceptor-triggered logouts (once only)
  if (!expiredListenerAdded) {
    window.addEventListener('auth:logout', () => {
      const token = localStorage.getItem('access_token');
      if (!token) {
        showWarningThenLogout(EXPIRED_GRACE_MS, true);
        return;
      }
      const expiry = getTokenExpiry(token);
      if (!expiry || expiry <= Date.now()) {
        showWarningThenLogout(EXPIRED_GRACE_MS, true);
      }
    });
    expiredListenerAdded = true;
  }

  // Start inactivity tracking
  attachActivityListeners();
  scheduleInactivityTimers();
}

function stopWatcher() {
  clearTimers();
  detachActivityListeners();
  showWarning.value = false;
  extensionPending.value = false;
  extensionError.value = '';
}

async function extendSession() {
  if (extensionPending.value) return;

  extensionPending.value = true;
  extensionError.value = '';
  clearTimeout(expiryTimer);
  expiryTimer = null;

  const accessToken = localStorage.getItem('access_token');
  const accessExpiry = accessToken ? getTokenExpiry(accessToken) : null;
  if (accessExpiry && accessExpiry > Date.now()) {
    showWarning.value = false;
    sessionExpired.value = false;
    extensionPending.value = false;
    startWatcher();
    return;
  }

  const refreshToken = localStorage.getItem('refresh_token');
  if (!refreshToken) {
    extensionPending.value = false;
    extensionError.value = 'Your session can no longer be extended. Please sign in again.';
    sessionExpired.value = true;
    return;
  }

  try {
    const resp = await fetch(`${API_BASE}/api/users/refresh`, {
      method: 'POST',
      credentials: 'include',
      headers: {
        Authorization: `Bearer ${refreshToken}`,
        'Content-Type': 'application/json',
      },
    });

    if (!resp.ok) {
      let message = '';
      try {
        const body = await resp.json();
        message = body?.error || body?.msg || body?.message || '';
      } catch (_) {
        // Ignore JSON parse issues and use status below.
      }

      const looksLikeAuthFailure =
        resp.status === 401 ||
        resp.status === 422 ||
        /signature verification failed|token|jwt|expired/i.test(message);

      if (looksLikeAuthFailure) {
        sessionExpired.value = true;
        extensionError.value = message || 'Your session has expired. Please sign in again.';
        return;
      }

      throw new Error(message || `Session refresh failed (${resp.status})`);
    }

    const data = await resp.json();
    const newToken = data?.access_token;
    if (!newToken) {
      throw new Error('Session refresh response did not include a new token');
    }

    localStorage.setItem('access_token', newToken);
    axios.defaults.headers.common['Authorization'] = `Bearer ${newToken}`;
    showWarning.value = false;
    sessionExpired.value = false;
    startWatcher(); // restart with fresh token expiry + fresh inactivity clock
  } catch (error) {
    // For transient refresh issues, keep the modal visible so users can retry
    // instead of treating both actions as immediate logout.
    console.error('Failed to extend session:', error);
    extensionError.value = error?.message || 'Unable to extend the session. Please try again.';
  } finally {
    extensionPending.value = false;
  }
}

export function useSessionTimeout() {
  return {
    showWarning,
    secondsRemaining,
    sessionExpired,
    extensionPending,
    extensionError,
    startWatcher,
    stopWatcher,
    extendSession,
    performLogout,
  };
}
