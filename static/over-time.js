"use strict";

// The graph “over time”: a line follows the mouse from day to day and shows the numbers of that day.
// They are those of the table below.

const plot = document.getElementById("plot");
if (plot) {
  const svg = plot.querySelector("svg");
  const cross = document.getElementById("cross");
  const tip = document.getElementById("tip");
  const days = [...document.querySelectorAll("#days [data-day]")].map((row) => [
    row.dataset.day,
    ...["open", "in-progress", "closed"].map((name) => row.querySelector(`[data-testid="${name}"]`).textContent),
  ]);
  const [left, right, width] = ["left", "right", "width"].map((name) => Number(svg.dataset[name]));

  const show = (event) => {
    const box = svg.getBoundingClientRect();
    const scale = box.width / width;
    const share = ((event.clientX - box.left) / scale - left) / (right - left);
    const i = Math.min(Math.max(Math.round(share * (days.length - 1)), 0), days.length - 1);
    const x = days.length > 1 ? left + (i * (right - left)) / (days.length - 1) : (left + right) / 2;
    cross.setAttribute("x1", x);
    cross.setAttribute("x2", x);
    cross.setAttribute("visibility", "visible");
    const [day, ...numbers] = days[i];
    const line = (kind, name, number) => {
      const row = document.createElement("div");
      const key = Object.assign(document.createElement("i"), { className: kind });
      const value = Object.assign(document.createElement("b"), { textContent: number });
      row.append(key, value, ` ${name}`);
      return row;
    };
    tip.replaceChildren(
      Object.assign(document.createElement("div"), { textContent: shownDay(day), className: "hint" }),
      line("open", say("open"), numbers[0]),
      line("in-progress", say("in progress"), numbers[1]),
      line("closed", say("closed"), numbers[2]));
    tip.hidden = false;
    const place = x * scale;
    tip.style.left = `${place + tip.offsetWidth + 24 > box.width ? place - tip.offsetWidth - 12 : place + 12}px`;
  };
  const hide = () => {
    tip.hidden = true;
    cross.setAttribute("visibility", "hidden");
  };
  svg.addEventListener("pointermove", show);
  svg.addEventListener("pointerdown", show);
  svg.addEventListener("pointerleave", hide);
}
