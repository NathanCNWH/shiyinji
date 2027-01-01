"use strict";

// Only the current page and expanded sentence windows live in the view.
// An older response must never overwrite a newer search, date or expansion.
const records = (() => {
  const lineLimit = 50, pageLimit = 20;
  const search = $("#record-search"), input = $("#record-query");
  const pageTabs = ["clips", "removed", "trash"];

  function apiPath(path, args) {
    const params = new URLSearchParams();
    for (const [key, value] of Object.entries(args))
      if (value !== "" && value != null) params.set(key, value);
    return path + "?" + params;
  }

  function pager(page, clip = "", bottom = false) {
    if (!page || page.total <= page.limit) return "";
    const { limit, offset, total } = page;
    const current = Math.floor(offset / limit) + 1, pages = Math.ceil(total / limit);
    const controls = clip ? `data-sentences="${text(clip)}"` : "data-records";
    const button = (label, n, disabled) =>
      `<button ${controls} data-offset="${n}" ${disabled ? "disabled" : ""}>${label}</button>`;
    const jump = bottom || clip
      ? `<small>${current} / ${pages}</small>`
      : `<select aria-label="选择页码" id="jump-records">${Array.from({length: pages}, (_, i) =>
          `<option value="${i * limit}" ${i + 1 === current ? "selected" : ""}>第 ${i + 1} / ${pages} 页</option>`
        ).join("")}</select>`;
    return `<div class="pager">
      <small>${offset + 1}–${Math.min(offset + limit, total)} / ${total} ${clip ? "句" : "条"}</small>
      ${button("上一页", offset - limit, !offset)}${jump}${button("下一页", offset + limit, !page.has_more)}
    </div>`;
  }

  function toolbar() {
    const enabled = data.paged && pageTabs.includes(tab);
    search.hidden = !enabled || tab !== "clips";
    if (!search.hidden && input.dataset.applied !== data.query) {
      input.value = input.dataset.applied = data.query;
    }
    $("#clear-search").hidden = !data.query;
    const pages = $("#record-pages");
    pages.hidden = !enabled || data.total <= data.limit;
    const key = pages.hidden ? "" : [data.offset, data.limit, data.total].join("/");
    if (key !== pages.dataset.page) {
      pages.dataset.page = key;
      pages.innerHTML = pages.hidden ? "" : pager(data);
    }
    $("#workspace").classList.toggle("trash-view", tab === "trash");
  }
  function clear() {
    input.value = "";
    delete input.dataset.applied;
    $("#record-pages").replaceChildren();
    delete $("#record-pages").dataset.page;
  }

  function searchDay(q) {
    return load(data.day, { view: "clips", q: q.trim(), offset: 0 }).catch(say);
  }
  search.onsubmit = (event) => {
    event.preventDefault();
    return searchDay(input.value);
  };
  $("#clear-search").onclick = () => searchDay("");
  input.onsearch = () => {
    if (!input.value && data?.query) searchDay("");
  };
  $("#record-pages").onchange = (event) => {
    if (event.target.id === "jump-records")
      return changePage(Number(event.target.value)).catch(say);
  };
  async function changePage(offset) {
    if (await load(data.day, { offset }) && !data.reader) $("#tabs").scrollIntoView({ block: "start" });
  }

  function mark(value) {
    const q = data?.query;
    if (!q || !value) return text(value);
    const i = value.toLowerCase().indexOf(q.toLowerCase());
    return i < 0 ? text(value)
      : text(value.slice(0, i)) + "<mark>" + text(value.slice(i, i + q.length)) + "</mark>" + text(value.slice(i + q.length));
  }

  // The editor and player operate on the same line objects as the visible rows.
  function syncLines() {
    data.lines = data.clips.flatMap((c) => c.detail?.lines || []);
  }
  function getDetail(day, clip, offset, target) {
    return api(apiPath("records/lines", {
      day, clip, limit: lineLimit, offset, target_line: target,
    }));
  }
  function applyDetail(c, detail) {
    c.detail = detail;
    c.refine = detail.clip.refine;
  }
  async function expand(id, offset) {
    const c = data.clips.find((row) => row.id === id);
    if (!c || c.loading) return;
    if (offset === undefined && c.detail) {
      delete c.detail;
      delete c.cloudOffset;
      c.refine = { state: c.refine?.state, error: c.refine?.error };
      syncLines();
      return updateClip(c);
    }
    if (offset !== undefined && showingRefined(c)) {
      c.cloudOffset = offset;
      updateClip(c);
      return document.getElementById("clip-" + id)?.scrollIntoView({ block: "start" });
    }
    c.loading = true;
    updateClip(c);
    try {
      const detail = await getDetail(data.day, id, offset ?? 0, offset === undefined ? c.match_line_id : null);
      if (!data?.clips.includes(c)) return;
      applyDetail(c, detail);
      syncLines();
    } catch (e) {
      if (data?.clips.includes(c)) throw e;
    } finally {
      c.loading = false;
      if (data?.clips.includes(c)) {
        updateClip(c);
        if (offset !== undefined) document.getElementById("clip-" + id)?.scrollIntoView({ block: "start" });
        else if (c.match_line_id) document.getElementById("line-" + c.match_line_id)?.scrollIntoView({ block: "nearest" });
      }
    }
  }
  function updateClip(c) {
    const el = document.getElementById("clip-" + c.id);
    if (el) {
      el.outerHTML = renderSummary(c);
      syncPlayer();
    }
  }

  // Reconcile only the visible page. Unchanged recordings and expanded clips
  // keep their DOM nodes, including the current keyboard focus and scroll anchor.
  function reconcile(container, fresh) {
    const before = [...container.children], after = [...fresh.children];
    for (const [i, child] of after.entries()) {
      const old = before[i];
      if (!old) container.append(child);
      else if (old.isEqualNode(child)) continue;
      else if (child.dataset.record && child.dataset.record === old.dataset.record) reconcile(old, child);
      else old.replaceWith(child);
    }
    for (const old of before.slice(after.length)) old.remove();
  }
  function paint(html, preserve) {
    const stage = $("#stage");
    if (!preserve) {
      stage.innerHTML = html;
      return;
    }
    const next = document.createElement("template");
    next.innerHTML = html;
    const anchor = [...stage.querySelectorAll(".clip, .removed-item, .moment")].find(
      (el) => el.getBoundingClientRect().bottom > 0,
    );
    const top = anchor?.getBoundingClientRect().top;
    reconcile(stage, next.content);
    if (anchor?.id) {
      const replacement = document.getElementById(anchor.id);
      const shift = replacement ? replacement.getBoundingClientRect().top - top : 0;
      if (shift) window.scrollBy(0, shift);
    }
  }

  function pathFor(view, day, offset, q, target, line) {
    if (view === "clips")
      return apiPath("records", { day, offset, limit: pageLimit, q, target_clip: target, target_line: line });
    if (view === "removed" || view === "trash")
      return apiPath(view === "removed" ? "hidden" : "trash", { day, offset, limit: pageLimit });
    return apiPath("day", { view: "summary", day });
  }

  async function reloadOpen(fresh, quiet) {
    const editing = sentenceEditor.current();
    // A match below the three-name preview can change without changing
    // the summary. Refresh open sentence windows when the scan finishes.
    const matched = fresh.backfill && !["running", "queued"].includes(fresh.backfill.state) &&
      fresh.backfill.revision !== data.backfill?.revision;
    const prior = new Map(data.clips.map((c) => [c.id, c]));
    const updated = new Map();
    await Promise.all(fresh.clips.map(async (c) => {
      const old = prior.get(c.id);
      if (!old?.detail || old.loading) return;
      const target = old.detail.lines.some((l) => l.id === editing) ? editing : null;
      const changed = !quiet || matched || target || c.day_line_count !== old.day_line_count ||
        old.preview !== c.preview || old.speakers.join() !== c.speakers.join() ||
        old.refine?.state !== c.refine?.state || old.speaker_state !== c.speaker_state ||
        old.detail.lines.some((l) => busy(l.refine?.state));
      if (changed) {
        const view = old.detail;
        updated.set(view, await getDetail(fresh.day, c.id, view.offset, target));
      }
    }));
    // While waiting, the reader may have expanded, collapsed or turned the
    // page in a clip. Preserve whichever window the reader selected last.
    fresh.clips.forEach((c, i) => {
      const old = prior.get(c.id);
      if (old?.loading) fresh.clips[i] = old;
      else if (old?.detail) {
        c.cloudOffset = old.cloudOffset;
        applyDetail(c, updated.get(old.detail) || old.detail);
      }
    });
  }

  async function fetchPage(d, view, opts, same) {
    const q = view === "clips" ? opts.q ?? (same ? data.query : "") : "";
    const offset = opts.offset ?? (same ? data.offset : 0);
    const preserve = same && opts.offset === undefined && opts.q === undefined;
    const editing = sentenceEditor.current();
    const target = preserve && view === "clips"
      ? data.lines.find((l) => l.id === editing)?.clip || data.clips.find((c) => c.detail)?.id
      : null;
    const fresh = await api(pathFor(view, d, offset, q, target, opts.line));
    fresh.query = q;
    fresh.paged = true;
    return fresh;
  }

  function pendingUpdates() {
    return data.busy || memberManager.checking() || data.highlights?.some(highlightBusy);
  }
  function schedule(delay = 2400) {
    clearTimeout(poll);
    if (data?.paged && pendingUpdates()) poll = setTimeout(check, delay);
  }
  async function check() {
    const id = seq;
    if (!data || !pendingUpdates()) return;
    if (document.hidden || data.clips.some((c) => c.loading)) return schedule();
    try {
      const state = await api(apiPath("day/status", { day: data.day }));
      if (id !== seq) return;
      memberManager.progress(state.backfill);
      // The favorites feed can contain work from dates outside day/status.
      if (state.revision !== data.revision || state.busy !== data.busy || state.voice_compute !== data.voice_compute ||
          ((tab === "stars" || !state.busy) && data.highlights?.some(highlightBusy)))
        return await load(data.day, { quiet: true });
      schedule();
    } catch {
      if (id === seq) schedule(6000);
    }
  }
  return { clear, toolbar, pager, mark, expand, changePage, paint, fetchPage, reloadOpen, syncLines, schedule, lineLimit };
})();

