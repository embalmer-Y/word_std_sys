import { api, esc, setAuth, state, toast } from "./api.js";
import {
  renderAdminDashboard,
  renderAdminSettings,
  renderAdminTextbooks,
  renderAdminUsersClasses,
} from "./views_admin.js";
import {
  renderTeacherAnalytics,
  renderTeacherMorningReading,
  renderTeacherWeeklyMonitor,
  renderTeacherWeeklyWizard,
  renderTeacherWordbooks,
  renderTeacherWordlists,
  renderTeacherWorkbench,
} from "./views_teacher.js";
import {
  renderStudentCheckin,
  renderStudentGrowth,
  renderStudentHome,
  renderStudentMistakes,
  renderStudentWeekly,
} from "./views_student.js";

const MENUS = {
  admin: [
    { key: "admin_dashboard", icon: "🏛️", label: "工作台" },
    { key: "admin_users", icon: "👥", label: "账号与班级" },
    { key: "admin_textbooks", icon: "📚", label: "课本词库" },
    { key: "admin_settings", icon: "⚙️", label: "全局设置" },
  ],
  teacher: [
    { key: "teacher_workbench", icon: "🧑‍🏫", label: "教学工作台" },
    { key: "teacher_wordbooks", icon: "📖", label: "我的词库" },
    { key: "teacher_wordlists", icon: "🗂️", label: "词单中心" },
    { key: "teacher_morning_reading", icon: "🌅", label: "早读投屏" },
    { key: "teacher_weekly_wizard", icon: "🧙", label: "周清发布" },
    { key: "teacher_weekly_monitor", icon: "📊", label: "周清监控" },
    { key: "teacher_analytics", icon: "📈", label: "学习数据" },
  ],
  student: [
    { key: "student_home", icon: "🏠", label: "学习首页" },
    { key: "student_checkin", icon: "⚡", label: "自助打卡" },
    { key: "student_weekly", icon: "🏆", label: "周清过关" },
    { key: "student_mistakes", icon: "📝", label: "错题本" },
    { key: "student_growth", icon: "🌟", label: "成长中心" },
  ],
};

function renderLogin() {
  const root = document.getElementById("app");
  root.innerHTML = `
    <div class="login-page">
      <div class="login-card">
        <h1 class="brand-title">词跃 WordStdSys</h1>
        <p class="brand-sub">高中英语单词复习巩固系统 · 早读 · 自助打卡 · 周清过关</p>
        <div class="form-group">
          <label class="form-label">登录账号</label>
          <input id="lg-user" class="input" placeholder="请输入账号" value="student1" />
        </div>
        <div class="form-group">
          <label class="form-label">登录密码</label>
          <input id="lg-pwd" type="password" class="input" placeholder="请输入密码" value="student123" />
        </div>
        <button class="btn btn-primary" id="lg-btn" style="width:100%; margin-bottom:16px;">立即登录</button>
        <div style="font-size:12px; color:var(--text-muted); margin-bottom:8px;">快速体验演示账号（点击一键填充）：</div>
        <div class="row">
          <button class="btn btn-outline btn-sm" data-demo="admin|admin123">管理员 (admin)</button>
          <button class="btn btn-outline btn-sm" data-demo="teacher1|teacher123">林老师 (teacher1)</button>
          <button class="btn btn-outline btn-sm" data-demo="stu01|student123">学生张明远 (stu01)</button>
        </div>
      </div>
    </div>
  `;

  root.querySelector("#lg-user").value = "stu01";
  root.querySelectorAll("[data-demo]").forEach((btn) => {
    btn.onclick = () => {
      const [u, p] = btn.dataset.demo.split("|");
      root.querySelector("#lg-user").value = u;
      root.querySelector("#lg-pwd").value = p;
    };
  });

  const doLogin = async () => {
    try {
      const res = await api("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({
          username: root.querySelector("#lg-user").value.trim(),
          password: root.querySelector("#lg-pwd").value,
        }),
      });
      setAuth(res.access_token, res.user);
      toast(`欢迎回来，${res.user.display_name}`, "success");
      state.currentView = MENUS[res.user.role][0].key;
      renderApp();
    } catch (e) {
      toast(e.message, "error");
    }
  };
  root.querySelector("#lg-btn").onclick = doLogin;
  root.querySelector("#lg-pwd").onkeydown = (e) => {
    if (e.key === "Enter") doLogin();
  };
}

