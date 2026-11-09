// A small menu that opens where you clicked, like a right-click menu.
//
// One at a time, and it owns the keyboard while it is up: j/k or the arrows
// move, Enter picks, a digit picks that row, Esc closes. Capture phase on
// `window`, so keys.js — which listens on `document` and would otherwise read
// `j` as "next item" on the card behind it — never sees a key meant for here.
//
// `show(entries)` swaps the rows in place rather than opening a second menu,
// which is how "change day…" becomes the day picker without the menu jumping.

import { el } from "./dom.js";

let open = null;

/**
 * @param {MouseEvent} event   the click that asked; a keyboard "click" has no
 *                             coordinates, so it falls back to `anchor`'s box
 * @param {Element} anchor     focus returns here when the menu closes
 * @param {Array} entries      `{ label, hint?, pick, current? }`, a `{ heading }`,
 *                             or any Node (dropped in as-is, e.g. a date input)
 */
export function openMenu(event, anchor, entries) {
  closeMenu();
  const node = el("div.popmenu", { role: "menu" });
  document.body.append(node);

  anchor?.setAttribute("aria-expanded", "true");
  const close = (refocus = true) => {
    node.remove();
    anchor?.removeAttribute("aria-expanded");
    window.removeEventListener("keydown", onKey, true);
    window.removeEventListener("pointerdown", onOutside, true);
    window.removeEventListener("resize", onAway);
    window.removeEventListener("scroll", onScroll, true);
    if (open?.node === node) open = null;
    if (refocus && anchor?.isConnected) anchor.focus({ preventScroll: true });
  };

  const rows = () => [...node.querySelectorAll("button.popmenu-item")];

  // Digits number the buttons on the screen showing, so they restart per show.
  let digit = 0;
  // Where the menu and its anchor were when it was placed, so a scroll can
  // carry the menu along with the row rather than close it.
  let pinned = null;
  const show = (list) => {
    digit = 0;
    node.replaceChildren(...list.map(build));
    place(node, event, anchor);
    pinned = {
      left: parseFloat(node.style.left),
      top: parseFloat(node.style.top),
      at: anchor?.getBoundingClientRect(),
    };
    (rows().find((b) => !b.disabled) ?? node.querySelector("input"))?.focus({ preventScroll: true });
  };

  const build = (entry) => {
    if (entry instanceof Node) return entry;
    if (entry.heading) return el("div.popmenu-head", { text: entry.heading });
    const n = ++digit;
    return el("button.popmenu-item", {
      type: "button",
      role: "menuitem",
      class: entry.current ? "current" : "",
      disabled: entry.current || null,
      onclick: (e) => {
        e.stopPropagation();
        entry.pick({ close, show });
      },
    },
      el("span.popmenu-label", { text: entry.label }),
      entry.hint ? el("span.popmenu-hint", { text: entry.hint }) : null,
      n <= 9 ? el("kbd.popmenu-key", { text: String(n) }) : null,
    );
  };

  const onKey = (e) => {
    // A date box keeps its own keys, bar the two ways out of it.
    const inInput = e.target instanceof HTMLInputElement;
    if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      close();
      return;
    }
    if (inInput && e.key !== "Tab") {
      e.stopPropagation();
      return;
    }
    // Nothing reaches the page behind while the menu is up.
    e.stopPropagation();
    const list = rows().filter((b) => !b.disabled);
    const at = list.indexOf(document.activeElement);
    const move = { ArrowDown: 1, j: 1, ArrowUp: -1, k: -1 }[e.key];
    if (move) {
      list[(at + move + list.length) % list.length]?.focus();
    } else if (e.key === "Enter" || e.key === " ") {
      if (node.contains(document.activeElement)) document.activeElement.click();
    } else if (/^[1-9]$/.test(e.key)) {
      const target = rows()[Number(e.key) - 1];
      if (target && !target.disabled) target.click();
    } else if (e.key === "Tab") {
      // Keep Tab inside: there is nothing behind a menu worth tabbing to.
      const stops = [...node.querySelectorAll("button:not(:disabled), input")];
      const i = stops.indexOf(document.activeElement);
      stops[(i + (e.shiftKey ? -1 : 1) + stops.length) % stops.length]?.focus();
    } else {
      return; // swallowed above, but its default (a typed letter) left alone
    }
    e.preventDefault();
  };

  const onOutside = (e) => {
    if (!node.contains(e.target)) close(false);
  };
  const onAway = () => close(false);
  // Not a close: nav scrolls a row into view smoothly as you step to it, so a
  // menu opened a moment later would die to the tail of that scroll. It rides
  // along with its row instead, and goes once the row is off the screen.
  const onScroll = (e) => {
    if (node.contains(e.target)) return;
    if (!anchor?.isConnected || !pinned?.at) return close(false);
    const now = anchor.getBoundingClientRect();
    if (now.bottom < 0 || now.top > window.innerHeight) return close(false);
    node.style.left = `${pinned.left + now.left - pinned.at.left}px`;
    node.style.top = `${pinned.top + now.top - pinned.at.top}px`;
  };

  window.addEventListener("keydown", onKey, true);
  window.addEventListener("pointerdown", onOutside, true);
  window.addEventListener("resize", onAway);
  window.addEventListener("scroll", onScroll, true);

  open = { node, close };
  show(entries);
  return { close, show };
}

export function closeMenu() {
  open?.close(false);
}

/** At the pointer, or under the anchor; then pulled back inside the window. */
function place(node, event, anchor) {
  const box = anchor?.getBoundingClientRect();
  const fromKeys = !event || (event.clientX === 0 && event.clientY === 0) || event.detail === 0;
  let x = fromKeys && box ? box.left + 12 : event.clientX;
  let y = fromKeys && box ? box.bottom : event.clientY;
  node.style.left = "0px";
  node.style.top = "0px";
  const { width, height } = node.getBoundingClientRect();
  const pad = 8;
  x = Math.min(x, window.innerWidth - width - pad);
  // Flip above the pointer rather than squash when there is no room below.
  if (y + height + pad > window.innerHeight) y = Math.max(pad, y - height);
  node.style.left = `${Math.max(pad, x)}px`;
  node.style.top = `${y}px`;
}
