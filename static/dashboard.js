"use strict";

// The own dashboard: a block is dragged with the mouse onto another one and comes before it. It is put
// in its new place before the server has answered; if that fails, it goes back. Uses showError from
// app.js.

const blocks = document.getElementById("blocks");
if (blocks) {
  const all = () => [...blocks.querySelectorAll(".block-box")];
  let start = null;  // {box, x, y} from pressing the button on
  let ghost = null;  // what follows the mouse
  let target;  // the block under the mouse, null: the end; undefined: nowhere
  let dropped = false;  // just now, so the click that follows doesn't count
  let saving = 0;
  let line = Promise.resolve();  // until the last change is answered

  const targetAt = (x, y) => {
    const under = document.elementFromPoint(x, y)?.closest(".block-box");
    if (under && blocks.contains(under)) return under;
    const last = all().at(-1).getBoundingClientRect();
    const area = blocks.getBoundingClientRect();
    return y > last.top && x > area.left && x < area.right && (y > last.bottom || x > last.right) ? null : undefined;
  };

  const mark = (now) => {
    for (const box of all()) box.classList.toggle("before-this", box === now && box !== start?.box);
    blocks.classList.toggle("at-end", now === null);
    target = now;
  };

  const begin = () => {
    ghost = document.createElement("div");
    ghost.className = "card ghost block-ghost";
    ghost.textContent = start.box.querySelector("h2").textContent;
    document.body.append(ghost);
    start.box.classList.add("lifted");
    document.body.classList.add("dragging");
    getSelection().removeAllRanges();
  };

  const end = () => {
    mark(undefined);
    ghost?.remove();
    start.box.classList.remove("lifted");
    document.body.classList.remove("dragging");
    start = ghost = null;
  };

  const follow = (event) => {
    if (!ghost) {
      if (Math.hypot(event.clientX - start.x, event.clientY - start.y) < 5) return false;
      begin();
    }
    ghost.style.transform = `translate(${event.clientX + 8}px, ${event.clientY + 8}px)`;
    const edge = 50;
    if (event.clientY < edge) scrollBy(0, -20);
    if (event.clientY > innerHeight - edge) scrollBy(0, 20);
    mark(targetAt(event.clientX, event.clientY));
    return true;
  };

  const place = (box, before) => {
    const next = box.nextElementSibling;
    blocks.insertBefore(box, before);
    saving++;
    // Pages that are opened meanwhile wait for it, see OwnChangesFirst in workshop/middleware.py.
    document.cookie = "saving=1; path=/; max-age=10; samesite=lax";
    showError("");
    line = line.then(async () => {
      let done = false;
      try {
        const answer = await fetch(`/dashboard/blocks/${box.dataset.number}/move`, {
          method: "POST",
          keepalive: true,  // goes through even when the page is left right away
          headers: { "X-CSRFToken": blocks.dataset.csrf },
          body: new URLSearchParams({ before: before?.dataset.number ?? "" }),
        });
        done = answer.status === 204;
      } catch { /* the server can't be reached */ }
      if (!--saving) document.cookie = "saving=; path=/; max-age=0; samesite=lax";
      if (done) return;
      blocks.insertBefore(box, next?.isConnected ? next : null);
      showError(say("Not saved. Please load the page again."), blocks);
    });
  };

  // Shift with an arrow key moves the block that has the focus by one place.
  document.addEventListener("keydown", (event) => {
    const [box, arrow] = [event.target, arrowOf(event)];
    if (!arrow || start || !box.matches?.(".block-box")) return;
    event.preventDefault();
    const forward = arrow === "Right" || arrow === "Down";
    const other = forward ? box.nextElementSibling : box.previousElementSibling;
    if (!other) return;
    place(box, forward ? other.nextElementSibling : other);
    box.focus();
    announce(say("{title}: place {place} of {all}",
      { title: box.querySelector("h2").textContent, place: all().indexOf(box) + 1, all: all().length }));
  });

  document.addEventListener("mousedown", (event) => {
    dropped = false;
    if (start || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey) return;
    const box = event.target.closest?.(".block-box");
    if (!box || !blocks.contains(box) || event.target.closest("button")) return;
    start = { box, x: event.clientX, y: event.clientY };
  });
  document.addEventListener("mousemove", (event) => {
    if (!start) return;
    if (!(event.buttons & 1)) end();  // it was let go somewhere outside
    else if (follow(event)) event.preventDefault();
  });
  document.addEventListener("mouseup", (event) => {
    if (!start || event.button !== 0) return;
    const { box } = start;
    const moved = follow(event);
    const before = target;
    end();
    if (!moved) return;  // a click
    dropped = true;
    setTimeout(() => { dropped = false; });
    if (before !== undefined && before !== box) place(box, before);
  });
  // Letting go over a link doesn't open it.
  document.addEventListener("click", (event) => {
    if (!dropped || !event.detail) return;
    dropped = false;
    event.preventDefault();
    event.stopPropagation();
  }, { capture: true });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && ghost) end();
  });
  document.addEventListener("dragstart", (event) => {
    if (start) event.preventDefault();
  });
}
