// Small progressive enhancements: live search in the sheet, whole rows clickable,
// a confirmation before deleting.
// The page works without JavaScript too (search then simply is not available).
(() => {
  const q = document.getElementById("q");
  const rows = [...document.querySelectorAll("tbody tr[data-text]")];
  const empty = document.getElementById("nohit");
  if (q) {
    q.hidden = false;
    q.addEventListener("input", () => {
      const words = q.value.toLowerCase().split(/\s+/).filter(Boolean);
      let shown = 0;
      for (const tr of rows) {
        const hit = words.every((w) => tr.dataset.text.includes(w));
        tr.hidden = !hit;
        shown += hit;
      }
      if (empty) empty.hidden = shown > 0 || rows.length === 0;
    });
  }
  const sort = document.getElementById("sort");
  if (sort) sort.addEventListener("change", () => sort.form.submit());
  for (const tr of document.querySelectorAll("tbody tr[data-href]")) {
    tr.addEventListener("click", (e) => {
      if (e.target.closest("a")) return;
      location.href = tr.dataset.href;
    });
    tr.addEventListener("keydown", (e) => {
      if (e.key === "Enter") location.href = tr.dataset.href;
    });
  }
  for (const form of document.querySelectorAll("form[data-confirm]")) {
    form.addEventListener("submit", (e) => {
      if (!confirm(form.dataset.confirm)) e.preventDefault();
    });
  }
})();
