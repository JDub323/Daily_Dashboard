// A tap that a scroll cannot become: the guard every list row and chip on
// this screen wears. Imports nothing, so the shell rule holds trivially.

/**
 * A tap that a scroll cannot become.
 *
 * The todo rows are the first controls in this app where a mis-hit costs
 * something you have to go and undo, and they are also the first ones in a list
 * long enough to need scrolling — which is the combination that produces the
 * complaint. A finger that starts on a row and drags to scroll fires `click` on
 * that row in Safari more often than it should, and a "sloppy tap" that moves
 * eight pixels fires it everywhere.
 *
 * So the row's own `click` is gated on the gesture having been a tap: a pointer
 * that moved more than `SLOP` or was cancelled by the scroller taking the
 * gesture over does not count. `pointercancel` is the important half — on a
 * touchscreen the browser hands the gesture to the scroller and stops sending
 * moves, so distance alone would not notice.
 *
 * `click` and not `pointerup`, deliberately: `click` is what a keyboard and a
 * screen reader produce, and neither of those sends a pointer event at all —
 * `down` stays null for them and the guard passes.
 */
const SLOP = 10;

export function safeTap(onTap) {
  let down = null;
  let dragged = false;
  return {
    onpointerdown: (e) => { down = [e.clientX, e.clientY]; dragged = false; },
    onpointermove: (e) => {
      if (!down) return;
      if (Math.hypot(e.clientX - down[0], e.clientY - down[1]) > SLOP) dragged = true;
    },
    onpointercancel: () => { dragged = true; },
    onclick: (e) => {
      const missed = dragged;
      down = null;
      dragged = false;
      if (!missed) onTap(e);
    },
  };
}
