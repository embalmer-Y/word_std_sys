import { state } from "./api.js";

/**
 * 游戏化视听与微交互引擎（零依赖，基于 Canvas 2D + Web Audio API + WAAPI + SVG 吉祥物）
 * 严格遵循方案 11.8 健康边界：清脆正向反馈、连击激励、可关闭音效、无刺耳失败噪音与羞辱提示。
 */

// ==================== 1. 全屏 60fps Canvas 粒子与飘字特效层 ====================

class ParticleEngine {
  constructor() {
    this.canvas = null;
    this.ctx = null;
    this.particles = [];
    this.floaters = [];
    this.running = false;
  }

  ensureCanvas() {
    if (this.canvas && document.body.contains(this.canvas)) return;
    const c = document.createElement("canvas");
    c.id = "game-fx-canvas";
    c.style.cssText =
      "position:fixed;inset:0;width:100vw;height:100vh;pointer-events:none;z-index:9500;";
    document.body.appendChild(c);
    this.canvas = c;
    this.ctx = c.getContext("2d");
    this.resize();
    window.addEventListener("resize", () => this.resize());
  }

  resize() {
    if (!this.canvas) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    this.canvas.width = Math.floor(window.innerWidth * dpr);
    this.canvas.height = Math.floor(window.innerHeight * dpr);
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  burst(x, y, preset = "correct") {
    this.ensureCanvas();
    const palettes = {
      tap: ["#6366f1", "#818cf8", "#38bdf8"],
      correct: ["#10b981", "#34d399", "#fbbf24", "#60a5fa", "#ffffff"],
      fever: ["#f59e0b", "#fbbf24", "#f43f5e", "#a855f7", "#38bdf8", "#10b981"],
      confetti: ["#4f46e5", "#10b981", "#f59e0b", "#ec4899", "#06b6d4", "#8b5cf6"],
    };
    const colors = palettes[preset] || palettes.correct;
    const count = preset === "tap" ? 10 : preset === "correct" ? 26 : preset === "fever" ? 42 : 75;

    for (let i = 0; i < count; i++) {
      const angle = preset === "confetti"
        ? -Math.PI / 2 + (Math.random() - 0.5) * 1.4
        : (Math.PI * 2 * i) / count + (Math.random() - 0.5) * 0.45;
      const speed =
        preset === "tap"
          ? 2 + Math.random() * 3.5
          : preset === "confetti"
          ? 6 + Math.random() * 10
          : 3.5 + Math.random() * 7.5;
      const shapes = preset === "confetti" ? ["rect", "circle", "star"] : ["circle", "star"];
      this.particles.push({
        x,
        y,
        vx: Math.cos(angle) * speed,
        vy: Math.sin(angle) * speed - (preset === "confetti" ? 4 : 1.5),
        gravity: preset === "confetti" ? 0.24 : 0.18,
        drag: 0.97,
        size: preset === "tap" ? 3 + Math.random() * 3 : 4 + Math.random() * 5.5,
        color: colors[Math.floor(Math.random() * colors.length)],
        shape: shapes[Math.floor(Math.random() * shapes.length)],
        rot: Math.random() * Math.PI * 2,
        vrot: (Math.random() - 0.5) * 0.25,
        alpha: 1,
        decay: preset === "confetti" ? 0.011 : 0.022 + Math.random() * 0.012,
      });
    }
    this.startLoop();
  }

  confettiCannon() {
    this.ensureCanvas();
    const w = window.innerWidth;
    const h = window.innerHeight;
    this.burst(w * 0.2, h * 0.65, "confetti");
    this.burst(w * 0.8, h * 0.65, "confetti");
    setTimeout(() => this.burst(w * 0.5, h * 0.38, "fever"), 180);
  }

  floatingText(x, y, text, color = "#10b981") {
    this.ensureCanvas();
    this.floaters.push({
      x,
      y,
      text,
      color,
      vy: -2.1,
      alpha: 1,
      scale: 0.65,
      age: 0,
    });
    this.startLoop();
  }

  startLoop() {
    if (this.running) return;
    this.running = true;
    const step = () => {
      if (!this.ctx) {
        this.running = false;
        return;
      }
      this.ctx.clearRect(0, 0, window.innerWidth, window.innerHeight);

      for (let i = this.particles.length - 1; i >= 0; i--) {
        const p = this.particles[i];
        p.vx *= p.drag;
        p.vy = p.vy * p.drag + p.gravity;
        p.x += p.vx;
        p.y += p.vy;
        p.rot += p.vrot;
        p.alpha -= p.decay;
        if (p.alpha <= 0) {
          this.particles.splice(i, 1);
          continue;
        }
        this.ctx.save();
        this.ctx.globalAlpha = Math.max(0, p.alpha);
        this.ctx.translate(p.x, p.y);
        this.ctx.rotate(p.rot);
        this.ctx.fillStyle = p.color;
        if (p.shape === "rect") {
          this.ctx.fillRect(-p.size, -p.size * 0.55, p.size * 2, p.size * 1.1);
        } else if (p.shape === "star") {
          this._drawStar(this.ctx, 0, 0, 5, p.size, p.size * 0.45);
          this.ctx.fill();
        } else {
          this.ctx.beginPath();
          this.ctx.arc(0, 0, p.size * 0.65, 0, Math.PI * 2);
          this.ctx.fill();
        }
        this.ctx.restore();
      }

      for (let i = this.floaters.length - 1; i >= 0; i--) {
        const f = this.floaters[i];
        f.age += 1;
        f.y += f.vy;
        f.vy *= 0.96;
        f.scale = f.age < 10 ? 0.65 + (f.age / 10) * 0.5 : Math.max(1.0, f.scale - 0.02);
        if (f.age > 24) f.alpha -= 0.04;
        if (f.alpha <= 0) {
          this.floaters.splice(i, 1);
          continue;
        }
        this.ctx.save();
        this.ctx.globalAlpha = Math.max(0, f.alpha);
        this.ctx.translate(f.x, f.y);
        this.ctx.scale(f.scale, f.scale);
        this.ctx.font = '800 20px -apple-system, BlinkMacSystemFont, "PingFang SC", sans-serif';
        this.ctx.textAlign = "center";
        this.ctx.lineWidth = 4;
        this.ctx.strokeStyle = "rgba(255,255,255,0.92)";
        this.ctx.strokeText(f.text, 0, 0);
        this.ctx.fillStyle = f.color;
        this.ctx.fillText(f.text, 0, 0);
        this.ctx.restore();
      }

      if (this.particles.length > 0 || this.floaters.length > 0) {
        requestAnimationFrame(step);
      } else {
        this.running = false;
      }
    };
    requestAnimationFrame(step);
  }

  _drawStar(ctx, cx, cy, spikes, outerR, innerR) {
    let rot = (Math.PI / 2) * 3;
    const step = Math.PI / spikes;
    ctx.beginPath();
    ctx.moveTo(cx, cy - outerR);
    for (let i = 0; i < spikes; i++) {
      ctx.lineTo(cx + Math.cos(rot) * outerR, cy + Math.sin(rot) * outerR);
      rot += step;
      ctx.lineTo(cx + Math.cos(rot) * innerR, cy + Math.sin(rot) * innerR);
      rot += step;
    }
    ctx.closePath();
  }
}

export const fxCanvas = new ParticleEngine();

// ==================== 2. 程序化连击升调音效引擎（Web Audio API） ====================

class GameAudioEngine {
  constructor() {
    this.ctx = null;
  }

