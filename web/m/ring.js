// The round clock, on screen: huge digits, a bell, a wake lock, and the whole
// screen as the button.
//
// Everything about *time* is `rounds.js`; this file is what it sounds and looks
// like. It owns one element, laid over the whole app and built once per run —
// never through `draw()`, which rebuilds the view and would restart every
// animation on it five times a second. `app.js` never touches it.
//
// --- the tap ---------------------------------------------------------------------
//
// One target: anywhere on the clock pauses it, and anywhere again goes on. Stop
// and skip are small, in the top corners, on purpose — they are the two taps
// that cost something, and a glove that lands on the screen should not find
// them. An honest note: a leather glove does not register on a phone screen at
// all, so the real design is that the clock never *needs* a tap: it runs round,
// rest, round on its own. The big target is for a wrapped knuckle, an elbow, a
// chin.
//
// --- the bell -----------------------------------------------------------------------
//
// Synthesised, not a file: a struck bell is a handful of inharmonic sines with
// long decays, and an audio file would be one more thing the offline shell has
// to carry. One ring starts a round, three end it, three wood knocks are the
// ten-second warning (the gym's clapper), two short beeps warn that the rest is
// ending, and one marks each change in a split card. `navigator.audioSession`
// set to `playback` is what lets it ring with the iPhone's silent switch on.
//
// Vibration is best effort and the honest word is *best*: iOS has no Vibration
// API. On Android `navigator.vibrate` buzzes; on an iPhone the only haptic a
// page can reach is the tick of an `<input type=checkbox switch>`, which iOS 18
// gives a tap, and whether it fires when clicked from code is not something the
// Browser pane can tell us. So every bell also flashes the whole screen.

import {
  addRound, advance, loadClock, mmss, modeLabel, reading, saveClock, skip, startClock, stop, toggle,
} from "./rounds.js";

let state = null;
let node = null;
let timer = null;
let hooks = { onRound: () => {}, onDone: () => {}, onLog: () => {}, today: () => "" };
let loggedThisRun = [];

export const ringOpen = () => Boolean(node);

// --- sound -----------------------------------------------------------------------------

let audio = null;
let master = null;

function context() {
  const AC = globalThis.AudioContext ?? globalThis.webkitAudioContext;
  if (!AC) return null;
  if (!audio) {
    audio = new AC();
    // A compressor in front of the speaker, so the bell can be loud without
    // the three-strike end clipping into a buzz.
    const squeeze = audio.createDynamicsCompressor();
    master = audio.createGain();
    master.gain.value = 1;
    master.connect(squeeze);
    squeeze.connect(audio.destination);
  }
  if (audio.state === "suspended") audio.resume().catch(() => {});
  return audio;
}

/** In the start tap's own call stack, which is the only place iOS will let a
 *  page begin making sound. A silent one-sample buffer is enough. */
function unlock() {
  try {
    if (navigator.audioSession) navigator.audioSession.type = "playback";
  } catch { /* older Safari */ }
  const ctx = context();
  if (!ctx) return;
  const buffer = ctx.createBuffer(1, 1, 22050);
  const source = ctx.createBufferSource();
  source.buffer = buffer;
  source.connect(master);
  source.start(0);
}

const PARTIALS = [[1, 1], [2.32, 0.55], [4.1, 0.32], [5.43, 0.24], [6.8, 0.12]];

function ring(at, base = 820) {
  const ctx = context();
  if (!ctx) return;
  for (const [ratio, level] of PARTIALS) {
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = "sine";
    osc.frequency.value = base * ratio;
    const decay = 2.4 / Math.sqrt(ratio);
    gain.gain.setValueAtTime(0.0001, at);
    gain.gain.exponentialRampToValueAtTime(0.5 * level, at + 0.004);
    gain.gain.exponentialRampToValueAtTime(0.0001, at + decay);
    osc.connect(gain).connect(master);
    osc.start(at);
    osc.stop(at + decay + 0.05);
  }
}

