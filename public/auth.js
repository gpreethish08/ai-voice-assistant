const $ = (id) => document.getElementById(id);
const B = document.body;
const chat = $("chat");
const inp = $("inp");
const micBtn = $("mic");
const sendBtn = $("send");
const langBadge = $("lang");
const taVoiceSel = $("taVoice");
const vtBtn = $("vt");
const searchToggle = $("searchToggle");
const stopBtn = $("stopBtn");
const clearBtn = $("clearBtn");
const logoutBtn = $("logoutBtn");
const topEmail = $("topEmail");
const profileBtn = $("profileBtn");
const profileMenu = $("profileMenu");
const menuEmail = $("menuEmail");
const menuLogoutBtn = $("menuLogoutBtn");
const newChatBtn = $("newChatBtn");
const chatListEl = $("chatList");
const sbUser = $("sbUser");
const sbToggle = $("sbToggle");
const sbClose = $("sbClose");
const sbBackdrop = $("sbBackdrop");
const stateEl = $("state");
const errEl = $("err");
const errText = $("errText");
const player = $("player");

const authTabs = $("authTabs");
const tabLogin = $("tabLogin");
const tabSignup = $("tabSignup");
const authTitle = $("authTitle");
const authSub = $("authSub");
const authForm = $("authForm");
const emailLabel = $("emailLabel");
const authEmail = $("authEmail");
const pwLabel = $("pwLabel");
const pwLabelText = $("pwLabelText");
const authPassword = $("authPassword");
const forgotRow = $("forgotRow");
const forgotBtn = $("forgotBtn");
const authSubmit = $("authSubmit");
const authMsg = $("authMsg");
const authBack = $("authBack");

const SESSION_KEY = "studyBuddyAuthSession";

let authConfig = null;
let authSession = null;
let authMode = "login";
let recoverySession = null;

let chatsList = [];
let currentChatId = null;
let history = [];
let voiceOn = true;
let searchOn = localStorage.getItem("studyBuddySearchOn") !== "false";
let isBusy = false;
let isRecording = false;
let mediaRecorder = null;
let mediaStream = null;
let audioChunks = [];
let currentAudioUrl = null;
let speakAbort = null;
let sessionSeq = 0;
let recTimerId = null;
let recSecondsLeft = 30;
const MAX_RECORDING_SECONDS = 30;
const MAX_UPLOAD_BYTES = 4200000;

const savedVoice = localStorage.getItem("studyBuddyTaVoice");
if (savedVoice === "valluvar" || savedVoice === "pallavi") {
  taVoiceSel.value = savedVoice;
}
taVoiceSel.onchange = () => {
  localStorage.setItem("studyBuddyTaVoice", taVoiceSel.value);
};

