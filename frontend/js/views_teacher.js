import { api, authAudioUrl, esc, QUESTION_TYPE_LABELS, toast, WEEKLY_STATUS_LABELS } from "./api.js";
import { renderMorningReadingView } from "./morning_reading_ui.js";

export async function renderTeacherWorkbench(container, navigate) {
  container.innerHTML = `<div class="card">加载教学工作台…</div>`;
  const data = await api("/api/analytics/teacher/workbench");

  container.innerHTML = `
    <div class="page-header">
      <h1 class="page-title">🧑‍🏫 教学工作台</h1>
      <div class="row">
        <button class="btn btn-primary" id="wb-go-mr">🌅 进入早读投屏</button>
        <button class="btn btn-outline" id="wb-go-wk">📋 发布本周周清</button>
      </div>
    </div>
    <div class="grid-3" style="margin-bottom:18px;">
      <div class="stat-box"><div class="stat-label">本人执教班级</div><div class="stat-val">${data.class_count}</div><div class="stat-sub">严格服务端数据隔离</div></div>
      <div class="stat-box"><div class="stat-label">早读领读方案</div><div class="stat-val">${data.morning_reading_plans.length}</div><div class="stat-sub">分音节 + 意群跟读</div></div>
      <div class="stat-box"><div class="stat-label">近期周清任务</div><div class="stat-val">${data.weekly_tasks.length}</div><div class="stat-sub">周一至周五每日必过</div></div>
    </div>
    <div class="grid-2">
      <div class="card">
        <div class="card-title">近期周清任务进度</div>
        ${data.weekly_tasks.length === 0 ? `<p style="color:var(--text-muted)">暂无周清任务，点击右上角发布。</p>` : ""}
        ${data.weekly_tasks
          .map(
            (t) => `<div style="padding:10px 0; border-bottom:1px solid var(--border); display:flex; justify-content:space-between; align-items:center;">
              <div><strong>${esc(t.name)}</strong><div style="font-size:12px; color:var(--text-muted);">${esc(t.week)}</div></div>
              <span class="tag tag-primary">${t.status} · 过关 ${t.passed_daily_records}/${t.total_daily_records}</span>
            </div>`
          )
          .join("")}
      </div>
      <div class="card">
        <div class="card-title">班级高频错词 Top 10</div>
        ${data.top_mistakes.length === 0 ? `<p style="color:var(--text-muted)">暂无错题记录</p>` : ""}
        <table>
          <thead><tr><th>单词</th><th>释义</th><th>错误次</th><th>人数</th></tr></thead>
          <tbody>
            ${data.top_mistakes.map((m) => `<tr><td><strong>${esc(m.spelling)}</strong></td><td>${esc(m.meaning)}</td><td>${m.error_total}</td><td>${m.affected_students}</td></tr>`).join("")}
          </tbody>
        </table>
      </div>
    </div>
  `;
  container.querySelector("#wb-go-mr").onclick = () => navigate("teacher_morning_reading");
  container.querySelector("#wb-go-wk").onclick = () => navigate("teacher_weekly_wizard");
}

