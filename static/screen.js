// The screen in the hall: every minute it takes what the server shows now. As long as the server
// doesn't answer, the last state stays, with a note above it. When the address was withdrawn,
// nothing stays.
"use strict";

const MINUTE = 60 * 1000;

function show(id, visible) {
  document.getElementById(id).hidden = !visible;
}

async function refresh() {
  let answer;
  try {
    answer = await fetch(location.href, { cache: "no-store", credentials: "omit" });
  } catch {
    show("old", true);
    return;
  }
  const screen = document.getElementById("screen");
  if (answer.status === 404) {
    show("old", false);
    screen.replaceChildren(document.createElement("p"));
    screen.firstChild.textContent = document.body.dataset.gone;
    return;
  }
  const page = answer.ok && new DOMParser().parseFromString(await answer.text(), "text/html");
  const fresh = page && page.getElementById("screen");
  show("old", !fresh);
  if (fresh) {
    screen.replaceWith(document.adoptNode(fresh));
    document.title = page.title;
  }
}

setInterval(() => refresh().catch(() => show("old", true)), MINUTE);
