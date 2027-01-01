"use strict";
const $ = (s) => document.querySelector(s),
  $$ = (s) => [...document.querySelectorAll(s)];
const text = (s) =>
  String(s ?? "").replace(
    /[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c],
  );
const icon = (s) => `<svg class="icon"><use href="#${s}"/></svg>`;
const ts = (t) => new Date(t + 28800000).toISOString().slice(0, 19),
  clock = (t) => ts(t).slice(11);
const dur = (ms) => {
  const s = Math.round(ms / 1000);
  return s >= 3600
    ? Math.floor(s / 3600) + "时" + Math.floor((s / 60) % 60) + "分"
    : s >= 60
      ? Math.floor(s / 60) + "分" + (s % 60) + "秒"
      : s + "秒";
};
const status = {
  queued: "排队中",
  working: "处理中",
  transcribing: "语音转写中",
  matching: "匹配讲话人中",
  waiting: "待转写",
  error: "处理失败",
  silent: "未检测到人声",
  ready: "已转写",
};
const dailyState = {
  queued: "已加入整理队列",
  working: "正在整理",
  pending: "等待转写完成",
  empty: "今天未发现合适的高光",
  partial: "有录音尚未转写",
  waiting: "待分析，请先配置文字模型",
  ready: "已完成整理",
  error: "整理未完成",
};
const busy = (s) => ["queued", "working", "transcribing", "matching"].includes(s);
let data = null,
  tab = "clips",
  poll = 0,
  flash = 0,
  seq = 0,
  endAt = null,
  playing = null;
