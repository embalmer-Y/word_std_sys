import { api, esc, QUESTION_TYPE_LABELS, state, toast, WEEKLY_STATUS_LABELS } from "./api.js";
import { centerOf, fxCanvas, gameAudio, punchAnimate, renderMascotSvg } from "./game_fx.js";
import { mountPracticeRunner } from "./practice_ui.js";

export async function renderStudentHome(container, navigate) {
  container.innerHTML = `<div class="card">加载学习首页…</div>`;
  const home = await api("/api/growth/home");
  const goalPct = Math.min(100, Math.round((home.today_xp / home.daily_xp_goal) * 100));

  container.innerHTML = `
    <div class="hero-banner">
      <div class="row" style="gap:16px;">
        <div style="background:rgba(255,255,255,0.16); padding:10px; border-radius:18px; backdrop-filter:blur(6px);">
          ${renderMascotSvg(goalPct >= 100 ? "victory" : "happy", 3)}
        </div>
        <div>
          <h1 style="margin:0 0 6px; font-size:24px; font-weight:900;">👋 欢迎回到词汇竞技场，${esc(home.student.display_name)}！</h1>
          <div style="font-size:13.5px; opacity:0.92;">
            称号：<strong>${esc(home.student.active_title)}</strong> · Lv.${home.student.level} · 本周赛季 ${esc(home.season.week_start)} ~ ${esc(home.season.week_end)}
          </div>
        </div>
      </div>
      <div class="row">
        <button class="btn btn-success" id="sh-checkin">⚡ 开始自助闯关</button>
        <button class="btn btn-outline" id="sh-weekly" style="color:#1e1b4b;">🏆 今日周清挑战</button>
      </div>
    </div>

    <div class="grid-4" style="margin-bottom:18px;">
      <div class="stat-box">
        <div class="stat-label">长期成长等级（永不倒退）</div>
        <div class="stat-val" style="color:var(--primary);">Lv.${home.student.level}</div>
        <div class="stat-sub">总经验 ${home.student.xp_total} XP · 距升级还差 ${home.student.xp_to_next_level} XP</div>
      </div>
      <div class="stat-box">
        <div class="stat-label">今日 XP 目标进度</div>
        <div class="stat-val">${home.today_xp} / ${home.daily_xp_goal}</div>
        <div class="progress-track" style="margin-top:8px;"><div class="progress-fill" style="width:${goalPct}%"></div></div>
      </div>
      <div class="stat-box">
        <div class="stat-label">单词图鉴掌握进度</div>
        <div class="stat-val" style="color:var(--success);">${home.mastery_counts.mastered} 已掌握</div>
        <div class="stat-sub">学习中 ${home.mastery_counts.learning} · 熟悉 ${home.mastery_counts.familiar}</div>
      </div>
      <div class="stat-box">
        <div class="stat-label">待征服高优错题</div>
        <div class="stat-val" style="color:var(--warning);">${home.active_mistake_count}</div>
        <div class="stat-sub">下轮练习自动 30% 错题优先回流</div>
      </div>
    </div>

    <div class="card">
      <div class="card-title">🎯 下一项可达成徽章奖励</div>
      ${home.next_badge ? `
        <div class="row" style="justify-content:space-between;">
          <div>
            <strong style="font-size:16px;">🏅 ${esc(home.next_badge.name)}</strong>
            <div style="color:var(--text-muted); font-size:14px; margin-top:4px;">达成条件：${esc(home.next_badge.description)}</div>
          </div>
          <button class="btn btn-outline btn-sm" id="sh-growth">查看成长中心</button>
        </div>
      ` : `<p>🎉 你已集齐首批全部徽章！</p>`}
    </div>
  `;

  container.querySelector("#sh-checkin").onclick = () => navigate("student_checkin");
  container.querySelector("#sh-weekly").onclick = () => navigate("student_weekly");
  const gBtn = container.querySelector("#sh-growth");
  if (gBtn) gBtn.onclick = () => navigate("student_growth");
}

