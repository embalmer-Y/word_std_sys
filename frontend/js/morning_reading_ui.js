import { api, authAudioUrl, esc, toast } from "./api.js";

/**
 * 早读子系统：备课与课堂投屏播放器（严格执行 A05 分音节跟读 + A06 意群句子跟读）
 */
export async function renderMorningReadingView(container) {
  container.innerHTML = `<div class="card">加载早读方案中…</div>`;
  const [plans, wordlists] = await Promise.all([
    api("/api/morning-reading/plans"),
    api("/api/wordlists"),
  ]);

  let activeScript = null;
  let wordIdx = 0;
  let stepIdx = 0;
  let playing = false;
  let stepTimer = null;
  const audioPlayer = new Audio();

  function stopPlayback() {
    playing = false;
    if (stepTimer) {
      clearTimeout(stepTimer);
      stepTimer = null;
    }
    audioPlayer.pause();
  }

  function renderMain() {
    stopPlayback();
    container.innerHTML = `
      <div class="page-header">
        <h1 class="page-title">🌅 早读备课与课堂投屏</h1>
      </div>
      <div class="grid-2">
        <div class="card">
          <div class="card-title">新建早读方案</div>
          <div class="form-group">
            <label class="form-label">方案名称</label>
            <input id="mr-name" class="input" placeholder="如：周二高一(1)班 Unit 1 领读" />
          </div>
          <div class="form-group">
            <label class="form-label">选择统一词单</label>
            <select id="mr-wordlist" class="select">
              ${wordlists.map((w) => `<option value="${w.id}">${esc(w.name)} (${w.word_count}词)</option>`).join("")}
            </select>
          </div>
          <div class="grid-3">
            <div class="form-group">
              <label class="form-label">朗读模式</label>
              <select id="mr-mode" class="select">
                <option value="word_and_sentence">单词 + 例句</option>
                <option value="word_only">仅分音节单词</option>
                <option value="sentence_only">仅意群例句</option>
              </select>
            </div>
            <div class="form-group">
              <label class="form-label">语速</label>
              <select id="mr-speed" class="select">
                <option value="0.8">0.8x 慢速</option>
                <option value="1.0" selected>1.0x 标准</option>
                <option value="1.2">1.2x 较快</option>
              </select>
            </div>
            <div class="form-group">
              <label class="form-label">跟读留空(ms)</label>
              <input id="mr-pause" class="input" type="number" value="1400" min="400" max="6000" />
            </div>
          </div>
          <div class="row" style="margin-bottom:14px;">
            <label><input type="checkbox" id="mr-meaning" checked /> 显示释义</label>
            <label><input type="checkbox" id="mr-phonetic" checked /> 显示音标</label>
            <label><input type="checkbox" id="mr-trans" checked /> 显示例句译文</label>
          </div>
          <button class="btn btn-primary" id="mr-create-btn">保存为早读方案</button>
        </div>

        <div class="card">
          <div class="card-title">已保存的早读方案</div>
          ${plans.length === 0 ? `<p style="color:var(--text-muted)">暂无方案</p>` : ""}
          <div style="display:flex; flex-direction:column; gap:10px;">
            ${plans
              .map(
                (p) => `
              <div style="padding:12px; border:1px solid var(--border); border-radius:10px; display:flex; justify-content:space-between; align-items:center; gap:10px;">
                <div>
                  <div style="font-weight:700;">${esc(p.name)}</div>
                  <div style="font-size:12px; color:var(--text-muted);">
                    词单：${esc(p.wordlist_name)} · 模式：${esc(p.mode)} · 留空 ${p.pause_ms}ms
                  </div>
                </div>
                <button class="btn btn-primary btn-sm" data-launch="${p.id}">进入课堂投屏</button>
              </div>`
              )
              .join("")}
          </div>
        </div>
      </div>
      <div id="mr-player-host"></div>
    `;

    container.querySelector("#mr-create-btn").onclick = async () => {
      try {
        const name = container.querySelector("#mr-name").value.trim() || "早读领读方案";
        const wordlist_id = Number(container.querySelector("#mr-wordlist").value);
        await api("/api/morning-reading/plans", {
          method: "POST",
          body: JSON.stringify({
            name,
            wordlist_id,
            mode: container.querySelector("#mr-mode").value,
            speed: Number(container.querySelector("#mr-speed").value),
            pause_ms: Number(container.querySelector("#mr-pause").value),
            show_meaning: container.querySelector("#mr-meaning").checked,
            show_phonetic: container.querySelector("#mr-phonetic").checked,
            show_translation: container.querySelector("#mr-trans").checked,
          }),
        });
        toast("早读方案已保存", "success");
        renderMorningReadingView(container);
      } catch (e) {
        toast(e.message, "error");
      }
    };

    container.querySelectorAll("[data-launch]").forEach((btn) => {
      btn.onclick = async () => {
        try {
          activeScript = await api(`/api/morning-reading/plans/${btn.dataset.launch}/script`);
          wordIdx = 0;
          stepIdx = 0;
          renderProjectionStage();
        } catch (e) {
          toast(e.message, "error");
        }
      };
    });
  }

  function renderProjectionStage() {
    const host = container.querySelector("#mr-player-host");
    if (!host || !activeScript || !activeScript.entries.length) return;
    const plan = activeScript.plan;
    const entry = activeScript.entries[wordIdx];
    const step = entry.steps[stepIdx] || entry.steps[0];

    const sylHtml = entry.reading_syllables
      .map((s, idx) => {
        let cls = "";
        if (step.phase === "syllable_read") {
          if (idx === step.active_syllable_index) cls = "active";
          else if (idx < step.active_syllable_index) cls = "done";
        } else if (step.phase === "word_outro") {
          cls = "done";
        }
        return `<span class="syllable-pill ${cls}">${esc(s.text)}</span>`;
      })
      .join("");

    let sentHtml = "";
    if (entry.sentence) {
      const grpHtml = entry.sentence.sense_groups
        .map((g, idx) => {
          let cls = "";
          if (step.phase === "sense_group_read") {
            if (idx === step.active_group_index) cls = "active";
            else if (idx < step.active_group_index) cls = "done";
          } else if (step.phase === "sentence_full_read") {
            cls = "active";
          }
          return `<span class="sense-pill ${cls}">${esc(g.text)}</span>`;
        })
        .join("");
      sentHtml = `
        <div style="margin-top:20px; padding-top:16px; border-top:1px solid rgba(255,255,255,0.12);">
          <div class="sense-group-row">${grpHtml}</div>
          ${plan.show_translation ? `<div style="color:#94a3b8; font-size:17px;">${esc(entry.sentence.chinese_translation)}</div>` : ""}
        </div>
      `;
    }

    host.innerHTML = `
      <div class="projection-board ${esc(plan.projection_skin)}" id="mr-board">
        <div class="row" style="justify-content:space-between;">
          <span class="tag" style="background:rgba(255,255,255,0.12); color:#e2e8f0; border:none;">
            ${esc(plan.name)} · 第 ${wordIdx + 1} / ${activeScript.entries.length} 词
          </span>
          <span class="tag" style="background:#4f46e5; color:#fff; border:none; font-size:14px; padding:6px 14px;">
            当前阶段：${esc(step.label)}
          </span>
        </div>

        <div>
          <div class="projection-word">${esc(entry.spelling)}</div>
          <div style="font-size:20px; color:#cbd5e1;">
            ${plan.show_phonetic ? `${esc(entry.phonetic)} ` : ""}
            ${plan.show_meaning ? `· ${esc(entry.pos)} ${esc(entry.meaning)}` : ""}
          </div>
          <div class="syllable-row">${sylHtml}</div>
          ${sentHtml}
        </div>

        <div class="row" style="justify-content:center; margin-top:20px;">
          <button class="btn btn-outline" id="mr-prev">⏮ 上一词</button>
          <button class="btn btn-primary" id="mr-toggle" style="min-width:140px;">${playing ? "⏸ 暂停跟读" : "▶ 自动领读"}</button>
          <button class="btn btn-outline" id="mr-repeat">🔁 重读本词</button>
          <button class="btn btn-outline" id="mr-next">⏭ 下一词</button>
          <button class="btn btn-outline" id="mr-fullscreen">⛶ 全屏投屏</button>
        </div>
      </div>
    `;

    host.querySelector("#mr-prev").onclick = () => {
      stopPlayback();
      wordIdx = (wordIdx - 1 + activeScript.entries.length) % activeScript.entries.length;
      stepIdx = 0;
      renderProjectionStage();
    };
    host.querySelector("#mr-next").onclick = () => {
      stopPlayback();
      wordIdx = (wordIdx + 1) % activeScript.entries.length;
      stepIdx = 0;
      renderProjectionStage();
    };
    host.querySelector("#mr-repeat").onclick = () => {
      stopPlayback();
      stepIdx = 0;
      playing = true;
      runCurrentStep();
    };
    host.querySelector("#mr-toggle").onclick = () => {
      if (playing) {
        stopPlayback();
        renderProjectionStage();
      } else {
        playing = true;
        runCurrentStep();
      }
    };
    host.querySelector("#mr-fullscreen").onclick = () => {
      const board = host.querySelector("#mr-board");
      if (document.fullscreenElement) document.exitFullscreen();
      else board.requestFullscreen?.();
    };
  }

  function runCurrentStep() {
    if (!playing || !activeScript) return;
    const entry = activeScript.entries[wordIdx];
    const step = entry.steps[stepIdx];
    renderProjectionStage();

    const plan = activeScript.plan;
    const advance = () => {
      if (!playing) return;
      stepTimer = setTimeout(() => {
        if (!playing) return;
        if (stepIdx + 1 < entry.steps.length) {
          stepIdx += 1;
        } else if (wordIdx + 1 < activeScript.entries.length) {
          wordIdx += 1;
          stepIdx = 0;
        } else {
          playing = false;
          toast("早读词单全部领读完成！", "success");
          renderProjectionStage();
          return;
        }
        runCurrentStep();
      }, step.pause_ms || plan.pause_ms || 1200);
    };

    if (step.audio_url) {
      audioPlayer.src = authAudioUrl(step.audio_url);
      audioPlayer.playbackRate = plan.speed || 1.0;
      const startSec = (step.start_ms || 0) / 1000;
      const endSec = (step.end_ms || 1200) / 1000;
      audioPlayer.currentTime = startSec;
      audioPlayer.play().catch(() => {});
      const clipMs = Math.max(350, ((endSec - startSec) * 1000) / (plan.speed || 1.0));
      stepTimer = setTimeout(() => {
        audioPlayer.pause();
        advance();
      }, clipMs);
    } else {
      advance();
    }
  }

  renderMain();
}