export async function renderTeacherWordbooks(container) {
  container.innerHTML = `<div class="card">加载词库与音频中心…</div>`;
  const [books, profiles] = await Promise.all([api("/api/wordbooks"), api("/api/audio/voice-profiles")]);
  let selectedBookId = books.find((b) => b.can_edit)?.id || books[0]?.id || null;

  async function paint() {
    const selectedBook = books.find((b) => b.id === selectedBookId);
    const words = selectedBookId ? await api(`/api/wordbooks/${selectedBookId}/words`) : [];

    container.innerHTML = `
      <div class="page-header"><h1 class="page-title">📖 我的词库、文件校对导入与自然音频中心</h1></div>
      <div class="grid-2">
        <div class="card">
          <div class="card-title">新建教师自定义词库</div>
          <div class="grid-2">
            <div class="form-group"><label class="form-label">词库名称</label><input id="tw-name" class="input" placeholder="如：Unit 3 易错补充词" /></div>
            <div class="form-group"><label class="form-label">共享范围</label>
              <select id="tw-vis" class="select"><option value="private">仅自己可见（私有）</option><option value="grade_shared">全年级共享（仅共享内容）</option></select>
            </div>
            <div class="form-group"><label class="form-label">单元标签</label><input id="tw-unit" class="input" placeholder="Unit 3" /></div>
            <div class="form-group"><label class="form-label">默认教学声音配置</label>
              <select id="tw-voice" class="select">${profiles.map((p) => `<option value="${p.id}">${esc(p.name)}</option>`).join("")}</select>
            </div>
          </div>
          <button class="btn btn-primary" id="tw-create-btn">创建词库</button>
        </div>

        <div class="card">
          <div class="card-title">可用词库列表（课本只读 / 私有 / 年级共享）</div>
          <div style="max-height:220px; overflow-y:auto; display:flex; flex-direction:column; gap:8px;">
            ${books
              .map(
                (b) => `
              <div style="padding:10px; border-radius:10px; border:2px solid ${b.id === selectedBookId ? "var(--primary)" : "var(--border)"}; display:flex; justify-content:space-between; align-items:center; gap:8px;">
                <div style="cursor:pointer; flex:1;" data-sel-book="${b.id}">
                  <strong>${esc(b.name)}</strong>
                  <div style="font-size:12px; color:var(--text-muted);">
                    ${b.book_type === "textbook" ? "课本只读" : b.visibility === "grade_shared" ? "年级共享" : "私有"} · v${b.current_version} · ${b.word_count} 词 · ${esc(b.owner_name)}
                  </div>
                </div>
                ${!b.can_edit ? `<button class="btn btn-outline btn-sm" data-copy-book="${b.id}">复制到私有</button>` : `<span class="tag tag-success">可编辑</span>`}
              </div>`
              )
              .join("")}
          </div>
        </div>
      </div>

      ${selectedBook ? `
        <div class="card">
          <div class="card-title">
            <span>当前词库：${esc(selectedBook.name)}（v${selectedBook.current_version}，${words.length} 词）</span>
            <div class="row">
              ${selectedBook.can_edit ? `<button class="btn btn-outline btn-sm" id="tw-batch-audio">🔊 批量兜底补齐缺失音频</button>` : ""}
              ${selectedBook.can_edit && selectedBook.book_type === "teacher" ? `<button class="btn btn-outline btn-sm" id="tw-toggle-vis">切换为${selectedBook.visibility === "grade_shared" ? "私有" : "全年级共享"}</button>` : ""}
            </div>
          </div>

          ${selectedBook.can_edit ? `
            <div class="grid-2" style="margin-bottom:16px; background:var(--surface-alt); padding:14px; border-radius:12px;">
              <div>
                <div style="font-weight:700; margin-bottom:8px;">➕ 手工录入单词（朗读音节与选拼词块独立）</div>
                <div class="grid-2">
                  <input id="nw-sp" class="input" placeholder="英文拼写，如 interaction" />
                  <input id="nw-pos" class="input" placeholder="词性，如 n." value="n." />
                  <input id="nw-mean" class="input" placeholder="中文释义" />
                  <input id="nw-ph" class="input" placeholder="音标，如 /ˌɪntərˈækʃn/" />
                  <input id="nw-syl" class="input" placeholder="朗读音节（/分隔，如 in/ter/ac/tion）" />
                  <input id="nw-chk" class="input" placeholder="选拼词块（/分隔，如 in/ter/action）" />
                </div>
                <button class="btn btn-primary btn-sm" id="nw-add-btn" style="margin-top:8px;">添加并生成音频</button>
              </div>
              <div>
                <div style="font-weight:700; margin-bottom:8px;">📥 文件导入（Excel / Word / 截图 OCR 校对后发布）</div>
                <div class="row" style="margin-bottom:8px;">
                  <select id="imp-type" class="select" style="width:130px;">
                    <option value="excel">Excel (.xlsx)</option>
                    <option value="word">Word (.docx)</option>
                    <option value="ocr">截图 OCR</option>
                  </select>
                  <input id="imp-file" type="file" class="input" style="flex:1;" />
                </div>
                <input id="imp-ocr-hint" class="input" placeholder="截图 OCR 识别辅助文本（可选，多行：word n. 释义）" style="margin-bottom:8px;" />
                <button class="btn btn-outline btn-sm" id="imp-upload-btn">上传解析并进入校对</button>
              </div>
            </div>
            <div id="imp-review-area"></div>
          ` : `<p style="color:var(--text-muted); font-size:13px;">此词库为只读或他人共享词库，可直接引用入词单或点击右上角“复制到私有”进行二次编辑。</p>`}

          <div class="table-wrap">
            <table>
              <thead><tr><th>单词 / 音标</th><th>释义</th><th>朗读音节 vs 选拼词块</th><th>音频版本与试听</th>${selectedBook.can_edit ? "<th>音频校对/替换</th>" : ""}</tr></thead>
              <tbody>
                ${words
                  .map(
                    (w) => `<tr>
                      <td><strong>${esc(w.spelling)}</strong> <span class="tag">${esc(w.pos)}</span><div style="font-size:12px;color:var(--text-muted);">${esc(w.phonetic)}</div></td>
                      <td>${esc(w.meaning)}</td>
                      <td>
                        <div style="font-size:12px;">朗读：<code>${w.reading_syllables.map((s) => esc(s.text)).join(" / ")}</code></div>
                        <div style="font-size:12px;">选拼：<code>${w.spelling_chunks.map((c) => esc(c.text)).join(" · ")}</code></div>
                      </td>
                      <td>
                        ${w.audio ? `<audio controls src="${authAudioUrl(w.audio.url)}" style="height:30px; width:170px;"></audio><div style="font-size:11px;color:var(--text-muted);">${esc(w.audio.source_type)} · v${w.audio.version} · ${esc(w.audio.pronunciation_variant)}</div>` : "无音频"}
                      </td>
                      ${selectedBook.can_edit ? `<td>
                        <button class="btn btn-outline btn-sm" data-regen="${w.id}">换声/多音重生成</button>
                      </td>` : ""}
                    </tr>`
                  )
                  .join("")}
              </tbody>
            </table>
          </div>
        </div>
      ` : ""}
    `;

    container.querySelector("#tw-create-btn").onclick = async () => {
      try {
        const res = await api("/api/wordbooks", {
          method: "POST",
          body: JSON.stringify({
            name: container.querySelector("#tw-name").value.trim() || "新建教师词库",
            book_type: "teacher",
            visibility: container.querySelector("#tw-vis").value,
            unit: container.querySelector("#tw-unit").value.trim(),
            voice_profile_id: Number(container.querySelector("#tw-voice").value),
          }),
        });
        toast("词库创建成功", "success");
        selectedBookId = res.id;
        renderTeacherWordbooks(container);
      } catch (e) {
        toast(e.message, "error");
      }
    };

    container.querySelectorAll("[data-sel-book]").forEach((el) => {
      el.onclick = () => {
        selectedBookId = Number(el.dataset.selBook);
        paint();
      };
    });
    container.querySelectorAll("[data-copy-book]").forEach((btn) => {
      btn.onclick = async () => {
        try {
          const res = await api(`/api/wordbooks/${btn.dataset.copyBook}/copy`, { method: "POST" });
          toast(`已复制 ${res.copied_words} 词到个人私有词库`, "success");
          renderTeacherWordbooks(container);
        } catch (e) {
          toast(e.message, "error");
        }
      };
    });

    if (selectedBook && selectedBook.can_edit) {
      container.querySelector("#tw-batch-audio").onclick = async () => {
        const res = await api(`/api/audio/wordbooks/${selectedBook.id}/batch-generate`, { method: "POST" });
        toast(`批量检查完成，新补齐 ${res.generated} 条音频`, "success");
        paint();
      };
      const togBtn = container.querySelector("#tw-toggle-vis");
      if (togBtn) {
        togBtn.onclick = async () => {
          const nextVis = selectedBook.visibility === "grade_shared" ? "private" : "grade_shared";
          await api(`/api/wordbooks/${selectedBook.id}`, {
            method: "PATCH",
            body: JSON.stringify({ visibility: nextVis, change_note: `切换可见范围为 ${nextVis}` }),
          });
          toast("共享范围已更新", "success");
          renderTeacherWordbooks(container);
        };
      }
      container.querySelector("#nw-add-btn").onclick = async () => {
        try {
          const sp = container.querySelector("#nw-sp").value.trim();
          const pos = container.querySelector("#nw-pos").value.trim() || "n.";
          const mean = container.querySelector("#nw-mean").value.trim();
          const ph = container.querySelector("#nw-ph").value.trim();
          const sylStr = container.querySelector("#nw-syl").value.trim();
          const chkStr = container.querySelector("#nw-chk").value.trim();
          await api(`/api/wordbooks/${selectedBook.id}/words`, {
            method: "POST",
            body: JSON.stringify({
              spelling: sp,
              pos,
              meaning: mean,
              phonetic: ph,
              reading_syllables: sylStr ? sylStr.split("/").map((t, i) => ({ text: t.trim(), order: i + 1 })) : null,
              spelling_chunks: chkStr ? chkStr.split("/").map((t, i) => ({ chunk_id: `c${i + 1}`, text: t.trim(), order: i + 1 })) : null,
            }),
          });
          toast(`单词 ${sp} 已添加并生成音频`, "success");
          paint();
        } catch (e) {
          toast(e.message, "error");
        }
      };
      container.querySelector("#imp-upload-btn").onclick = async () => {
        const fileInput = container.querySelector("#imp-file");
        if (!fileInput.files.length) return toast("请选择待导入文件", "error");
        const fd = new FormData();
        fd.append("file_type", container.querySelector("#imp-type").value);
        fd.append("file", fileInput.files[0]);
        const hint = container.querySelector("#imp-ocr-hint").value.trim();
        if (hint) fd.append("ocr_hint_text", hint);
        try {
          const job = await api(`/api/wordbooks/${selectedBook.id}/imports`, { method: "POST", body: fd });
          renderImportReview(container.querySelector("#imp-review-area"), job, () => paint());
        } catch (e) {
          toast(e.message, "error");
        }
      };
      container.querySelectorAll("[data-regen]").forEach((btn) => {
        btn.onclick = async () => {
          const variant = prompt("请输入发音变体标识（如 default / noun_initial_stress / verb_second_stress）：", "default");
          if (variant === null) return;
          await api(`/api/audio/words/${btn.dataset.regen}/regenerate`, {
            method: "POST",
            body: JSON.stringify({ pronunciation_variant: variant || "default" }),
          });
          toast("已生成新版本音频（历史快照保留原版本）", "success");
          paint();
        };
      });
    }
  }

  function renderImportReview(host, job, onPublished) {
    host.innerHTML = `
      <div style="border:2px solid var(--primary); border-radius:12px; padding:14px; margin-bottom:16px; background:#fff;">
        <div class="card-title">
          <span>📋 导入校对台（${esc(job.original_filename)} · ${job.valid_rows}/${job.total_rows} 行合格 · 未确认前不会写入词库）</span>
          <button class="btn btn-success btn-sm" id="imp-confirm-btn">确认校对并发布合格行</button>
        </div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>行</th><th>原文</th><th>解析拼写</th><th>词性</th><th>中文释义</th><th>校对状态</th></tr></thead>
            <tbody>
              ${job.rows
                .map(
                  (r) => `<tr>
                    <td>${r.row_index}</td>
                    <td style="font-size:12px;color:var(--text-muted);">${esc(r.raw_text)}</td>
                    <td><strong>${esc(r.parsed.spelling || "")}</strong></td>
                    <td>${esc(r.parsed.pos || "")}</td>
                    <td>${esc(r.parsed.meaning || "")}</td>
                    <td>${r.is_valid && !r.is_duplicate ? '<span class="tag tag-success">合格</span>' : `<span class="tag tag-warning">${esc(r.issues.join("；"))}</span>`}</td>
                  </tr>`
                )
                .join("")}
            </tbody>
          </table>
        </div>
      </div>
    `;
    host.querySelector("#imp-confirm-btn").onclick = async () => {
      try {
        const res = await api(`/api/imports/${job.id}/confirm`, { method: "POST" });
        toast(`校对发布成功，共导入 ${res.imported_count} 个单词`, "success");
        host.innerHTML = "";
        onPublished();
      } catch (e) {
        toast(e.message, "error");
      }
    };
  }

  paint();
}

