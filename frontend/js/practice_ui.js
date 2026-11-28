import { api, authAudioUrl, esc, QUESTION_TYPE_LABELS, toast } from "./api.js";
import {
  animateCountUp,
  centerOf,
  fxCanvas,
  gameAudio,
  haptic,
  punchAnimate,
  renderMascotSvg,
} from "./game_fx.js";

/**
 * 统一练习引擎游戏化竞技台（Duolingo + Kahoot 级交互体验）：
 * - 实时连击 Combo / Fever 能量光环与五声音阶升调音效
 * - SVG 环形倒计时 + 进度点阵 + 伴学吉祥物实时表情互动
 * - Canvas 60fps 粒子迸发、飘字反馈、100% 过关礼花炮、滚动分数结算
 * - 严格保留服务端权威计时、听音播完起算(A08)、词块独立ID(A07)、全对过关(A10)与幂等保护(A28)
 */
export function mountPracticeRunner(container, roundData, onExit) {
  let currentIndex = roundData.items.findIndex((it) => !it.answered);
  if (currentIndex < 0) currentIndex = roundData.items.length - 1;

  let timerHandle = null;
  let remainingMs = roundData.seconds_per_question * 1000;
  let selectedChunkIds = [];
  let submitting = false;
  let combo = 0;
  let maxCombo = 0;
  let lastTickSec = -1;
  let activeKeyHandler = null;

  const RING_R = 24;
  const RING_CIRC = 2 * Math.PI * RING_R;

  function cleanupKeyListener() {
    if (activeKeyHandler) {
      window.removeEventListener("keydown", activeKeyHandler);
      activeKeyHandler = null;
    }
  }

  function clearTimer() {
    if (timerHandle) {
      clearInterval(timerHandle);
      timerHandle = null;
    }
    lastTickSec = -1;
  }

  function startCountdown(item) {
    clearTimer();
    const limitMs = roundData.seconds_per_question * 1000;
    remainingMs = limitMs;
    const startTs = Date.now();
    const bar = container.querySelector("#pr-timer-fill");
    const ring = container.querySelector("#pr-ring-fg");
    const ringNum = container.querySelector("#pr-ring-num");

    timerHandle = setInterval(() => {
      const elapsed = Date.now() - startTs;
      remainingMs = Math.max(0, limitMs - elapsed);
      const ratio = remainingMs / limitMs;
      const pct = ratio * 100;
      const secCeil = Math.ceil(remainingMs / 1000);

      if (bar) {
        bar.style.width = `${pct}%`;
        bar.classList.toggle("urgent", pct < 32);
      }
      if (ring) {
        ring.style.strokeDashoffset = String(RING_CIRC * (1 - ratio));
        ring.classList.toggle("warn", pct < 55 && pct >= 30);
        ring.classList.toggle("urgent", pct < 30);
      }
      if (ringNum) {
        ringNum.textContent = `${(remainingMs / 1000).toFixed(1)}`;
      }
      // 最后 3 秒轻快滴答提示
      if (secCeil > 0 && secCeil <= 3 && secCeil !== lastTickSec) {
        lastTickSec = secCeil;
        gameAudio.tick();
      }
      if (remainingMs <= 0) {
        clearTimer();
        submitAnswer(item, {}, true, null);
      }
    }, 60);
  }

  async function submitAnswer(item, answerPayload, clientTimeout = false, triggerEl = null) {
    if (submitting) return;
    submitting = true;
    clearTimer();
    cleanupKeyListener();

    const origin = centerOf(triggerEl || container.querySelector(".prompt-card"));
    try {
      const res = await api(`/api/practice/rounds/${roundData.round_id}/items/${item.item_index}/answer`, {
        method: "POST",
        body: JSON.stringify({
          answer: answerPayload,
          client_timeout: clientTimeout,
          idempotency_key: `rnd-${roundData.round_id}-it-${item.item_index}`,
        }),
      });
      item.answered = true;
      item.is_correct = res.is_correct;
      item.is_timeout = res.is_timeout;

      const arena = container.querySelector("#game-arena");
      const mascotHost = container.querySelector("#pr-mascot-host");
      const fb = container.querySelector("#pr-feedback");

      // Kahoot 风格选项锁定反馈
      const allChoices = container.querySelectorAll(".choice-btn");
      if (allChoices.length) {
        allChoices.forEach((btn) => {
          btn.disabled = true;
          const val = btn.dataset.choice;
          if (val === res.expected) {
            btn.classList.add("correct");
          } else if (btn === triggerEl && !res.is_correct) {
            btn.classList.add("wrong");
          } else {
            btn.classList.add("dimmed");
          }
        });
      }

      if (res.is_correct) {
        combo += 1;
        maxCombo = Math.max(maxCombo, combo);
        haptic(combo >= 5 ? 20 : 12);

        const isFast = res.duration_ms < roundData.seconds_per_question * 350;
        const isFeverMilestone = combo === 3 || combo === 5 || combo === 10;

        if (isFeverMilestone) {
          gameAudio.fever();
          fxCanvas.burst(origin.x, origin.y, "fever");
          fxCanvas.floatingText(origin.x, origin.y - 26, `🔥 ${combo} 连击 FEVER!`, "#f59e0b");
        } else {
          gameAudio.correct(combo);
          fxCanvas.burst(origin.x, origin.y, combo >= 5 ? "fever" : "correct");
          fxCanvas.floatingText(
            origin.x,
            origin.y - 20,
            isFast ? `⚡ 秒杀! +1` : combo >= 2 ? `✨ ${combo} 连击!` : `✓ 漂亮!`,
            combo >= 5 ? "#7c3aed" : "#10b981"
          );
        }

        if (mascotHost) {
          mascotHost.innerHTML = renderMascotSvg(combo >= 5 ? "fever" : "happy", combo);
          punchAnimate(mascotHost, "pop");
        }
        const comboEl = container.querySelector("#pr-combo-badge");
        if (comboEl) {
          comboEl.style.display = "inline-flex";
          comboEl.textContent = combo >= 5 ? `🔥 ${combo} 连击 FEVER` : `⚡ ${combo} 连击`;
          comboEl.classList.toggle("fever-max", combo >= 5);
          punchAnimate(comboEl, "comboHit");
        }
        if (fb) {
          fb.innerHTML = `<div class="tag tag-success" style="font-size:14px;padding:6px 14px;">✨ 回答正确 · ${(res.duration_ms / 1000).toFixed(2)}s ${isFast ? "· ⚡极速反应" : ""}</div>`;
        }
      } else {
        combo = 0;
        gameAudio.softMiss();
        if (arena) punchAnimate(arena, "wobble");
        if (mascotHost) {
          mascotHost.innerHTML = renderMascotSvg("encourage", 0);
        }
        if (fb) {
          fb.innerHTML = `<div class="tag tag-warning" style="font-size:14px;padding:6px 14px;">💡 ${res.is_timeout ? "时间到啦，已记入错题巩固" : "差一点！"} · 正确答案：<strong>${esc(res.expected)}</strong></div>`;
        }
      }

      setTimeout(async () => {
        submitting = false;
        if (currentIndex + 1 < roundData.items.length) {
          currentIndex += 1;
          selectedChunkIds = [];
          await renderItem();
        } else {
          await finishAndShowSummary();
        }
      }, res.is_correct ? 560 : 980);
    } catch (e) {
      submitting = false;
      toast(e.message, "error");
    }
  }

  async function finishAndShowSummary() {
    clearTimer();
    cleanupKeyListener();
    try {
      const result = await api(`/api/practice/rounds/${roundData.round_id}/finish`, { method: "POST" });
      if (result.passed) {
        gameAudio.victory();
        fxCanvas.confettiCannon();
        haptic([25, 40, 40]);
      } else {
        gameAudio.correct(2);
      }
      renderSummary(result);
    } catch (e) {
      toast(e.message, "error");
    }
  }

  function renderSummary(res) {
    container.innerHTML = `
      <div class="practice-stage card game-arena ${res.passed ? "fever-1" : ""}" id="pr-summary-card">
        <div style="text-align:center; padding: 10px 0 18px;">
          <div style="display:flex; justify-content:center; margin-bottom:8px;">
            ${renderMascotSvg(res.passed ? "victory" : "encourage", maxCombo)}
          </div>
          <h2 style="margin:0 0 6px; font-size:26px;">
            ${res.passed ? "🏆 全对通关 · PERFECT!" : "📘 本轮完成（再接再厉，全对即可过关）"}
          </h2>
          <p style="color:var(--text-muted); margin:0;">
            正确率 ${(res.accuracy * 100).toFixed(1)}%（${res.correct_count}/${res.total_questions}） · 最高连击 🔥 ${maxCombo} · 难度系数 D=${res.difficulty_coeff}
          </p>
        </div>

        <div class="grid-4" style="margin-bottom:18px;">
          <div class="stat-box" style="text-align:center;">
            <div class="stat-label">本轮得分</div>
            <div class="stat-val" id="sum-score">0</div>
          </div>
          <div class="stat-box" style="text-align:center;">
            <div class="stat-label">获得成长 XP</div>
            <div class="stat-val" style="color:var(--primary);" id="sum-xp">+0</div>
          </div>
          <div class="stat-box" style="text-align:center;">
            <div class="stat-label">最高连击</div>
            <div class="stat-val" style="color:#f59e0b;" id="sum-combo">0</div>
          </div>
          <div class="stat-box" style="text-align:center;">
            <div class="stat-label">有效用时</div>
            <div class="stat-val">${(res.total_valid_duration_ms / 1000).toFixed(1)}s</div>
          </div>
        </div>

        <div class="card-title">逐题快照复核（已永久留档）</div>
        <div class="table-wrap" style="max-height:300px; overflow-y:auto;">
          <table>
            <thead><tr><th>#</th><th>题型</th><th>我的答案</th><th>标准答案</th><th>结果</th><th>用时</th></tr></thead>
            <tbody>
              ${res.items
                .map(
                  (it) => `
                <tr>
                  <td>${it.item_index + 1}</td>
                  <td>${QUESTION_TYPE_LABELS[it.question_type] || it.question_type} ${it.from_mistake ? '<span class="tag tag-warning">错题回流</span>' : ""}</td>
                  <td>${esc(it.student_answer?.display || (it.is_timeout ? "超时" : "-"))}</td>
                  <td><strong>${esc(it.student_answer?.expected || "")}</strong></td>
                  <td>${it.is_correct ? '<span class="tag tag-success">正确</span>' : '<span class="tag tag-warning">待巩固</span>'}</td>
                  <td>${(it.duration_ms / 1000).toFixed(2)}s</td>
                </tr>`
                )
                .join("")}
            </tbody>
          </table>
        </div>
        <div class="row" style="justify-content:center; margin-top:20px;">
          <button class="btn btn-primary" id="pr-exit-btn" style="min-width:200px;">返回学习页面</button>
        </div>
      </div>
    `;

    punchAnimate(container.querySelector("#pr-summary-card"), "slideIn");
    animateCountUp(container.querySelector("#sum-score"), 0, res.round_score, 750);
    animateCountUp(container.querySelector("#sum-xp"), 0, res.xp_awarded, 750, "+");
    animateCountUp(container.querySelector("#sum-combo"), 0, maxCombo, 600, "🔥 ");

    container.querySelector("#pr-exit-btn").onclick = () => onExit(res);
  }

  async function renderItem() {
    clearTimer();
    cleanupKeyListener();
    const item = roundData.items[currentIndex];
    const p = item.prompt;

    await api(`/api/practice/rounds/${roundData.round_id}/items/${item.item_index}/show`, { method: "POST" }).catch(() => {});

    const feverClass = combo >= 5 ? "fever-2" : combo >= 3 ? "fever-1" : "";
    const mascotMood =
      item.question_type === "listen_to_zh"
        ? "listening"
        : combo >= 5
        ? "fever"
        : combo >= 2
        ? "happy"
        : "idle";

    const dotsHtml = roundData.items
      .map((it, i) => {
        let cls = "";
        if (i === currentIndex) cls = "current";
        else if (it.answered) cls = it.is_correct ? "ok" : "miss";
        return `<span class="q-dot ${cls}"></span>`;
      })
      .join("");

    let bodyHtml = "";
    if (item.question_type === "en_to_zh") {
      bodyHtml = `
        <div class="prompt-card">
          <div class="prompt-word">${esc(p.spelling)}</div>
          <div class="prompt-sub">${esc(p.pos || "")} ${esc(p.phonetic || "")}</div>
        </div>
        <div class="choice-grid">
          ${p.choices
            .map(
              (c, i) => `<button class="choice-btn" data-choice="${esc(c)}" data-idx="${i}">
                <span class="choice-key">${i + 1}</span>
                <span>${esc(c)}</span>
              </button>`
            )
            .join("")}
        </div>
        <div style="text-align:center; font-size:12px; color:var(--text-muted); margin-top:10px;">
          提示：电脑端可直接按键盘数字键 1 / 2 / 3 / 4 极速作答
        </div>
      `;
    } else if (item.question_type === "listen_to_zh") {
      bodyHtml = `
        <div class="prompt-card">
          <div style="display:flex; align-items:center; justify-content:center; margin-bottom:10px;">
            <div class="soundwave" id="listen-wave"><span></span><span></span><span></span><span></span></div>
            <span id="listen-status" class="tag tag-primary" style="font-size:14px; padding:6px 14px;">
              正在播放英式教学发音，播完后开始 ${roundData.seconds_per_question} 秒倒计时…
            </span>
          </div>
          <div style="margin-bottom:10px;">
            <audio id="listen-audio" src="${authAudioUrl(p.audio?.url || "")}" controls style="max-width:100%;"></audio>
          </div>
          <button class="btn btn-outline btn-sm" id="btn-audio-done">⚡ 已完成听音，立即解锁作答</button>
        </div>
        <div class="choice-grid" id="listen-choices" style="opacity:0.4; pointer-events:none;">
          ${p.choices
            .map(
              (c, i) => `<button class="choice-btn" data-choice="${esc(c)}" data-idx="${i}">
                <span class="choice-key">${i + 1}</span>
                <span>${esc(c)}</span>
              </button>`
            )
            .join("")}
        </div>
      `;
    } else if (item.question_type === "zh_to_en" || item.question_type === "pos_transform") {
      const heading =
        item.question_type === "pos_transform"
          ? `${esc(p.root_spelling)} <span class="tag tag-primary" style="font-size:15px;">${esc(p.root_pos)} → ${esc(p.target_pos)}</span>`
          : esc(p.meaning);
      const sub =
        item.question_type === "pos_transform"
          ? `释义：${esc(p.meaning)} · 请输入目标词性变形`
          : `词性：${esc(p.pos || "")} · 请输入英文拼写`;
      bodyHtml = `
        <div class="prompt-card">
          <div class="prompt-word" style="font-size:28px;">${heading}</div>
          <div class="prompt-sub">${sub}</div>
        </div>
        <div class="form-group">
          <input id="pr-text-input" class="input" style="font-size:22px; font-weight:700; text-align:center; padding:15px; border-width:2px;" placeholder="输入英文答案后按 Enter 提交" autocomplete="off" autocapitalize="none" spellcheck="false" />
        </div>
        <div class="row" style="justify-content:center;">
          <button class="btn btn-primary" id="pr-submit-text" style="min-width:200px;">🚀 提交答案</button>
        </div>
      `;
    } else if (item.question_type === "chunk_spelling") {
      bodyHtml = `
        <div class="prompt-card">
          <div class="prompt-word" style="font-size:28px;">${esc(p.meaning)}</div>
          <div class="prompt-sub">${esc(p.pos || "")} · 像拼积木一样按顺序点击下方词块</div>
        </div>
        <div class="chunk-zone" id="chunk-selected-zone">
          <span style="color:var(--text-muted); font-size:14px;">请依次点击下方 3D 词块拼出单词</span>
        </div>
        <div class="chunk-pool" id="chunk-pool">
          ${p.chunks
            .map((c) => `<button class="chunk-chip" data-cid="${esc(c.chunk_id)}" data-text="${esc(c.text)}">${esc(c.text)}</button>`)
            .join("")}
        </div>
        <div class="row" style="justify-content:center;">
          <button class="btn btn-outline" id="chunk-undo">↩ 撤销</button>
          <button class="btn btn-outline" id="chunk-clear">🧹 清空</button>
          <button class="btn btn-primary" id="chunk-submit" style="min-width:160px;">✨ 确认拼写</button>
        </div>
      `;
    }

    container.innerHTML = `
      <div class="practice-stage card game-arena ${feverClass}" id="game-arena">
        <div class="arena-hud">
          <div class="row">
            <div id="pr-mascot-host">${renderMascotSvg(mascotMood, combo)}</div>
            <div>
              <div class="row" style="gap:6px; margin-bottom:4px;">
                <span class="tag tag-primary">${QUESTION_TYPE_LABELS[item.question_type] || item.question_type}</span>
                ${item.from_mistake ? '<span class="tag tag-warning">🔁 错题回流</span>' : ""}
                <span class="tag">第 ${currentIndex + 1} / ${roundData.items.length} 题</span>
              </div>
              <span class="combo-badge ${combo >= 5 ? "fever-max" : ""}" id="pr-combo-badge" style="display:${combo >= 2 ? "inline-flex" : "none"};">
                ${combo >= 5 ? `🔥 ${combo} 连击 FEVER` : `⚡ ${combo} 连击`}
              </span>
            </div>
          </div>

          <div class="row">
            <div class="timer-ring-wrap">
              <svg class="timer-ring-svg" viewBox="0 0 58 58">
                <circle class="timer-ring-bg" cx="29" cy="29" r="${RING_R}"></circle>
                <circle class="timer-ring-fg" id="pr-ring-fg" cx="29" cy="29" r="${RING_R}"
                  stroke-dasharray="${RING_CIRC}" stroke-dashoffset="0"></circle>
              </svg>
              <span class="timer-ring-num" id="pr-ring-num">${roundData.seconds_per_question}.0</span>
            </div>
            <button class="btn btn-outline btn-sm" id="pr-abandon-btn">退出</button>
          </div>
        </div>

        <div class="q-dots">${dotsHtml}</div>
        <div class="timer-bar"><div class="timer-fill" id="pr-timer-fill" style="width:100%"></div></div>
        <div id="pr-question-body">${bodyHtml}</div>
        <div id="pr-feedback" style="text-align:center; margin-top:14px; min-height:34px;"></div>
      </div>
    `;

    punchAnimate(container.querySelector("#pr-question-body"), "slideIn");

    container.querySelector("#pr-abandon-btn").onclick = async () => {
      if (!confirm("中途退出将被记为未完成，不能算作过关（若为周清将计一次失败）。确认退出吗？")) return;
      clearTimer();
      cleanupKeyListener();
      await api(`/api/practice/rounds/${roundData.round_id}/abandon`, { method: "POST" }).catch(() => {});
      onExit(null);
    };

    if (item.question_type === "en_to_zh") {
      const btns = [...container.querySelectorAll(".choice-btn")];
      btns.forEach((btn) => {
        btn.onclick = () => {
          punchAnimate(btn, "pop");
          submitAnswer(item, { choice: btn.dataset.choice }, false, btn);
        };
      });
      activeKeyHandler = (e) => {
        if (["1", "2", "3", "4"].includes(e.key)) {
          const idx = Number(e.key) - 1;
          if (btns[idx]) btns[idx].click();
        }
      };
      window.addEventListener("keydown", activeKeyHandler);
      startCountdown(item);
    } else if (item.question_type === "listen_to_zh") {
      const audioEl = container.querySelector("#listen-audio");
      const choicesBox = container.querySelector("#listen-choices");
      const statusTag = container.querySelector("#listen-status");
      const waveEl = container.querySelector("#listen-wave");
      const doneBtn = container.querySelector("#btn-audio-done");
      const btns = [...choicesBox.querySelectorAll(".choice-btn")];
      let audioFinished = false;

      const unlockAfterAudio = async () => {
        if (audioFinished) return;
        audioFinished = true;
        await api(`/api/practice/rounds/${roundData.round_id}/items/${item.item_index}/audio-ended`, { method: "POST" }).catch(() => {});
        if (waveEl) waveEl.classList.add("paused");
        choicesBox.style.opacity = "1";
        choicesBox.style.pointerEvents = "auto";
        punchAnimate(choicesBox, "slideIn");
        statusTag.textContent = "⏱️ 倒计时开始，快选出正确释义！";
        doneBtn.style.display = "none";
        gameAudio.tap();
        startCountdown(item);
      };

      audioEl.addEventListener("ended", unlockAfterAudio);
      audioEl.addEventListener("error", unlockAfterAudio);
      doneBtn.onclick = unlockAfterAudio;
      audioEl.play().catch(() => {
        statusTag.textContent = "🔊 请点击播放音频（播完自动解锁答题倒计时）";
      });

      btns.forEach((btn) => {
        btn.onclick = () => {
          if (!audioFinished) return;
          punchAnimate(btn, "pop");
          submitAnswer(item, { choice: btn.dataset.choice }, false, btn);
        };
      });
      activeKeyHandler = (e) => {
        if (audioFinished && ["1", "2", "3", "4"].includes(e.key)) {
          const idx = Number(e.key) - 1;
          if (btns[idx]) btns[idx].click();
        }
      };
      window.addEventListener("keydown", activeKeyHandler);
    } else if (item.question_type === "zh_to_en" || item.question_type === "pos_transform") {
      const inp = container.querySelector("#pr-text-input");
      const subBtn = container.querySelector("#pr-submit-text");
      inp.focus();
      const doSubmit = () => submitAnswer(item, { text: inp.value.trim() }, false, subBtn);
      subBtn.onclick = doSubmit;
      inp.onkeydown = (e) => {
        if (e.key === "Enter") doSubmit();
      };
      startCountdown(item);
    } else if (item.question_type === "chunk_spelling") {
      const zone = container.querySelector("#chunk-selected-zone");
      const pool = container.querySelector("#chunk-pool");
      const idToText = Object.fromEntries(p.chunks.map((c) => [c.chunk_id, c.text]));

      const rerenderChunks = () => {
        zone.classList.toggle("filled", selectedChunkIds.length > 0);
        zone.innerHTML = selectedChunkIds.length
          ? selectedChunkIds
              .map((cid) => `<button class="chunk-chip selected" data-rm-cid="${esc(cid)}">${esc(idToText[cid])}</button>`)
              .join("")
          : `<span style="color:var(--text-muted); font-size:14px;">请依次点击下方 3D 词块拼出单词</span>`;
        zone.querySelectorAll("[data-rm-cid]").forEach((b) => {
          b.onclick = () => {
            selectedChunkIds = selectedChunkIds.filter((x) => x !== b.dataset.rmCid);
            gameAudio.tap();
            rerenderChunks();
          };
        });
        pool.querySelectorAll(".chunk-chip").forEach((b) => {
          b.classList.toggle("used", selectedChunkIds.includes(b.dataset.cid));
        });
      };

      pool.querySelectorAll(".chunk-chip").forEach((b) => {
        b.onclick = () => {
          if (selectedChunkIds.includes(b.dataset.cid)) return;
          selectedChunkIds.push(b.dataset.cid);
          const pos = centerOf(b);
          fxCanvas.burst(pos.x, pos.y, "tap");
          gameAudio.tap();
          haptic(8);
          rerenderChunks();
          const lastAdded = zone.querySelector(".chunk-chip:last-child");
          if (lastAdded) punchAnimate(lastAdded, "pop");
        };
      });
      container.querySelector("#chunk-undo").onclick = () => {
        selectedChunkIds.pop();
        gameAudio.tap();
        rerenderChunks();
      };
      container.querySelector("#chunk-clear").onclick = () => {
        selectedChunkIds = [];
        gameAudio.tap();
        rerenderChunks();
      };
      const subBtn = container.querySelector("#chunk-submit");
      subBtn.onclick = () => submitAnswer(item, { chunk_ids: selectedChunkIds }, false, subBtn);
      activeKeyHandler = (e) => {
        if (e.key === "Backspace") {
          selectedChunkIds.pop();
          rerenderChunks();
        } else if (e.key === "Enter" && selectedChunkIds.length > 0) {
          subBtn.click();
        }
      };
      window.addEventListener("keydown", activeKeyHandler);
      startCountdown(item);
    }
  }

  renderItem();
}