async function load(d, opts = {}) {
  const id = ++seq;
  clearTimeout(poll);
  const view = opts.view ?? tab;
  const same = d === data?.day && Boolean(data) && tab === view;
  const preserve = same && opts.offset === undefined && opts.q === undefined;
  try {
    let fresh;
    if (reader.enabled()) {
      try {
        fresh = await reader.fetchPage(d, view, opts, same);
      } catch (e) {
        if (id !== seq || data || e.status !== 404) throw e;
        reader.disable();
      }
    }
    if (!fresh && data && !data.paged) {
      fresh = await api("day?day=" + d);
    } else if (!fresh) {
      try {
        fresh = await records.fetchPage(d, view, opts, same);
      } catch (e) {
        // During a rolling upgrade a pre-pagination server only has /day.
        if (data || e.status !== 404) throw e;
        fresh = await api("day" + (d ? "?day=" + d : ""));
      }
    }
    if (id !== seq) return false;
    if (preserve && fresh.paged && (view === "files" || (view === "clips" && !fresh.reader))) {
      await records.reloadOpen(fresh, opts.quiet);
      if (id !== seq) return false;
    }
    if (data?.day !== fresh.day) {
      preferredDraft.clear();
      removals.reset();
      records.clear();
    }
    data = fresh;
    tab = view;
    if (data.paged && !(data.reader && view === "clips")) records.syncLines();
    $("#logout").hidden = Boolean(data.lan);
    $("#login").hidden = true;
    $("#workspace").hidden = false;
    render(preserve && data.paged);
    memberManager.progress(data.backfill);
    if (data.paged) records.schedule();
    else if (busy(data.daily.state) || data.recordings.some((r) => busy(r.state)) || transcriptBusy(data))
      poll = setTimeout(() => load(data.day).catch(say), 2400);
    return true;
  } catch (e) {
    if (id !== seq) return false;
    records.schedule(6000);
    if (!opts.quiet) throw e;
    return false;
  }
}
