import { api, esc, toast } from "./api.js";

export async function renderAdminDashboard(container) {
  container.innerHTML = `<div class="card">加载工作台数据…</div>`;
  const data = await api("/api/admin/dashboard");
  const c = data.counts;
  container.innerHTML = `
    <div class="page-header"><h1 class="page-title">🏛️ 管理员工作台</h1></div>
    <div class="grid-4" style="margin-bottom:18px;">
      <div class="stat-box"><div class="stat-label">平台总用户</div><div class="stat-val">${c.users}</div><div class="stat-sub">教师 ${c.teachers} · 学生 ${c.students}</div></div>
      <div class="stat-box"><div class="stat-label">活跃班级数</div><div class="stat-val">${c.classes}</div><div class="stat-sub">数据严格按教师与班级隔离</div></div>
      <div class="stat-box"><div class="stat-label">词库总数</div><div class="stat-val">${c.wordbooks}</div><div class="stat-sub">课本只读 + 教师自定义</div></div>
      <div class="stat-box"><div class="stat-label">累计练习 / 周清任务</div><div class="stat-val">${c.practice_rounds} / ${c.weekly_tasks}</div><div class="stat-sub">服务端权威判分与快照</div></div>
    </div>
    <div class="card">
      <div class="card-title">系统异常提醒</div>
      <div class="row">
        <span class="tag ${data.anomalies.failed_imports > 0 ? "tag-danger" : "tag-success"}">文件导入失败：${data.anomalies.failed_imports}</span>
        <span class="tag ${data.anomalies.failed_audio > 0 ? "tag-danger" : "tag-success"}">音频生成失败：${data.anomalies.failed_audio}</span>
      </div>
    </div>
  `;
}

export async function renderAdminUsersClasses(container) {
  container.innerHTML = `<div class="card">加载账号与班级…</div>`;
  const [users, grades, classes] = await Promise.all([
    api("/api/admin/users"),
    api("/api/grades"),
    api("/api/classes"),
  ]);
  const teachers = users.filter((u) => u.role === "teacher");

  container.innerHTML = `
    <div class="page-header"><h1 class="page-title">👥 账号与班级管理</h1></div>
    <div class="grid-2">
      <div class="card">
        <div class="card-title">新建账号</div>
        <div class="grid-2">
          <div class="form-group"><label class="form-label">登录账号</label><input id="au-uname" class="input" placeholder="如 teacher4 / stu11" /></div>
          <div class="form-group"><label class="form-label">姓名</label><input id="au-name" class="input" placeholder="真实姓名" /></div>
          <div class="form-group"><label class="form-label">初始密码</label><input id="au-pwd" class="input" value="123456" /></div>
          <div class="form-group"><label class="form-label">角色</label>
            <select id="au-role" class="select"><option value="student">学生</option><option value="teacher">教师</option><option value="admin">管理员</option></select>
          </div>
          <div class="form-group"><label class="form-label">所属年级</label>
            <select id="au-grade" class="select">${grades.map((g) => `<option value="${g.id}">${esc(g.name)}</option>`).join("")}</select>
          </div>
        </div>
        <button class="btn btn-primary" id="au-create-btn">创建账号</button>
      </div>

      <div class="card">
        <div class="card-title">新建班级</div>
        <div class="form-group"><label class="form-label">班级名称</label><input id="ac-name" class="input" placeholder="如 高一(3)班" /></div>
        <div class="grid-2">
          <div class="form-group"><label class="form-label">年级</label>
            <select id="ac-grade" class="select">${grades.map((g) => `<option value="${g.id}">${esc(g.name)}</option>`).join("")}</select>
          </div>
          <div class="form-group"><label class="form-label">负责教师</label>
            <select id="ac-teacher" class="select">${teachers.map((t) => `<option value="${t.id}">${esc(t.display_name)} (${esc(t.username)})</option>`).join("")}</select>
          </div>
        </div>
        <button class="btn btn-primary" id="ac-create-btn">创建班级</button>
      </div>
    </div>

    <div class="card">
      <div class="card-title">全部班级（${classes.length}）</div>
      <div class="table-wrap">
        <table>
          <thead><tr><th>ID</th><th>班级名</th><th>年级</th><th>所属教师</th><th>学生人数</th></tr></thead>
          <tbody>${classes.map((c) => `<tr><td>${c.id}</td><td><strong>${esc(c.name)}</strong></td><td>${esc(c.grade_name)}</td><td>${esc(c.owner_teacher_name)}</td><td>${c.student_count}</td></tr>`).join("")}</tbody>
        </table>
      </div>
    </div>

    <div class="card">
      <div class="card-title">平台账号列表（${users.length}）</div>
      <div class="table-wrap">
        <table>
          <thead><tr><th>ID</th><th>账号</th><th>姓名</th><th>角色</th><th>状态</th><th>等级/XP</th></tr></thead>
          <tbody>
            ${users.map((u) => `<tr><td>${u.id}</td><td>${esc(u.username)}</td><td>${esc(u.display_name)}</td><td><span class="tag tag-primary">${u.role}</span></td><td>${u.status}</td><td>Lv.${u.level} (${u.xp_total} XP)</td></tr>`).join("")}
          </tbody>
        </table>
      </div>
    </div>
  `;

  container.querySelector("#au-create-btn").onclick = async () => {
    try {
      await api("/api/admin/users", {
        method: "POST",
        body: JSON.stringify({
          username: container.querySelector("#au-uname").value.trim(),
          display_name: container.querySelector("#au-name").value.trim(),
          password: container.querySelector("#au-pwd").value.trim(),
          role: container.querySelector("#au-role").value,
          grade_id: Number(container.querySelector("#au-grade").value),
        }),
      });
      toast("账号创建成功", "success");
      renderAdminUsersClasses(container);
    } catch (e) {
      toast(e.message, "error");
    }
  };

  container.querySelector("#ac-create-btn").onclick = async () => {
    try {
      await api("/api/classes", {
        method: "POST",
        body: JSON.stringify({
          name: container.querySelector("#ac-name").value.trim(),
          grade_id: Number(container.querySelector("#ac-grade").value),
          owner_teacher_id: Number(container.querySelector("#ac-teacher").value),
        }),
      });
      toast("班级创建成功", "success");
      renderAdminUsersClasses(container);
    } catch (e) {
      toast(e.message, "error");
    }
  };
}