export async function renderStudentCheckin(container) {
  container.innerHTML = `<div class="card">加载自助打卡…</div>`;
  const [wordlists, history] = await Promise.all([
    api("/api/wordlists"),
    api("/api/practice/history?round_type=self_checkin&limit=15"),
  ]);

  container.innerHTML = `
    <div class="page-header"><h1 class="page-title">⚡ 自助打卡（全天候自主练习）</h1></div>
    <div class="card">
      <div class="card-title">选择词单与挑战难度（全对才算过关，错题自动优先回流）</div>
      <div class="form-group">
        <label class="form-label">开放词单</label>
        <select id="sc-wl" class="select">
          ${wordlists.map((w) => `<option value="${w.id}">${esc(w.name)} (${w.word_count}词)</option>`).join("")}
        </select>
      </div>
      <div class="grid-3">
        <div class="form-group">
          <label class="form-label">每轮词数</label>
          <select id="sc-wc" class="select"><option value="20">20 词 (×1.00)</option><option value="30">30 词 (×1.10)</option><option value="50">50 词 (×1.20)</option></select>
        </div>
        <div class="form-group">
          <label class="form-label">每题停留时间</label>
          <select id="sc-sec" class="select"><option value="10">10 秒 (×1.00)</option><option value="8" selected>8 秒 (×1.10)</option><option value="5">5 秒 (×1.20)</option><option value="3">3 秒 (×1.30)</option></select>
        </div>
        <div class="form-group">
          <label class="form-label">题型组合（可多选混合）</label>
          <div class="row" style="gap:6px;">
            ${Object.entries(QUESTION_TYPE_LABELS)
              .map(
                ([k, v]) => `<label class="tag" style="cursor:pointer;"><input type="checkbox" class="sc-qt" value="${k}" ${k === "en_to_zh" ? "checked" : ""} /> ${v}</label>`
              )
              .join("")}
          </div>
        </div>
      </div>
      <button class="btn btn-primary" id="sc-start-btn" style="min-width:180px;">🚀 生成本轮题目并开始</button>
    </div>

    <div class="card">
      <div class="card-title">最近自助打卡记录（不计入周清正式积分）</div>
      <div class="table-wrap">
        <table>
          <thead><tr><th>词单</th><th>难度</th><th>正确率</th><th>得分</th><th>成长XP</th><th>过关状态</th></tr></thead>
          <tbody>
            ${history
              .map(
                (h) => `<tr>
                  <td>${esc(h.wordlist_name)}</td>
                  <td>${h.word_count}词 / ${h.seconds_per_question}秒 / D=${h.difficulty_coeff}</td>
                  <td>${(h.accuracy * 100).toFixed(0)}% (${h.correct_count}/${h.total_questions})</td>
                  <td>${h.round_score}</td>
                  <td>+${h.xp_awarded}</td>
                  <td><span class="tag ${h.status === "passed" ? "tag-success" : "tag-warning"}">${h.status === "passed" ? "已过关" : h.status === "abandoned" ? "中途退出" : "未过关"}</span></td>
                </tr>`
              )
              .join("")}
          </tbody>
        </table>
      </div>
    </div>
  `;

  container.querySelector("#sc-start-btn").onclick = async () => {
    const qts = [...container.querySelectorAll(".sc-qt:checked")].map((c) => c.value);
    if (!qts.length) return toast("请至少选择一种题型", "error");
    try {
      const rnd = await api("/api/practice/self-checkin/start", {
        method: "POST",
        body: JSON.stringify({
          wordlist_id: Number(container.querySelector("#sc-wl").value),
          word_count: Number(container.querySelector("#sc-wc").value),
          seconds_per_question: Number(container.querySelector("#sc-sec").value),
          question_types: qts,
        }),
      });
      mountPracticeRunner(container, rnd, () => renderStudentCheckin(container));
    } catch (e) {
      toast(e.message, "error");
    }
  };
}