function toast(msg) {
  const el = $("#toast");
  (document.activeElement?.closest("dialog[open]") || $("dialog[open]") || document.body).append(el);
  el.textContent = msg;
  el.hidden = false;
  clearTimeout(flash);
  flash = setTimeout(() => (el.hidden = true), 3900);
}
function showLogin() {
  reader.clear();
  clearTimeout(poll);
  removals.reset();
  records.clear();
  tab = "clips";
  seq++;
  data = null;
  preferredDraft.clear();
  $("#stage").replaceChildren();
  $("#history").replaceChildren();
  $("#stats").replaceChildren();
  stop();
  $$("dialog[open]").forEach((x) => x.close());
  $("#workspace").hidden = true;
  $("#login").hidden = false;
  $("#access").focus();
}
async function api(path, body, signal) {
  const form = body instanceof FormData;
  const opts =
    body === undefined
      ? {}
      : {
          method: "POST",
          headers: { "X-Diary": "1", ...(form ? {} : { "Content-Type": "application/json" }) },
          body: form ? body : JSON.stringify(body),
        };
  if (signal) opts.signal = signal;
  const r = await fetch("/api/" + path, opts);
  if (r.status === 401 && path !== "login") showLogin();
  const a = await r.json().catch(() => ({}));
  if (!r.ok) throw Object.assign(new Error(a.detail || "暂时无法连接服务，请稍后重试。"), { status: r.status });
  return a;
}
function say(e) {
  toast(e instanceof TypeError ? "服务连接中断，请稍后重试。" : e.message);
}
const art = `<svg class="art" viewBox="0 0 156 84" aria-hidden="true">
<ellipse cx="73" cy="75" rx="61" ry="6" fill="#e9eee8"/>
<g transform="rotate(-7 75 43)"><rect x="29" y="12" width="94" height="59" rx="9" fill="#f8dfaf" stroke="#345d50" stroke-width="2"/>
<rect x="39" y="21" width="74" height="33" rx="6" fill="#fffaf0" stroke="#345d50" stroke-width="1.7"/>
<path d="M54 36h43" stroke="#377967" stroke-width="14" stroke-linecap="round"/><circle cx="54" cy="36" r="9" fill="#fff" stroke="#345d50" stroke-width="2"/><circle cx="97" cy="36" r="9" fill="#fff" stroke="#345d50" stroke-width="2"/>
<path d="M49 71l6-11h42l6 11Z" stroke="#345d50" fill="#e6b874" stroke-width="1.8"/>
<path d="m52 36h4m39 0h4" stroke="#345d50" stroke-width="3"/></g><path d="M135 14v15m-8-8h16M16 37v10m-5-5h10" stroke="#d39645" stroke-width="3" stroke-linecap="round"/></svg>`;
function empty(title, msg, action = "") {
  return `<div class="paper empty">${art}<h2>${text(title)}</h2><p>${text(msg)}</p>${action}</div>`;
}
const imp = `<div class="choice-row"><button data-import class="primary">${icon("add")}导入录音</button><button data-phones>${icon("phone")}连接手机</button></div>`;
function renderSummary(c) {
  const session = c.session_size > 1 ? ` · 会话 ${c.session_number}（${c.session_index}/${c.session_size}）` : "";
  return clipHTML(c, c.detail?.lines || [], session);
}
function clipHTML(c, list, session) {
  const refined = showingRefined(c);
  const open = !data.paged || Boolean(c.detail);
  const label = c.loading ? "载入中…" : open ? "收起" : c.day_line_count ? `展开 ${c.day_line_count} 句` : "展开复转稿";
  const toggle = data.paged && c.done && (c.day_line_count || c.refine?.state === "done")
    ? `<button data-expand="${text(c.id)}" aria-expanded="${open}" ${c.loading ? "disabled" : ""}>${label}</button>`
    : "";
  const preview = [c.speakers?.join("、"), c.preview].filter(Boolean).map(records.mark).join(" · ");
  const audio =
    `<button data-play="${c.id}" data-mode="clean">${icon("play")}降噪</button>` +
    (c.has_original ? `<button data-play="${c.id}" data-mode="original">${icon("play")}原声</button>` : "");
  const emptyText = c.done ? "<small>这一段没有当天的转写文字，可直接回听。</small>" : "";
  const summary = preview
    ? `<button class="clip-preview" data-expand="${text(c.id)}" aria-expanded="false">${preview}</button>`
    : emptyText;
  return `<section class="clip" id="clip-${text(c.id)}">
    <div class="bar">
      <span>${clock(c.start_ms)} · ${dur(c.end_ms - c.start_ms)}${session}</span>
      <div class="actions">${toggle}${audio}${c.done ? refineAction("clip", c) : ""}${removals.clipButton(c)}</div>
    </div>
    ${refineError(c)}
    ${!open ? summary : `
    <div class="transcript-head">
      ${draftControl("clip", c)}
      ${!refined && list.length ? speakerAction(c) : ""}
    </div>
    ${!refined && c.speaker_error ? `<small class="warn">${text(c.speaker_error)}</small>` : ""}
    ${!refined && list.length && !c.speaker_state && c.engine === "qwen" ? "<small>这段旧录音的讲话人编号仅在段内有效。</small>" : ""}
    ${refined ? cloudLines("clip", c) : (list.map(utterance).join("") || emptyText) + records.pager(c.detail, c.id)}`}
  </section>`;
}
const micModes = { MIC: "常规采集", UNPROCESSED: "低处理采集", VOICE_RECOGNITION: "语音识别采集" };
// The 0.4 server can still process local recordings while the new assets deploy.
function familyEnabled() {
  return data?.family === true && typeof data.cloud_asr === "boolean";
}
function recordingName(r) {
  return r.name.replace(/ · (MIC|UNPROCESSED|VOICE_RECOGNITION)$/, (_, mode) => " · " + micModes[mode]);
}
function recordings() {
  if (!data.recordings.length && data.query)
    return empty("当天没有匹配的录音", "换一个关键词，或清除搜索查看全部录音。");
  if (!data.recordings.length && data.hidden_count)
    return empty("当天只有已隐藏的句子", "恢复后会重新出现在录音列表。", '<button data-tab="removed">查看已隐藏</button>');
  if (!data.recordings.length && data.hidden_clips?.length)
    return empty(
      "当天录音已隐藏",
      "原录音、已有高光和收藏都保留着，随时可以恢复片段。",
      '<button data-tab="removed">查看已隐藏</button>',
    );
  if (!data.recordings.length)
    return empty(
      "留下一段今天的声音",
      data.asr
        ? "录音降噪后按日记服务器设置转写，可逐句回听。"
        : "语音识别尚未就绪。可先导入录音，等语音识别服务就绪后再转写。",
      imp,
    );
  let notice = "点文字回听，点讲话人更正。";
  if (familyEnabled())
    notice = data.paged
      ? "展开片段后可逐句回听，点文字编辑或隐藏，点讲话人更正或登记样本。"
      : "点播放键回听，点文字编辑或复转本句，点讲话人更正或登记声音样本。";
  if (!data.asr) notice = "语音识别尚未就绪。新录音降噪后会等待转写。";
  // Older servers supply all lines. Paged session numbers come from the full day.
  const groups = new Map(),
    byClip = new Map(),
    byRecording = new Map();
  for (const line of data.paged ? [] : data.lines) {
    if (!byClip.has(line.clip)) byClip.set(line.clip, []);
    byClip.get(line.clip).push(line);
  }
  for (const c of data.clips) {
    if (!byRecording.has(c.parent)) byRecording.set(c.parent, []);
    byRecording.get(c.parent).push(c);
    if (data.paged) continue;
    const id = c.session_id || byClip.get(c.id)?.[0]?.session_id;
    if (!id) continue;
    if (!groups.has(id)) groups.set(id, { number: groups.size + 1, positions: new Map() });
    const group = groups.get(id);
    group.positions.set(c.id, group.positions.size + 1);
  }
  function renderClip(c) {
    if (data.paged) return renderSummary(c);
    const lines = byClip.get(c.id) || [],
      group = groups.get(c.session_id || lines[0]?.session_id);
    const session =
      group?.positions.size > 1
        ? ` · 会话 ${group.number}（${group.positions.get(c.id)}/${group.positions.size}）`
        : "";
    return clipHTML(c, lines, session);
  }
  // Simultaneous recordings can interleave. Keep adjacent parts together
  // without moving a later clip ahead of another recording's earlier one.
  const rows = [];
  if (data.paged) {
    const parents = new Map(data.recordings.map((r) => [r.id, r]));
    const items = data.clips.concat(data.recordings.filter((r) => !byRecording.has(r.id)));
    items.sort((a, b) => a.start_ms - b.start_ms || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
    for (const item of items) {
      const r = item.parent ? parents.get(item.parent) : item;
      if (rows.at(-1)?.r !== r) rows.push({ r, clips: [] });
      if (item.parent) rows.at(-1).clips.push(item);
    }
  } else {
    for (const r of data.recordings) rows.push({ r, clips: byRecording.get(r.id) || [] });
  }
  return (
    `<p class="guide${data.asr ? "" : " warn"}">${data.query
      ? `“${text(data.query)}” · 当天找到 ${data.total} 条记录`
      : data.paged && data.session_count ? `${data.session_count} 个会话 · ${notice}` : notice}</p>` +
    rows
      .map(({ r, clips }) => {
        const retry = ["waiting", "error"].includes(r.state) && (r.state === "error" || data.asr);
        return `<article class="paper" data-record="${text(r.id)}">
        <div class="bar">
          <div>
            <h3>${records.mark(recordingName(r))}</h3>
            <small>${clock(r.start_ms)} 开始 · ${r.raw_ms ? dur(r.raw_ms) + " · " : ""}${data.paged && data.total > data.limit ? "本页 " : ""}${clips.length} 个片段</small>
          </div>
          <span class="pill${r.state === "error" ? " muted-badge" : ""}">${r.state === "queued" && data.voice_compute === "waiting" ? (data.voice_route==="local"?"等待本地模型就绪":"等待语音转发恢复") : status[r.state]}</span>
        </div>
        ${r.error ? `<p class="warn">${text(r.error)}</p>` : ""}
        ${r.state === "waiting" ? `<p>${data.asr ? "语音识别已就绪，可以开始转写。" : "请检查离线模型或语音转发配置。"}</p>` : ""}
        ${retry ? `<button class="retry" data-retry="${r.id}">${r.state === "error" ? "重新处理" : "开始转写"}</button>` : ""}
        ${clips.map(renderClip).join("")}
      </article>`;
      })
      .join("")
  );
}
function highlightCard(h) {
  const links = data.paged && h.sources?.length > 1 ? h.sources.map((part, i) =>
    `<button class="plain" data-source-line="${part.first_line}">第 ${i+1} 段 · ${clock(part.start_ms)}</button>`
  ).join("") : "";
  return `<article class="paper moment" id="moment-${text(h.id)}">
    <div class="bar">
      <div>
        <small>${clock(h.start_ms)} · ${text(h.category)} · ${dur(h.duration_ms ?? h.end_ms - h.start_ms)}${highlightStatus(h) ? " · " + text(highlightStatus(h)) : ""}</small>
        <h3>${text(h.title)}</h3>
      </div>
      <button class="plain ${h.favorite ? "fav" : ""}" aria-label="${h.favorite ? "取消收藏" : "收藏"}" data-fav="${h.id}">${icon("star")}</button>
    </div>
    <p>${text(h.reason)}</p>
    ${links ? `<div class="source-links"><small>跨段对话 · 查看原句</small>${links}</div>` : ""}
    ${h.refine?.state === "done" ? `<div class="transcript-head">${draftControl("highlight", h)}</div>` : ""}
    ${showingRefined(h) ? cloudLines("highlight", h) : `<div class="quote">${text(h.quote)}</div>`}
    <div class="actions">
      <button data-mode="highlight" data-play="${h.id}">${icon("play")}回听高光</button>
      ${refineAction("highlight", h)}
    </div>
    ${refineError(h)}
  </article>`;
}
function recapTime() {
  const p=data?.preferences;
  if (p?.interval) return "每 "+p.interval+" 小时整理一次";
  if (p?.times?.length && p.times.join()!=="07:00") return "每日 "+p.times.join("、")+" 整理";
  return "每日 07:00 整理前一天";
}
function cards() {
  const hasLines = Boolean(data.line_count ?? data.lines.length);
  const fav = tab === "stars",
    list = data.highlights.filter((h) => fav ? h.favorite : h.active !== 0 && h.active !== false);
  const s = data.daily;
  const info = s.error || dailyState[s.state] || recapTime()+"的高光。";
  const active = list.length;
  const failed = data.failed_recordings || [];
  const count = s.state === "working" || s.state === "queued" || s.error
    ? (active ? `已保留 ${active} 条高光` : "")
    : active ? `已整理 ${active} 条高光` : "";
  const missing = failed.length ? `<details class="recap-errors">
      <summary>${failed.length} 段录音转写失败，未纳入整理</summary>
      ${failed.map((r) => `<button class="retry" data-retry="${text(r.id)}">重新处理 ${clock(r.start_ms)}</button>`).join("")}
    </details>` : "";
  const head = fav
    ? ""
    : `<div class="bar lead">
        <div>
          <p${s.error ? ' class="warn"' : ""}>${text([count, info].filter(Boolean).join(" · "))}</p>
          ${missing}
          <small>${text(highlightMode())}。 ${text(highlightNotice())}</small>
        </div>
        ${hasLines ? (data.llm ? `<button id="run" ${busy(s.state) ? "disabled" : ""}>${s.state ? "重新整理" : "整理高光"}</button>` : "<button data-config>配置文字模型</button>") : ""}
      </div>`;
  if (!list.length)
    return (
      head +
      empty(
        fav ? "还没有收藏" : "还没有高光",
        fav
          ? "在每日高光中点击星标，保留喜欢的片段。"
          : hasLines
            ? "入选的故事可以单独回听，也能只对这一小段重新转写。"
            : "请先完成录音转写。",
        `<button data-tab="${fav ? "cards" : "clips"}">${fav ? "查看每日高光" : "查看录音与文字"}</button>`,
      )
    );
  return head + list.map(highlightCard).join("");
}
function render(preserve = false) {
  if (data.reader) return reader.render(preserve);
  const [yr, mo, dy] = data.day.split("-"),
    dt = new Date(data.day + "T00:00:00Z");
  $("#year").textContent = yr + " 年 · 星期" + "日一二三四五六"[dt.getUTCDay()];
  $("#date-title").textContent = Number(mo) + " 月 " + Number(dy) + " 日";
  if (!preserve) $("#day").value = data.day;
  const history = data.days
    .filter((d) => d !== data.day)
    .slice(0, 8)
    .map((d) => `<button data-date="${d}">${d.slice(5).replace("-", " / ")}</button>`)
    .join("");
  if ($("#history").innerHTML !== history) $("#history").innerHTML = history;
  const lo = dt.getTime() - 28800000,
    total = data.clips.reduce((s, c) => s + Math.min(c.end_ms, lo + 86400000) - Math.max(lo, c.start_ms), 0);
  const vals = [
    [data.recording_count ?? data.recordings.length, "录音数量"],
    [dur(data.duration_ms ?? total), "保留时长"],
    [data.highlight_count ?? data.highlights.length, "精彩片段"],
  ];
  if (!preserve || $("#stats").dataset.values !== vals.join()) {
    $("#stats").dataset.values = vals.join();
    $("#stats").innerHTML =
      vals.map(([v, l]) => `<div class="stat"><b>${v}</b><small>${l}</small></div>`).join("") +
      `<div class="song" aria-hidden="true">${Array.from({ length: 35 }, (_, i) => `<i style="height:${Math.round(6 + 47 * Math.pow(Math.sin(0.49 * i), 2) * Math.sin(i * 0.09) ** 2 + 10 * Math.abs(Math.sin(i * 1.6)))}px"></i>`).join("")}</div>`;
  }
  removals.updateTab();
  records.toolbar();
  $$(".tab").forEach((b) => b.classList.toggle("selected", b.dataset.tab === tab));
  // Static files are replaced before the desktop service finishes restarting.
  // The old server's asr flag indicates a cloud key, not a local model.
  const legacy = typeof data.cloud_asr !== "boolean";
  $("#members").hidden = $("#settings-members").hidden = !familyEnabled();
  for (const button of $$("[data-import], #settings, #phones")) button.disabled = legacy;
  if (legacy) {
    $("#stage").innerHTML = empty(
      "本机服务等待重启",
      "当前服务仍使用旧版云端转写。请在脚本管理器重启本机日记服务，再刷新日记。",
      '<button data-date="' + text(data.day) + '">刷新日记</button>',
    );
    $("#connection").textContent = "新版语音转写尚未启动";
    return;
  }
  const content = tab === "clips" ? recordings() : ["removed", "trash"].includes(tab) ? removals.list() : cards();
  const footer = data.paged && ["clips", "removed", "trash"].includes(tab) ? records.pager(data, "", true) : "";
  records.paint(content + footer, preserve);
  if (familyEnabled()) sentenceEditor.refresh();
  if ($("#recap-time")) $("#recap-time").textContent = recapTime() + " · 北京时间";
  $("#connection").textContent =
    `${data.voice_route==="local" ? (data.asr?"离线转写已就绪":"等待离线转写模型") : !data.asr ? "语音转发待配置" : data.voice_compute === "waiting" ? "等待语音转发恢复" : "语音转发已配置"}  ·  文字分析${data.llm ? "已配置" : "待配置"}  ·  云端复转${data.cloud_asr ? "已配置" : "待配置"}`;
  syncPlayer();
}
const player = $("#audio");
const playbackTime = (ms) => ms < 60000 ? `${ms / 1000} 秒` : dur(ms);

// Persist only a preference. The browser streams each same-origin recording
// directly, without fetching a blob or retaining a second copy of the audio.
let enhanceQuiet = true;
try {
  enhanceQuiet = localStorage.getItem("diary.enhanceQuiet") !== "off";
} catch { /* Private browsing may disable storage. */ }
const listeningOptions = [];

// Shared by the record list, sentence editor and speaker correction dialog.
// Confirmation previews use their own unmodified media elements.
function playback(audio, prefix, changed = () => {}) {
  const state = $("#" + prefix + "-state"),
    retry = $("#" + prefix + "-retry"),
    download = $("#" + prefix + "-download"),
    option = $("#" + prefix + "-option"),
    enhance = $("#" + prefix + "-enhance");
  let track = null, attempt = 0, phase = "", watch = null, resumeAt = 0, compressed = false;
  const labels = {
    loading: "正在加载…", waiting: "缓冲中…", playing: "播放中",
    paused: "已暂停", ended: "已播完", error: "播放失败", timeout: "加载超时",
  };
  const pending = () => phase === "loading" || phase === "waiting";
  const active = () => pending() || phase === "playing";
  const failed = () => phase === "error" || phase === "timeout";

  // A stalled request may never fire error. Repeated waiting events must
  // not extend the same deadline or interfere with the next selection.
  function guardWait() {
    if (!pending()) {
      clearTimeout(watch);
      watch = null;
    } else if (watch === null) {
      const id = attempt, position = audio.currentTime;
      watch = setTimeout(() => {
        if (id !== attempt || !pending()) return;
        if (!audio.paused && audio.readyState >= 3 && audio.currentTime > position)
          return show("playing");
        resumeAt = Math.max(track.start || 0, audio.currentTime || 0);
        attempt++;
        show("timeout");
        audio.pause();
        audio.removeAttribute("src");
        audio.load();
      }, 10000);
    }
  }
  function show(next) {
    phase = next;
    guardWait();
    state.textContent = labels[next] || "";
    state.classList.toggle("warn", failed());
    retry.hidden = !failed();
    retry.textContent = compressed ? "用 WAV 重试" : "重试";
    changed();
  }
  function setSource(item, position = item.start || 0, preferMp3 = true) {
    attempt++;
    audio.pause();
    track = item;
    option.hidden = !item.enhance;
    compressed = Boolean(data?.paged && preferMp3);
    const params = [];
    if (item.enhance && enhanceQuiet) params.push("enhance=1");
    if (compressed) params.push("format=mp3");
    audio.src = item.url + (params.length ? "?" + params.join("&") : "");
    // The native download action would save the playback rendition.
    if (download) {
      download.href = item.url;
      download.download = item.url.split("/").slice(-2).join("-") + ".wav";
      download.hidden = false;
    }
    audio.currentTime = position;
    show("");
  }
  function pause() {
    attempt++;
    audio.pause();
    if (active()) show("paused");
  }
  function clear() {
    attempt++;
    track = null;
    audio.pause();
    audio.removeAttribute("src");
    audio.load();
    option.hidden = true;
    if (download) {
      download.removeAttribute("href");
      download.hidden = true;
    }
    show("");
  }
  async function start() {
    if (!track) return;
    if (failed()) setSource(track, phase === "timeout" ? resumeAt : track.start || 0, false);
    else if (phase === "ended" || audio.ended) audio.currentTime = track.start || 0;
    const id = ++attempt;
    show("loading");
    try {
      await audio.play();
      if (id === attempt && !audio.paused && (phase === "loading" || (pending() && audio.readyState >= 3)))
        show("playing");
    } catch (e) {
      // pause(), switching clips and close all invalidate this promise.
      if (id === attempt) show(e.name === "AbortError" && audio.paused ? "paused" : "error");
    }
  }
  function toggle() {
    return active() ? pause() : start();
  }

  retry.onclick = start;
  // The native controls can also pause, resume, seek and replay.
  audio.onplay = () => {
    if (!track || audio.paused) return;
    if (phase === "ended" && track.end != null) audio.currentTime = track.start;
    if (!active()) show("loading");
  };
  audio.onplaying = () => {
    if (track && !audio.paused && !audio.error) show("playing");
  };
  audio.onwaiting = audio.onstalled = () => {
    if (track && active() && !audio.paused && audio.readyState < 3) show("waiting");
  };
  audio.onpause = () => {
    if (track && audio.paused && active() && !audio.error) {
      attempt++;
      show(audio.ended ? "ended" : "paused");
    }
  };
  audio.onended = () => {
    if (track && audio.ended) show("ended");
  };
  audio.ontimeupdate = () => {
    if (track?.end != null && audio.currentTime >= track.end && active()) {
      pause();
      show("ended");
    }
  };
  audio.onerror = () => {
    if (track && audio.error && phase !== "timeout") {
      attempt++;
      show("error");
    }
  };
  enhance.checked = enhanceQuiet;
  listeningOptions.push(() => {
    enhance.checked = enhanceQuiet;
    if (!track?.enhance) return;
    const resume = active(), paused = phase === "paused";
    setSource(track, resume || paused ? audio.currentTime : track.start || 0);
    if (resume) start();
    else if (paused) show("paused");
  });
  enhance.onchange = () => {
    enhanceQuiet = enhance.checked;
    try {
      localStorage.setItem("diary.enhanceQuiet", enhanceQuiet ? "on" : "off");
    } catch { /* Keep the setting for this page. */ }
    for (const apply of listeningOptions) apply();
  };
  return { setSource, start, toggle, pause, clear, active, pending };
}

const mainPlayback = playback(player, "audio", syncPlayer);
function stop() {
  playing = null;
  endAt = null;
  mainPlayback.clear();
  $("#player").hidden = true;
}
function sameSelection({ play, mode, line }) {
  return playing && playing.id === play && playing.mode === mode && playing.line === line;
}
function syncPlayer() {
  for (const b of $$("[data-play]")) {
    const selected = Boolean(sameSelection(b.dataset) && mainPlayback.active());
    b.classList.toggle("playing", selected);
    b.classList.toggle("loading", selected && mainPlayback.pending());
    if (selected) b.setAttribute("aria-pressed", "true");
    else b.removeAttribute("aria-pressed");
  }
  if (data?.reader) reader.syncPlayback();
}
function play(b) {
  const { play: id, mode, line } = b.dataset;
  if (sameSelection(b.dataset)) return mainPlayback.toggle();
  const clip = data.clips.find((c) => c.id === id),
    h = data.highlights.find((h) => h.id === id),
    owner = h || clip,
    cloud = line?.startsWith("cloud-"),
    s = cloud
      ? owner?.refine?.lines?.[Number(line.slice(6))]
      : line && data.lines.find((s) => String(s.id) === line && s.clip === id);
  if (!owner || (line && !s)) return toast("记录已变化，请重新展开后回听。");
  const exact = familyEnabled() && s && !cloud;
  let start = 0;
  endAt = null;
  if (h && cloud && h.refine?.enhanced) {
    const range = highlightRange(h, s);
    if (!range) return toast("高光分句时间无效，请回听整条高光。");
    start = range[0] / 1000;
    endAt = range[1] / 1000;
  } else if (s && !exact) {
    start = Math.max(0, (s.start_ms - owner.start_ms) / 1000 - 0.3);
    endAt = (s.end_ms - owner.start_ms) / 1000 + 0.45;
  }
  playing = { id, mode, line };
  const item = s || owner;
  const label = h ? "高光" : s ? "单句" : mode === "clean" ? "降噪" : "原声";
  $("#now").textContent = h ? h.title : data.recordings.find((r) => r.id === clip.parent).name;
  const duration = h && cloud && h.refine?.enhanced
    ? s.audio_end_ms - s.audio_start_ms : item.duration_ms ?? item.end_ms - item.start_ms;
  $("#now-sub").textContent = `${clock(item.start_ms)} · ${label} · ${playbackTime(duration)}`;
  $("#player").hidden = false;
  mainPlayback.setSource({
    url: exact ? "/api/audio/line/" + s.id : "/api/audio/" + id + "/" + mode,
    enhance: data.paged && mode === "clean", start, end: endAt,
  });
  return mainPlayback.start();
}
$("#stop").onclick = stop;
async function settings() {
  const { values: v, fixed } = await api("config");
  const field = (k, label, placeholder, pass = false) =>
    `<label>${label}${fixed.includes(k) ? " · 环境指定" : ""}<input name="${k}" ${fixed.includes(k) ? "disabled" : ""} type="${pass ? "password" : "text"}" autocomplete="off" value="${pass ? "" : text(v[k])}" placeholder="${pass && v[k] ? "已设置，留空保留" : placeholder}"></label>`;
  const group = (pre, title) =>
    `<h3>${title}</h3>${field(pre + "BASE_URL", "接口地址", "https://…/v1")}${field(pre + "MODEL", "模型 ID", "填写平台实际 ID")}${field(pre + "API_KEY", "API Key", "输入密钥", true)}`;
  $("#fields").innerHTML = `
    <section class="preview">
      <strong>Qwen3 ${data.voice_route==="local"?"离线转写":"语音转发"} · ${data.asr ? "已配置" : "待配置"}</strong>
      <small>${data.voice_route==="local"?"降噪和初转在日记服务器本地进行。":"降噪片段经过转发器送到语音服务，断线时保留任务。"}</small>
      <small>日记服务器讲话人匹配${data.speaker_ready ? "已就绪" : "暂不可用"}。${familyEnabled() ? "已登记成员可跨会话匹配，其他声音沿用会话内编号。" : "仅在同一场对话中区分讲话人。"}</small>
    </section>
    <h3>${text(highlightMode())}</h3>
    <small>${text(highlightNotice())}手动复转${familyEnabled() ? "单句、" : ""}录音片段或高光仍需确认。</small>
    ${field("DASHSCOPE_API_KEY", "北京地域 API Key", "可选，留空不影响初稿转写", true)}
    <h3>每日高光 · 文字分析</h3>
    <small>${text(recapTime())}。转写文字会发给主用模型，失败时再发给备用模型。例如主用 Qwen4、备用 DeepSeek Flash，请按所用服务填写模型 ID。</small>
    ${group("LLM_", "主用文字模型")}
    ${group("LLM_FALLBACK_", "备用文字模型（可选）")}`;
  $("#config").showModal();
  $("#config").scrollTop = 0;
}
$("#settings").onclick = () => settings().catch(say);
$("#config-form").onsubmit = async (e) => {
  e.preventDefault();
  try {
    const body = Object.fromEntries(new FormData(e.target));
    for (const field of e.target.querySelectorAll("input[type=password]")) {
      if (!field.value.trim()) delete body[field.name];
    }
    await api("config", body);
    $("#config").close();
    toast("设置已保存");
    await load(data.day);
  } catch (e) {
    say(e);
  }
};
$("#config").onclose = () => {
  $("#fields").innerHTML = "";
};
$("#logout").onclick = async () => {
  try {
    await api("logout", {});
    seq++;
    data = null;
    $("#stage").replaceChildren();
    showLogin();
  } catch (e) {
    say(e);
  }
};
$("#login-form").onsubmit = async (e) => {
  e.preventDefault();
  try {
    await api("login", { key: $("#access").value });
    $("#login-error").textContent = "";
    $("#access").value = "";
    await load();
  } catch (e) {
    $("#login-error").textContent = e.message;
  }
};
$("#file").onchange = () => {
  $("#filename").textContent = $("#file").files[0]?.name || "选择一段家庭录音";
};
$("#upload-form").onsubmit = async (e) => {
  e.preventDefault();
  const btn = $("#send"),
    body = new FormData(),
    file = $("#file").files[0];
  if (!file) return;
  if (file.size > 1024 ** 3) return toast("录音大小超过 1 GB，请先分段。");
  body.append("file", file);
  body.append("mode", "clean");
  body.append("started", $("#started").value);
  btn.disabled = true;
  btn.textContent = "正在上传…";
  try {
    const result = await api("import", body);
    $("#upload").close();
    stop();
    await load(result.day, { view: "clips", q: "", offset: 0 });
    toast(result.duplicate ? "这段录音已经导入，不重复保存。" : "已导入，正在检测人声。");
  } catch (e) {
    say(e);
  } finally {
    btn.disabled = false;
    btn.textContent = "导入并处理";
  }
};
document.addEventListener("click", async (ev) => {
  const b = ev.target.closest("button");
  if (!b) return;
  const a = b.dataset;
  try {
    if ("close" in a) b.closest("dialog").close();
    else if ("import" in a) {
      $("#upload-form").reset();
      $("#filename").textContent = "选择一段家庭录音";
      $("#started").value = data.day + "T" + ts(Date.now()).slice(11);
      $("#consent").textContent = recordingNotice();
      $("#upload").showModal();
    } else if ("config" in a) await settings();
    else if (a.tab) {
      await load(data.day, { view: a.tab });
    } else if (a.sourceLine) {
      const line = Number(a.sourceLine);
      if (!(await load(data.day, { view: "clips", line, q:"", offset:0 }))) return;
      const clip = data.clips.find((c) => c.id === data.target_clip);
      if (!clip || data.target_line !== line) return toast("这句录音已隐藏或移除。");
      clip.match_line_id = line;
      preferredDraft.set(clip.id, "initial");
      await records.expand(clip.id);
    } else if ("records" in a) {
      await records.changePage(Number(a.offset));
    } else if (a.expand || a.sentences) {
      await records.expand(a.expand || a.sentences, a.sentences ? Number(a.offset) : undefined);
    } else if (a.date) {
      stop();
      await load(a.date);
    } else if (a.play) play(b);
    else if (a.removeClip) removals.open("clip", a.removeClip);
    else if (a.restore) await removals.restore(a.restoreKind, a.restore);
    else if (a.editLine && familyEnabled()) sentenceEditor.open(a.editLine);
    else if (a.refine || a.draft || a.speaker || a.match || a.rematchHighlight) await transcriptAction(b);
    else if (b.id === "reload-day" || "refresh" in a) await load(data.day);
    else if (a.fav) {
      const h = data.highlights.find((h) => h.id === a.fav);
      await api("highlight/" + h.id + "/favorite", { favorite: !h.favorite });
      await load(data.day);
    } else if (a.retry) {
      await api("retry/" + a.retry, {});
      await load(data.day);
    } else if (b.id === "run") {
      if (data.auto_highlight_asr && !confirm(highlightNotice() + "继续整理当天高光？")) return;
      await api("day/" + data.day + "/run", {});
      await load(data.day);
    } else if (["next", "prev", "today"].includes(b.id)) {
      stop();
      const d = new Date(data.day + "T00:00:00Z");
      d.setUTCDate(d.getUTCDate() + (b.id === "prev" ? -1 : 1));
      await load(b.id === "today" ? data.today : d.toISOString().slice(0, 10));
    }
  } catch (e) {
    say(e);
  }
});
$("#day").onchange = (e) => {
  if (e.target.value) {
    stop();
    load(e.target.value).catch(say);
  }
};
document.addEventListener("DOMContentLoaded", () => {
  reader.enable();
  load().catch((e) => {
    if (!$("#login").hidden) return;
    say(e);
  });
});
