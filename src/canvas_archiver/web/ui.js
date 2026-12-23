// Shared helpers: talking to the local server, steps, the folder picker and job progress.

export const $ = (id) => document.getElementById(id);

const secret = location.hash.slice(1) || sessionStorage.getItem("secret") || "";
sessionStorage.setItem("secret", secret);
history.replaceState(null, "", location.pathname);

export async function api(name, body = {}) {
  let response;
  try {
    response = await fetch(`/api/${name}`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-App-Secret": secret },
      body: JSON.stringify(body),
    });
  } catch {
    throw new Error("The app is no longer running. Close this tab and start it again.");
  }
  const data = await response.json();
  if (!response.ok) throw new Error(data.error);
  return data;
}

// Text always goes in as text, never as HTML: names come from other people.
export function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children);
  return node;
}

export function showStep(id) {
  const sections = [...document.querySelectorAll("[data-step]")];
  const current = sections.find((s) => s.id === id);
  for (const s of sections) s.hidden = s !== current;
  document.querySelectorAll(".steps li").forEach((li) => {
    const n = Number(li.dataset.n);
    li.classList.toggle("past", n < Number(current.dataset.step));
    if (n === Number(current.dataset.step)) li.setAttribute("aria-current", "step");
    else li.removeAttribute("aria-current");
  });
  current.querySelector("h1").focus();
  window.scrollTo(0, 0);
}

// Runs an action for a button: disables it meanwhile and shows errors next to it.
export function onClick(id, action, busyText) {
  const button = $(id);
  const error = button.closest("[data-step], dialog").querySelector(".error");
  button.addEventListener("click", async () => {
    const label = button.textContent;
    button.disabled = true;
    if (busyText) button.textContent = busyText;
    error.textContent = "";
    try {
      await action();
    } catch (e) {
      error.textContent = e.message;
    } finally {
      button.disabled = false;
      button.textContent = label;
    }
  });
}

export function setupFolderPicker() {
  const dialog = $("picker");
  let input;
  let path;
  async function show(target) {
    const data = await api("folders", { path: target });
    path = data.path;
    $("picker-path").textContent = path;
    const items = data.folders.map((f) => [f.name, f.path]);
    if (data.parent) items.unshift(["\u2191 Up one folder", data.parent]);
    for (const d of data.drives) if (!path.startsWith(d)) items.push([d, d]);
    $("picker-list").replaceChildren(
      ...items.map(([name, to]) => {
        const button = el("button", { type: "button", textContent: name });
        button.addEventListener("click", () => open(to));
        return el("li", {}, button);
      }),
    );
    $("picker-list").scrollTop = 0;
  }
  async function open(target) {
    dialog.querySelector(".error").textContent = "";
    try {
      await show(target);
    } catch (e) {
      dialog.querySelector(".error").textContent = e.message;
    }
  }
  for (const button of document.querySelectorAll("[data-browse]")) {
    button.addEventListener("click", () => {
      input = $(button.dataset.browse);
      dialog.showModal();
      open(input.value);
    });
  }
  $("picker-cancel").addEventListener("click", () => dialog.close());
  $("picker-use").addEventListener("click", () => {
    input.value = path;
    input.dispatchEvent(new Event("change"));
    dialog.close();
  });
}

// A list of checkboxes with a filter, "select all" and a live count.
export function checkList({ list, filter, all, count, items, noun }) {
  const rows = items.map((item) => {
    const box = el("input", { type: "checkbox", checked: item.checked !== false });
    const row = el(
      "li",
      {},
      el(
        "label",
        {},
        box,
        el("span", { className: "main", textContent: item.name }),
        el("span", { className: "side", textContent: item.side }),
      ),
    );
    return { item, box, row };
  });
  const shown = () => rows.filter((r) => !r.row.hidden);
  const update = () => {
    const n = rows.filter((r) => r.box.checked).length;
    $(count).textContent = `${n} of ${rows.length} ${noun} selected`;
    $(all).textContent = shown().every((r) => r.box.checked) ? "Select none" : "Select all";
  };
  $(list).replaceChildren(...rows.map((r) => r.row));
  $(list).onchange = update;
  $(filter).value = "";
  $(filter).oninput = () => {
    const text = $(filter).value.toLowerCase();
    for (const r of rows) {
      r.row.hidden = !`${r.item.name} ${r.item.side}`.toLowerCase().includes(text);
    }
    update();
  };
  $(all).onclick = () => {
    const value = !shown().every((r) => r.box.checked);
    for (const r of shown()) r.box.checked = value;
    update();
  };
  update();
  return () => rows.filter((r) => r.box.checked).map((r) => r.item.value);
}

// Follows the running job until it ends, then resolves with its last status.
export async function followJob(onUpdate) {
  let since = 0;
  $("log").replaceChildren();
  for (;;) {
    const job = await api("job", { since });
    since = job.next;
    const log = $("log");
    const atEnd = log.scrollHeight - log.scrollTop - log.clientHeight < 40;
    for (const [level, text] of job.messages) {
      log.append(el("div", { className: level, textContent: text }));
    }
    while (log.childElementCount > 500) log.firstChild.remove();
    if (atEnd) log.scrollTop = log.scrollHeight;
    onUpdate(job);
    if (job.state !== "running") return job;
    await new Promise((done) => setTimeout(done, 700));
  }
}

export function showProblems(problems) {
  $("problems").hidden = problems.length === 0;
  $("problems-title").textContent =
    problems.length === 1 ? "1 item needs attention" : `${problems.length} items need attention`;
  $("problems-list").replaceChildren(
    ...problems.map((p) =>
      el(
        "li",
        {},
        el("strong", { textContent: p.name }),
        ` ${p.reason} `,
        el("span", { className: "hint", textContent: p.where }),
      ),
    ),
  );
}

export function setupQuit() {
  $("quit").addEventListener("click", async () => {
    const job = await api("job").catch(() => ({}));
    if (job.state === "running" && !confirm("Stop the running task and quit?")) return;
    await api("quit").catch(() => {});
    document.body.replaceChildren(
      el("div", { className: "shell" }, el("p", { textContent: "Stopped. You can close this tab." })),
    );
  });
}
