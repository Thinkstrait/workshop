"use strict";

// The language. In German pages static/de.js comes first with the German texts; all pages and
// scripts write days and numbers with the functions here.
const german = document.documentElement.lang === "de" ? window.germanTexts ?? {} : null;

function say(text, values = {}) {
  return (german?.[text] ?? text).replace(/\{(\w+)\}/g, (_, name) => values[name] ?? "");
}

function shownDay(day) {  // from 2027-05-14
  const match = german && /^(\d{4})-(\d\d)-(\d\d)$/.exec(day);
  return match ? `${match[3]}.${match[2]}.${match[1]}` : day;
}

function plainDay(text) {
  const match = german && /^(\d{1,2})\.\s?(\d{1,2})\.\s?(\d{4})$/.exec(text.trim());
  return match ? `${match[3]}-${match[2].padStart(2, "0")}-${match[1].padStart(2, "0")}` : text.trim();
}

function shownNumber(text) {  // from 1234.5
  return german ? text.replace(".", ",") : text;
}

function plainNumber(text) {
  const both = german && /^\s*[+-]?\d{1,3}(\.\d{3})+,\d*\s*$/.test(text);
  return (both ? text.replaceAll(".", "") : text).replaceAll(",", ".").trim();
}

// For screen readers: what has happened on the page is said there.
function announce(text) {
  const place = document.getElementById("announcer");
  if (!place) return;
  place.textContent = "";
  setTimeout(() => { place.textContent = text; }, 50);
}

// What a page says when it opens (a message, or why something was refused): screen readers only say
// what appears while the page is open.
addEventListener("load", () => {
  const said = [...document.querySelectorAll("main > .error p, #messages p")].map((one) => one.textContent);
  if (said.length) setTimeout(() => announce(said.join(" ")), 200);
});

// Shift with an arrow key, for moving what has the focus: "Left", "Right", "Up", "Down"
function arrowOf(event) {
  if (!event.shiftKey || event.ctrlKey || event.altKey || event.metaKey) return "";
  return /^Arrow(Left|Right|Up|Down)$/.exec(event.key)?.[1] ?? "";
}

// Checkboxes that save at once ("locked" on the page "people", "checked" in a checklist ...).
// A refusal is shown and undone.
let boxesSaving = 0;
document.addEventListener("change", async (event) => {
  const box = event.target.closest("input[type=checkbox][data-url]");
  if (!box) return;
  const wanted = box.checked;
  let reason = "";
  box.disabled = true;
  // Pages that are opened meanwhile wait for it, see OwnChangesFirst in workshop/middleware.py.
  boxesSaving++;
  document.cookie = "saving=1; path=/; max-age=10; samesite=lax";
  try {
    const answer = await fetch(box.dataset.url, {
      method: "POST",
      keepalive: true, // goes through even when the page is left right away
      headers: { "X-CSRFToken": box.closest("[data-csrf]").dataset.csrf },
      body: new URLSearchParams({ [box.dataset.testid]: wanted ? "1" : "0" }),
    });
    if (answer.status === 422) reason = await answer.text();
    else if (answer.status !== 204) reason = say("Not saved. Please load the page again.");
  } catch {
    reason = say("Not saved: the server can't be reached.");
  }
  if (!--boxesSaving) document.cookie = "saving=; path=/; max-age=0; samesite=lax";
  box.disabled = false;
  showError(reason, box.closest("[data-csrf]"));
  if (reason) {
    box.checked = !wanted;
  } else {
    countChecked();
    // What is only there while the box is ticked, or while it isn't
    for (const part of document.querySelectorAll(`[data-when="${box.dataset.testid}"]`)) part.hidden = !wanted;
    for (const part of document.querySelectorAll(`[data-unless="${box.dataset.testid}"]`)) part.hidden = wanted;
  }
});

function countChecked() {
  const count = document.querySelector('#checklist [data-testid="check-count"]');
  if (!count) return;
  const boxes = [...document.querySelectorAll('#checklist [data-testid="checked"]')];
  // One that is still being saved doesn't count as changed yet.
  const ticked = boxes.filter((box) => box.checked !== box.disabled).length;
  count.textContent = say("{ticked} of {all}", { ticked, all: boxes.length });
}

