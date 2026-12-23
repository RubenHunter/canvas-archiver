import {
  $, api, checkList, followJob, onClick, setupFolderPicker, setupQuit, showProblems, showStep,
} from "./ui.js";

let selectedCourses = () => [];

async function run(kind) {
  const drive = kind === "drive";
  showStep("progress");
  $("progress-title").textContent = drive ? "Downloading from Google Drive" : "Downloading courses";
  $("n-done-label").textContent = drive ? "Files checked" : "Courses";
  for (const id of ["open-folder", "to-drive", "again"]) $(id).hidden = true;
  $("stop").hidden = false;
  $("stop").disabled = false;
  $("problems").hidden = true;
  const error = $("progress").querySelector(".error");
  error.textContent = "";

  let job;
  try {
    job = await followJob((j) => {
      $("progress-current").textContent = j.current || "";
      if (j.total) {
        $("bar").max = j.total;
        $("bar").value = j.done;
      } else {
        $("bar").removeAttribute("value");
      }
      $("n-done").textContent = `${j.done ?? 0} / ${j.total ?? 0}`;
      $("n-downloaded").textContent = j.downloaded ?? 0;
      $("n-skipped").textContent = j.skipped ?? 0;
    });
  } catch (e) {
    error.textContent = e.message;
    return;
  }

  const problems = job.problems ?? [];
  showProblems(problems);
  if (!job.total) $("bar").value = 0;
  $("stop").hidden = true;
  $("open-folder").hidden = false;
  $("again").hidden = false;
  $("to-drive").hidden = drive;
  $("progress-current").textContent = "";
  if (job.state === "failed") {
    $("progress-title").textContent = "This did not work";
    error.textContent = job.error;
  } else if (job.state === "cancelled") {
    $("progress-title").textContent = "Stopped";
    $("progress-current").textContent = "What was already downloaded is safe. Start again to continue.";
  } else {
    $("progress-title").textContent = problems.length ? "Finished, with some gaps" : "All saved";
  }
  $("progress-title").focus();
}

async function showDrive() {
  const status = await api("drive-status", { folder: $("folder").value });
  $("drive-count").textContent = status.files
    ? `Google Drive files linked in your courses: ${status.files}. Docs, Slides and Sheets are saved as Office files.`
    : "Your archive has no links to Google Drive files, so there is nothing to do here.";
  $("drive-setup").hidden = status.configured || !status.files;
  $("drive-go").hidden = !status.files;
  $("old-token").hidden = !status.old_token;
  $("old-token-path").textContent = status.old_token ?? "";
  showStep("drive");
}

onClick("connect-go", async () => {
  const { courses, site } = await api("connect", { url: $("url").value, token: $("token").value });
  if (!courses.length) throw new Error("Connected, but this account has no courses.");
  localStorage.setItem("url", site);
  $("token").value = "";
  selectedCourses = checkList({
    list: "course-list", filter: "filter", all: "select-all", count: "course-count", noun: "courses",
    items: courses.map((c) => ({ value: c.id, name: c.name, side: c.term })),
  });
  showStep("courses");
}, "Connecting…");

onClick("archive-go", async () => {
  await api("archive", { folder: $("folder").value, courses: selectedCourses() });
  localStorage.setItem("folder", $("folder").value);
  run("archive");
});

onClick("drive-go", async () => {
  if (!$("drive-setup").hidden) {
    const file = $("credentials").files[0];
    if (!file) throw new Error("Choose the JSON file you downloaded from Google.");
    await api("drive-setup", { credentials: await file.text() });
  }
  await api("drive", { folder: $("folder").value });
  run("drive");
});

onClick("to-drive", showDrive);
onClick("open-folder", () => api("open", { folder: $("folder").value }));
$("stop").addEventListener("click", () => {
  $("stop").disabled = true;
  $("progress-current").textContent = "Stopping…";
  api("cancel").catch(() => {});
});
$("again").addEventListener("click", () => showStep($("course-list").childElementCount ? "courses" : "connect"));
$("courses-back").addEventListener("click", () => showStep("connect"));
$("drive-back").addEventListener("click", () => showStep("progress"));
for (const id of ["url", "token"]) {
  $(id).addEventListener("keydown", (e) => e.key === "Enter" && $("connect-go").click());
}

setupFolderPicker();
setupQuit();
$("url").value = localStorage.getItem("url") ?? "";
try {
  const start = await api("start");
  $("version").textContent = `Version ${start.version}`;
  $("folder").value = localStorage.getItem("folder") ?? start.folder;
  const job = await api("job");
  if (job.state === "running") run(job.kind); // the page was reloaded during a download
} catch (e) {
  $("connect").querySelector(".error").textContent = e.message;
}