async function navigate(viewKey) {
  state.currentView = viewKey;
  document.querySelectorAll("[data-nav]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.nav === viewKey);
  });
  const main = document.getElementById("main-content");
  if (!main) return;
  try {
    switch (viewKey) {
      case "admin_dashboard": await renderAdminDashboard(main); break;
      case "admin_users": await renderAdminUsersClasses(main); break;
      case "admin_textbooks": await renderAdminTextbooks(main); break;
      case "admin_settings": await renderAdminSettings(main); break;
      case "teacher_workbench": await renderTeacherWorkbench(main, navigate); break;
      case "teacher_wordbooks": await renderTeacherWordbooks(main); break;
      case "teacher_wordlists": await renderTeacherWordlists(main); break;
      case "teacher_morning_reading": await renderTeacherMorningReading(main); break;
      case "teacher_weekly_wizard": await renderTeacherWeeklyWizard(main, navigate); break;
      case "teacher_weekly_monitor": await renderTeacherWeeklyMonitor(main); break;
      case "teacher_analytics": await renderTeacherAnalytics(main); break;
      case "student_home": await renderStudentHome(main, navigate); break;
      case "student_checkin": await renderStudentCheckin(main); break;
      case "student_weekly": await renderStudentWeekly(main); break;
      case "student_mistakes": await renderStudentMistakes(main); break;
      case "student_growth": await renderStudentGrowth(main); break;
      default: main.innerHTML = `<div class="card">未知页面</div>`;
    }
  } catch (e) {
    main.innerHTML = `<div class="card"><strong style="color:var(--danger);">加载失败：${esc(e.message)}</strong></div>`;
  }
}

function renderApp() {
  if (!state.token || !state.user) {
    renderLogin();
    return;
  }
  const role = state.user.role;
  const menu = MENUS[role] || [];
  if (!state.currentView || !menu.some((m) => m.key === state.currentView)) {
    state.currentView = menu[0].key;
  }

  const root = document.getElementById("app");
  root.innerHTML = `
    <div class="shell">
      <aside class="sidebar">
        <div class="sidebar-logo">📘 词跃 WordStdSys</div>
        <nav class="nav-list">
          ${menu.map((m) => `<button class="nav-btn ${m.key === state.currentView ? "active" : ""}" data-nav="${m.key}"><span>${m.icon}</span><span>${m.label}</span></button>`).join("")}
        </nav>
        <div class="sidebar-footer">
          <div class="user-chip">${esc(state.user.display_name)}</div>
          <div class="user-role">${role === "admin" ? "系统管理员" : role === "teacher" ? "高中英语教师" : `学生 · Lv.${state.user.level}`}</div>
          <div class="row">
            <button class="btn btn-outline btn-sm" id="btn-sound-toggle">${state.user.sound_enabled ? "🔊 音效开" : "🔇 音效关"}</button>
            <button class="btn btn-outline btn-sm" id="btn-logout">退出登录</button>
          </div>
        </div>
      </aside>
      <main class="main" id="main-content"></main>
    </div>
    <nav class="mobile-nav">
      ${menu.map((m) => `<button class="mobile-nav-btn ${m.key === state.currentView ? "active" : ""}" data-nav="${m.key}"><span style="font-size:17px;">${m.icon}</span><span>${m.label}</span></button>`).join("")}
    </nav>
  `;

  root.querySelectorAll("[data-nav]").forEach((btn) => {
    btn.onclick = () => navigate(btn.dataset.nav);
  });
  root.querySelector("#btn-logout").onclick = () => {
    setAuth("", null);
    renderLogin();
  };
  root.querySelector("#btn-sound-toggle").onclick = async () => {
    const next = !state.user.sound_enabled;
    const updated = await api("/api/auth/preferences", { method: "PATCH", body: JSON.stringify({ sound_enabled: next }) });
    setAuth(state.token, updated);
    renderApp();
  };

  navigate(state.currentView);
}

window.addEventListener("auth-expired", () => renderLogin());

async function bootstrap() {
  if (state.token) {
    try {
      const me = await api("/api/auth/me");
      setAuth(state.token, me);
    } catch (_) {
      setAuth("", null);
    }
  }
  renderApp();
}

bootstrap();