export async function renderStudentWeekly(container) {
  container.innerHTML = `<div class="card">加载本周周清任务…</div>`;
  const tasks = await api("/api/weekly/tasks");
  if (!tasks.length) {
    container.innerHTML = `
      <div class="page-header"><h1 class="page-title">🏆 周清过关</h1></div>
      <div class="card"><p style="color:var(--text-muted);">你当前未被列入进行中的周清名单，可继续使用“自助打卡”巩固单词！</p></div>
    `;
    return;
  }

  let selectedTaskId = tasks[0].id;
  async function paint() {
    const [detail, rankWin] = await Promise.all([
      api(`/api/weekly/tasks/${selectedTaskId}`),
      api(`/api/weekly/tasks/${selectedTaskId}/ranking`),
    ]);

    container.innerHTML = `
      <div class="page-header">
        <h1 class="page-title">🏆 周清过关（周一至周五每日必过）</h1>
        <select id="sw-sel" class="select" style="max-width:260px;">
          ${tasks.map((t) => `<option value="${t.id}" ${t.id === selectedTaskId ? "selected" : ""}>${esc(t.name)}</option>`).join("")}
        </select>
      </div>

      <div class="card">
        <div class="card-title">
          <span>${esc(detail.name)}（${esc(detail.week_start_date)} ~ ${esc(detail.week_end_date)}）</span>
          <span class="tag tag-primary">个人锁定难度：${detail.personal_difficulty.word_count}词 · ${detail.personal_difficulty.seconds_per_question}秒 · ${detail.personal_difficulty.question_types.map((t) => QUESTION_TYPE_LABELS[t] || t).join("+")}</span>
        </div>
        <p style="font-size:13px; color:var(--text-muted); margin-top:0;">
          规则：重试不扣分，每日首次全对过关即得 <code>100 × D</code> 分；当日第 1~2 次失败无冷却，第 3 次起递增冷却 1、2、3 分钟，次日零点清零冷却。
        </p>

        <div class="grid-3">
          ${detail.my_days
            .map((d) => {
              const [lbl, cls] = WEEKLY_STATUS_LABELS[d.status] || [d.status, "tag"];
              const isToday = d.task_date === detail.today_date;
              const canStart = (isToday || (d.is_makeup && d.status !== "passed")) && d.cooldown_remaining_seconds === 0 && d.status !== "exempted";
              return `
                <div class="stat-box" style="border-color:${isToday ? "var(--primary)" : "var(--border)"};">
                  <div class="row" style="justify-content:space-between; margin-bottom:6px;">
                    <strong>${esc(d.task_date)} ${isToday ? "(今日)" : ""}</strong>
                    <span class="tag ${cls}">${lbl}</span>
                  </div>
                  <div style="font-size:13px; color:var(--text-muted); margin-bottom:10px;">
                    当日周清分：<strong>${d.daily_score}</strong> · 尝试 ${d.attempt_count} 次 · 失败 ${d.fail_count} 次
                  </div>
                  ${d.cooldown_remaining_seconds > 0
                    ? `<div class="tag tag-warning">⏳ 冷却中：剩余 ${d.cooldown_remaining_seconds} 秒</div>`
                    : canStart
                    ? `<button class="btn ${d.status === "passed" ? "btn-outline" : "btn-primary"} btn-sm" data-start-day="${d.task_date}">${d.status === "passed" ? "额外练习(不加周清分)" : d.is_makeup ? "开始补过挑战" : "开始今日正式挑战"}</button>`
                    : `<span style="font-size:12px; color:var(--text-muted);">${d.status === "incomplete" ? "未完成（需教师批准补过）" : "未到开放日"}</span>`
                  }
                </div>
              `;
            })
            .join("")}
        </div>
      </div>

      <div class="card">
        <div class="card-title">
          <span>📈 周清邻近排名（我的名次 #${rankWin.my_rank ?? "-"} / ${rankWin.total_participants ?? 0}）</span>
          ${rankWin.gap_to_prev > 0 ? `<span class="tag tag-warning">距前一名仅差 ${rankWin.gap_to_prev} 分</span>` : `<span class="tag tag-success">领跑中！</span>`}
        </div>
        <table>
          <thead><tr><th>名次</th><th>同学</th><th>个人难度 D</th><th>已过关天数</th><th>首过天数</th><th>周清积分</th></tr></thead>
          <tbody>
            ${rankWin.entries
              .map(
                (e) => `<tr style="${e.is_me ? "background:var(--primary-soft); font-weight:700;" : ""}">
                  <td>#${e.rank}</td>
                  <td>${esc(e.student_name)} ${e.is_me ? '<span class="tag tag-primary">我</span>' : ""}</td>
                  <td>${e.difficulty_coeff}</td>
                  <td>${e.passed_days}/5</td>
                  <td>${e.first_attempt_pass_days}</td>
                  <td><strong>${e.weekly_score}</strong></td>
                </tr>`
              )
              .join("")}
          </tbody>
        </table>
      </div>
    `;

    container.querySelector("#sw-sel").onchange = (e) => {
      selectedTaskId = Number(e.target.value);
      paint();
    };
    container.querySelectorAll("[data-start-day]").forEach((btn) => {
      btn.onclick = async () => {
        try {
          const rnd = await api(`/api/weekly/tasks/${selectedTaskId}/start`, {
            method: "POST",
            body: JSON.stringify({ target_date: btn.dataset.startDay }),
          });
          mountPracticeRunner(container, rnd, () => paint());
        } catch (e) {
          toast(e.message, "error");
        }
      };
    });
  }
  paint();
}

