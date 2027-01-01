"use strict";

// The draft selector is view state only. Neither text is ever overwritten.
const preferredDraft = new Map();
const refinePanel = $("#refine-panel");
const speakerPanel = $("#speaker-panel");
const refineAudio = $("#refine-audio");
const speakerAudio = $("#speaker-audio");
const speakerPlayback = playback(speakerAudio, "speaker", renderListen);
const refineButton = $("#confirm-refine");
const matchingHighlights = new Set();
let target = null,
  correction = null;

function highlightMode() {
  if (!data.auto_highlight_asr) return "千问 3.1 自动精转未启用";
  if (!data.cloud_asr) return "千问 3.1 自动精转待配置百炼密钥";
  return "千问 3.1 自动精转已启用";
}

function highlightNotice() {
  const intro = "整理高光会将转写文字发给已配置的文字模型。";
  if (!data.auto_highlight_asr)
    return intro + "自动精转未启用。手动确认复转后，选中的音频会发送给阿里云百炼，按用量计费。";
  return intro + (data.cloud_asr ? "已启用自动精转。" : "配置百炼密钥后，自动精转才会生效。") +
    "手动或定时整理后，符合条件的高光音频会自动发送给阿里云百炼，千问 3.1 按用量计费。声纹在日记服务器本地比对。";
}

function recordingNotice() {
  return (
    "请先征得家人同意。" +
    (data.voice_route==="local"?"日记服务在本机完成降噪和离线初转，模型未配置时保留任务。":data.asr ? "降噪后的语音片段经电脑转发给 Qwen3 语音服务器，日记保留降噪录音和转写结果。" : "降噪后将等待语音转发就绪。") +
    highlightNotice()
  );
}

function highlightBusy(item) {
  const r = item.refine;
  return busy(r?.state) || (r?.state === "done" && r.match_state === "pending");
}

function highlightStatus(item) {
  const r = item.refine;
  if (r?.state === "blocked") return "已保护 · 已停止处理";
  if (r?.state === "error") return "精转失败 · 保留原稿";
  if (r?.match_state === "pending") return "精转完成 · 正在本地匹配";
  if (r?.state === "queued") return "精转排队中";
  if (busy(r?.state)) return "千问 3.1 精转中";
  if (r?.state === "done") {
    if (r.match_state === "error") return "精转完成 · 本地匹配失败";
    if (r.enhanced) return r.lines?.length ? "千问 3.1 已精转" : "未识别到文字 · 保留原稿";
    return "已有复转稿";
  }
  return "";
}

function transcriptBusy(day) {
  return (
    day.clips.some((c) => busy(c.refine?.state) || busy(c.speaker_state)) ||
    (day.family === true && day.lines.some((l) => busy(l.refine?.state))) ||
    day.highlights.some(highlightBusy)
  );
}

function showingRefined(item) {
  const r = item.refine;
  const selected = preferredDraft.get(item.id);
  return r?.state === "done" && (r.enhanced
    ? !!r.lines?.length && selected !== "initial"
    : selected === "cloud" || (selected == null && r.match_state === "error" && !!r.text));
}

function refineAction(kind, item) {
  const state = item.refine?.state;
  if (kind === "highlight" && state === "blocked") return "";
  if (kind === "highlight" && item.refine?.match_state === "pending")
    return '<span class="task">正在本地匹配讲话人</span>';
  if (kind === "highlight" && data.auto_highlight_asr && state === "done" && item.refine.match_state === "error")
    return `<button class="refine" data-rematch-highlight="${text(item.id)}">${icon("people")}仅重试本地声纹匹配</button>`;
  if (state === "done" || (kind === "clip" && !item.done)) return "";
  if (busy(state)) return `<span class="task">${state === "queued" ? "云端排队中" : "云端复转中"}</span>`;
  return `<button class="refine" data-kind="${kind}" data-refine="${item.id}">${icon("cloud")}${
    (state === "error" ? "重试" : "") + (kind === "clip" ? "复转整段" : "复转高光")
  }</button>`;
}

function refineError(item) {
  if (item.refine?.state === "blocked")
    return `<small class="warn">${text(item.refine.error || "高光来源受保护，已跳过音频上传。")}</small>`;
  if (item.refine?.state === "done" && item.refine.match_state === "error")
    return '<small class="warn">本地声纹匹配未完成。已保留精转稿，无需再次上传音频。</small>';
  return item.refine?.state === "error"
    ? `<small class="warn">${text(item.refine.error || "云端转写未完成")} 请核对调用记录后再手动重试。</small>`
    : "";
}