  _enabled() {
    return !state.user || state.user.sound_enabled !== false;
  }

  _ctx() {
    if (!this._enabled()) return null;
    try {
      const AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return null;
      if (!this.ctx) this.ctx = new AC();
      if (this.ctx.state === "suspended") this.ctx.resume();
      return this.ctx;
    } catch (_) {
      return null;
    }
  }

  _tone(ctx, freq, startOffset, duration, type = "sine", peakGain = 0.08) {
    const now = ctx.currentTime + startOffset;
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = type;
    osc.frequency.setValueAtTime(freq, now);
    gain.gain.setValueAtTime(0.0001, now);
    gain.gain.linearRampToValueAtTime(peakGain, now + 0.012);
    gain.gain.exponentialRampToValueAtTime(0.0001, now + duration);
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start(now);
    osc.stop(now + duration + 0.02);
  }

  tap() {
    const ctx = this._ctx();
    if (!ctx) return;
    this._tone(ctx, 520, 0, 0.06, "triangle", 0.06);
  }

  /** 连击升调答对音效：随着 combo 提升沿大调五声音阶逐级升高，爽感拉满 */
  correct(combo = 1) {
    const ctx = this._ctx();
    if (!ctx) return;
    const scale = [523.25, 587.33, 659.25, 783.99, 880.0, 1046.5, 1174.66, 1318.51];
    const idx = Math.min(Math.max(0, combo - 1), scale.length - 1);
    const root = scale[idx];
    this._tone(ctx, root, 0, 0.14, "triangle", 0.09);
    this._tone(ctx, root * 1.25, 0.065, 0.2, "sine", 0.08);
  }

