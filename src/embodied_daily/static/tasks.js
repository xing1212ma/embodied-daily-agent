(() => {
  "use strict";
  const body = document.body;
  const csrf = body.dataset.csrf;
  const rows = document.getElementById("task-rows");
  const filter = document.getElementById("status-filter");
  const startResult = document.getElementById("start-result");
  const dateInput = document.getElementById("run-date");
  if (!dateInput.value) {
    const now = new Date();
    dateInput.value = `${now.getFullYear()}-${String(now.getMonth()+1).padStart(2,"0")}-${String(now.getDate()).padStart(2,"0")}`;
  }

  function cell(text) {
    const td = document.createElement("td");
    td.textContent = text;
    return td;
  }

  async function loadRuns() {
    rows.replaceChildren();
    const loading = document.createElement("tr");
    const content = cell("正在加载任务…");
    content.colSpan = 6;
    loading.appendChild(content);
    rows.appendChild(loading);
    try {
      const response = await fetch("/api/runs", {credentials: "same-origin"});
      const data = await response.json();
      if (!response.ok) throw new Error("读取任务失败");
      const selected = data.runs.filter(run => !filter.value || run.status === filter.value);
      rows.replaceChildren();
      if (!selected.length) {
        const empty = document.createElement("tr");
        const value = cell("当前没有符合条件的任务");
        value.colSpan = 6;
        value.className = "muted";
        empty.appendChild(value);
        rows.appendChild(empty);
        return;
      }
      selected.forEach(run => {
        const row = document.createElement("tr");
        row.appendChild(cell(run.run_date));
        row.appendChild(cell(run.mode === "fixture" ? "固定来源演示" : "实时来源"));
        row.appendChild(cell(run.status));
        row.appendChild(cell(run.content_state || "无稿件"));
        row.appendChild(cell(run.article_version ? `V${run.article_version}` : "—"));
        const action = document.createElement("td");
        if (run.article_version) {
          const link = document.createElement("a");
          link.href = `/runs/${encodeURIComponent(run.run_id)}`;
          link.textContent = "打开审核";
          action.appendChild(link);
        } else {
          action.textContent = "—";
        }
        row.appendChild(action);
        rows.appendChild(row);
      });
    } catch (error) {
      rows.replaceChildren();
      const row = document.createElement("tr");
      const value = cell(error.message);
      value.colSpan = 6;
      row.appendChild(value);
      rows.appendChild(row);
    }
  }

  document.getElementById("refresh-tasks").addEventListener("click", loadRuns);
  filter.addEventListener("change", loadRuns);
  document.getElementById("start-form").addEventListener("submit", async event => {
    event.preventDefault();
    const submit = event.submitter;
    submit.disabled = true;
    startResult.className = "notice";
    startResult.textContent = "正在运行采集、筛选、分析与门禁，请稍候…";
    try {
      const response = await fetch("/api/runs/start", {
        method: "POST",
        credentials: "same-origin",
        headers: {"Content-Type": "application/json", "X-CSRF-Token": csrf},
        body: JSON.stringify({run_date: dateInput.value, mode: document.getElementById("run-mode").value})
      });
      const data = await response.json();
      if (!response.ok || !data.ok) throw new Error(data.error || "启动失败");
      startResult.textContent = `${data.outcome.message}（${data.outcome.status}）`;
      await loadRuns();
    } catch (error) {
      startResult.className = "notice danger";
      startResult.textContent = error.message;
    } finally {
      submit.disabled = false;
    }
  });
  loadRuns();
})();
