// Restart the server from the dashboard: the statusline's `restart` segment
// and `R`, sharing one arm.
//
// Static files reload from disk but Python and migrations do not, so after
// backend work the server has to be restarted -- which used to mean finding
// the WSL window. This asks the server to re-exec itself (see `/api/restart`).
//
// Two presses, because one is a stray click away from a dropped editor socket
// and a minute of "cannot reach the dashboard". The first arms it and says so
// in the segment; a second inside ARM_MS goes. No modal: the confirmation is
// where your eye already is.
//
// Then it waits for a *different* process to answer `/api/boot` before
// reloading. "It answered" is not enough -- the old server answers too, for
// the moment between replying and letting go of the port.

import * as api from "./api.js";
import { $ } from "./dom.js";
import { toast } from "./ui.js";

const ARM_MS = 3000;
const POLL_MS = 500;
const GIVE_UP_MS = 60_000;
/** Survives the reload, so the page that comes back skips the title screen. */
const FLAG = "sharpness.restarted";

let armedUntil = 0;
let disarmTimer = null;
let busy = false;

function show(text, state = "") {
  const seg = $("#st-restart");
  seg.textContent = text;
  seg.dataset.state = state;
}

function disarm() {
  armedUntil = 0;
  clearTimeout(disarmTimer);
  if (!busy) show("restart");
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/** One press: arm, or -- if already armed -- restart. */
export function pressRestart() {
  if (busy) return;
  if (Date.now() < armedUntil) {
    disarm();
    restart();
    return;
  }
  armedUntil = Date.now() + ARM_MS;
  show("restart? press again", "armed");
  clearTimeout(disarmTimer);
  disarmTimer = setTimeout(disarm, ARM_MS);
}

async function restart() {
  busy = true;
  show("restarting…", "busy");
  let before;
  try {
    ({ boot: before } = await api.postRaw("/api/restart"));
  } catch (error) {
    busy = false;
    show("restart");
    toast(`restart refused: ${error.message}`);
    return;
  }
  const deadline = Date.now() + GIVE_UP_MS;
  while (Date.now() < deadline) {
    await sleep(POLL_MS);
    try {
      const { boot } = await api.get("/api/boot");
      if (boot !== before) {
        try {
          sessionStorage.setItem(FLAG, "1");
        } catch {
          /* no storage: the reload just shows the title screen */
        }
        location.reload();
        return;
      }
    } catch {
      /* between processes -- nothing is listening yet */
    }
  }
  busy = false;
  show("restart");
  toast("the server did not come back within a minute — see dashboard.log");
}

/** Did this page load come from a restart? Read once, at boot. */
export function justRestarted() {
  try {
    const flag = sessionStorage.getItem(FLAG);
    sessionStorage.removeItem(FLAG);
    return flag === "1";
  } catch {
    return false;
  }
}

export function initRestart() {
  $("#st-restart").addEventListener("click", pressRestart);
}
