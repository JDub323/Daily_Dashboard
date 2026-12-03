// The plate sheet.
//
// What a plate is made of, and the place to correct it: each item with its
// grams and macros and where they came from. Opened from the card's numbers
// line, or by tapping a meal in the list. A correction is `typed`, goes through
// the queue like a meal, and changes every meal of that plate — his choice:
// history follows the plate.
//
// Kept out of `app.js` the way `boxing.js` is: drawn with the controls
// `app.js` hands over in `ctx` -- `{ el, draw, toast, send, mealMenu }`.

import { mealItem, mealName } from "../app/logs.js";
import { itemLine, macroLine, numberIn } from "./plates.js";
import { count } from "./tally.js";

/** `{ slug, edit }` while the sheet is up: `edit` is the item being changed,
 *  `""` for a new one, null for none. */
let plateSheet = null;

/** Whether the sheet has the eat screen to itself. */
export const plateOpen = () => plateSheet !== null;

export function openPlate(ctx, slug) {
  plateSheet = { slug, edit: null };
  count("eat.plate");
  ctx.draw();
}

const SOURCE_WORDS = { estimate: "est", label: "label", typed: "yours" };

export function plateScreen(ctx) {
  const { el, draw, mealMenu } = ctx;
  const all = mealMenu();
  const { slug } = plateSheet;
  const plate = mealItem(all, slug);
  const items = plate?.items ?? [];
  const parent = plate?.parent ?? (slug.includes(".") ? slug.split(".")[0] : null);
  const note = plate?.borrowed
    ? `these are ${mealName(all, parent)}'s — a change here makes this plate its own`
    : items.length
      ? "est = a guess · label = off the package · yours = you typed it"
      : "no numbers yet — add what is on it, or let the batch estimate it";
  const row = (item) => plateSheet.edit === item.name
    ? el("li.plate-item.editing", null, itemForm(ctx, slug, item))
    : el("li.plate-item", null,
        el("span.plate-name", { text: item.name }),
        el("span.plate-nums", {
          text: `${itemLine(item)} · ${SOURCE_WORDS[item.source] ?? item.source}`
            + (item.confidence != null ? ` ${Math.round(item.confidence * 100)}%` : ""),
        }),
        el("button.just-act", {
          text: "edit",
          onclick: () => { plateSheet.edit = item.name; draw(); },
        }));
  const sum = macroLine(plate?.macros ?? null);
  return [
    el("button.menu-crumb", {
      text: `‹ ${mealName(all, slug)}`,
      onclick: () => { plateSheet = null; draw(); },
    }),
    el("p.plate-note", { text: note }),
    items.length ? el("ul.plate-items", null, ...items.map(row)) : null,
    plateSheet.edit === ""
      ? itemForm(ctx, slug, null)
      : el("button.opt.plate-add", {
          text: "+ item",
          onclick: () => { plateSheet.edit = ""; draw(); },
        }),
    sum ? el("p.plate-total", { text: `plate ${sum}` }) : null,
  ];
}

/** The boxes for one item. Grams changed alone scales the macros with it —
 *  the commonest correction is "it was more chicken than that". */
function itemForm(ctx, slug, item) {
  const { el, draw, toast, send } = ctx;
  const box = (name, value, label, mode = "decimal") => el("label.plate-field", null,
    el("span", { text: label }),
    el("input.amount", {
      type: "text",
      inputmode: mode,
      value: value == null ? "" : mode === "text" ? String(value) : String(Math.round(value * 10) / 10),
      "data-field": name,
      autocomplete: "off",
      ...(mode === "text" ? { maxlength: 48, autocapitalize: "none" } : {}),
    }));
  const fields = [
    box("name", item?.name ?? null, "item", "text"),
    box("grams", item?.grams, "g"),
    box("kcal", item?.kcal, "kcal"),
    box("protein", item?.protein, "protein"),
    box("carbs", item?.carbs, "carbs"),
    box("fat", item?.fat, "fat"),
  ];
  const form = el("div.plate-form", null, ...fields);
  const read = (name) => form.querySelector(`[data-field="${name}"]`).value;
  const LIMITS = { grams: 5000, kcal: 5000, protein: 500, carbs: 1000, fat: 500 };
  const save = () => {
    const name = read("name").trim();
    const nums = Object.fromEntries(
      Object.entries(LIMITS).map(([key, max]) => [key, numberIn(read(key), max)]));
    const bad = !name || Object.values(nums).some((value) => value === undefined);
    form.classList.toggle("bad", bad);
    if (bad) return toast("a name, and numbers only");
    if (nums.grams === 0) nums.grams = null;
    // Grams changed and nothing else: the macros follow the grams.
    const untouched = ["kcal", "protein", "carbs", "fat"]
      .every((key) => nums[key] === (item?.[key] == null ? null : Math.round(item[key] * 10) / 10));
    if (item?.grams && nums.grams && nums.grams !== Math.round(item.grams * 10) / 10 && untouched) {
      const scale = nums.grams / item.grams;
      for (const key of ["kcal", "protein", "carbs", "fat"]) {
        if (item[key] != null) nums[key] = Math.round(item[key] * scale * 10) / 10;
      }
    }
    send("/api/plate/item", {
      plate: slug,
      name,
      was: item && item.name !== name ? item.name : null,
      ...nums,
    }, "plate");
    plateSheet.edit = null;
    draw();
  };
  const remove = () => {
    send("/api/plate/item/delete", { plate: slug, name: item.name }, "plate");
    plateSheet.edit = null;
    draw();
  };
  return el("div.plate-edit", null,
    form,
    el("div.row", null,
      el("button.go.small", { text: "save", onclick: save }),
      item ? el("button.go.small", { text: "delete", onclick: remove }) : null,
      el("button.go.small", { text: "cancel", onclick: () => { plateSheet.edit = null; draw(); } }),
    ),
  );
}