export async function renderTeacherWordlists(container) {
  container.innerHTML = `<div class="card">加载词单中心…</div>`;
  const [wordlists, books, classes] = await Promise.all([
    api("/api/wordlists"),
    api("/api/wordbooks"),
    api("/api/classes"),
  ]);

  container.innerHTML = `
    <div class="page-header"><h1 class="page-title">🗂️ 统一词单中心</h1></div>
    <div class="grid-2">
      <div class="card">
        <div class="card-title">跨词库组合新建词单（自动去重）</div>
        <div class="form-group"><label class="form-label">词单名称</label><input id="wl-name" class="input" placeholder="如：本周早读与周清核心词单" /></div>
        <div class="grid-2">
          <div class="form-group"><label class="form-label">适用班级</label>
            <select id="wl-cls" class="select">${classes.map((c) => `<option value="${c.id}">${esc(c.name)}</option>`).join("")}</select>
          </div>
          <div class="form-group"><label class="form-label">主要用途</label>
            <select id="wl-purpose" class="select">
              <option value="general">三场景通用</option>
              <option value="morning_reading">早读专用</option>
              <option value="self_checkin">自助打卡</option>
              <option value="weekly_clearance">周清过关</option>
            </select>
          </div>
        </div>
        <div class="form-group">
          <label class="form-label">勾选来源词库（可多选，自动去重）</label>
          <div style="display:flex; flex-direction:column; gap:6px; max-height:140px; overflow-y:auto;">
            ${books.map((b) => `<label><input type="checkbox" class="wl-book-chk" value="${b.id}" checked /> ${esc(b.name)} (${b.word_count}词)</label>`).join("")}
          </div>
        </div>
        <button class="btn btn-primary" id="wl-create-btn">创建词单</button>
      </div>

      <div class="card">
        <div class="card-title">我的词单列表（${wordlists.length}）</div>
        <div style="display:flex; flex-direction:column; gap:10px;">
          ${wordlists
            .map(
              (wl) => `
            <div style="padding:12px; border:1px solid var(--border); border-radius:10px; display:flex; justify-content:space-between; align-items:center; gap:8px;">
              <div>
                <strong>${esc(wl.name)}</strong>
                <div style="font-size:12px; color:var(--text-muted);">v${wl.version} · ${wl.word_count} 词 · 自助打卡${wl.is_open_for_self_checkin ? "开放" : "关闭"}</div>
              </div>
              <div class="row">
                <button class="btn btn-outline btn-sm" data-shuffle-wl="${wl.id}">🔀 随机打乱</button>
                <button class="btn btn-outline btn-sm" data-val-wl="${wl.id}">✅ 发布前校验</button>
              </div>
            </div>`
            )
            .join("")}
        </div>
      </div>
    </div>
  `;

  container.querySelector("#wl-create-btn").onclick = async () => {
    const ids = [...container.querySelectorAll(".wl-book-chk:checked")].map((c) => Number(c.value));
    try {
      await api("/api/wordlists", {
        method: "POST",
        body: JSON.stringify({
          name: container.querySelector("#wl-name").value.trim() || "新建统一词单",
          class_id: Number(container.querySelector("#wl-cls").value) || null,
          purpose: container.querySelector("#wl-purpose").value,
          wordbook_ids: ids,
          is_open_for_self_checkin: true,
        }),
      });
      toast("统一词单已创建", "success");
      renderTeacherWordlists(container);
    } catch (e) {
      toast(e.message, "error");
    }
  };

  container.querySelectorAll("[data-shuffle-wl]").forEach((btn) => {
    btn.onclick = async () => {
      const res = await api(`/api/wordlists/${btn.dataset.shuffleWl}/shuffle`, { method: "POST" });
      toast(`词单已随机打乱，更新至 v${res.version}`, "success");
      renderTeacherWordlists(container);
    };
  });

  container.querySelectorAll("[data-val-wl]").forEach((btn) => {
    btn.onclick = async () => {
      const res = await api(`/api/wordlists/${btn.dataset.valWl}/validate`, {
        method: "POST",
        body: JSON.stringify({ word_count: 20, question_types: ["en_to_zh", "zh_to_en", "chunk_spelling", "listen_to_zh", "pos_transform"] }),
      });
      if (res.valid) toast(`校验通过！有效词 ${res.total_active_words} 个，全部 5 类题型数据齐全。`, "success");
      else toast(`校验未通过：${res.problems.join("；")}`, "error");
    };
  });
}