let noise = null;
function knock(at) {
  const ctx = context();
  if (!ctx) return;
  if (!noise) {
    noise = ctx.createBuffer(1, Math.floor(ctx.sampleRate * 0.05), ctx.sampleRate);
    const data = noise.getChannelData(0);
    for (let i = 0; i < data.length; i++) data[i] = Math.random() * 2 - 1;
  }
  const source = ctx.createBufferSource();
  source.buffer = noise;
  const band = ctx.createBiquadFilter();
  band.type = "bandpass";
  band.frequency.value = 1900;
  band.Q.value = 3;
  const gain = ctx.createGain();
  gain.gain.setValueAtTime(1.4, at);
  gain.gain.exponentialRampToValueAtTime(0.001, at + 0.07);
  source.connect(band).connect(gain).connect(master);
  source.start(at);
}

function beep(at, freq = 1320, length = 0.12) {
  const ctx = context();
  if (!ctx) return;
  const osc = ctx.createOscillator();
  const gain = ctx.createGain();
  osc.type = "square";
  osc.frequency.value = freq;
  gain.gain.setValueAtTime(0.18, at);
  gain.gain.setValueAtTime(0.18, at + length - 0.01);
  gain.gain.linearRampToValueAtTime(0.0001, at + length);
  osc.connect(gain).connect(master);
  osc.start(at);
  osc.stop(at + length + 0.02);
}

const SOUNDS = {
  start: (t) => ring(t),
  end: (t) => { ring(t); ring(t + 0.42); ring(t + 0.84); },
  done: () => {},
  warn: (t) => { knock(t); knock(t + 0.16); knock(t + 0.32); },
  "rest-warn": (t) => { beep(t, 990); beep(t + 0.22, 990); },
  split: (t) => beep(t, 1500, 0.09),
  rest: () => {},
};

const BUZZ = {
  start: [400],
  end: [300, 120, 300, 120, 300],
  warn: [80, 80, 80, 80, 80],
  "rest-warn": [80, 120, 80],
  split: [60],
};

// --- touch ---------------------------------------------------------------------------

let haptic = null;
function tick() {
  if (!haptic) {
    haptic = document.createElement("label");
    haptic.className = "ring-haptic";
    haptic.setAttribute("aria-hidden", "true");
    const input = document.createElement("input");
    input.type = "checkbox";
    input.setAttribute("switch", "");
    input.tabIndex = -1;
    haptic.append(input);
    document.body.append(haptic);
  }
  haptic.click();
}

function buzz(type) {
  const pattern = BUZZ[type];
  if (!pattern) return;
  if (typeof navigator.vibrate === "function") {
    navigator.vibrate(pattern);
    return;
  }
  // The iPhone path: one tick per pulse in the pattern.
  pattern.filter((_, i) => i % 2 === 0).forEach((_, i) => setTimeout(tick, i * 160));
}

function flash(type) {
  if (!node || !["start", "end", "warn"].includes(type)) return;
  node.classList.remove("flash", "flash-warn");
  void node.offsetWidth; // restart the keyframes
  node.classList.add(type === "warn" ? "flash-warn" : "flash");
}

// --- the screen staying on -------------------------------------------------------

let lock = null;
let wantLock = false;

async function holdScreen() {
  wantLock = true;
  if (lock || !navigator.wakeLock?.request) return paintFoot();
  try {
    lock = await navigator.wakeLock.request("screen");
    lock.addEventListener?.("release", () => { lock = null; paintFoot(); });
  } catch {
    lock = null;
  }
  paintFoot();
}

function releaseScreen() {
  wantLock = false;
  lock?.release?.().catch?.(() => {});
  lock = null;
}

// The lock is dropped whenever the page is hidden and has to be asked for again
// on the way back; and a clock that was hidden has events to catch up on.
if (typeof document !== "undefined") {
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState !== "visible" || !node) return;
    if (wantLock && !lock) holdScreen();
    step();
  });
}

// --- the element ---------------------------------------------------------------------

const parts = {};

function make(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text != null) n.textContent = text;
  return n;
}