export async function renderAdminTextbooks(container) {
  container.innerHTML = `<div class="card">加载课本词库…</div>`;
  const [books, grades] = await Promise.all([api("/api/wordbooks"), api("/api/grades")]);
  const textbooks = books.filter((b) => b.book_type === "textbook");

  container.innerHTML = `
    <div class="page-header"><h1 class="page-title">📚 课本词库维护（仅管理员可写）</h1></div>
    <div class="card">
      <div class="card-title">新建课本单词表</div>
      <div class="grid-4">
        <input id="tb-name" class="input" placeholder="词库名称，如 人教版必修二 Unit 1" />
        <input id="tb-ed" class="input" placeholder="教材版本，如 人教版(PEP)" />
        <input id="tb-vol" class="input" placeholder="册次，如 必修第二册" />
        <input id="tb-unit" class="input" placeholder="单元，如 Unit 1" />
      </div>
      <div class="row" style="margin-top:12px;">
        <select id="tb-grade" class="select" style="max-width:200px;">${grades.map((g) => `<option value="${g.id}">${esc(g.name)}</option>`).join("")}</select>
        <button class="btn btn-primary" id="tb-create-btn">创建课本词库</button>
      </div>
    </div>

    <div class="card">
      <div class="card-title">现有课本词库（全员只读）</div>
      <div class="table-wrap">
        <table>
          <thead><tr><th>ID</th><th>名称</th><th>教材/册次/单元</th><th>版本</th><th>词数</th><th>操作</th></tr></thead>
          <tbody>
            ${textbooks
              .map(
                (b) => `<tr>
                  <td>${b.id}</td>
                  <td><strong>${esc(b.name)}</strong></td>
                  <td>${esc(b.textbook_edition)} / ${esc(b.volume)} / ${esc(b.unit)}</td>
                  <td>v${b.current_version}</td>
                  <td>${b.word_count}</td>
                  <td><button class="btn btn-outline btn-sm" data-open-tb="${b.id}">管理单词</button></td>
                </tr>`
              )
              .join("")}
          </tbody>
        </table>
      </div>
    </div>
    <div id="tb-words-box"></div>
  `;

  container.querySelector("#tb-create-btn").onclick = async () => {
    try {
      await api("/api/wordbooks", {
        method: "POST",
        body: JSON.stringify({
          name: container.querySelector("#tb-name").value.trim(),
          book_type: "textbook",
          grade_id: Number(container.querySelector("#tb-grade").value),
          textbook_edition: container.querySelector("#tb-ed").value.trim(),
          volume: container.querySelector("#tb-vol").value.trim(),
          unit: container.querySelector("#tb-unit").value.trim(),
        }),
      });
      toast("课本词库已发布", "success");
      renderAdminTextbooks(container);
    } catch (e) {
      toast(e.message, "error");
    }
  };

  container.querySelectorAll("[data-open-tb]").forEach((btn) => {
    btn.onclick = async () => {
      const bid = Number(btn.dataset.openTb);
      const words = await api(`/api/wordbooks/${bid}/words`);
      const box = container.querySelector("#tb-words-box");
      box.innerHTML = `
        <div class="card">
          <div class="card-title">词库 #${bid} 词条明细（共 ${words.length} 词）</div>
          <div class="table-wrap" style="max-height:360px; overflow-y:auto;">
            <table>
              <thead><tr><th>拼写</th><th>词性</th><th>释义</th><th>朗读音节</th><th>选拼词块</th><th>音源</th></tr></thead>
              <tbody>
                ${words
                  .map(
                    (w) => `<tr>
                      <td><strong>${esc(w.spelling)}</strong></td>
                      <td>${esc(w.pos)}</td>
                      <td>${esc(w.meaning)}</td>
                      <td>${w.reading_syllables.map((s) => esc(s.text)).join(" / ")}</td>
                      <td>${w.spelling_chunks.map((c) => esc(c.text)).join(" · ")}</td>
                      <td><span class="tag">${esc(w.audio?.source_type || "无")} v${w.audio?.version || 0}</span></td>
                    </tr>`
                  )
                  .join("")}
              </tbody>
            </table>
          </div>
        </div>
      `;
    };
  });
}

