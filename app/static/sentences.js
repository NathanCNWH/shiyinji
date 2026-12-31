"use strict";

const sentenceEditor = (() => {
  const panel = $("#line-panel"),
    confirmPanel = $("#confirm-line");
  const audio = $("#line-audio"),
    preview = $("#confirm-audio");
  const linePlayback = playback(audio, "line");
  const field = $("#line-text"),
    save = $("#save-line"),
    request = $("#request-line");
  const submit = $("#submit-line");
  let edit = null;

  function find() {
    return edit && familyEnabled() && data.lines.find((line) => line.id === edit.id);
  }

  function validRange(line) {
    const clip = data.clips.find((item) => item.id === line.clip);
    return clip && line.start_ms >= clip.start_ms && line.end_ms <= clip.end_ms && line.end_ms > line.start_ms;
  }

  const range = (line) => {
    const time = (t) => clock(t) + "." + String(t % 1000).padStart(3, "0");
    return `${time(line.start_ms)} – ${time(line.end_ms)}`;
  };
  const duration = (line) => `${(line.end_ms - line.start_ms) / 1000} 秒`;

  function changed() {
    return edit && edit.saved !== field.value.trim();
  }

  function buttons() {
    const line = find();
    const dirty = changed();
    const status = $("#line-edits");
    const stale = line && line.text_version !== edit.version;
    save.disabled = !line || edit.saving || !dirty || !field.value.trim() || stale;
    $("#delete-line").hidden = !removals.linesEnabled();
    $("#delete-line").disabled = !line || edit.saving || edit.submitting || stale;
    $("#use-initial").disabled = !line || edit.saving || field.value === line.initial_text;
    $("#use-candidate").disabled = !line || edit.saving || field.value === line.refine?.text;
    status.textContent = dirty ? "尚未保存" : edit?.version ? "已修改" : "";
  }

  // Keep the version and textarea fixed across day polling, including late ASR responses.
  function refresh() {
    if (!edit || !panel.open) return;
    const line = find();
    buttons();
    if (!line) {
      request.disabled = true;
      $("#line-status").textContent = "当前记录已变化，请复制未保存的文字后重新打开。";
      return;
    }
    const state = line.refine?.state;
    const candidate = state === "done" ? line.refine.text?.trim() : "";
    const stale = line.text_version !== edit.version;
    $("#line-speaker").innerHTML = `${text(line.speaker || "待确认")}${icon("pencil")}`;
    $("#line-conflict").hidden = !stale;
    $("#line-latest").textContent = stale ? line.text : "";
    $("#candidate").hidden = !candidate;
    $("#line-result").textContent = candidate || "";
    request.hidden = state === "done";
    request.disabled = busy(state) || edit.submitting || edit.saving || !validRange(line);
    const action = busy(state) ? "本句复转中" : state === "error" ? "重试本句复转" : "重新转写本句";
    request.innerHTML = icon("cloud") + action;
    const note = $("#line-status");
    note.classList.toggle("warn", state === "error");
    if (!validRange(line)) note.textContent = "本句时间超出片段范围，无法试听或复转。";
    else if (state === "error")
      note.textContent = line.refine.error || "上次复转未完成，请核对调用记录后手动重试。";
    else if (busy(state)) note.textContent = "你可以继续编辑，候选返回时会保留这里的修改。";
    else if (state === "done")
      note.textContent = candidate ? "请核对候选，采用后仍需保存正文。" : "本次复转未识别到文字，原稿已保留。";
    else note.textContent = "复转只发送这一句。保存正文不会更改初稿。";
  }

  function open(id) {
    if (!familyEnabled() || edit) return;
    const line = data.lines.find((l) => String(l.id) === String(id));
    if (!line) return;
    mainPlayback.pause();
    edit = { id: line.id, version: line.text_version, saved: line.text, saving: false, submitting: false };
    reader.lineActions(line);
    field.value = line.text;
    $("#line-initial").textContent = line.initial_text;
    $("#line-range").textContent = range(line);
    $("#line-duration").textContent = duration(line);
    audio.hidden = !validRange(line);
    if (!audio.hidden) linePlayback.setSource({ url: "/api/audio/line/" + line.id, enhance: data.paged });
    panel.showModal();
    panel.scrollTop = 0;
    refresh();
  }

  function replaceWith(value) {
    if (!edit || !value || edit.saving) return;
    if (changed() && !confirm("替换尚未保存的文字？")) return;
    field.value = value;
    buttons();
    field.focus();
  }

  field.oninput = buttons;
  $("#delete-line").onclick = () => {
    const line = find(),
      current = edit;
    if (!line || $("#delete-line").disabled || !removals.linesEnabled()) return;
    linePlayback.pause();
    removals.open("line", line.id, changed(), () => {
      if (current === edit) panel.close();
    });
  };
  $("#use-initial").onclick = () => replaceWith(find()?.initial_text);
  $("#use-candidate").onclick = () => replaceWith(find()?.refine?.text);
  $("#reload-line").onclick = () => {
    const line = find();
    if (!line || (changed() && !confirm("放弃未保存的修改，载入最新正文？"))) return;
    edit.version = line.text_version;
    edit.saved = field.value = line.text;
    refresh();
  };

  $("#line-speaker").onclick = () => {
    const line = find();
    if (!line) return;
    linePlayback.pause();
    openSpeaker(line);
  };
  $("#register-sample").onclick = () => {
    const line = find();
    if (!line) return;
    linePlayback.pause();
    memberManager.open(line);
  };

  request.onclick = () => {
    const line = find();
    if (!line || request.disabled || line.refine?.state === "done" || !validRange(line)) return;
    linePlayback.pause();
    if (!data.cloud_asr) {
      toast("请先配置百炼密钥，再确认复转。");
      return settings().catch(say);
    }
    preview.src = "/api/audio/line/" + line.id;
    $("#confirm-range").textContent = range(line);
    $("#confirm-length").textContent = "本句 · " + duration(line) + " · 降噪";
    $("#confirm-quote").textContent = field.value;
    $("#confirm-retry").hidden = line.refine?.state !== "error";
    confirmPanel.showModal();
  };

  submit.onclick = async () => {
    const line = find(),
      current = edit;
    if (!line || !confirmPanel.open || current.submitting || !validRange(line) || !data.cloud_asr) return;
    if (busy(line.refine?.state) || line.refine?.state === "done") {
      confirmPanel.close();
      return;
    }
    current.submitting = true;
    submit.disabled = true;
    request.disabled = true;
    preview.pause();
    try {
      await api("refine/line/" + line.id, { confirm: true });
      if (edit === current) confirmPanel.close();
      if (data) await load(data.day);
    } catch (e) {
      // A lost response is not authorization to submit a second time.
      if (edit === current) confirmPanel.close();
      if (data) await load(data.day).catch(() => {});
      say(e);
    } finally {
      current.submitting = false;
      submit.disabled = false;
      if (edit === current) refresh();
    }
  };
  confirmPanel.onclose = () => clearAudio(preview);

  save.onclick = async () => {
    const line = find(),
      current = edit;
    if (!line || save.disabled || current.saving || !changed() || current.version !== line.text_version) return;
    const value = field.value.trim();
    if (!value || value.length > 2000) return toast("正文应为 1 至 2000 字。");
    current.saving = true;
    field.readOnly = true;
    buttons();
    try {
      await api(`line/${current.id}/text`, { text: value, version: current.version });
      if (edit === current) panel.close();
      if (data) await load(data.day);
      toast("这句话已保存，转写初稿仍可查看。");
    } catch (e) {
      if (data && e.status === 409) await load(data.day).catch(() => {});
      say(e);
    } finally {
      current.saving = false;
      field.readOnly = false;
      if (current === edit) refresh();
    }
  };

  function close() {
    if (edit?.saving || (changed() && !confirm("放弃这句话尚未保存的修改？"))) return;
    panel.close();
  }
  $("#close-line").onclick = $("#cancel-line").onclick = close;
  panel.oncancel = (event) => {
    event.preventDefault();
    close();
  };
  panel.onclose = () => {
    edit = null;
    linePlayback.clear();
    field.value = "";
    for (const id of ["line-initial", "line-result", "line-latest", "confirm-quote", "line-speaker"])
      $("#" + id).textContent = "";
  };
  return { open, refresh, current: () => edit?.id };
})();