function loadSavedSession() {
  try {
    const raw = localStorage.getItem(SESSION_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (parsed && parsed.access_token) return parsed;
  } catch (e) {}
  return null;
}

function shortenEmail(email) {
  if (!email) return "";
  if (email.length <= 24) return email;
  return email.slice(0, 21) + "...";
}

function closeProfileMenu() {
  profileMenu.classList.remove("open");
  profileBtn.setAttribute("aria-expanded", "false");
}

function syncLoggedInUI() {
  const loggedIn = Boolean(authSession && authSession.access_token);
  const email = (loggedIn && authSession.user && authSession.user.email) ? authSession.user.email : "";
  const short = shortenEmail(email);
  B.classList.toggle("logged-in", loggedIn);
  topEmail.textContent = short;
  topEmail.title = email;
  menuEmail.textContent = short || "Signed in";
  menuEmail.title = email;
  sbUser.textContent = email ? "👤 " + short : "Signed in";
  sbUser.title = email;
  if (!loggedIn) {
    closeProfileMenu();
  }
}

function saveSession(data) {
  if (!data || !data.access_token) {
    authSession = null;
    localStorage.removeItem(SESSION_KEY);
    syncLoggedInUI();
    return;
  }
  const expiresIn = Number(data.expires_in || 3600);
  authSession = {
    access_token: data.access_token,
    refresh_token: data.refresh_token || "",
    expires_at: data.expires_at || (Math.floor(Date.now() / 1000) + expiresIn),
    user: data.user || null,
  };
  localStorage.setItem(SESSION_KEY, JSON.stringify(authSession));
  syncLoggedInUI();
}

function setAuthMessage(text, isError = true) {
  if (!text) {
    authMsg.className = "auth-msg";
    authMsg.textContent = "";
    return;
  }
  authMsg.className = "auth-msg " + (isError ? "err-msg" : "ok-msg");
  authMsg.textContent = text;
}

function setAuthMode(mode, keepMsg = false) {
  authMode = mode;
  tabLogin.classList.toggle("active", mode === "login");
  tabSignup.classList.toggle("active", mode === "signup");

  const isForgot = mode === "forgot";
  const isReset = mode === "reset";

  authTabs.style.display = (isForgot || isReset) ? "none" : "grid";
  emailLabel.style.display = isReset ? "none" : "flex";
  pwLabel.style.display = isForgot ? "none" : "flex";
  forgotRow.style.display = mode === "login" ? "flex" : "none";
  authBack.style.display = isReset ? "none" : "inline-block";
  authBack.textContent = isForgot ? "← Back to Log in" : "← Back";

  authEmail.required = !isReset;
  authPassword.required = !isForgot;

  if (mode === "login") {
    authTitle.textContent = "Log in to Study Buddy";
    authSub.textContent = "Sign in to keep your study chats private and synced";
    pwLabelText.textContent = "Password";
    authSubmit.textContent = "Log in";
    authPassword.autocomplete = "current-password";
  } else if (mode === "signup") {
    authTitle.textContent = "Create your Study Buddy account";
    authSub.textContent = "Sign in to keep your study chats private and synced";
    pwLabelText.textContent = "Password";
    authSubmit.textContent = "Sign up";
    authPassword.autocomplete = "new-password";
  } else if (isForgot) {
    authTitle.textContent = "Reset your password";
    authSub.textContent = "Enter your email and we will send you a password reset link";
    authSubmit.textContent = "Send reset link";
  } else if (isReset) {
    authTitle.textContent = "Set new password";
    authSub.textContent = "Enter a new password (minimum 6 characters)";
    pwLabelText.textContent = "New password";
    authSubmit.textContent = "Update password";
    authPassword.autocomplete = "new-password";
  }
  if (!keepMsg) setAuthMessage("");
}

tabLogin.onclick = () => setAuthMode("login");
tabSignup.onclick = () => setAuthMode("signup");
forgotBtn.onclick = () => setAuthMode("forgot");
authBack.onclick = () => {
  if (authMode === "forgot") {
    setAuthMode("login");
    return;
  }
  B.classList.remove("auth", "run");
  setAuthMessage("");
};

async function ensureAuthConfig() {
  if (authConfig && authConfig.supabase_url && authConfig.supabase_publishable_key) {
    return authConfig;
  }
  let res;
  try {
    res = await fetch("/api/auth-config");
  } catch (err) {
    throw new Error("Could not connect to Study Buddy server. Please check your internet connection.");
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.detail || "Authentication is not configured on the server.");
  }
  authConfig = data;
  return authConfig;
}

async function supabaseAuthFetch(proxyPath, directPath, options = {}) {
  const { method = "POST", body = null, bearerToken = null, signal = null } = options;
  const headers = { "Content-Type": "application/json" };
  if (bearerToken) headers.Authorization = "Bearer " + bearerToken;

  let res = null;
  try {
    res = await fetch(proxyPath, {
      method,
      headers,
      body: body !== null ? JSON.stringify(body) : undefined,
      signal,
    });
  } catch (proxyErr) {
    if (proxyErr && proxyErr.name === "AbortError") throw proxyErr;
    res = null;
  }

  if (!res || res.status === 404 || res.status === 405) {
    const cfg = await ensureAuthConfig();
    const directHeaders = {
      "Content-Type": "application/json",
      apikey: cfg.supabase_publishable_key,
    };
    if (bearerToken) directHeaders.Authorization = "Bearer " + bearerToken;
    try {
      res = await fetch(`${cfg.supabase_url}/auth/v1${directPath}`, {
        method,
        headers: directHeaders,
        body: body !== null ? JSON.stringify(body) : undefined,
        signal,
      });
    } catch (directErr) {
      if (directErr && directErr.name === "AbortError") throw directErr;
      throw new Error("Could not connect to the login server. Check your internet connection and try again.");
    }
  }
  return res;
}

