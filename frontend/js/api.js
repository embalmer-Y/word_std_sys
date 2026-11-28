export const state = {
  token: localStorage.getItem("word_sys_token") || "",
  user: JSON.parse(localStorage.getItem("word_sys_user") || "null"),
  currentView: "",
  activeRound: null,
};

export function setAuth(token, user) {
  state.token = token;
  state.user = user;
  if (token) localStorage.setItem("word_sys_token", token);
  else localStorage.removeItem("word_sys_token");
  if (user) localStorage.setItem("word_sys_user", JSON.stringify(user));
  else localStorage.removeItem("word_sys_user");
}

export function toast(msg, type = "info") {
  const box = document.getElementById("toast-container");
  if (!box) return;
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = msg;
  box.appendChild(el);
  setTimeout(() => el.remove(), 3400);
}

export async function api(path, options = {}) {
  const headers = { ...(options.headers || {}) };
  if (state.token) {
    headers["Authorization"] = `Bearer ${state.token}`;
  }
  if (!(options.body instanceof FormData) && options.body && !headers["Content-Type"]) {
    headers["Content-Type"] = "application/json";
  }
  const res = await fetch(path, { ...options, headers });
  if (res.status === 401) {
    setAuth("", null);
    window.dispatchEvent(new CustomEvent("auth-expired"));
    throw new Error("登录已过期，请重新登录");
  }
  const contentType = res.headers.get("content-type") || "";
  if (contentType.includes("application/json")) {
    const data = await res.json();
    if (!res.ok) {
      throw new Error(data.detail || "请求失败");
    }
    return data;
  }
  if (!res.ok) {
    const txt = await res.text();
    throw new Error(txt || "请求失败");
  }
  return res;
}

export function authAudioUrl(url) {
  if (!url) return "";
  const sep = url.includes("?") ? "&" : "?";
  return `${url}${sep}token=${encodeURIComponent(state.token)}`;
}

export function playSoftTone(kind = "tap") {
  // 方案 11.8：短促清晰反馈，支持关闭音效，不使用刺耳失败提示音
  if (!state.user || state.user.sound_enabled === false) return;
  try {
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) return;
    const ctx = new AudioCtx();
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.connect(gain);
    gain.connect(ctx.destination);
    const now = ctx.currentTime;
    if (kind === "correct") {
      osc.frequency.setValueAtTime(523.25, now);
      osc.frequency.setValueAtTime(659.25, now + 0.08);
      gain.gain.setValueAtTime(0.08, now);
      gain.gain.exponentialRampToValueAtTime(0.001, now + 0.22);
      osc.start(now);
      osc.stop(now + 0.22);
    } else if (kind === "pass") {
      osc.frequency.setValueAtTime(523.25, now);
      osc.frequency.setValueAtTime(659.25, now + 0.1);
      osc.frequency.setValueAtTime(783.99, now + 0.2);
      gain.gain.setValueAtTime(0.1, now);
      gain.gain.exponentialRampToValueAtTime(0.001, now + 0.45);
      osc.start(now);
      osc.stop(now + 0.45);
    } else if (kind === "soft_miss") {
      osc.frequency.setValueAtTime(310, now);
      gain.gain.setValueAtTime(0.04, now);
      gain.gain.exponentialRampToValueAtTime(0.001, now + 0.14);
      osc.start(now);
      osc.stop(now + 0.14);
    } else {
      osc.frequency.setValueAtTime(440, now);
      gain.gain.setValueAtTime(0.04, now);
      gain.gain.exponentialRampToValueAtTime(0.001, now + 0.06);
      osc.start(now);
      osc.stop(now + 0.06);
    }
  } catch (_) {}
}

export function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

export const QUESTION_TYPE_LABELS = {
  en_to_zh: "英译汉",
  zh_to_en: "汉译英",
  chunk_spelling: "词块选拼",
  listen_to_zh: "听音选意",
  pos_transform: "词性转化",
};

export const WEEKLY_STATUS_LABELS = {
  not_started: ["未开始", "tag"],
  in_progress: ["挑战中", "tag-primary"],
  cooldown: ["冷却中", "tag-warning"],
  passed: ["已过关", "tag-success"],
  incomplete: ["未完成", "tag-danger"],
  exempted: ["教师豁免", "tag-primary"],
};
