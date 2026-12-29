"use strict";

// The timelines. A bar that is let go is sent to the server at once, which answers with the page of
// the timeline as it is then; that one replaces what is here. So a refused bar goes back by itself.
// Uses showError from app.js.

const DAY = 24 * 60 * 60 * 1000;
let line = document.getElementById("timeline");
const moves = {
  pending: 0,  // sent and not answered yet
  line: Promise.resolve(),  // until the last of them is answered
  held: null,  // the bar that the mouse holds
  page: null,  // the newest answer that isn't shown yet
};
const leaving = new Promise((leave) => addEventListener("beforeunload", leave));

const pane = () => line.querySelector(".tl-pane");
const width = () => Number(line.dataset.dayWidth);

function setUp(left) {
  const [box, head] = [pane(), line.querySelector(".tl-head")];
  box.addEventListener("scroll", () => { head.scrollLeft = box.scrollLeft; });
  box.scrollLeft = left;
  head.scrollLeft = box.scrollLeft;
}

// Today, if there is something to see around it; otherwise where the first bar begins.
function whereToLook() {
  const bars = [...line.querySelectorAll(".bar")];
  if (!bars.length) return 0;
  const first = Math.min(...bars.map((bar) => bar.offsetLeft));
  const last = Math.max(...bars.map((bar) => bar.offsetLeft + bar.offsetWidth));
  const today = Number(line.dataset.today ?? -1);
  let wanted = first - 2 * width();
  if (today > first && today < last) wanted = today - pane().clientWidth / 4;
  else if (today >= 0 && today <= first && first - today < pane().clientWidth / 3) {
    wanted = today - 2 * width();
  }
  return Math.max(wanted, 0);
}

if (line) {
  setUp(whereToLook());
  if ("movable" in line.dataset) {
    dragging();
    byKeyboard();
  }
}

function show() {
  if (!moves.page || moves.pending || moves.held) return;
  const page = moves.page;
  moves.page = null;
  const [now, fresh] = [document, page].map((one) => one.getElementById("timeline-page"));
  const before = line;
  const left = pane().scrollLeft;
  const typed = now.querySelector("[data-testid=plan-name]")?.value ?? "";
  const focused = placeOfFocus(now);
  now.replaceWith(document.importNode(fresh, true));
  line = document.getElementById("timeline");
  // The first day at the left can be another one now; what is seen doesn't jump.
  const days = (Date.parse(before.dataset.first) - Date.parse(line.dataset.first)) / DAY;
  setUp(left + days * width());
  const name = document.querySelector("[data-testid=plan-name]");
  if (name) name.value = typed;
  if (focused) document.querySelector(focused)?.focus({ preventScroll: true });
  document.getElementById("messages").replaceChildren(...page.getElementById("messages").childNodes);
}

// How to find what has the focus again after the page was replaced
function placeOfFocus(page) {
  const active = document.activeElement;
  if (!active || !page.contains(active)) return "";
  const bar = active.closest(".bar, [data-testid=line-row], [data-testid=undated-row]");
  const own = active.dataset.testid ? `[data-testid="${active.dataset.testid}"]` : "";
  if (!bar) return own;
  const whole = `[data-testid="${bar.dataset.testid}"][data-task="${bar.dataset.task}"]`;
  return bar === active ? whole : `${whole} ${own}`;
}

// keys: it was moved with an arrow key. The server then goes on over free days.
async function send(bar, by, pull, undo, keys = false) {
  const address = line.dataset.address;
  const csrf = line.dataset.csrf;
  const entries = { number: bar.dataset.task, version: bar.dataset.version, by, pull: pull ? 1 : 0, keys: keys ? 1 : 0 };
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
    if (!page.getElementById("timeline")) {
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
  if (reason) showError(reason, document.getElementById("timeline-page"));
  return !reason;
}

// Shift with Left or Right moves the bar that has the focus by a day, or its end if that has the
// focus. The way is only shown when the server has answered, because free days are left out.
function byKeyboard() {
  document.addEventListener("keydown", async (event) => {
    const arrow = arrowOf(event);
    const bar = event.target.closest?.(".bar");
    if (!arrow || !bar || !line.contains(bar)) return;
    event.preventDefault();  // no text is marked
    if (moves.held || arrow === "Up" || arrow === "Down") return;
    const pull = Boolean(event.target.closest(".pull"));
    const by = arrow === "Left" ? -1 : 1;
    if (!await send(bar, by, pull, () => {}, true) || moves.pending) return;
    const now = line.querySelector(`.bar[data-task="${bar.dataset.task}"]`);
    if (now) announce(now.getAttribute("aria-label"));
  });
}

function dragging() {
  let start = null;  // {bar, pull, x, left, width, scroll, by, note} from pressing the button on

  const dayAfter = (day, days) => {
    const date = new Date(Date.parse(day) + days * DAY);
    return Number.isNaN(date.getTime()) ? "" : date.toISOString().slice(0, 10);
  };

  const follow = (x) => {
    const { bar, pull } = start;
    start.by = Math.round((x - start.x + pane().scrollLeft - start.scroll) / width());
    const way = start.by * width();
    if (pull) bar.style.width = `${Math.max(start.width + way, 4)}px`;
    else bar.style.left = `${start.left + way}px`;
    const { start: first, end: last } = bar.dataset;
    start.note.textContent = pull ? say("until {day}", { day: shownDay(dayAfter(last, start.by)) })
      : say("from {day}", { day: shownDay(dayAfter(first, start.by)) });
  };

  const put = ({ bar, left, width: before }) => {
    bar.style.left = `${left}px`;
    bar.style.width = `${before}px`;
    bar.classList.remove("saving");
  };

  const letGo = () => {
    const last = start;
    last.note.remove();
    last.bar.classList.remove("moving");
    document.body.classList.remove("moving-bar");
    start = moves.held = null;
    return last;
  };

  const cancel = () => {
    put(letGo());
    show();
  };

  document.addEventListener("mousedown", (event) => {
    if (start || event.button !== 0) return;
    const bar = event.target.closest?.(".bar");
    if (!bar || !line.contains(bar)) return;
    event.preventDefault();  // no text is marked
    const note = Object.assign(document.createElement("div"), { className: "tl-note" });
    note.classList.toggle("below", bar.offsetTop === 0);
    start = {
      bar,
      note,
      pull: Boolean(event.target.closest(".pull")),
      x: event.clientX,
      left: bar.offsetLeft,
      width: bar.offsetWidth,
      scroll: pane().scrollLeft,
      by: 0,
    };
    moves.held = bar;
    bar.classList.add("moving");
    bar.append(note);
    document.body.classList.add("moving-bar");
    follow(event.clientX);
  });

  document.addEventListener("mousemove", (event) => {
    if (!start) return;
    if (!(event.buttons & 1)) cancel();  // it was let go somewhere outside
    else follow(event.clientX);
  });

  document.addEventListener("mouseup", (event) => {
    if (!start || event.button !== 0) return;
    follow(event.clientX);
    if (!start.by) {
      cancel();
      return;
    }
    const last = letGo();
    last.bar.classList.add("saving");
    send(last.bar, last.by, last.pull, () => put(last));
  });

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && start) cancel();
  });
}
