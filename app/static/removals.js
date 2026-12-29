"use strict";

// Only the server owns the two deletion flags. Restoring a clip must never
// fan out into requests to restore any of its individual sentences.
const removals = (() => {
  const panel = $("#remove-panel"),
    submit = $("#confirm-remove");
  const undo = $("#remove-undo"),
    undoButton = $("#undo-remove");
  let selection = null,
    latest = null,
    timeout = 0,
    pending = false;

  function linesEnabled() {
    // 0.6 already supported single-line deletion. Earlier versions did not.
    return familyEnabled() && Array.isArray(data.hidden);
  }
  function clipsEnabled() {
    return data?.clip_delete === true && Array.isArray(data.hidden_clips);
  }
  function hiddenItems() {
    const clips = clipsEnabled() ? data.hidden_clips : [];
    const parents = new Set(clips.map((c) => c.id));
    const lines = linesEnabled() ? data.hidden.filter((l) => !parents.has(l.clip)) : [];
    return { clips, lines };
  }
  function updateTab() {
    const enabled = linesEnabled() || clipsEnabled();
    $("#removed-tab").hidden = !enabled;
    if (!enabled && tab === "removed") tab = "clips";
    const { clips, lines } = hiddenItems();
    const count = clips.length + lines.length;
    $("#removed-count").hidden = !count;
    $("#removed-count").textContent = count > 99 ? "99+" : String(count);
  }
  function hideUndo() {
    latest = null;
    clearTimeout(timeout);
    undo.hidden = true;
  }
  function reset() {
    selection = null;
    if (panel.open) panel.close();
    hideUndo();
  }
  function interval(item) {
    const { start_ms: start, end_ms: end } = item;
    const time = (ms) =>
      clock(ms) +
      (ms % 1000
        ? "." +
          String(ms % 1000)
            .padStart(3, "0")
            .replace(/0+$/, "")
        : "");
    const date = (ms) => ts(ms).slice(0, 10);
    const cross = date(start) !== date(end);
    const span = end - start;
    const duration = (span >= 60000 ? Math.floor(span / 60000) + " 分 " : "") + (span % 60000) / 1000 + " 秒";
    return `${date(start)} · ${time(start)} – ${cross ? date(end) + " " : ""}${time(end)} · ${duration}`;
  }

  function summary(kind, item) {
    if (kind === "line") return interval(item) + " · 1 句";
    const visible = item.visible_line_count ?? item.line_count;
    const count = Number.isInteger(visible)
      ? `${visible} 句`
      : `当天可见 ${data.lines.filter((l) => l.clip === item.id).length} 句`;
    return `${interval(item)} · ${count}`;
  }
  function clipButton(c) {
    if (!clipsEnabled()) return "";
    if (!c.done) return '<button class="delete-item" title="转写完成后可删除" disabled>删除本段</button>';
    return `<button class="delete-item" data-remove-clip="${text(c.id)}">${icon("trash")}删除本段</button>`;
  }
  function lookup(kind, id) {
    const items =
      kind === "line" && linesEnabled() ? data.lines : kind === "clip" && clipsEnabled() ? data.clips : [];
    return items.find((item) => String(item.id) === String(id) && (kind !== "clip" || item.done));
  }
  function open(kind, id, dirty = false, onDeleted = null) {
    if (panel.open || pending) return;
    const item = lookup(kind, id);
    if (!item) return;
    const line = kind === "line";
    const rec = line ? null : data.recordings.find((r) => r.id === item.parent);
    const scope = summary(kind, item);
    selection = { kind, id: item.id, day: data.day, scope, version: item.text_version, onDeleted };
    $("#remove-title").textContent = line ? "删除这句？" : "删除本段？";
    $("#remove-range").textContent = scope;
    $("#remove-item").textContent = line ? item.text : rec ? recordingName(rec) : "录音片段";
    $("#remove-scope").textContent = line
      ? "只隐藏这句话，其余对话不受影响。"
      : "只隐藏这个录音片段，同一场对话的其他片段不受影响。恢复本段时，此前单独删除的句子仍会隐藏。";
    $("#remove-unsaved").hidden = !dirty;
    $("#remove-error").hidden = true;
    submit.textContent = line ? "确认删除这句" : "确认删除本段";
    player.pause();
    panel.showModal();
    panel.scrollTop = 0;
  }

  function list() {
    const { clips, lines } = hiddenItems();
    const count = [
      clips.length && `${clips.length} 个录音片段`,
      lines.length && `${lines.length} 句单独移除的文字`,
    ]
      .filter(Boolean)
      .join(" · ");
    const head = `<p class="guide">${text(data.day)} · ${count}。${
      clips.length ? "恢复片段后，原先单独删除的句子仍在这里，可另行恢复。" : "恢复后可在「录音与文字」中查看。"
    }</p>`;
    if (!clips.length && !lines.length)
      return empty(
        "这一天没有已移除的记录",
        "可以切换日期查看其他记录。",
        '<button data-tab="clips">返回录音与文字</button>',
      );
    function row(kind, item) {
      const line = kind === "line";
      return `<article class="paper removed-item">
        <div class="bar"><div><h3>${line ? "单句 · " + text(item.speaker || "待确认") : "录音片段 · " + text(recordingName(item))}</h3>
          <small>${text(summary(kind, item))}</small></div>
          <button data-restore="${text(item.id)}" data-restore-kind="${kind}" ${pending ? "disabled" : ""}>${line ? "恢复这句" : "恢复本段"}</button>
        </div>${line ? `<p>${text(item.text)}</p>` : ""}
      </article>`;
    }
    return head + clips.map((c) => row("clip", c)).join("") + lines.map((l) => row("line", l)).join("");
  }
  function offerUndo(item) {
    hideUndo();
    latest = item;
    $("#undo-note").textContent = item.kind === "line" ? "已移除这句话" : "已移除本段录音";
    undo.hidden = false;
    timeout = setTimeout(hideUndo, 6500);
  }

  function busyUI(active) {
    pending = active;
    submit.disabled = undoButton.disabled = active;
    for (const b of $$("[data-restore], #remove-panel [data-close]")) b.disabled = active;
  }
  panel.oncancel = (e) => {
    if (pending) e.preventDefault();
  };
  panel.onclose = () => {
    selection = null;
    $("#remove-item").textContent = "";
    $("#remove-range").textContent = "";
  };
  submit.onclick = async () => {
    const item = selection;
    if (!item || pending || !panel.open) return;
    const { kind, id, day } = item;
    const current = lookup(kind, id);
    if (
      !current ||
      day !== data.day ||
      current.text_version !== item.version ||
      summary(kind, current) !== item.scope
    ) {
      panel.close();
      return toast("这条记录已有变化，请重新核对后再删除。");
    }
    busyUI(true);
    try {
      await api(`${kind}/${encodeURIComponent(id)}/delete`, { confirm: true });
    } catch (e) {
      if (panel.open) {
        $("#remove-error").textContent = e instanceof TypeError ? "操作结果未确认，请刷新核对。" : e.message;
        $("#remove-error").hidden = false;
      }
      return;
    } finally {
      busyUI(false);
    }
    if (data?.day !== day || selection !== item) return;
    panel.close();
    item.onDeleted?.();
    if ((kind === "clip" && playing?.id === id) || (kind === "line" && playing?.line === String(id))) stop();
    offerUndo({ kind, id, day });
    await load(day).catch(say);
  };

  async function restore(kind, id) {
    if (pending || !data) return;
    const { clips, lines } = hiddenItems();
    const items = kind === "line" ? lines : kind === "clip" ? clips : [];
    const found = items.find((item) => String(item.id) === String(id));
    const matches = latest?.kind === kind && String(latest.id) === String(id) && latest.day === data.day;
    if (!found && !matches) return;
    const day = data.day;
    busyUI(true);
    try {
      await api(`${kind}/${encodeURIComponent(id)}/restore`, { confirm: true });
      if (matches) hideUndo();
      if (data?.day !== day) return;
      toast(kind === "clip" ? "已恢复本段。单独删除的句子仍保留在「已移除」。" : "已恢复这句话。");
      await load(day);
    } catch (e) {
      say(e);
      return;
    } finally {
      busyUI(false);
    }
  }
  undoButton.onclick = () => latest && restore(latest.kind, latest.id);
  return { open, linesEnabled, clipButton, list, updateTab, reset, restore };
})();