function build() {
  node = make("div", "ring");
  node.setAttribute("role", "dialog");
  node.setAttribute("aria-label", "round clock");
  node.dataset.mode = state.plan.mode;

  const top = make("div", "ring-top");
  parts.stop = make("button", "ring-btn", "stop");
  parts.what = make("span", "ring-what");
  parts.skip = make("button", "ring-btn", "skip ›");
  top.append(parts.stop, parts.what, parts.skip);

  parts.pips = make("div", "ring-pips");
  parts.phase = make("div", "ring-phase");
  parts.digits = make("div", "ring-digits");
  parts.seg = make("div", "ring-seg");
  parts.focus = make("div", "ring-focus");
  parts.holder = make("div", "ring-holder");
  parts.every = make("div", "ring-every");
  parts.between = make("div", "ring-between");
  parts.foot = make("div", "ring-foot");
  parts.done = make("div", "ring-done");

  node.append(top, parts.pips, parts.phase, parts.digits, parts.seg, parts.focus, parts.holder,
    parts.every, parts.between, parts.done, parts.foot);

  // `stop` while the clock runs; `close` once it is done, the same as the
  // close button under the count.
  parts.stop.addEventListener("click", (event) => {
    event.stopPropagation();
    if (state.phase === "done") {
      close();
      hooks.onDone();
      return;
    }
    apply(stop(state, Date.now()));
  });
  parts.skip.addEventListener("click", (event) => {
    event.stopPropagation();
    apply(skip(state, Date.now()));
  });
  node.addEventListener("click", () => {
    if (state.phase === "done") return;
    apply(toggle(state, Date.now()));
  });
  document.body.append(node);
  document.body.classList.add("ring-up");
}

function close() {
  clearInterval(timer);
  timer = null;
  releaseScreen();
  node?.remove();
  node = null;
  state = null;
  document.body.classList.remove("ring-up");
}

function paintFoot() {
  if (!parts.foot || !state) return;
  const screen = lock ? "screen stays on" : wantLock ? "screen may sleep — keep it awake" : "";
  const what = state.phase === "done" ? ""
    : state.paused ? "paused — tap anywhere to go on" : "tap anywhere to pause";
  parts.foot.textContent = [what, screen].filter(Boolean).join(" · ");
}

function paint() {
  if (!node || !state) return;
  const now = Date.now();
  const r = reading(state, now);
  node.dataset.phase = r.phase;
  node.classList.toggle("paused", r.paused);
  node.classList.toggle("warn", r.warn && !r.paused);

  parts.what.textContent = [modeLabel(state.plan.mode), state.plan.name].filter(Boolean).join(" · ");
  parts.skip.hidden = r.phase === "done";
  parts.stop.textContent = r.phase === "done" ? "close" : "stop";

  // Done rounds gold, the one on now in the tab's hue, the rest outlined.
  const pips = Array.from({ length: r.rounds }, (_, i) => {
    const done = i + 1 < r.n || (i + 1 === r.n && (r.phase === "rest" || r.phase === "done"));
    const now = i + 1 === r.n && r.phase === "round";
    return `<i class="${done ? "done" : now ? "now" : ""}"></i>`;
  });
  parts.pips.innerHTML = pips.join("");

  if (r.phase === "done") {
    const run = loggedThisRun;
    const worked = run.reduce((a, x) => a + x.seconds, 0);
    parts.phase.textContent = "done";
    parts.digits.textContent = String(run.length);
    parts.digits.classList.toggle("long", false);
    parts.seg.textContent = `${run.length === 1 ? "round" : "rounds"} · ${mmss(worked)} worked`;
    parts.focus.textContent = "";
    parts.holder.textContent = "";
    parts.every.textContent = "";
    parts.between.textContent = run.length
      ? "logged to today — they go up with the session you log next"
      : "nothing ran long enough to log";
    renderDone(run.length > 0);
    paintFoot();
    return;
  }
  parts.done.replaceChildren();

  parts.phase.textContent = r.phase === "ready" ? "get ready"
    : r.phase === "rest" ? `rest · round ${r.n + 1} next`
      : `round ${r.n} / ${r.rounds}`;
  const digits = mmss(r.left / 1000);
  parts.digits.textContent = digits;
  parts.digits.classList.toggle("long", digits.length > 4);

  if (r.segment) {
    parts.seg.textContent = [r.segment.name, mmss(r.segment.left / 1000)].filter(Boolean).join(" · ");
    parts.seg.dataset.index = String(r.segment.index);
  } else {
    parts.seg.textContent = "";
  }

  if (r.phase === "round") {
    parts.focus.textContent = r.focus ?? "";
    parts.holder.textContent = r.holder ? `holder: ${r.holder}` : "";
    parts.every.textContent = r.every ?? "";
    parts.between.textContent = "";
  } else {
    // The rest previews the next round, the whole minute — his answer,
    // 2026-11-18 — so whoever is holding can set it up.
    const next = r.next;
    parts.focus.textContent = next?.focus ? `next: ${next.focus}` : "";
    parts.holder.textContent = next?.holder ? `holder: ${next.holder}` : "";
    parts.every.textContent = "";
    parts.between.textContent = r.between ?? (r.phase === "ready" && state.plan.note ? state.plan.note : "");
  }
  paintFoot();
}