async function refreshSessionIfNeeded(forceRefresh = false) {
  if (!authSession || !authSession.access_token) return false;
  const nowSec = Math.floor(Date.now() / 1000);
  if (!forceRefresh && authSession.expires_at && authSession.expires_at - nowSec > 60) {
    return true;
  }
  if (!authSession.refresh_token) return !forceRefresh;

  try {
    const res = await supabaseAuthFetch("/api/auth/refresh", "/token?grant_type=refresh_token", {
      method: "POST",
      body: { refresh_token: authSession.refresh_token },
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || !data.access_token) return false;
    saveSession(data);
    return true;
  } catch (e) {
    return false;
  }
}

function showAuthScreen(message = "") {
  closeProfileMenu();
  authPassword.value = "";
  resetActiveUI(false);
  chatsList = [];
  currentChatId = null;
  chat.innerHTML = "";
  chatListEl.innerHTML = "";
  renderSidebar();
  B.classList.remove("run");
  B.classList.add("auth");
  if (message) setAuthMessage(message, true);
}

async function logoutUser(message = "") {
  const token = authSession && authSession.access_token;
  if (token) {
    try {
      const ctrl = new AbortController();
      const timer = setTimeout(() => ctrl.abort(), 2000);
      await supabaseAuthFetch("/api/auth/logout", "/logout", {
        method: "POST",
        bearerToken: token,
        signal: ctrl.signal,
      }).finally(() => clearTimeout(timer));
    } catch (e) {}
  }
  saveSession(null);
  stopSpeaking();
  setAuthMode("login", Boolean(message));
  showAuthScreen(message);
  if (window.location.hash !== "#login") {
    window.history.replaceState({ screen: "auth" }, "", "#login");
  }
}

async function authFetch(url, options = {}, retried = false) {
  const ok = await refreshSessionIfNeeded(false);
  if (!ok || !authSession || !authSession.access_token) {
    await logoutUser("Please log in to continue.");
    throw new Error("Please log in to continue.");
  }

  const headers = new Headers(options.headers || {});
  headers.set("Authorization", "Bearer " + authSession.access_token);

  const res = await fetch(url, { ...options, headers });
  if (res.status === 401 && !retried) {
    const refreshed = await refreshSessionIfNeeded(true);
    if (refreshed) {
      return authFetch(url, options, true);
    }
    await logoutUser("Your session expired. Please log in again.");
    throw new Error("Your session expired. Please log in again.");
  }
  if (res.status === 401) {
    await logoutUser("Please log in to continue.");
    throw new Error("Please log in to continue.");
  }
  return res;
}

async function enterAppAfterLogin() {
  syncLoggedInUI();
  B.classList.remove("auth");
  B.classList.add("run");
  if (window.location.hash !== "#chat") {
    window.history.pushState({ screen: "chat" }, "", "#chat");
  }
  await loadInitialChats();
  if (typeof window.__flushQueuedDesktopScreenshot === "function") {
    await window.__flushQueuedDesktopScreenshot();
  }
}

authForm.onsubmit = async (e) => {
  e.preventDefault();
  setAuthMessage("");
  const email = authEmail.value.trim();
  const password = authPassword.value;

  if (authMode === "forgot") {
    if (!email) {
      setAuthMessage("Please enter your email address.");
      return;
    }
    authSubmit.disabled = true;
    try {
      const redirectTo = window.location.origin;
      const res = await supabaseAuthFetch(
        "/api/auth/recover",
        `/recover?redirect_to=${encodeURIComponent(redirectTo)}`,
        {
          method: "POST",
          body: { email, redirect_to: redirectTo },
        }
      );
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.msg || data.error_description || data.error || "Could not send reset email.");
      }
      setAuthMessage("Password reset link sent! Check your email and click the link to set a new password.", false);
    } catch (err) {
      setAuthMessage(err.message || "Could not send reset email. Please try again.");
    } finally {
      authSubmit.disabled = false;
    }
    return;
  }

  if (authMode === "reset") {
    if (password.length < 6) {
      setAuthMessage("Password must be at least 6 characters.");
      return;
    }
    if (!recoverySession || !recoverySession.access_token) {
      setAuthMessage("Reset link is missing or expired. Please request a new password reset.");
      return;
    }
    authSubmit.disabled = true;
    try {
      const res = await supabaseAuthFetch("/api/auth/user", "/user", {
        method: "PUT",
        bearerToken: recoverySession.access_token,
        body: { password },
      });
      const updatedUser = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(updatedUser.msg || updatedUser.error_description || updatedUser.error || "Could not update password.");
      }

      const userObj = (updatedUser && updatedUser.id) ? updatedUser : (updatedUser.user || recoverySession.user || null);
      let sessionPayload = { ...recoverySession, user: userObj };

      if (userObj && userObj.email) {
        try {
          const loginRes = await supabaseAuthFetch("/api/auth/login", "/token?grant_type=password", {
            method: "POST",
            body: { email: userObj.email, password },
          });
          const loginData = await loginRes.json().catch(() => ({}));
          if (loginRes.ok && loginData.access_token) {
            sessionPayload = loginData;
          }
        } catch (loginErr) {}
      }

      recoverySession = null;
      saveSession(sessionPayload);
      authPassword.value = "";
      setAuthMessage("Password updated! Logging you in...", false);
      setAuthMode("login", true);
      window.history.replaceState({ screen: "chat" }, "", "/#chat");
      await enterAppAfterLogin();
    } catch (err) {
      setAuthMessage(err.message || "Could not update password. Please request a new reset link.");
    } finally {
      authSubmit.disabled = false;
    }
    return;
  }

  if (!email || password.length < 6) {
    setAuthMessage("Please enter a valid email and at least 6 characters.");
    return;
  }

  authSubmit.disabled = true;
  try {
    const redirectTo = window.location.origin;
    const isSignup = authMode === "signup";
    const res = await supabaseAuthFetch(
      isSignup ? "/api/auth/signup" : "/api/auth/login",
      isSignup ? `/signup?redirect_to=${encodeURIComponent(redirectTo)}` : "/token?grant_type=password",
      {
        method: "POST",
        body: isSignup ? { email, password, redirect_to: redirectTo } : { email, password },
      }
    );
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.msg || data.error_description || data.error || "Authentication failed.");
    }

    if (data.access_token) {
      saveSession(data);
      authPassword.value = "";
      await enterAppAfterLogin();
    } else if (authMode === "signup") {
      setAuthMessage("Account created! Check your email to confirm, then log in.", false);
      setAuthMode("login", true);
    } else {
      throw new Error("Could not sign in. Please try again.");
    }
  } catch (err) {
    const rawMsg = (err && err.message) ? String(err.message) : "";
    const friendly = /failed to fetch/i.test(rawMsg)
      ? "Could not connect to the login server. Check your internet connection and try again."
      : rawMsg;
    setAuthMessage(friendly || "Authentication failed.");
  } finally {
    authSubmit.disabled = false;
  }
};