// Everything else on the page of a task (a comment, a file ...) loads it again: don't lose
// what isn't saved in its form. The same for the entries on the page of a field, and for all
// texts on the page of a meeting.
function hasUnsavedEntries(form) {
  if (!form) return false;
  return "unsaved" in form.dataset || [...form.elements].some((field) => {
    if (field.type === "hidden" || field.type === "date") return false;
    if (field.type === "checkbox") return field.checked !== field.defaultChecked;
    if (field.options) {
      const saved = [...field.options].findIndex((option) => option.defaultSelected);
      return field.selectedIndex !== Math.max(saved, 0);
    }
    return "defaultValue" in field && field.value !== field.defaultValue;
  });
}

// A double click must not send a form twice.
document.addEventListener("submit", (event) => {
  const form = event.target;
  if (form.method !== "post") return;
  const unsaved = form.closest("main, #clock") && [...document.querySelectorAll("form[data-keep]")]
    .find((other) => other !== form && hasUnsavedEntries(other));
  const question = [unsaved?.dataset.keep, form.dataset.confirm, event.submitter?.dataset.confirm].filter(Boolean).join("\n\n");
  if (question && !confirm(question)) {
    event.preventDefault();
    return;
  }
  if (form.dataset.sent) {
    event.preventDefault();
    return;
  }
  form.dataset.sent = "1";
  setTimeout(() => delete form.dataset.sent, 3000);
});

// A notice is clicked away without loading the page again, so nothing that somebody is just writing
// is lost.
document.addEventListener("submit", async (event) => {
  const form = event.target.closest("form[data-in-place]");
  if (!form || event.defaultPrevented) return;
  event.preventDefault();
  boxesSaving++;
  document.cookie = "saving=1; path=/; max-age=10; samesite=lax";
  let done = false;
  try {
    const answer = await fetch(form.action, {
      method: "POST",
      keepalive: true,
      headers: { "X-In-Place": "1" },
      body: new URLSearchParams(new FormData(form)),
    });
    done = answer.status === 204;
  } catch {
    // It stays, and can be clicked again.
  }
  if (!--boxesSaving) document.cookie = "saving=; path=/; max-age=0; samesite=lax";
  delete form.dataset.sent;
  if (done) form.closest("[data-testid=notice]").remove();
  else showError(say("Not saved. Please try it again."), document.querySelector("main"));
});

// Days are typed as 2027-05-14. The button next to it opens the calendar of the browser.
function addCalendars(root) {
  for (const input of root.querySelectorAll('input[data-day=""]:enabled')) addCalendar(input);
}

function addCalendar(input) {
  const picker = Object.assign(document.createElement("input"), { type: "date", tabIndex: -1 });
  picker.setAttribute("aria-hidden", "true");
  if (!picker.showPicker) return;
  const button = Object.assign(document.createElement("button"), { type: "button", className: "quiet", title: say("Calendar"), textContent: "▾" });
  button.setAttribute("aria-label", say("Open the calendar"));
  button.addEventListener("click", () => {
    picker.value = plainDay(input.value);
    picker.showPicker();
  });
  if (input.dataset.quick) button.tabIndex = -1;  // in a list the next stop is the next field
  // The field keeps the focus: it is saved when it is left, and choosing a day isn't leaving it.
  button.addEventListener("mousedown", (event) => event.preventDefault());
  picker.addEventListener("change", () => {
    input.value = shownDay(picker.value);
    input.dispatchEvent(new Event("change", { bubbles: true }));
  });
  const day = Object.assign(document.createElement("span"), { className: "day-input" });
  input.replaceWith(day);
  day.append(input, button, picker);
}

addCalendars(document);

// The form of a task: with another type come its fields, and in a new task its text.

const ownFields = document.getElementById("own-fields");
if (ownFields) showTypes(ownFields);