export async function renderTeacherMorningReading(container) {
  await renderMorningReadingView(container);
}

export async function renderTeacherWeeklyWizard(container, navigate) {
  container.innerHTML = `<div class="card">加载周清发布向导…</div>`;
  const [classes, wordlists, tasks] = await Promise.all([
    api("/api/classes"),
    api("/api/wordlists"),
    api("/api/weekly/tasks"),
  ]);
  const draftTasks = tasks.filter((t) => t.status === "draft");
  let activeTaskId = draftTasks[0]?.id || null;

  async function paint() {
    let taskDetail = null;
    let classStudents = [];
    if (activeTaskId) {
      taskDetail = await api(`/api/weekly/tasks/${activeTaskId}`);
      classStudents = await api(`/api/classes/${taskDetail.class_id}/students`);
    }

    container.innerHTML = `
      <div class="page-header"><h1 class="page-title">🧙 周清发布向导（手动名单 + 加权随机不放回 + 个人难度）</h1></div>
      <div class="card">
        <div class="card-title">步骤 1：创建本周周清草稿任务</div>
        <div class="grid-4">
          <input id="wk-name" class="input" placeholder="如：第12周高一(1)班周清" />
          <select id="wk-cls" class="select">${classes.map((c) => `<option value="${c.id}">${esc(c.name)}</option>`).join("")}</select>
          <select id="wk-wl" class="select">${wordlists.map((w) => `<option value="${w.id}">${esc(w.name)} (${w.word_count}词)</option>`).join("")}</select>
          <input id="wk-date" type="date" class="input" value="2026-11-23" />
        </div>
        <div class="row" style="margin-top:12px;">
          <label class="form-label" style="margin:0;">默认难度：</label>
          <select id="wk-wc" class="select" style="width:110px;"><option value="20">20词</option><option value="30">30词</option><option value="50">50词</option></select>
          <select id="wk-sec" class="select" style="width:110px;"><option value="10">10秒/题</option><option value="8" selected>8秒/题</option><option value="5">5秒/题</option><option value="3">3秒/题</option></select>
          <select id="wk-qt" class="select" style="width:170px;">
            <option value="en_to_zh">英译汉</option>
            <option value="zh_to_en">汉译英</option>
            <option value="chunk_spelling">词块选拼</option>
            <option value="listen_to_zh">听音选意</option>
            <option value="pos_transform">词性转化</option>
            <option value="mixed">五题型混合</option>
          </select>
          <button class="btn btn-primary" id="wk-create-btn">创建草稿任务</button>
        </div>
      </div>

      ${taskDetail ? `
        <div class="card" style="border:2px solid var(--primary);">
          <div class="card-title">
            <span>当前配置草稿：${esc(taskDetail.name)}（${esc(taskDetail.week_start_date)} ~ ${esc(taskDetail.week_end_date)}）</span>
            <button class="btn btn-success" id="wk-publish-btn">🚀 确认名单与个人难度并正式发布</button>
          </div>
          <div class="grid-2">
            <div>
              <div style="font-weight:700; margin-bottom:8px;">步骤 2：先确定手动名单（不进入随机池，历史不降权）</div>
              <div style="display:flex; flex-wrap:wrap; gap:8px; margin-bottom:10px;">
                ${classStudents.map((s) => `<label class="tag" style="cursor:pointer;"><input type="checkbox" class="wk-manual-chk" value="${s.id}" ${taskDetail.roster.some((r) => r.student_id === s.id && r.source_type === "manual") ? "checked" : ""} /> ${esc(s.display_name)}</label>`).join("")}
              </div>
              <button class="btn btn-outline btn-sm" id="wk-save-manual">保存手动名单</button>
            </div>
            <div>
              <div style="font-weight:700; margin-bottom:8px;">步骤 3：加权随机不放回抽取（上周随机抽中者权重 0.3，其余 1.0）</div>
              <div class="row">
                <input id="wk-draw-cnt" class="input" type="number" value="3" min="0" style="width:100px;" />
                <button class="btn btn-primary btn-sm" id="wk-draw-btn">🎲 执行加权随机抽取</button>
              </div>
              ${taskDetail.draw_logs.length ? `<div style="font-size:12px; color:var(--text-muted); margin-top:8px;">最近抽取日志 #${taskDetail.draw_logs[0].id}：选中学生 ID ${JSON.stringify(taskDetail.draw_logs[0].selected_student_ids)}</div>` : ""}
            </div>
          </div>

          <div style="margin-top:18px;">
            <div style="font-weight:700; margin-bottom:8px;">步骤 4：最终固定名单与学生个人难度（${taskDetail.roster.length} 人）</div>
            <div class="table-wrap">
              <table>
                <thead><tr><th>学生</th><th>来源</th><th>当前个人难度</th><th>调整个人难度</th></tr></thead>
                <tbody>
                  ${taskDetail.roster
                    .map(
                      (r) => `<tr>
                        <td><strong>${esc(r.student_name)}</strong></td>
                        <td><span class="tag ${r.source_type === "manual" ? "tag-primary" : "tag-warning"}">${r.source_type === "manual" ? "手动名单" : "加权随机"}</span></td>
                        <td>${r.personal_difficulty.word_count}词 · ${r.personal_difficulty.seconds_per_question}秒 · ${r.personal_difficulty.question_types.map((t) => QUESTION_TYPE_LABELS[t] || t).join("+")}</td>
                        <td>
                          <button class="btn btn-outline btn-sm" data-diff-easy="${r.student_id}">照顾基础(20词/10秒/英译汉)</button>
                          <button class="btn btn-outline btn-sm" data-diff-hard="${r.student_id}">进阶挑战(30词/5秒/词块)</button>
                        </td>
                      </tr>`
                    )
                    .join("")}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      ` : `<div class="card"><p style="color:var(--text-muted);">当前没有未发布的周清草稿，请在上方创建新任务，或前往“周清监控与排名”查看已发布任务。</p></div>`}
    `;

    container.querySelector("#wk-create-btn").onclick = async () => {
      const qtVal = container.querySelector("#wk-qt").value;
      const qts = qtVal === "mixed" ? ["en_to_zh", "zh_to_en", "chunk_spelling", "listen_to_zh", "pos_transform"] : [qtVal];
      try {
        const res = await api("/api/weekly/tasks", {
          method: "POST",
          body: JSON.stringify({
            name: container.querySelector("#wk-name").value.trim() || "本周单词周清",
            class_id: Number(container.querySelector("#wk-cls").value),
            wordlist_id: Number(container.querySelector("#wk-wl").value),
            week_date: container.querySelector("#wk-date").value || null,
            default_difficulty: {
              word_count: Number(container.querySelector("#wk-wc").value),
              seconds_per_question: Number(container.querySelector("#wk-sec").value),
              question_types: qts,
            },
          }),
        });
        toast("草稿任务已创建，请继续配置名单", "success");
        activeTaskId = res.id;
        paint();
      } catch (e) {
        toast(e.message, "error");
      }
    };

    if (taskDetail) {
      container.querySelector("#wk-save-manual").onclick = async () => {
        const ids = [...container.querySelectorAll(".wk-manual-chk:checked")].map((c) => Number(c.value));
        await api(`/api/weekly/tasks/${taskDetail.id}/manual-roster`, { method: "POST", body: JSON.stringify({ student_ids: ids }) });
        toast("手动名单已保存", "success");
        paint();
      };
      container.querySelector("#wk-draw-btn").onclick = async () => {
        try {
          const cnt = Number(container.querySelector("#wk-draw-cnt").value);
          const res = await api(`/api/weekly/tasks/${taskDetail.id}/draw-random`, { method: "POST", body: JSON.stringify({ count: cnt }) });
          toast(`加权随机抽取完成！抽中 ${res.selected_student_ids.length} 人（候选池 ${res.candidate_pool.length} 人）`, "success");
          paint();
        } catch (e) {
          toast(e.message, "error");
        }
      };
      container.querySelectorAll("[data-diff-easy]").forEach((btn) => {
        btn.onclick = async () => {
          await api(`/api/weekly/tasks/${taskDetail.id}/roster/${btn.dataset.diffEasy}/difficulty`, {
            method: "PUT",
            body: JSON.stringify({ difficulty: { word_count: 20, seconds_per_question: 10, question_types: ["en_to_zh"] }, reason: "照顾基础配置" }),
          });
          toast("已设置为基础巩固难度", "success");
          paint();
        };
      });
      container.querySelectorAll("[data-diff-hard]").forEach((btn) => {
        btn.onclick = async () => {
          await api(`/api/weekly/tasks/${taskDetail.id}/roster/${btn.dataset.diffHard}/difficulty`, {
            method: "PUT",
            body: JSON.stringify({ difficulty: { word_count: 30, seconds_per_question: 5, question_types: ["chunk_spelling"] }, reason: "进阶提优配置" }),
          });
          toast("已设置为进阶挑战难度", "success");
          paint();
        };
      });
      container.querySelector("#wk-publish-btn").onclick = async () => {
        try {
          await api(`/api/weekly/tasks/${taskDetail.id}/publish`, { method: "POST" });
          toast("周清任务已正式发布并生成周一至周五每日必过记录！", "success");
          navigate("teacher_weekly_monitor");
        } catch (e) {
          toast(e.message, "error");
        }
      };
    }
  }
  paint();
}