  /** 进入 3x / 5x / 10x FEVER 状态的闪亮和弦 */
  fever() {
    const ctx = this._ctx();
    if (!ctx) return;
    [523.25, 659.25, 783.99, 1046.5].forEach((f, i) => {
      this._tone(ctx, f, i * 0.055, 0.25, "triangle", 0.085);
    });
  }

  /** 倒计时最后 3 秒轻快滴答 */
  tick() {
    const ctx = this._ctx();
    if (!ctx) return;
    this._tone(ctx, 880, 0, 0.04, "sine", 0.035);
  }

  /** 方案 11.8：温和不刺耳的木琴轻敲，绝不制造挫败刺耳噪音 */
  softMiss() {
    const ctx = this._ctx();
    if (!ctx) return;
    this._tone(ctx, 310, 0, 0.11, "sine", 0.045);
    this._tone(ctx, 260, 0.08, 0.14, "sine", 0.035);
  }

  /** 100% 全对过关胜利号角 */
  victory() {
    const ctx = this._ctx();
    if (!ctx) return;
    const notes = [523.25, 659.25, 783.99, 1046.5, 1318.51];
    notes.forEach((f, i) => {
      this._tone(ctx, f, i * 0.08, i === notes.length - 1 ? 0.5 : 0.22, "triangle", 0.1);
    });
  }
}

export const gameAudio = new GameAudioEngine();

// ==================== 3. WAAPI 弹性微交互 & 滚动数字 & 触觉反馈 ====================

export function haptic(ms = 12) {
  try {
    if (navigator.vibrate) navigator.vibrate(ms);
  } catch (_) {}
}

export function punchAnimate(el, kind = "pop") {
  if (!el || typeof el.animate !== "function") return;
  if (kind === "pop") {
    el.animate(
      [
        { transform: "scale(0.92)" },
        { transform: "scale(1.08)" },
        { transform: "scale(1)" },
      ],
      { duration: 260, easing: "cubic-bezier(0.175, 0.885, 0.32, 1.275)" }
    );
  } else if (kind === "comboHit") {
    el.animate(
      [
        { transform: "scale(0.8) rotate(-6deg)" },
        { transform: "scale(1.32) rotate(4deg)" },
        { transform: "scale(1) rotate(0deg)" },
      ],
      { duration: 360, easing: "cubic-bezier(0.175, 0.885, 0.32, 1.275)" }
    );
  } else if (kind === "wobble") {
    el.animate(
      [
        { transform: "translateX(0)" },
        { transform: "translateX(-7px)" },
        { transform: "translateX(6px)" },
        { transform: "translateX(-4px)" },
        { transform: "translateX(0)" },
      ],
      { duration: 280, easing: "ease-out" }
    );
  } else if (kind === "slideIn") {
    el.animate(
      [
        { opacity: 0, transform: "translateY(14px) scale(0.98)" },
        { opacity: 1, transform: "translateY(0) scale(1)" },
      ],
      { duration: 260, easing: "cubic-bezier(0.22, 1, 0.36, 1)" }
    );
  }
}

export function animateCountUp(el, from, to, durationMs = 700, prefix = "", suffix = "") {
  if (!el) return;
  const start = performance.now();
  const diff = to - from;
  const frame = (now) => {
    const t = Math.min(1, (now - start) / durationMs);
    const eased = 1 - Math.pow(1 - t, 3);
    const val = Math.round(from + diff * eased);
    el.textContent = `${prefix}${val}${suffix}`;
    if (t < 1) requestAnimationFrame(frame);
  };
  requestAnimationFrame(frame);
}

export function centerOf(el) {
  if (!el) return { x: window.innerWidth / 2, y: window.innerHeight * 0.4 };
  const r = el.getBoundingClientRect();
  return { x: r.left + r.width / 2, y: r.top + r.height / 2 };
}

// ==================== 4. 实时表情交互 SVG 伴学吉祥物（词跃小星灵） ====================

export function renderMascotSvg(mood = "idle", combo = 0) {
  const isFever = mood === "fever" || combo >= 5;
  const bodyColor =
    mood === "victory"
      ? "#f59e0b"
      : isFever
      ? "#7c3aed"
      : mood === "happy"
      ? "#10b981"
      : "#4f46e5";
  const cheekColor = isFever ? "#fb7185" : "#fda4af";

  let eyes = `
    <circle cx="32" cy="38" r="4.5" fill="#0f172a"/>
    <circle cx="33.5" cy="36.5" r="1.6" fill="#fff"/>
    <circle cx="52" cy="38" r="4.5" fill="#0f172a"/>
    <circle cx="53.5" cy="36.5" r="1.6" fill="#fff"/>
  `;
  let mouth = `<path d="M36 49 Q42 54 48 49" stroke="#0f172a" stroke-width="2.8" fill="none" stroke-linecap="round"/>`;
  let extra = "";

  if (mood === "happy" || mood === "victory") {
    eyes = `
      <path d="M27 38 Q32 32 37 38" stroke="#0f172a" stroke-width="3" fill="none" stroke-linecap="round"/>
      <path d="M47 38 Q52 32 57 38" stroke="#0f172a" stroke-width="3" fill="none" stroke-linecap="round"/>
    `;
    mouth = `<path d="M34 47 Q42 57 50 47 Z" fill="#0f172a"/>`;
  } else if (mood === "fever") {
    eyes = `
      <polygon points="32,32 34,37 39,37 35,40 36.5,45 32,42 27.5,45 29,40 25,37 30,37" fill="#fbbf24"/>
      <polygon points="52,32 54,37 59,37 55,40 56.5,45 52,42 47.5,45 49,40 45,37 50,37" fill="#fbbf24"/>
    `;
    mouth = `<path d="M34 48 Q42 57 50 48" stroke="#fff" stroke-width="3" fill="none" stroke-linecap="round"/>`;
    extra = `<path d="M18 20 Q24 6 32 16 Q42 2 52 16 Q60 6 66 20" stroke="#fbbf24" stroke-width="3.5" fill="none" stroke-linecap="round"/>`;
  } else if (mood === "encourage") {
    mouth = `<path d="M37 50 Q42 48 47 50" stroke="#0f172a" stroke-width="2.6" fill="none" stroke-linecap="round"/>`;
  } else if (mood === "listening") {
    extra = `
      <path d="M68 30 Q76 38 68 46" stroke="#38bdf8" stroke-width="3" fill="none" stroke-linecap="round"/>
      <path d="M74 25 Q84 38 74 51" stroke="#818cf8" stroke-width="2.5" fill="none" stroke-linecap="round"/>
    `;
  }

  const cls = mood === "victory" || isFever ? "mascot-svg mascot-excited" : "mascot-svg mascot-bob";
  return `
    <svg class="${cls}" viewBox="0 0 84 74" width="64" height="56" aria-hidden="true">
      ${extra}
      <ellipse cx="42" cy="68" rx="22" ry="4" fill="rgba(15,23,42,0.12)"/>
      <rect x="14" y="16" width="56" height="48" rx="22" fill="${bodyColor}"/>
      <polygon points="22,20 14,6 32,16" fill="${bodyColor}"/>
      <polygon points="62,20 70,6 52,16" fill="${bodyColor}"/>
      <rect x="20" y="25" width="44" height="32" rx="15" fill="#ffffff" fill-opacity="0.92"/>
      ${eyes}
      <circle cx="25" cy="45" r="3.5" fill="${cheekColor}" fill-opacity="0.7"/>
      <circle cx="59" cy="45" r="3.5" fill="${cheekColor}" fill-opacity="0.7"/>
      ${mouth}
    </svg>
  `;
}