function draftControl(kind, item) {
  const name = kind === "highlight" ? "高光初稿" : familyEnabled() ? "正文" : "原稿";
  if (item.refine?.state !== "done" || (item.refine.enhanced && !item.refine.lines?.length)) return "";
  const cloud = showingRefined(item);
  return `<div role="group" class="drafts" aria-label="查看不同转写稿">
    <button data-draft="initial" data-item="${item.id}" aria-pressed="${!cloud}">${name}</button>
    <button data-draft="cloud" data-item="${item.id}" aria-pressed="${cloud}">${item.refine.enhanced ? "精转对话" : "复转稿"}</button>
  </div>`;
}

function speakerAction(clip) {
  if (busy(clip.speaker_state)) return '<small class="task">正在匹配讲话人</small>';
  if (!data.speaker_ready) return "<small>自动匹配暂不可用，可手动更正。</small>";
  const label = clip.speaker_state === "done" ? "重新匹配讲话人" : "匹配讲话人";
  return `<button class="plain match" data-match="${clip.id}" title="仅在本机整理这次会话，保留手动更正">${icon("people")}${label}</button>`;
}

function utterance(line) {
  const label = text(line.speaker || "待确认");
  const badge =
    !familyEnabled() || line.speaker_manual
      ? ""
      : line.speaker_source === "auto"
        ? "自动"
        : line.speaker_source === "sample"
          ? "样本"
          : "";
  const mark = line.speaker_manual ? "已手动更正" : badge ? badge + " · 点此更正" : "点此更正";
  const who = `<button class="person${line.speaker_manual ? " manual" : ""}" data-speaker="${line.id}"
    title="${label} · ${mark}" aria-label="更正 ${clock(line.start_ms)} 的讲话人，当前为${label}${badge ? "，" + badge : ""}">
    <span>${label}</span>${badge ? `<small>${badge}</small>` : icon("pencil")}</button>`;
  const listen = `data-play="${line.clip}" data-mode="clean" data-line="${line.id}"`;
  const duration = playbackTime(line.end_ms - line.start_ms);
  const when = `<time>${clock(line.start_ms)}${line.end_ms - line.start_ms < 1000 ? `<small>${duration}</small>` : ""}</time>`;
  if (!familyEnabled())
    return `<div class="utterance">${who}
    <button class="sentence" ${listen}>${when}<span>${text(line.text)}</span></button>
  </div>`;
  const state = line.refine?.state;
  const note = busy(state)
    ? "复转中"
    : state === "error"
      ? "复转失败"
      : state === "done" && line.refine.text && line.refine.text !== line.text && !line.text_version
        ? "有候选"
        : "";
  return `<div class="utterance editable" id="line-${line.id}">
    <button class="line-play" ${listen} aria-label="回听 ${clock(line.start_ms)} 这一句，${duration}">${icon("play")}</button>
    ${when}${who}
    <button class="edit-text" data-edit-line="${line.id}" title="编辑、复转或隐藏这句话">${records.mark(line.text)}${
      note ? `<small>${note}</small>` : ""
    }</button>
  </div>`;
}
function highlightRange(item, line) {
  const { audio_start_ms: start, audio_end_ms: end } = line;
  if (!Number.isSafeInteger(start) || !Number.isSafeInteger(end) ||
      start < 0 || start >= end || end > (item.duration_ms ?? item.end_ms - item.start_ms)) return null;
  return [start, end];
}

function cloudLines(kind, item) {
  const result = item.refine;
  if (!result.lines?.length) return `<div class="quote">${text(result.text || "未识别到文字。")}</div>`;
  const mode = kind === "clip" ? "clean" : "highlight";
  // Cloud speaker numbers are scoped to the individual request, never a session.
  const paged = data.paged && kind === "clip";
  const offset = item.cloudOffset || 0, total = result.lines.length, limit = records.lineLimit;
  const rows = paged ? result.lines.slice(offset, offset + limit) : result.lines;
  const enhanced = kind === "highlight" && result.enhanced;
  return `<div class="refined-lines">${rows
    .map(
      (s, index) =>
        `<button class="sentence" data-play="${item.id}" data-mode="${mode}" data-line="cloud-${offset + index}" ${enhanced && !highlightRange(item,s) ? "disabled" : ""}>
      <time>${clock(s.start_ms)}</time><span>${enhanced ? `<b>${text(s.speaker || "待确认")}</b>　` : ""}${text(s.text)}</span>
    </button>`,
    )
    .join("")}</div>` + (paged ? records.pager({ offset, total, limit, has_more: offset + limit < total }, item.id) : "");
}