export async function renderTeacherWeeklyMonitor(container) {
  container.innerHTML = `<div class="card">加载周清监控与排名…</div>`;
  const tasks = await api("/api/weekly/tasks");
  const published = tasks.filter((t) => t.status !== "draft");
  let selectedId = published[0]?.id || tasks[0]?.id || null;

  async function paint() {
    const detail = selectedId ? await api(`/api/weekly/tasks/${selectedId}`) : null;
    container.innerHTML = `
      <div class="page-header">
        <h1 class="page-title">📊 周清监控与五日矩阵排名</h1>
        <div class="row">
          <select id="wm-task-sel" class="select" style="min-width:240px;">
            ${tasks.map((t) => `<option value="${t.id}" ${t.id === selectedId ? "selected" : ""}>${esc(t.name)} (${t.week_start_date} · ${t.status})</option>`).join("")}
          </select>
          ${detail ? `<button class="btn btn-outline" id="wm-export">📥 导出 Excel 报表</button>` : ""}
        </div>
      </div>
      ${detail ? `
        <div class="card">
          <div class="card-title">五日必过监控矩阵与横向排名（积分无重试扣分 · 四级同分排序）</div>
          <div class="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>名次</th><th>学生</th><th>来源</th><th>难度D</th><th>周清积分</th><th>过关/首过</th><th>尝试/失败</th>
                  ${detail.days_list.map((d) => `<th>${d.slice(5)}</th>`).join("")}
                </tr>
              </thead>
              <tbody>
                ${detail.ranking_matrix
                  .map(
                    (r) => `<tr>
                      <td><strong>#${r.rank}</strong></td>
                      <td><strong>${esc(r.student_name)}</strong></td>
                      <td><span class="tag">${r.source_type === "manual" ? "手动" : "随机"}</span></td>
                      <td>${r.difficulty_coeff}</td>
                      <td><strong style="color:var(--primary);">${r.weekly_score}</strong></td>
                      <td>${r.passed_days}/5（首过 ${r.first_attempt_pass_days}）</td>
                      <td>${r.total_attempts} / ${r.total_fails}</td>
                      ${r.days
                        .map((d) => {
                          const [label, cls] = WEEKLY_STATUS_LABELS[d.status] || [d.status, "tag"];
                          return `<td>
                            <span class="tag ${cls}">${label}${d.is_makeup ? "(补)" : ""}</span>
                            ${d.status === "incomplete" ? `<div style="margin-top:4px;"><button class="btn btn-outline btn-sm" style="padding:2px 6px;font-size:11px;min-height:22px;" data-makeup="${d.record_id}">准补过</button> <button class="btn btn-outline btn-sm" style="padding:2px 6px;font-size:11px;min-height:22px;" data-exempt="${d.record_id}">豁免</button></div>` : ""}
                          </td>`;
                        })
                        .join("")}
                    </tr>`
                  )
                  .join("")}
              </tbody>
            </table>
          </div>
        </div>
        <div class="card">
          <div class="card-title">加权随机抽取审计日志</div>
          ${detail.draw_logs.length === 0 ? `<p style="color:var(--text-muted)">无随机抽取记录</p>` : ""}
          ${detail.draw_logs
            .map(
              (dl) => `<div style="font-size:13px; padding:8px 0; border-bottom:1px solid var(--border);">
                <strong>日志 #${dl.id}</strong> ${dl.is_published_snapshot ? '<span class="tag tag-success">发布锁定快照</span>' : ""} · 请求人数 ${dl.requested_count} · 选中 ID：<code>${JSON.stringify(dl.selected_student_ids)}</code> · 权重：<code>${JSON.stringify(dl.weights)}</code>
              </div>`
            )
            .join("")}
        </div>
      ` : `<div class="card"><p style="color:var(--text-muted)">暂无周清任务</p></div>`}
    `;

    const sel = container.querySelector("#wm-task-sel");
    if (sel) {
      sel.onchange = () => {
        selectedId = Number(sel.value);
        paint();
      };
    }
    const expBtn = container.querySelector("#wm-export");
    if (expBtn) {
      expBtn.onclick = async () => {
        const res = await api(`/api/weekly/tasks/${selectedId}/export`);
        const blob = await res.blob();
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = `weekly_task_${selectedId}.xlsx`;
        a.click();
        toast("周清 Excel 报表已导出", "success");
      };
    }
    container.querySelectorAll("[data-makeup]").forEach((btn) => {
      btn.onclick = async () => {
        await api(`/api/weekly/daily/${btn.dataset.makeup}/teacher-action`, {
          method: "POST",
          body: JSON.stringify({ action: "approve_makeup", reason: "教师批准补过" }),
        });
        toast("已批准补过（不计入首次尝试过关天数）", "success");
        paint();
      };
    });
    container.querySelectorAll("[data-exempt]").forEach((btn) => {
      btn.onclick = async () => {
        await api(`/api/weekly/daily/${btn.dataset.exempt}/teacher-action`, {
          method: "POST",
          body: JSON.stringify({ action: "exempt", reason: "请假豁免" }),
        });
        toast("已标记教师豁免", "success");
        paint();
      };
    });
  }
  paint();
}