export async function renderAdminSettings(container) {
  container.innerHTML = `<div class="card">加载全局配置与审计日志…</div>`;
  const [configs, logs] = await Promise.all([
    api("/api/admin/configs"),
    api("/api/admin/audit-logs?limit=60"),
  ]);

  container.innerHTML = `
    <div class="page-header"><h1 class="page-title">⚙️ 全局参数设置与操作审计</h1></div>
    <div class="card">
      <div class="card-title">系统可配置默认参数（附录 A 基线）</div>
      ${configs
        .map(
          (cfg) => `
        <div style="border:1px solid var(--border); border-radius:10px; padding:12px; margin-bottom:12px;">
          <div class="row" style="justify-content:space-between; margin-bottom:6px;">
            <div><strong>${esc(cfg.key)}</strong> <span style="color:var(--text-muted); font-size:13px;">— ${esc(cfg.description)}</span></div>
            <button class="btn btn-primary btn-sm" data-save-cfg="${esc(cfg.key)}">保存参数</button>
          </div>
          <textarea class="textarea" rows="2" id="cfg-${esc(cfg.key)}" style="font-family:monospace; font-size:12px;">${esc(JSON.stringify(cfg.value))}</textarea>
        </div>`
        )
        .join("")}
    </div>
    <div class="card">
      <div class="card-title">关键操作审计日志（最近 60 条）</div>
      <div class="table-wrap" style="max-height:380px; overflow-y:auto;">
        <table>
          <thead><tr><th>时间</th><th>操作人角色</th><th>对象</th><th>动作</th><th>变更后内容</th></tr></thead>
          <tbody>
            ${logs
              .map(
                (l) => `<tr>
                  <td style="white-space:nowrap;">${esc(l.created_at.slice(0, 19).replace("T", " "))}</td>
                  <td><span class="tag">${esc(l.actor_role)} #${l.actor_id ?? "-"}</span></td>
                  <td>${esc(l.object_type)}#${esc(l.object_id)}</td>
                  <td><strong>${esc(l.action)}</strong></td>
                  <td style="font-family:monospace; font-size:12px; max-width:340px; overflow:hidden; text-overflow:ellipsis;">${esc(JSON.stringify(l.after || {}))}</td>
                </tr>`
              )
              .join("")}
          </tbody>
        </table>
      </div>
    </div>
  `;

  container.querySelectorAll("[data-save-cfg]").forEach((btn) => {
    btn.onclick = async () => {
      const key = btn.dataset.saveCfg;
      try {
        const parsed = JSON.parse(container.querySelector(`#cfg-${key}`).value);
        await api(`/api/admin/configs/${key}`, { method: "PUT", body: JSON.stringify({ value: parsed }) });
        toast(`配置 ${key} 已保存并记录审计日志`, "success");
      } catch (e) {
        toast(`保存失败：${e.message}`, "error");
      }
    };
  });
}