function showTypes(box) {
  const types = JSON.parse(document.getElementById("types-setup").textContent);
  const select = box.closest("form").elements.type;
  const description = box.closest("form").elements.description;
  const others = document.importNode(document.getElementById("other-fields").content, true);
  addCalendars(others);
  // All fields, also those that aren't on the page now: what was typed in them isn't lost.
  const parts = new Map(
    [...box.querySelectorAll("[data-part]"), ...others.querySelectorAll("[data-part]")]
      .map((part) => [part.dataset.part, part]));
  let last = types[select.value];

  const show = () => {
    const type = types[select.value];
    if (!type) return;
    box.replaceChildren(...type.fields.map((key) => parts.get(key)));
    // Only as long as nobody has typed something else there.
    if (type.text !== null && description.value === last.text) description.value = type.text;
    last = type;
    calculate();
  };
  const calculate = () => {
    for (const result of box.querySelectorAll("[data-operation]")) {
      const { first, operation, second } = result.dataset;
      const [a, b] = [first, second].map((key) => {
        const input = parts.get(key)?.isConnected && parts.get(key).querySelector("input");
        return input ? millionths(input.value) : null;
      });
      const text = a === null || b === null ? "" : shownNumber(resultOf(a, operation, b));
      if (result.textContent !== text) result.textContent = text;
    }
  };
  select.addEventListener("change", show);
  box.addEventListener("input", calculate);
  show();
}

// Like read_number and Field.calculate in custom/models.py: exact, and rounded in the same way.
function millionths(text) {
  const match = /^([+-]?)(\d*)(?:\.(\d*))?$/.exec(plainNumber(text));
  if (!match || !(match[2] || match[3])) return null;
  const whole = match[2].replace(/^0+/, "");
  const part = (match[3] ?? "").replace(/0+$/, "");
  if (whole.length > 12 || part.length > 6) return null;
  const number = BigInt(whole + part.padEnd(6, "0"));
  return match[1] === "-" ? -number : number;
}

function resultOf(a, operation, b) {
  const [value, one] = operation === "times" ? [a * b, 10n ** 12n]
    : [operation === "plus" ? a + b : a - b, 10n ** 6n];
  const cents = ((value < 0n ? -value : value) * 200n + one) / (2n * one);
  const digits = String(cents).padStart(3, "0");
  return `${value < 0n && cents ? "-" : ""}${digits.slice(0, -2)}.${digits.slice(-2)}`;
}

// The form of a field shows what belongs to its kind.
const kind = document.querySelector('select[data-testid="kind"]');
if (kind) {
  const show = () => {
    for (const part of document.querySelectorAll("[data-kinds]")) {
      part.hidden = !part.dataset.kinds.split(" ").includes(kind.value);
    }
  };
  kind.addEventListener("change", show);
  show();
}

// The filter for a field offers the entries of a choice.
const filterField = document.querySelector('select[data-testid="filter-field"]');
if (filterField) {
  const value = document.querySelector('input[data-testid="filter-value"]');
  const offer = () => {
    const lists = [...document.querySelectorAll("datalist[data-for]")];
    const list = lists.find((candidate) => candidate.dataset.for === filterField.value);
    if (list) value.setAttribute("list", list.id);
    else value.removeAttribute("list");
  };
  filterField.addEventListener("change", offer);
  offer();
}

// The list of tasks

const list = document.getElementById("list");
if (list) {
  setUpList();
  quickChanges();
  picking();
}

// Each filter offers only what fits its field.
function offerInFilters(form, names) {
  const field = (name) => form.elements[name];
  for (const i of [1, 2, 3]) {
    const [column, comparison, value] = ["field", "is", "value"].map((part) => field(`${part}_${i}`));
    const offers = document.createElement("datalist");
    offers.id = `offers-${i}`;
    value.after(offers);
    const show = () => {
      const about = names.columns[column.value];
      for (const option of comparison.options) {
        const kind = names.comparisons[option.value];
        option.hidden = Boolean(about && kind && kind !== about.kind);
      }
      if (comparison.selectedOptions[0]?.hidden) comparison.value = "is";
      const inDays = ["in the next days", "more than days ago"].includes(comparison.value);
      value.placeholder = names.withoutValue.includes(comparison.value) ? say("not needed")
        : inDays ? say("number of days") : about?.kind === "day" ? say("YYYY-MM-DD") : "";
      offers.replaceChildren(...(about?.values ?? []).map((name) => new Option(name, name)));
      if (offers.children.length) value.setAttribute("list", offers.id);
      else value.removeAttribute("list");
    };
    column.addEventListener("change", show);
    comparison.addEventListener("change", show);
    show();
  }
}