export async function renderStudentMistakes(container) {
  container.innerHTML = `<div class="card">加载错题本…</div>`;
  const mistakes = await api("/api/mistakes");

  container.innerHTML = `
    <div class="page-header"><h1 class="page-title">📝 我的错题本（自助打卡与周清共用）</h1></div>
    <div class="card">
      <div class="card-title">累计错题（${mistakes.length} 条 · 连续 2 轮答对自动降权并保留历史）</div>
      ${mistakes.length === 0 ? `<p style="color:var(--text-muted);">太棒了！目前没有错题记录。</p>` : `
        <div class="table-wrap">
          <table>
            <thead><tr><th>单词</th><th>释义</th><th>来源</th><th>上次作答 / 正确</th><th>错次</th><th>连对进度</th><th>抽题优先级</th></tr></thead>
            <tbody>
              ${mistakes
                .map(
                  (m) => `<tr>
                    <td><strong>${esc(m.spelling)}</strong> <span style="font-size:12px;color:var(--text-muted);">${esc(m.pos)}</span></td>
                    <td>${esc(m.meaning)}</td>
                    <td><span class="tag">${m.source === "weekly_clearance" ? "周清" : "自助打卡"}</span></td>
                    <td><span style="color:var(--danger);">${esc(m.last_student_answer || (m.is_timeout ? "超时" : "-"))}</span> → <strong>${esc(m.correct_answer)}</strong></td>
                    <td>${m.error_count}</td>
                    <td>${m.consecutive_correct_rounds}/2 ${m.conquered ? '<span class="tag tag-success">已征服</span>' : ""}</td>
                    <td><span class="tag ${m.priority_level === "high" ? "tag-danger" : "tag-success"}">${m.priority_level}</span></td>
                  </tr>`
                )
                .join("")}
            </tbody>
          </table>
        </div>
      `}
    </div>
  `;
}