logoutBtn.onclick = () => logoutUser("");
menuLogoutBtn.onclick = () => logoutUser("");
profileBtn.onclick = (e) => {
  e.stopPropagation();
  const isOpen = profileMenu.classList.toggle("open");
  profileBtn.setAttribute("aria-expanded", String(isOpen));
};
document.addEventListener("click", (e) => {
  if (profileMenu.classList.contains("open") && !profileMenu.contains(e.target) && e.target !== profileBtn) {
    closeProfileMenu();
  }
});

window.addEventListener("popstate", () => {
  authSession = loadSavedSession();
  syncLoggedInUI();
  if (!authSession || !authSession.access_token) {
    showAuthScreen();
  } else if (window.location.hash === "#chat") {
    B.classList.remove("auth");
    B.classList.add("run");
  } else {
    B.classList.remove("auth", "run");
  }
});

window.addEventListener("pageshow", (e) => {
  authSession = loadSavedSession();
  syncLoggedInUI();
  if (e.persisted && (!authSession || !authSession.access_token)) {
    showAuthScreen();
  }
});

function setState(mode, label) {
  B.classList.remove("listening", "thinking", "speaking");
  if (mode) B.classList.add(mode);
  stateEl.textContent = label || "Ready";
  stopBtn.classList.toggle("stop-active", mode === "speaking");
}

function showError(msg) {
  errText.textContent = msg;
  errEl.classList.add("show");
}

function clearError() {
  errEl.classList.remove("show");
  errText.textContent = "";
}

errEl.onclick = clearError;

function closeMobileSidebar() {
  B.classList.remove("sb-open");
}

sbToggle.onclick = () => {
  if (window.innerWidth <= 820) {
    B.classList.toggle("sb-open");
  } else {
    B.classList.toggle("sb-collapsed");
  }
};
sbClose.onclick = closeMobileSidebar;
sbBackdrop.onclick = closeMobileSidebar;