export async function renderTeacherAnalytics(container) {
  container.innerHTML = `<div class="card">加载班级学习数据…</div>`;
  const classes = await api("/api/classes");
  let classId = classes[0]?.id || null;

  async function paint() {
    if (!classId) {
      container.innerHTML = `<div class="card">暂无执教班级</div>`;
      return;
    }
    const [overview, history, groups] = await Promise.all([
      api(`/api/analytics/teacher/class-overview?class_id=${classId}`),
      api(`/api/practice/history?class_id=${classId}&limit=30`),
      api(`/api/groups?class_id=${classId}`),
    ]);

    container.innerHTML = `
      <div class="page-header">
        <h1 class="page-title">📈 学习数据中心与异质小组</h1>
        <div class="row">
          <select id="an-cls" class="select">${classes.map((c) => `<option value="${c.id}" ${c.id === classId ? "selected" : ""}>${esc(c.name)}</option>`).join("")}</select>
          <button class="btn btn-outline" id="an-export">📥 导出班级 Excel</button>
        </div>
      </div>
      <div class="grid-3" style="margin-bottom:18px;">
        <div class="stat-box"><div class="stat-label">班级学生数</div><div class="stat-val">${overview.student_count}</div></div>
        <div class="stat-box"><div class="stat-label">累计练习轮次</div><div class="stat-val">${overview.total_rounds}</div></div>
        <div class="stat-box"><div class="stat-label">整体全对过关率</div><div class="stat-val">${overview.pass_rate_pct}%</div></div>
      </div>

      <div class="card">
        <div class="card-title">学生个人视角统计</div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>姓名</th><th>练习轮次</th><th>过关次数</th><th>平均正确率</th><th>已掌握词数</th><th>成长等级 / XP</th></tr></thead>
            <tbody>
              ${overview.students
                .map(
                  (s) => `<tr>
                    <td><strong>${esc(s.display_name)}</strong> (${esc(s.username)})</td>
                    <td>${s.rounds_total}</td>
                    <td>${s.rounds_passed}</td>
                    <td>${s.avg_accuracy_pct}%</td>
                    <td>${s.mastered_words}</td>
                    <td>Lv.${s.level} (${s.xp_total} XP)</td>
                  </tr>`
                )
                .join("")}
            </tbody>
          </table>
        </div>
      </div>

      <div class="grid-2">
        <div class="card">
          <div class="card-title">最近练习明细（可复核历史快照）</div>
          <div class="table-wrap" style="max-height:300px; overflow-y:auto;">
            <table>
              <thead><tr><th>学生</th><th>场景</th><th>词单</th><th>正确率</th><th>状态</th></tr></thead>
              <tbody>
                ${history
                  .map(
                    (h) => `<tr>
                      <td>${esc(h.student_name)}</td>
                      <td><span class="tag">${h.round_type}</span></td>
                      <td>${esc(h.wordlist_name)}</td>
                      <td>${(h.accuracy * 100).toFixed(0)}% (D=${h.difficulty_coeff})</td>
                      <td><span class="tag ${h.status === "passed" ? "tag-success" : "tag-warning"}">${h.status}</span></td>
                    </tr>`
                  )
                  .join("")}
              </tbody>
            </table>
          </div>
        </div>
        <div class="card">
          <div class="card-title">学习小组与共同目标（${groups.length} 组）</div>
          ${groups
            .map(
              (g) => `<div style="border:1px solid var(--border); border-radius:10px; padding:12px; margin-bottom:10px;">
                <strong>${esc(g.name)}</strong> <span style="font-size:12px; color:var(--text-muted);">成员：${g.members.map((m) => esc(m.display_name)).join("、")}</span>
                ${g.goals.map((gl) => `<div style="margin-top:8px;"><div style="font-size:13px; display:flex; justify-content:space-between;"><span>${esc(gl.title)}</span><strong>${gl.current_value}/${gl.target_value} (${gl.progress_pct}%)</strong></div><div class="progress-track" style="margin-top:4px;"><div class="progress-fill" style="width:${gl.progress_pct}%"></div></div></div>`).join("")}
              </div>`
            )
            .join("")}
        </div>
      </div>
    `;

    container.querySelector("#an-cls").onchange = (e) => {
      classId = Number(e.target.value);
      paint();
    };
    container.querySelector("#an-export").onclick = async () => {
      const res = await api(`/api/analytics/teacher/export-class-report?class_id=${classId}`);
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `class_${classId}_report.xlsx`;
      a.click();
      toast("班级学习报表已导出", "success");
    };
  }
  paint();
}