export async function renderStudentGrowth(container) {
  let activeTab = "codex";
  const myClassId = state.user?.classes?.[0]?.id || null;

  async function paint() {
    container.innerHTML = `
      <div class="page-header"><h1 class="page-title">🌟 成长中心（图鉴 · 徽章 · 多维榜单 · 小组 · 异步PK）</h1></div>
      <div class="tabs">
        <button class="tab-btn ${activeTab === "codex" ? "active" : ""}" data-tab="codex">📚 单词图鉴</button>
        <button class="tab-btn ${activeTab === "badges" ? "active" : ""}" data-tab="badges">🏅 徽章与外观</button>
        <button class="tab-btn ${activeTab === "boards" ? "active" : ""}" data-tab="boards">🏆 五大榜单与赛季</button>
        <button class="tab-btn ${activeTab === "groups" ? "active" : ""}" data-tab="groups">🤝 小组协作</button>
        <button class="tab-btn ${activeTab === "pk" ? "active" : ""}" data-tab="pk">⚔️ 异步单词 PK</button>
      </div>
      <div id="sg-body"><div class="card">加载中…</div></div>
    `;
    container.querySelectorAll("[data-tab]").forEach((btn) => {
      btn.onclick = () => {
        activeTab = btn.dataset.tab;
        paint();
      };
    });

    const body = container.querySelector("#sg-body");
    if (activeTab === "codex") {
      const data = await api("/api/growth/codex");
      body.innerHTML = data.collections
        .map(
          (col) => `
        <div class="card">
          <div class="card-title">
            <span>${esc(col.name)}（点亮 ${col.lit_count}/${col.total_words} · 已掌握 ${col.mastered_count}）</span>
            <span class="tag tag-success">掌握度 ${col.completion_pct}%</span>
          </div>
          <p style="font-size:12px; color:var(--text-muted); margin-top:0;">规则：需跨轮次、跨自然日复习才可依次升级为 学习中 → 熟悉 → 已掌握（单轮不可速刷）。</p>
          <div class="codex-grid">
            ${col.cards
              .map(
                (c) => `
              <div class="codex-card level-${c.level}">
                <div style="font-weight:800; font-size:15px;">${esc(c.spelling)}</div>
                <div style="font-size:12px; color:var(--text-muted); margin:4px 0;">${esc(c.meaning)}</div>
                <span class="tag">${c.level === "unlearned" ? "未点亮" : c.level === "learning" ? "学习中" : c.level === "familiar" ? "熟悉" : "⭐ 已掌握"}</span>
              </div>`
              )
              .join("")}
          </div>
        </div>`
        )
        .join("");
      body.querySelectorAll(".codex-card").forEach((card) => {
        card.onclick = () => {
          const pos = centerOf(card);
          fxCanvas.burst(pos.x, pos.y, card.classList.contains("level-mastered") ? "fever" : "tap");
          gameAudio.tap();
          punchAnimate(card, "pop");
        };
      });
    } else if (activeTab === "badges") {
      const data = await api("/api/growth/badges");
      body.innerHTML = `
        <div class="card">
          <div class="card-title">首批成长徽章（无付费道具、无随机抽奖）</div>
          <div class="grid-3">
            ${data.badges
              .map(
                (b) => `<div class="stat-box" style="opacity:${b.unlocked ? 1 : 0.55}; border-color:${b.unlocked ? "var(--success)" : "var(--border)"};">
                  <div style="font-size:24px;">${b.unlocked ? "🏅" : "🔒"}</div>
                  <div style="font-weight:700; margin:6px 0;">${esc(b.name)}</div>
                  <div style="font-size:12px; color:var(--text-muted);">${esc(b.description)}</div>
                </div>`
              )
              .join("")}
          </div>
        </div>
        <div class="card">
          <div class="card-title">已解锁外观奖励（${data.cosmetics.length}）</div>
          ${data.cosmetics.length === 0 ? `<p style="color:var(--text-muted);">解锁徽章后自动获得头像框、主页主题或专属称号！</p>` : `<div class="row">${data.cosmetics.map((c) => `<span class="tag tag-primary">${esc(c.name)} (${esc(c.type)})</span>`).join("")}</div>`}
        </div>
      `;
    } else if (activeTab === "boards") {
      if (!myClassId) return (body.innerHTML = `<div class="card">暂未加入班级</div>`);
      const boardTypes = [
        ["weekly_strength", "周清实力榜"],
        ["personal_improvement", "个人进步榜"],
        ["mistake_conqueror", "错题征服榜"],
        ["persistence", "坚持完成榜"],
        ["group_collaboration", "小组协作榜"],
      ];
      const [season, ...boards] = await Promise.all([
        api(`/api/seasons/current?class_id=${myClassId}`),
        ...boardTypes.map(([k]) => api(`/api/leaderboards/${k}?class_id=${myClassId}`)),
      ]);

      body.innerHTML = `
        <div class="card">
          <div class="card-title">🗓️ 本周赛季（${esc(season.season_week)}）荣誉称号</div>
          ${season.awards.length ? `<div class="row">${season.awards.map((a) => `<span class="tag tag-primary">👑 ${esc(a.title)}：${esc(a.winner)} (${esc(a.metric)})</span>`).join("")}</div>` : `<p style="color:var(--text-muted);">赛季进行中，完成每日挑战即可角逐本周荣誉称号！</p>`}
        </div>
        <div class="grid-2">
          ${boards
            .map(
              (b, idx) => `
            <div class="card">
              <div class="card-title"><span>${boardTypes[idx][1]}</span>${b.my_rank ? `<span class="tag tag-primary">我的名次 #${b.my_rank}</span>` : ""}</div>
              ${!b.entries.length ? `<p style="color:var(--text-muted);">暂无上榜数据</p>` : `
                <table>
                  <thead><tr><th>名次</th><th>名称</th><th>核心指标</th></tr></thead>
                  <tbody>
                    ${b.entries
                      .map(
                        (e) => `<tr style="${e.is_me ? "background:var(--primary-soft);font-weight:700;" : ""}">
                          <td>#${e.rank}</td>
                          <td>${esc(e.student_name || e.group_name)} ${e.is_me ? '<span class="tag tag-primary">我</span>' : ""}</td>
                          <td>${e.weekly_score ?? e.improvement_score ?? e.conquered_count ?? e.active_days ?? (e.completion_pct + "%")}</td>
                        </tr>`
                      )
                      .join("")}
                  </tbody>
                </table>
              `}
            </div>`
            )
            .join("")}
        </div>
      `;
    } else if (activeTab === "groups") {
      const groups = await api("/api/groups");
      body.innerHTML = groups.length
        ? groups
            .map(
              (g) => `
            <div class="card">
              <div class="card-title">🤝 ${esc(g.name)}（${g.members.length} 人）</div>
              <div class="row" style="margin-bottom:14px;">${g.members.map((m) => `<span class="tag">Lv.${m.level} ${esc(m.display_name)}</span>`).join("")}</div>
              ${g.goals
                .map(
                  (gl) => `<div style="margin-bottom:12px;">
                    <div class="row" style="justify-content:space-between; margin-bottom:4px;"><strong>${esc(gl.title)}</strong><span>${gl.current_value} / ${gl.target_value} (${gl.progress_pct}%)</span></div>
                    <div class="progress-track"><div class="progress-fill" style="width:${gl.progress_pct}%"></div></div>
                  </div>`
                )
                .join("")}
            </div>`
            )
            .join("")
        : `<div class="card"><p style="color:var(--text-muted);">你暂未加入学习小组。</p></div>`;
    } else if (activeTab === "pk") {
      if (!myClassId) return (body.innerHTML = `<div class="card">暂未加入班级</div>`);
      const [matches, classmates, wordlists] = await Promise.all([
        api("/api/pk/matches"),
        api(`/api/pk/classmates/${myClassId}`),
        api("/api/wordlists"),
      ]);
      body.innerHTML = `
        <div class="card">
          <div class="card-title">⚔️ 发起异步单词 PK（同题同难度 · 双方均获参与XP · 不影响周清积分）</div>
          <div class="row">
            <select id="pk-opp" class="select" style="max-width:180px;">${classmates.map((c) => `<option value="${c.id}">${esc(c.display_name)} (Lv.${c.level})</option>`).join("")}</select>
            <select id="pk-wl" class="select" style="max-width:240px;">${wordlists.map((w) => `<option value="${w.id}">${esc(w.name)}</option>`).join("")}</select>
            <button class="btn btn-primary" id="pk-new-btn">发起 20 词 PK 挑战</button>
          </div>
        </div>
        <div class="card">
          <div class="card-title">我的 PK 赛局（${matches.length}）</div>
          ${matches.length === 0 ? `<p style="color:var(--text-muted);">暂无 PK 赛局</p>` : `
            <table>
              <thead><tr><th>发起方</th><th>对手</th><th>状态</th><th>操作</th></tr></thead>
              <tbody>
                ${matches
                  .map(
                    (m) => `<tr>
                      <td>${esc(m.challenger.name)} (${m.challenger.status})</td>
                      <td>${esc(m.opponent.name)} (${m.opponent.status})</td>
                      <td><span class="tag ${m.status === "completed" ? "tag-success" : "tag-primary"}">${m.status === "completed" ? (m.winner_id ? `胜者 #${m.winner_id}` : "平局") : "进行中"}</span></td>
                      <td>${m.status === "active" ? `<button class="btn btn-primary btn-sm" data-play-pk="${m.id}">开始我的场次</button>` : "-"}</td>
                    </tr>`
                  )
                  .join("")}
              </tbody>
            </table>
          `}
        </div>
      `;
      body.querySelector("#pk-new-btn").onclick = async () => {
        try {
          await api("/api/pk/matches", {
            method: "POST",
            body: JSON.stringify({
              class_id: myClassId,
              wordlist_id: Number(body.querySelector("#pk-wl").value),
              opponent_id: Number(body.querySelector("#pk-opp").value),
              word_count: 20,
              seconds_per_question: 8,
              question_types: ["en_to_zh"],
            }),
          });
          toast("异步 PK 已发起！双方共享同一套题目快照。", "success");
          paint();
        } catch (e) {
          toast(e.message, "error");
        }
      };
      body.querySelectorAll("[data-play-pk]").forEach((btn) => {
        btn.onclick = async () => {
          try {
            const rnd = await api(`/api/pk/matches/${btn.dataset.playPk}/start`, { method: "POST" });
            mountPracticeRunner(container, rnd, () => paint());
          } catch (e) {
            toast(e.message, "error");
          }
        };
      });
    }
  }
  paint();
}