async function transcriptAction(b) {
  const a = b.dataset;
  if (a.draft) {
    preferredDraft.set(a.item, a.draft);
    render(data.paged);
    $$("[data-draft]")
      .find((el) => el.dataset.item === a.item && el.dataset.draft === a.draft)
      ?.focus({ preventScroll: true });
  } else if (a.rematchHighlight) {
    const id = a.rematchHighlight;
    const item = data.highlights.find((h) => h.id === id);
    if (!data.auto_highlight_asr || item?.refine?.state !== "done" || item.refine.match_state !== "error" ||
        matchingHighlights.has(id) || !confirm("使用已有精转稿在本地重新匹配讲话人？不会再次上传音频。")) return;
    matchingHighlights.add(id);
    b.disabled = true;
    try {
      await api("highlight/" + id + "/rematch", { confirm: true });
      if (data) {
        toast("已提交本地声纹匹配。");
        await load(data.day, { refresh: true });
      }
    } finally {
      matchingHighlights.delete(id);
      b.disabled = false;
    }
  } else if (a.refine) {
    const items = a.kind === "clip" ? data.clips : data.highlights;
    const item = items.find((i) => i.id === a.refine);
    if (
      item &&
      (a.kind === "highlight" || item.done) &&
      !busy(item.refine?.state) &&
      !["done", "blocked"].includes(item.refine?.state)
    )
      openRefine(a.kind, item);
  } else if (a.speaker) {
    const line = data.lines.find((l) => String(l.id) === a.speaker);
    if (line) openSpeaker(line);
  } else if (a.match) {
    b.disabled = true;
    try {
      await api("speakers/" + a.match, {});
      toast("已开始整理本次会话的讲话人，手动更正会保留。");
      await load(data.day);
    } finally {
      b.disabled = false;
    }
  }
}

function clearAudio(audio) {
  audio.pause();
  audio.removeAttribute("src");
  audio.load();
}

function openRefine(kind, item) {
  const isClip = kind === "clip";
  const mode = isClip ? "clean" : "highlight";
  mainPlayback.pause();
  target = { kind, id: item.id };
  $("#refine-title").textContent = isClip ? "复转整个录音片段" : "复转这条高光";
  $("#refine-name").textContent = isClip
    ? "录音片段 · " + recordingName(data.recordings.find((r) => r.id === item.parent))
    : "高光 · " + item.title;
  $("#refine-range").textContent =
    `${clock(item.start_ms)} – ${clock(item.end_ms)} · ${dur(item.duration_ms ?? item.end_ms - item.start_ms)} · ${
      isClip || !item.has_original ? "降噪音频" : "历史高光音频"
    }`;
  refineAudio.src = "/api/audio/" + item.id + "/" + mode;
  $("#refine-info").textContent =
    (isClip
      ? "将上面一整段降噪音频发送给阿里云百炼。" +
        (familyEnabled() ? "如需只转一句，请取消并直接点那句话的文字。" : "")
      : "只将上面这段高光音频发送给阿里云百炼。") + "千问 3.1 按实际用量计费，原稿保留，之后可以切换查看。";
  const warning = $("#refine-warning");
  warning.textContent = !data.cloud_asr
    ? "尚未配置百炼密钥。保存设置后请重新选择要转写的音频。"
    : item.refine?.state === "error"
      ? "上次调用可能已计费。请先核实控制台记录，确认后将再次发送。"
      : "";
  warning.hidden = !warning.textContent;
  refineButton.textContent = data.cloud_asr ? (isClip ? "确认发送整段" : "确认发送高光") : "去配置百炼";
  refinePanel.showModal();
}

refinePanel.onclose = () => {
  target = null;
  clearAudio(refineAudio);
};
refinePanel.oncancel = (event) => {
  if (refineButton.disabled) event.preventDefault();
};

refineButton.onclick = async () => {
  if (!target || refineButton.disabled) return;
  const { kind, id } = target;
  if (!data.cloud_asr) {
    refinePanel.close();
    await settings().catch(say);
    return;
  }
  const controls = [...refinePanel.querySelectorAll("button")];
  controls.forEach((b) => (b.disabled = true));
  refineButton.textContent = "正在提交…";
  try {
    await api(`refine/${kind}/${id}`, { confirm: true });
    if (!data) return;
    preferredDraft.set(id, "cloud");
    refinePanel.close();
    toast("已提交千问 3.1，完成后会显示复转稿。");
    await load(data.day);
  } catch (e) {
    if (refinePanel.open) refinePanel.close();
    if (data) {
      // A timed-out POST may have reached the server. Never retry automatically.
      await load(data.day).catch(() => {});
      say(e);
    }
  } finally {
    controls.forEach((b) => (b.disabled = false));
    refineButton.textContent = "确认发送并转写";
  }
};