function setUpList() {
  const form = document.getElementById("list-form");
  const names = JSON.parse(document.getElementById("list-names").textContent);
  offerInFilters(form, names);

  // The columns can be typed, or put together with a click on their names.
  const columns = form.elements.columns;
  const box = document.getElementById("column-names");
  const all = Object.keys(names.columns);
  const label = (name) => names.columns[name].label;
  columns.placeholder = names.standard.map(label).join(",");
  const chosen = () => {
    const parts = columns.value.split(",");
    const found = [];
    while (parts.length) {
      let size = parts.length;
      let name;
      for (; size > 0; size--) {  // a name can have a comma itself
        const text = parts.slice(0, size).join(",").trim();
        name = all.find((one) => one === text) ??
          all.find((one) => [one, label(one)].some((known) => known.toLowerCase() === text.toLowerCase()));
        if (name) break;
      }
      if (name) found.push(name);
      parts.splice(0, Math.max(size, 1));
    }
    return found.length ? found : [...names.standard];
  };
  const chips = all.map((name) => {
    const chip = Object.assign(document.createElement("button"), { type: "button", className: "quiet", textContent: label(name) });
    chip.addEventListener("click", () => {
      const now = chosen();
      columns.value = (now.includes(name) ? now.filter((one) => one !== name) : [...now, name]).map(label).join(",");
      mark();
    });
    return chip;
  });
  const mark = () => {
    const now = chosen();
    chips.forEach((chip, i) => chip.setAttribute("aria-pressed", now.includes(all[i])));
  };
  box.append(`${say("Click to add or take out:")} `, ...chips);
  box.hidden = false;
  columns.addEventListener("input", mark);
  mark();

  // What is saved as a view is what stands in the form, also if nobody has clicked "Find" yet.
  document.getElementById("view-form").addEventListener("submit", (event) => {
    event.target.elements.query.value = new URLSearchParams(new FormData(form)).toString();
  });

  // Open or closed, as this person has left it.
  const setup = document.getElementById("list-setup");
  try {
    if (localStorage.getItem("list-setup") === "closed") setup.open = false;
    setup.addEventListener("toggle", () => localStorage.setItem("list-setup", setup.open ? "open" : "closed"));
  } catch { /* the browser keeps nothing: then it's always open */ }
}

// The page “Table”: what is saved is what stands in the form, also if nobody has clicked “Show” yet.
const tableForm = document.getElementById("table-form");
if (tableForm) {
  offerInFilters(tableForm, JSON.parse(document.getElementById("list-names").textContent));
  document.getElementById("save-table-form").addEventListener("submit", (event) => {
    event.target.elements.query.value = new URLSearchParams(new FormData(tableForm)).toString();
  });
}

function showError(reason, place) {
  document.querySelector('[data-testid="error"]')?.remove();
  if (!reason) return;
  const error = document.createElement("div");
  error.className = "error";
  error.dataset.testid = "error";
  error.setAttribute("role", "alert");
  error.append(Object.assign(document.createElement("p"), { textContent: reason }));
  place.before(error);
}

