// Two small things on top of server-rendered pages. Listeners sit on the document so they survive refreshes.
(() => {
  // value under the pointer on a trend line
  const tip = document.createElement("div");
  tip.className = "tip";
  tip.hidden = true;
  document.body.append(tip);
  document.addEventListener("pointermove", (event) => {
    const chart = event.target.closest && event.target.closest("svg.trend");
    if (!chart) { tip.hidden = true; return; }
    const values = JSON.parse(chart.dataset.values);
    const box = chart.getBoundingClientRect();
    const share = Math.min(1, Math.max(0, (event.clientX - box.left) / box.width));
    const index = Math.round(share * (values.length - 1));
    const x = (index / (values.length - 1)) * chart.viewBox.baseVal.width;
    const cursor = chart.querySelector(".cursor");
    cursor.setAttribute("x1", x);
    cursor.setAttribute("x2", x);
    const ago = (values.length - 1 - index) * 5;
    tip.textContent = values[index] + (ago ? `, about ${ago} s ago` : ", now");
    tip.style.left = `${event.clientX + 12}px`;
    tip.style.top = `${box.top - 30}px`;
    tip.hidden = false;
  });

  // the 5 s refresh replaces the page body: keep opened sections open
  let open = [];
  document.addEventListener("htmx:beforeSwap", () => {
    open = [...document.querySelectorAll("#live details[open]")].map((d) => d.id);
  });
  document.addEventListener("htmx:afterSettle", () => {
    open.forEach((id) => { const d = document.getElementById(id); if (d) d.open = true; });
  });
})();