function openSpeaker(line) {
  mainPlayback.pause();
  const clip = data.clips.find((c) => c.id === line.clip);
  const members = line.member_options || [];
  correction = { id: line.id, members, chosen: members.find((m) => m.id === line.member_id) };
  $("#speaker-family").hidden = !members.length;
  $("#speaker-members").innerHTML = members.map((m) =>
    `<button type="button" data-member-id="${m.id}" aria-pressed="${m.id === line.member_id}">${text(m.name)}${m.role && m.role !== m.name ? ` <small>· ${text(m.role)}</small>` : ""}</button>`
  ).join("");
  speakerPlayback.setSource({
    url: familyEnabled() ? "/api/audio/line/" + line.id : "/api/audio/" + line.clip + "/clean",
    enhance: data.paged,
    start: familyEnabled() ? 0 : Math.max(0, (line.start_ms - clip.start_ms) / 1000 - 0.25),
    end: familyEnabled() ? null : (line.end_ms - clip.start_ms) / 1000 + 0.35,
  });
  $("#speaker-duration").textContent = playbackTime(line.end_ms - line.start_ms);
  $("#speaker-quote").textContent = line.text;
  $("#speaker-register").hidden = !familyEnabled();
  $("#speaker-options").innerHTML = (line.speaker_options || [])
    .map((label) => `<button type="button" data-label="${text(label)}">${text(label)}</button>`)
    .join("");
  $("#speaker-name").value = line.speaker === "待确认" ? "" : line.speaker || "";
  $("#undo-speaker").hidden = !line.speaker_manual;
  speakerPanel.showModal();
}

function renderListen() {
  $("#speaker-listen").innerHTML = speakerPlayback.active() ? "暂停" : icon("play") + "回听这一句";
}

$("#speaker-listen").onclick = () => correction && speakerPlayback.toggle();
$("#speaker-register").onclick = () => {
  if (!familyEnabled() || !correction) return;
  const line = data.lines.find((l) => l.id === correction.id);
  if (line) {
    speakerPlayback.pause();
    memberManager.open(line);
  }
};
function chooseMember(member) {
  if (!correction) return;
  correction.chosen = member;
  if (member) $("#speaker-name").value = member.name;
  for (const b of $("#speaker-members").querySelectorAll("[data-member-id]"))
    b.setAttribute("aria-pressed", String(Number(b.dataset.memberId) === member?.id));
}
$("#speaker-members").onclick = (event) => {
  const b = event.target.closest("[data-member-id]");
  if (correction && b) chooseMember(correction.members.find((m) => m.id === Number(b.dataset.memberId)));
};
$("#speaker-name").oninput = () => chooseMember(null);
$("#speaker-options").onclick = (event) => {
  const b = event.target.closest("[data-label]");
  if (b) {
    chooseMember(null);
    $("#speaker-name").value = b.dataset.label;
  }
};
speakerPanel.onclose = () => {
  correction = null;
  speakerPlayback.clear();
  $("#speaker-name").value = "";
  $("#speaker-quote").textContent = "";
  $("#speaker-options").replaceChildren();
  $("#speaker-members").replaceChildren();
};
async function saveSpeaker(label) {
  const submit = $("#save-speaker"),
    undo = $("#undo-speaker");
  if (!correction || submit.disabled) return;
  submit.disabled = undo.disabled = true;
  const editing = correction;
  try {
    const member = editing.chosen;
    await api(`line/${editing.id}/speaker`, member && member.name === label ? { member_id: member.id } : { label });
    if (correction === editing) speakerPanel.close();
    if (data) await load(data.day);
    toast(label ? "已更正这句话的讲话人。" : "已恢复自动判断。");
  } catch (e) {
    say(e);
  } finally {
    submit.disabled = undo.disabled = false;
  }
}
$("#speaker-form").onsubmit = (e) => {
  e.preventDefault();
  const value = $("#speaker-name").value.trim();
  if (!value) return toast("请选择讲话人或输入称呼。");
  return saveSpeaker(value);
};
$("#undo-speaker").onclick = () => saveSpeaker("");