// The person and the last day in a row are saved when they are chosen or left. Then the list is
// fetched again, because other tasks, sums and the order can be different now.
function quickChanges() {
  const saved = new WeakMap();  // field: the value that the server has
  const known = (input) => saved.get(input) ??
    (input.options ? [...input.options].find((option) => option.defaultSelected)?.value ?? "" : input.defaultValue);
  let saving = 0;

  const save = async (input) => {
    const row = input.closest("[data-testid=task-row]");
    const before = known(input);
    const value = input.value.trim();
    if (value === before) return;
    saved.set(input, value);
    saving++;
    let reason = "";
    try {
      const answer = await fetch(`/t/${row.dataset.number}/quick`, {
        method: "POST",
        keepalive: true,
        headers: { "X-CSRFToken": list.dataset.csrf },
        body: new URLSearchParams({ [input.dataset.quick]: value, version: row.dataset.version }),
      });
      if (answer.status === 422) reason = await answer.text();
      else if (answer.status !== 204) reason = say("Not saved. Please load the page again.");
    } catch {
      reason = say("Not saved: the server can't be reached.");
    }
    saving--;
    showError(reason, list);
    if (reason) {
      saved.set(input, before);
      if (input.value.trim() === value) input.value = before;
    } else {
      await refresh();
    }
  };

  const refresh = async () => {
    // Not while somebody is typing in another row; saving that one brings the new list.
    const active = document.activeElement?.closest?.("[data-quick]");
    if (saving || (active && active.value.trim() !== known(active))) return;
    let page;
    try {
      const answer = await fetch(list.dataset.address);
      if (!answer.ok) return;
      page = new DOMParser().parseFromString(await answer.text(), "text/html");
    } catch {
      return;  // it is saved; the list is only not fresh
    }
    const fresh = page.getElementById("list");
    const now = document.activeElement?.closest?.("[data-quick]");
    if (!fresh || saving || (now && now.value.trim() !== known(now))) return;
    const focused = list.contains(document.activeElement) ? document.activeElement : null;
    const place = focused?.dataset.testid && focused.closest("tr[data-number]") &&
      `tr[data-number="${focused.closest("tr").dataset.number}"] [data-testid="${focused.dataset.testid}"]`;
    const picked = [...list.querySelectorAll("[data-testid=pick]:checked")]
      .map((box) => box.closest("tr").dataset.number);
    list.replaceChildren(...document.importNode(fresh, true).childNodes);
    list.dataset.address = fresh.dataset.address;
    document.getElementById("messages").replaceChildren(...page.getElementById("messages").childNodes);
    addCalendars(list);
    for (const number of picked) {
      const box = list.querySelector(`tr[data-number="${number}"] [data-testid=pick]`);
      if (box) box.checked = true;
    }
    if (place) list.querySelector(place)?.focus();
    list.dispatchEvent(new Event("fresh"));
  };

  const quick = (event) => event.target.closest?.("[data-quick]");
  list.addEventListener("change", (event) => { if (quick(event)) save(quick(event)); });
  list.addEventListener("focusout", (event) => { if (quick(event)) save(quick(event)); });
  list.addEventListener("keydown", (event) => {
    const input = quick(event);
    if (!input || input.options) return;
    if (event.key === "Enter") input.blur();
    if (event.key === "Escape") {
      input.value = known(input);
      input.blur();
    }
  });
}

function picking() {
  const form = document.getElementById("change-form");
  if (!form) return;
  const boxes = () => [...list.querySelectorAll("[data-testid=pick]")];
  const count = () => {
    const picked = boxes().filter((box) => box.checked).length;
    document.getElementById("picked-count").textContent =
      !picked ? say("Change the ticked tasks:")
        : picked === 1 ? say("Change 1 ticked task:") : say("Change {picked} ticked tasks:", { picked });
    form.classList.toggle("ready", picked > 0);
    const all = document.getElementById("pick-all");
    if (all) {
      all.checked = picked > 0 && picked === boxes().length;
      all.indeterminate = picked > 0 && !all.checked;
    }
  };
  list.addEventListener("change", (event) => {
    if (event.target.id === "pick-all") {
      for (const box of boxes()) box.checked = event.target.checked;
    }
    count();
  });
  list.addEventListener("fresh", count);
  count();
}

// The roadmap has the rows with the closed milestones, or without them, ready in a template.
const showClosed = document.getElementById("show-closed");
if (showClosed) {
  showClosed.addEventListener("change", () => {
    const rows = document.getElementById("milestone-rows");
    const other = document.getElementById("other-rows").content;
    const now = [...rows.childNodes];
    rows.replaceChildren(...other.childNodes);
    other.replaceChildren(...now);
    history.replaceState(null, "", showClosed.checked ? "?closed=1" : location.pathname);
  });
}

// The budget of a project, alone or with the projects inside it, is ready in the same way.
const withInside = document.getElementById("with-inside");
if (withInside) {
  withInside.addEventListener("change", () => {
    const shown = document.getElementById("overview");
    const other = document.getElementById("other-overview").content;
    const now = [...shown.childNodes];
    shown.replaceChildren(...other.childNodes);
    other.replaceChildren(...now);
    history.replaceState(null, "", withInside.checked ? "?with_inside=1" : location.pathname);
  });
}

// The proposal for an invoice: the sums are those of the lines that are ticked. The tax is rounded
// like in workshop/amounts.py.
const invoiceForm = document.getElementById("invoice-form");
if (invoiceForm) {
  const show = (cents) => {
    const digits = String(cents).padStart(3, "0");
    const whole = digits.slice(0, -2);
    return german ? `${whole.replace(/\B(?=(\d{3})+$)/g, ".")},${digits.slice(-2)}` : `${whole}.${digits.slice(-2)}`;
  };
  const put = (name, cents) => {
    invoiceForm.querySelector(`[data-testid="${name}"]`).textContent = show(cents);
  };
  const addUp = () => {
    let net = 0n;
    for (const row of invoiceForm.querySelectorAll("[data-cents]")) {
      if (row.querySelector("[data-testid=use]").checked) net += BigInt(row.dataset.cents);
    }
    const tax = (2n * net * BigInt(invoiceForm.dataset.tax) + 10000n) / 20000n;
    put("net", net);
    put("tax-sum", tax);
    put("total", net + tax);
  };
  invoiceForm.addEventListener("change", addUp);
  addUp();
}

