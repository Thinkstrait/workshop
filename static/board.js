"use strict";

// A board. Whatever is done here is sent to the server, which answers with the page of the board
// as it is then, and what is different there is changed here. A dropped card is put in its new
// place before the answer is there; if it isn't allowed, the answer brings it back. Uses showError
// from app.js.

const board = document.getElementById("board");
const saves = {
  pending: 0,  // what was done and isn't answered yet
  line: Promise.resolve(),  // until the last of them is answered
  answer: null,  // the newest page that isn't shown yet
  holding: false,  // a card, with the mouse
};
const leaving = new Promise((leave) => addEventListener("beforeunload", leave));
if (board) {
  boardForms();
  if ("movable" in board.dataset) {
    dragging();
    byKeyboard();
  }
}

// undo: what to do if there is no board in the answer. Returns whether it was accepted.
async function send(address, entries, undo) {
  saves.pending++;
  // Tells the server to finish this first if another page is opened meanwhile, see
  // workshop/middleware.py.
  document.cookie = "saving=1; path=/; max-age=10; samesite=lax";
  showError("");
  // One after the other, in the order in which it was done. But when the page is left, there is no
  // time to wait.
  const before = saves.line;
  let answered;
  saves.line = new Promise((done) => { answered = done; });
  await Promise.race([before, leaving]);
  let page, reason;
  try {
    const answer = await fetch(address, {
      method: "POST",
      keepalive: true,  // goes through even when the page is left right away
      headers: { "X-CSRFToken": board.dataset.csrf },
      body: new URLSearchParams(entries),
    });
    page = new DOMParser().parseFromString(await answer.text(), "text/html");
    reason = [...page.querySelectorAll('[data-testid="error"] p')]
      .map((sentence) => sentence.textContent).join(" ");
    if (!page.getElementById("board")) {
      page = null;
      reason ||= say("Not saved. Please load the page again.");
    }
  } catch {
    reason = say("Not saved: the server can't be reached.");
  }
  answered();
  if (!--saves.pending) document.cookie = "saving=; path=/; max-age=0; samesite=lax";
  if (page) saves.answer = page;
  else undo?.();
  show();
  if (reason) showError(reason, board);
  return !reason;
}

// Not while a card is being dragged, or when something newer is on its way to the server.
function show() {
  const page = saves.answer;
  if (!page || saves.pending || saves.holding) return;
  saves.answer = null;
  const cards = new Map([...board.querySelectorAll(".ticket")].map((card) => [keyOf(card), card]));
  const active = document.activeElement;
  update(board, page.getElementById("board"), cards);
  // A card that was put somewhere else has lost it.
  if (board.contains(active) && document.activeElement !== active) active.focus({ preventScroll: true });
  document.getElementById("messages").replaceChildren(...page.getElementById("messages").childNodes);
}

function keyOf(node) {
  if (node.nodeType !== Node.ELEMENT_NODE) return null;
  if (node.matches(".ticket")) return `card ${node.dataset.number}`;
  if (node.matches(".lane")) return `lane ${node.dataset.key}`;
  return node.matches(".column") ? `column ${node.dataset.status}` : null;
}

// Makes the element the same as the fresh one. What is the same already isn't touched, so nothing
// jumps, and what somebody is typing stays. cards: all that are on the board, by their keys.
function update(now, fresh, cards) {
  if (now.isEqualNode(fresh)) return;
  if (now.nodeType !== Node.ELEMENT_NODE) {
    now.nodeValue = fresh.nodeValue;
    return;
  }
  const untouched = now.matches("input") && now.value === now.defaultValue;
  for (const { name } of [...now.attributes]) if (!fresh.hasAttribute(name)) now.removeAttribute(name);
  for (const { name, value } of fresh.attributes) {
    if (now.getAttribute(name) !== value) now.setAttribute(name, value);
  }
  if (untouched) now.value = now.defaultValue;

  const others = [...now.childNodes];
  let place = now.firstChild;
  for (const child of fresh.childNodes) {
    const key = keyOf(child);
    let node = key && cards.get(key);
    if (!node) {
      const i = others.findIndex((other) => other.nodeName === child.nodeName && keyOf(other) === key);
      if (i >= 0) [node] = others.splice(i, 1);
    }
    if (node) update(node, child, cards);
    else node = document.importNode(child, true);
    if (node === place) place = place.nextSibling;
    else now.insertBefore(node, place);
  }
  while (place) {
    const next = place.nextSibling;
    place.remove();
    place = next;
  }
}

