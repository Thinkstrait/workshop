"use strict";

// The calendar. A task that is dropped on another day is put there at once and sent to the server,
// which answers with the page as it is then; that one replaces what is here. So a task that can't
// be moved goes back by itself. Uses showError from app.js.

const DAY = 24 * 60 * 60 * 1000;
const NEAR = 5;  // pixels; with less than that it was a click
const calendar = () => document.getElementById("calendar");
const moves = {
  pending: 0,  // sent and not answered yet
  line: Promise.resolve(),  // until the last of them is answered
  page: null,  // the newest answer that isn't shown yet
};
const leaving = new Promise((leave) => addEventListener("beforeunload", leave));
let held = null;  // {entry, x, y, ghost, over} from pressing the button on
let dropped = false;  // just now, so the click that follows doesn't count

function show() {
  if (!moves.page || moves.pending || held) return;
  const page = moves.page;
  moves.page = null;
  const task = calendar().contains(document.activeElement) && document.activeElement.dataset.task;
  calendar().replaceWith(document.importNode(page.getElementById("calendar"), true));
  if (task) calendar().querySelector(`.entry[data-task="${task}"]`)?.focus({ preventScroll: true });
  document.getElementById("messages").replaceChildren(...page.getElementById("messages").childNodes);
}

// keys: it was moved with an arrow key. The server then goes on over free days.
async function send(entry, by, undo, keys = false) {
  const { address, csrf } = calendar().dataset;
  const entries = { number: entry.dataset.task, version: entry.dataset.version, by, keys: keys ? 1 : 0 };
  moves.pending++;
  // Tells the server to finish this first if another page is opened meanwhile, see
  // workshop/middleware.py.
  document.cookie = "saving=1; path=/; max-age=10; samesite=lax";
  showError("");
  const before = moves.line;
  let answered;
  moves.line = new Promise((done) => { answered = done; });
  await Promise.race([before, leaving]);
  let page = null;
  let reason;
  try {
    const answer = await fetch(address, {
      method: "POST",
      keepalive: true,  // goes through even when the page is left right away
      headers: { "X-CSRFToken": csrf },
      body: new URLSearchParams(entries),
    });
    page = new DOMParser().parseFromString(await answer.text(), "text/html");
    reason = [...page.querySelectorAll('[data-testid="error"] p')]
      .map((sentence) => sentence.textContent).join(" ");
    if (!page.getElementById("calendar")) {
      page = null;
      reason ||= say("Not saved. Please load the page again.");
    }
  } catch {
    reason = say("Not saved: the server can't be reached.");
  }
  answered();
  if (!--moves.pending) document.cookie = "saving=; path=/; max-age=0; samesite=lax";
  if (page) moves.page = page;
  else undo();
  show();
  if (reason) showError(reason, calendar());
  return !reason;
}

// Shift with an arrow key moves the task that has the focus: by a day, or up and down by a week.
document.addEventListener("keydown", async (event) => {
  const entry = event.target.closest?.(".entry[data-movable]");
  const by = { Left: -1, Right: 1, Up: -7, Down: 7 }[arrowOf(event)];
  if (!entry || !by || held) return;
  event.preventDefault();
  if (!await send(entry, by, () => {}, true) || moves.pending) return;
  const now = calendar().querySelector(`.entry[data-task="${entry.dataset.task}"]`);
  if (now) announce(now.title);
});

function mark(day) {
  if (held.over === day) return;
  held.over?.classList.remove("over");
  day?.classList.add("over");
  held.over = day;
}

function follow(event) {
  if (!held.ghost) {
    if (Math.hypot(event.clientX - held.x, event.clientY - held.y) < NEAR) return;
    held.ghost = held.entry.cloneNode(true);
    held.ghost.removeAttribute("data-testid");
    held.ghost.classList.add("ghost");
    held.ghost.style.width = `${held.entry.offsetWidth}px`;
    document.body.append(held.ghost);
    document.body.classList.add("dragging");
    held.entry.classList.add("lifted");
  }
  held.ghost.style.transform = `translate(${event.clientX + 8}px, ${event.clientY + 8}px)`;
  mark(document.elementFromPoint(event.clientX, event.clientY)?.closest(".day-box[data-day]") ?? null);
}

function letGo() {
  const last = held;
  mark(null);
  last.ghost?.remove();
  last.entry.classList.remove("lifted");
  document.body.classList.remove("dragging");
  held = null;
  return last;
}

document.addEventListener("mousedown", (event) => {
  dropped = false;
  if (held || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey) return;
  const entry = event.target.closest?.(".entry[data-movable]");
  if (entry) held = { entry, x: event.clientX, y: event.clientY, ghost: null, over: null };
});

document.addEventListener("mousemove", (event) => {
  if (!held) return;
  if (event.buttons & 1) {
    follow(event);
    event.preventDefault();
  } else {  // it was let go somewhere outside
    letGo();
    show();
  }
});

document.addEventListener("mouseup", (event) => {
  if (!held || event.button !== 0) return;
  follow(event);
  const day = held.over;
  const { entry, ghost } = letGo();
  if (ghost) {
    dropped = true;
    setTimeout(() => { dropped = false; });
  }
  const from = entry.closest("[data-day]");
  if (!day || day === from) {
    show();
    return;
  }
  const next = entry.nextSibling;
  day.append(entry);
  entry.classList.add("saving");
  const by = Math.round((Date.parse(day.dataset.day) - Date.parse(from.dataset.day)) / DAY);
  send(entry, by, () => {
    entry.classList.remove("saving");
    from.insertBefore(entry, next);
  });
});

// Letting go over an entry doesn't open it.
document.addEventListener("click", (event) => {
  if (!dropped || !event.detail) return;
  dropped = false;
  event.preventDefault();
  event.stopPropagation();
}, { capture: true });

document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape" || !held) return;
  letGo();
  show();
});

// The browser would drag the address of the link.
document.addEventListener("dragstart", (event) => {
  if (event.target.closest?.(".entry")) event.preventDefault();
});
