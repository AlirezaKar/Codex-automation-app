if (window.htmx) {
  htmx.config.allowEval = false;
  htmx.config.allowScriptTags = false;
  htmx.config.selfRequestsOnly = true;
}

function countdowns() {
  for (const element of document.querySelectorAll("[data-countdown]")) {
    if (!element.title) element.title = element.textContent;
    const remaining = Math.ceil((Number(element.dataset.countdown) - Date.now() / 1000) / 60);
    if (remaining <= 0) {
      element.textContent = "awaiting fresh data";
      continue;
    }
    const hours = Math.floor(remaining / 60);
    const minutes = remaining % 60;
    element.textContent = hours ? `in ${hours}h ${minutes}m` : `in ${minutes}m`;
  }
}

function updateEfforts(select) {
  const panel = select.closest("form");
  const effort = panel.querySelector("[data-effort-select]");
  const selected = effort.value || effort.dataset.current;
  const model = select.selectedOptions[0];
  const options = JSON.parse(model?.dataset.efforts || "[]");
  effort.replaceChildren(new Option("Codex default", ""));
  if (!options.length && selected && !model?.dataset.efforts) {
    options.push({reasoningEffort: selected});
  }
  for (const entry of options) {
    const value = entry.reasoningEffort;
    if (value) effort.add(new Option(value, value, false, value === selected));
  }
}

document.addEventListener("change", (event) => {
  const target = event.target;
  if (target.matches("[data-model-select]")) updateEfforts(target);
  if (target.matches("[data-template-loader]") && target.value) {
    const content = document.querySelector(`#prompt-${target.value}`);
    const prompt = target.form.elements.prompt;
    if (content && (!prompt.value.trim() || window.confirm("Replace the current prompt with this template?"))) {
      prompt.value = content.content.textContent;
    }
    target.value = "";
  }
});

for (const select of document.querySelectorAll("[data-model-select]")) updateEfforts(select);
document.addEventListener("htmx:afterSwap", countdowns);
countdowns();
setInterval(countdowns, 30_000);

const output = document.querySelector("[data-events]");
if (output) {
  const stream = new EventSource(output.dataset.events);
  let entries = [];
  stream.onopen = () => {
    if (!entries.length) output.textContent = "Waiting for execution output…";
  };
  stream.onmessage = ({ data }) => {
    const entry = JSON.parse(data);
    entries.push(`[${entry.event_type}] ${entry.payload.message ?? JSON.stringify(entry.payload)}`);
    if (entries.length > 500) entries = entries.slice(-500);
    output.textContent = entries.join("\n");
    output.scrollTop = output.scrollHeight;
  };
  stream.addEventListener("finished", ({ data }) => {
    stream.close();
    if (!entries.length) output.textContent = "No execution output recorded.";
    const status = document.getElementById("execution-status");
    status.textContent = data;
    const refresh = document.createElement("a");
    refresh.href = location.pathname;
    refresh.textContent = " Refresh details";
    status.append(refresh);
  });
  stream.onerror = () => { if (!entries.length) output.textContent = "Reconnecting to log stream…"; };
}

const canvas = document.getElementById("usage-chart");
const samples = document.getElementById("usage-samples");
if (canvas && samples) {
  const measurements = [...samples.content.querySelectorAll("[data-time]")].map((node) => ({
    time: Number(node.dataset.time), windows: JSON.parse(node.dataset.windows),
  }));
  function draw() {
    const ctx = canvas.getContext("2d");
    const width = canvas.clientWidth;
    const height = 240;
    const scale = window.devicePixelRatio || 1;
    canvas.width = width * scale;
    canvas.height = height * scale;
    canvas.style.height = `${height}px`;
    ctx.scale(scale, scale);
    ctx.font = "12px system-ui";
    const startX = 44;
    const chartWidth = Math.max(50, width - startX - 18);
    const chartHeight = height - 46;
    const top = 14;
    for (const value of [0, 25, 50, 75, 100]) {
      const y = top + chartHeight * (1 - value / 100);
      ctx.fillStyle = "#a4b7ab";
      ctx.fillText(`${value}%`, 4, y + 4);
      ctx.strokeStyle = "#33423b";
      ctx.beginPath();
      ctx.moveTo(startX, y);
      ctx.lineTo(startX + chartWidth, y);
      ctx.stroke();
    }
    if (!measurements.length) {
      ctx.fillText("Waiting for usage observations", startX + 14, top + 44);
      return;
    }
    const first = measurements[0].time;
    const span = Math.max(1, measurements.at(-1).time - first);
    const series = [...new Set(measurements.flatMap((m) => m.windows.map((w) => w.limit_id)))];
    let legendX = startX;
    series.forEach((name, index) => {
      const color = ["#c4eea6", "#7fc8e3", "#f0c77b", "#d9b5ed"][index % 4];
      ctx.strokeStyle = ctx.fillStyle = color;
      ctx.lineWidth = 2;
      ctx.beginPath();
      let previous = false;
      for (const measurement of measurements) {
        const window = measurement.windows.find((w) => w.limit_id === name);
        if (!window) {
          previous = false;
          continue;
        }
        const x = startX + chartWidth * (measurement.time - first) / span;
        const y = top + chartHeight * window.used / 100;
        if (previous) ctx.lineTo(x, y); else ctx.moveTo(x, y);
        ctx.fillRect(x - 1, y - 1, 2, 2);
        previous = true;
      }
      ctx.stroke();
      ctx.fillText(name, legendX, height - 8);
      legendX += ctx.measureText(name).width + 16;
    });
  }
  new ResizeObserver(draw).observe(canvas.parentElement);
  draw();
}