// New cards and limits
function boardForms() {
  let adding = 0;
  document.addEventListener("submit", async (event) => {
    const form = event.target;
    if (!board.contains(form) || event.defaultPrevented) return;
    event.preventDefault();
    delete form.dataset.sent;  // another one can follow at once
    const input = form.querySelector("input:not([type=hidden])");
    const entries = [...new FormData(form)];
    if (!form.matches(".add-card")) {
      if (await send(form.action, entries)) input.value = input.defaultValue;
      return;
    }
    const title = input.value;
    if (adding && !title.trim()) return;  // Enter was pressed twice
    input.value = "";
    input.focus({ preventScroll: true });  // for the next one
    adding++;
    const added = await send(form.action, entries);
    adding--;
    if (!added && !input.value) input.value = title;
  });
}

// Puts the card there and tells the server.
function drop(card, { column, before }) {
  const [parent, next] = [card.parentNode, card.nextSibling];
  column.querySelector(".cards").insertBefore(card, before);
  card.classList.add("saving");
  return send(`${board.dataset.address}/move`, {
    number: card.dataset.number,
    version: card.dataset.version,
    status: column.dataset.status,
    lanes: board.dataset.lanes,
    lane: column.closest(".lane")?.dataset.key ?? "",
    before: before?.dataset.number ?? "",
  }, () => {
    card.classList.remove("saving");
    parent.insertBefore(card, next?.parentNode === parent ? next : null);
  });
}

// Shift with an arrow key moves the card that has the focus: Left or Right to the next column of
// its lane, at the same height; Up or Down within the column.
function byKeyboard() {
  const cardsOf = (column) => [...column.querySelectorAll(".ticket")];
  const targetOf = (card, arrow) => {
    const column = card.closest(".column");
    const cards = cardsOf(column);
    const i = cards.indexOf(card);
    if (arrow === "Up") return i > 0 ? { column, before: cards[i - 1] } : null;
    if (arrow === "Down") return i < cards.length - 1 ? { column, before: cards[i + 2] ?? null } : null;
    const columns = [...column.parentNode.querySelectorAll(".column")];
    const other = columns[columns.indexOf(column) + (arrow === "Left" ? -1 : 1)];
    return other ? { column: other, before: cardsOf(other)[i] ?? null } : null;
  };

  document.addEventListener("keydown", async (event) => {
    const arrow = arrowOf(event);
    const card = arrow && event.target.closest?.(".ticket");
    if (!card || !board.contains(card) || saves.holding) return;
    event.preventDefault();
    const target = targetOf(card, arrow);
    if (!target) return;
    const active = document.activeElement;
    const saved = drop(card, target);
    active.focus();
    card.scrollIntoView({ block: "nearest", inline: "nearest" });
    if (!await saved || saves.pending) return;
    const cards = cardsOf(card.closest(".column"));
    announce(say("{title}: {column}, place {place} of {all}", {
      title: card.querySelector(".ticket-title").textContent,
      column: card.closest(".column").getAttribute("aria-label"),
      place: cards.indexOf(card) + 1,
      all: cards.length,
    }));
  });
}

