(() => {
  "use strict";
  const body = document.body;
  const runId = body.dataset.run;
  const csrf = body.dataset.csrf;
  const toast = document.getElementById("toast");
  const markdownInput = document.getElementById("article-markdown");
  const titleInput = document.getElementById("article-title");
  const preview = document.getElementById("article-preview");
  const previewStatus = document.getElementById("preview-status");
  const buttons = ["save-button", "approve-button", "reject-button", "export-button"].map(id => document.getElementById(id));
  let previewTimer = null;

  function show(message, error = false) {
    toast.textContent = message;
    toast.className = "toast" + (error ? " error" : "");
    toast.classList.remove("hidden");
  }

  function setBusy(value) {
    buttons.forEach(button => { button.disabled = value; });
  }

  async function post(path, payload) {
    setBusy(true);
    try {
      const response = await fetch(path, {
        method: "POST",
        credentials: "same-origin",
        headers: {"Content-Type": "application/json", "X-CSRF-Token": csrf},
        body: JSON.stringify(payload)
      });
      const data = await response.json();
      if (!response.ok || !data.ok) throw new Error(data.error || "请求失败");
      return data;
    } finally {
      setBusy(false);
    }
  }

  function common() {
    return {
      actor: document.getElementById("actor").value.trim(),
      note: document.getElementById("note").value.trim()
    };
  }

  async function refreshPreview() {
    previewStatus.textContent = "正在渲染";
    previewStatus.className = "badge warn";
    try {
      const response = await fetch("/api/markdown/render", {
        method: "POST",
        credentials: "same-origin",
        headers: {"Content-Type": "application/json", "X-CSRF-Token": csrf},
        body: JSON.stringify({markdown: markdownInput.value})
      });
      const data = await response.json();
      if (!response.ok || !data.ok) throw new Error(data.error || "渲染失败");
      preview.innerHTML = data.html;
      const heading = preview.querySelector("h1");
      if (heading && titleInput.value.trim()) heading.textContent = titleInput.value.trim();
      previewStatus.textContent = "预览已更新";
      previewStatus.className = "badge";
    } catch (error) {
      previewStatus.textContent = "渲染失败";
      previewStatus.className = "badge danger";
      show(error.message, true);
    }
  }

  function schedulePreview() {
    window.clearTimeout(previewTimer);
    previewTimer = window.setTimeout(refreshPreview, 280);
  }

  markdownInput.addEventListener("input", schedulePreview);
  titleInput.addEventListener("input", () => {
    const heading = preview.querySelector("h1");
    if (heading) heading.textContent = titleInput.value;
  });

  document.getElementById("save-button").addEventListener("click", async () => {
    try {
      const values = common();
      const data = await post(`/api/runs/${runId}/versions`, {
        base_version: Number(body.dataset.version),
        title: titleInput.value,
        markdown: markdownInput.value,
        ...values
      });
      show(`已保存 V${data.article.version}，正在重新执行门禁`);
      window.setTimeout(() => window.location.reload(), 450);
    } catch (error) { show(error.message, true); }
  });

  document.getElementById("approve-button").addEventListener("click", async () => {
    try {
      const values = common();
      await post(`/api/runs/${runId}/approve`, {
        version: Number(body.dataset.version),
        acknowledge_warnings: document.getElementById("ack-warnings").checked,
        ...values
      });
      show("当前版本已批准，可以导出");
      window.setTimeout(() => window.location.reload(), 450);
    } catch (error) { show(error.message, true); }
  });

  document.getElementById("reject-button").addEventListener("click", async () => {
    try {
      const values = common();
      if (!values.note) throw new Error("驳回前必须在备注中填写原因");
      await post(`/api/runs/${runId}/reject`, {version: Number(body.dataset.version), ...values});
      show("当前版本已驳回，未生成批准导出");
      window.setTimeout(() => window.location.reload(), 450);
    } catch (error) { show(error.message, true); }
  });

  document.getElementById("export-button").addEventListener("click", async () => {
    try {
      const data = await post(`/api/runs/${runId}/export`, {notify: true});
      let message = `已导出 V${data.export.version}：${data.export.markdown_path}`;
      if (Array.isArray(data.notify) && data.notify.length) {
        const ok = data.notify.filter(item => item.endsWith(":ok")).length;
        const errs = data.notify.filter(item => !item.endsWith(":ok"));
        message += `；推送成功 ${ok} 项`;
        if (errs.length) message += `；失败 ${errs.join("，")}`;
      }
      show(message);
    } catch (error) { show(error.message, true); }
  });
})();