// The page of the board: every row knows its place in both orders.
const worstFirst = document.getElementById("worst-first");
if (worstFirst && document.getElementById("portfolio")) {
  worstFirst.addEventListener("change", () => {
    const name = worstFirst.checked ? "worst" : "place";
    const body = document.getElementById("portfolio");
    body.append(...[...body.rows].sort((a, b) => a.dataset[name] - b.dataset[name]));
    history.replaceState(null, "", worstFirst.checked ? "?worst=1" : location.pathname);
  });
}

document.getElementById("print")?.addEventListener("click", () => print());

// The minutes of a meeting: Enter in the fields of an entry adds it, instead of the first button.
document.addEventListener("keydown", (event) => {
  const fields = event.key === "Enter" && event.target.matches("input") && event.target.closest(".new-entry");
  if (!fields) return;
  event.preventDefault();
  fields.closest("form").requestSubmit(fields.querySelector("[data-testid=add-entry]"));
});

// The running clock on top of the page: how much it would be if it was stopped now.
const clockTime = document.getElementById("clock-time");
if (clockTime) {
  const begin = performance.now() - Number(clockTime.dataset.seconds) * 1000;
  const since = clockTime.textContent;
  const tick = () => {
    clockTime.textContent = `${hoursText(Math.max(Math.ceil((performance.now() - begin) / 60000), 1))} (${since})`;
  };
  tick();
  setInterval(tick, 5000);
}

function hoursText(minutes) {
  return `${Math.floor(minutes / 60)}:${String(minutes % 60).padStart(2, "0")}`;
}

// The week sheet: the sums follow while somebody is typing.
const weekForm = document.getElementById("week-form");
if (weekForm) {
  // Like read_minutes in hours/amounts.py; what can't be understood counts as nothing here.
  const minutesIn = (text) => {
    text = text.trim().toLowerCase();
    let match = /^(\d{1,6}):([0-5]\d)$/.exec(text);
    if (match) return Number(match[1]) * 60 + Number(match[2]);
    match = /^(\d{1,8})\s*m(?:in)?$/.exec(text);
    if (match) return Number(match[1]);
    match = /^(\d{0,6}(?:[.,]\d{0,12})?)\s*h?$/.exec(german ? text.replace(/^(\d{1,3})\.(\d{3},)/, "$1$2") : text);
    return match && /\d/.test(match[1]) ? Math.round(Number(match[1].replace(",", ".")) * 60) : 0;
  };
  const cells = [...weekForm.querySelectorAll("[data-testid=cell]")];
  const sum = (some) => some.reduce((total, cell) => total + minutesIn(cell.value), 0);
  const put = (place, minutes) => { place.textContent = hoursText(minutes); };
  const addUp = (changed) => {
    const row = changed.closest("tr");
    const day = changed.dataset.day;
    put(row.querySelector("[data-testid=row-sum]"), sum(cells.filter((cell) => row.contains(cell))));
    put(weekForm.querySelector(`[data-testid=day-sum][data-day="${day}"]`),
      sum(cells.filter((cell) => cell.dataset.day === day)));
    put(weekForm.querySelector("[data-testid=week-sum]"), sum(cells));
  };
  weekForm.addEventListener("input", (event) => {
    if (cells.includes(event.target)) addUp(event.target);
  });
  if ("unsaved" in weekForm.dataset) cells.forEach(addUp);  // something was refused
  weekForm.addEventListener("keydown", (event) => {
    if (event.key !== "Enter" || !event.target.matches("input")) return;
    // Otherwise the browser takes the first button of the form.
    event.preventDefault();
    const adds = event.target.matches("[data-testid=task-number]");
    weekForm.requestSubmit(weekForm.querySelector(`[data-testid=${adds ? "add-row" : "save"}]`));
  });
}