// Dragging with the mouse. The page doesn't change its layout meanwhile, so what is under the
// mouse stays there; only a line shows where the card would go.
function dragging() {
  const EDGE = 40;  // so close to the edge (in pixels) it scrolls
  const WAIT = 300;  // but not at once (in milliseconds): perhaps the mouse only passes by
  let start = null;  // {card, x, y} from pressing the button on
  let ghost = null;  // the picture of the card that follows the mouse
  let mouse = null;
  let target = null;  // {column, before}
  let atEdge = 0;
  let dropped = false;  // just now, so the click that follows doesn't count

  const targetAt = ({ x, y }) => {
    const under = document.elementFromPoint(x, y);
    const column = under?.closest(".column");
    if (!column || !board.contains(column)) return null;
    return { column, before: under.closest(".ticket") };
  };

  const mark = (now) => {
    if (target?.column === now?.column && target?.before === now?.before) return;
    target?.column.classList.remove("over", "at-end");
    target?.before?.classList.remove("before-this");
    target = now;
    if (!target) return;
    target.column.classList.add("over");
    if (!target.before) target.column.classList.add("at-end");
    else if (target.before !== start.card) target.before.classList.add("before-this");
  };

  const begin = () => {
    const { card } = start;
    const box = card.getBoundingClientRect();
    start.dx = start.x - box.left;
    start.dy = start.y - box.top;
    ghost = card.cloneNode(true);
    for (const part of [ghost, ...ghost.querySelectorAll("*")]) {
      part.removeAttribute("data-testid");
    }
    ghost.classList.add("ghost");
    ghost.setAttribute("aria-hidden", "true");
    ghost.style.width = `${box.width}px`;
    document.body.append(ghost);
    card.classList.add("lifted");
    document.body.classList.add("dragging");
    requestAnimationFrame(scroll);
  };

  const follow = () => {
    ghost.style.transform = `translate(${mouse.x - start.dx}px, ${mouse.y - start.dy}px) rotate(1.5deg)`;
    mark(targetAt(mouse));
  };

  const scroll = (now) => {
    if (!ghost) return;
    const box = board.getBoundingClientRect();
    const speed = (place, first, end) =>
      place < first + EDGE ? -12 : place > end - EDGE ? 12 : 0;
    const right = speed(mouse.x, Math.max(box.left, 0), Math.min(box.right, innerWidth));
    const down = speed(mouse.y, 0, innerHeight);
    if (!right && !down) atEdge = 0;
    else if (!atEdge) atEdge = now;
    else if (now - atEdge > WAIT) {
      board.scrollLeft += right;
      window.scrollBy(0, down);
      follow();
    }
    requestAnimationFrame(scroll);
  };

  const end = () => {
    mark(null);
    ghost?.remove();
    start.card.classList.remove("lifted");
    document.body.classList.remove("dragging");
    start = ghost = null;
    atEdge = 0;
    saves.holding = false;
  };
  const cancel = () => {
    end();
    show();
  };

  document.addEventListener("mousedown", (event) => {
    dropped = false;
    if (start || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey) return;
    const card = event.target.closest?.(".ticket");
    if (!card || !board.contains(card)) return;
    start = { card, x: event.clientX, y: event.clientY };
    saves.holding = true;
  });

  // Letting go over a title doesn't open the task. Only this one click of the mouse is stopped, not
  // the one that the browser makes for a button when somebody presses Enter (detail 0).
  document.addEventListener("click", (event) => {
    if (!dropped || !event.detail) return;
    dropped = false;
    event.preventDefault();
    event.stopPropagation();
  }, { capture: true });

  const moved = (event) => {
    mouse = { x: event.clientX, y: event.clientY };
    if (!ghost) {
      if (Math.hypot(mouse.x - start.x, mouse.y - start.y) < 5) return false;
      begin();
    }
    follow();
    return true;
  };

  document.addEventListener("mousemove", (event) => {
    if (!start) return;
    if (!(event.buttons & 1)) cancel();  // it was let go somewhere outside
    else if (moved(event)) event.preventDefault();
  });

  document.addEventListener("mouseup", (event) => {
    if (!start || event.button !== 0) return;
    if (!moved(event)) {
      cancel();  // a click
      return;
    }
    dropped = true;
    setTimeout(() => { dropped = false; });
    const { card } = start;
    const now = target;
    if (!now || now.before === card) {
      cancel();
      return;
    }
    end();
    drop(card, now);
  });

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && ghost) cancel();
  });
  document.addEventListener("dragstart", (event) => {
    if (start) event.preventDefault();
  });
}