function renderDone(any) {
  if (parts.done.childElementCount) return;
  const log = make("button", "go commit ring-log", "log the session");
  log.addEventListener("click", (event) => {
    event.stopPropagation();
    close();
    hooks.onLog();
  });
  const shut = make("button", "go small ring-close", "close");
  shut.addEventListener("click", (event) => {
    event.stopPropagation();
    close();
    hooks.onDone();
  });
  parts.done.append(...(any ? [log, shut] : [shut]));
}

/** Take a step's result: log what finished, sound what is fresh, save, paint.
 *  Saved only when something happened -- a tap, or a phase boundary -- since
 *  the state between them is the same state, and a tick is five a second. */
function apply({ state: next, events }, { save = true } = {}) {
  const now = Date.now();
  // Draft first, clock second: a round written and then lost to a killed app
  // is re-emitted on reopen and refused by its key, never logged twice.
  for (const event of events) {
    if (event.type === "end" && event.round) {
      if (addRound(event.round, hooks.today())) loggedThisRun.push(event.round);
      hooks.onRound(event.round);
    }
  }
  state = next;
  if (save || events.length) saveClock(state);
  // Only what happened just now makes a sound. A clock catching up on ten
  // minutes in a locked pocket logs every round silently and rings once.
  const fresh = events.filter((e) => now - e.at < 1500);
  const ctx = fresh.length ? context() : null;
  for (const event of fresh) {
    const at = ctx ? ctx.currentTime + Math.max(0, (event.at - now) / 1000) : 0;
    SOUNDS[event.type]?.(at);
    buzz(event.type);
    flash(event.type);
  }
  if (state.phase === "done") releaseScreen();
  paint();
}

function step() {
  if (!state) return;
  apply(advance(state, Date.now()), { save: false });
}

function run() {
  clearInterval(timer);
  timer = setInterval(step, 200);
  step();
}

/**
 * Start a new run. Called from the start button's tap, which is what lets the
 * bell sound at all.
 *
 * `hooks.onRound(round)` fires as each round lands in the draft; `onLog` when
 * the clock is closed with "log the session"; `onDone` when it is closed any
 * other way. `today()` is the app's own date.
 */
export function openRing(plan, given) {
  hooks = { ...hooks, ...given };
  unlock();
  close();
  loggedThisRun = [];
  state = startClock(plan, Date.now());
  saveClock(state);
  build();
  holdScreen();
  run();
}

/** Reopen a clock the app was killed under, where it should be by now. */
export function resumeRing(given) {
  const held = loadClock(Date.now());
  if (!held) return false;
  hooks = { ...hooks, ...given };
  loggedThisRun = [];
  state = held;
  build();
  // No sound until a tap: iOS will not start audio outside one. The first tap
  // (a pause) unlocks it, and the bell after that rings.
  node.addEventListener("click", unlock, { once: true });
  holdScreen();
  run();
  return true;
}
