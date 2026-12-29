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
  transcribing: "本地转写中",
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
  clearTimeout(poll);
  removals.reset();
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
async function api(path, body) {
  const form = body instanceof FormData;
  const opts =
    body === undefined
      ? {}
      : {
          method: "POST",
          headers: { "X-Diary": "1", ...(form ? {} : { "Content-Type": "application/json" }) },
          body: form ? body : JSON.stringify(body),
        };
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
function clipHTML(c, list, session) {
  const refined = showingRefined(c);
  const audio =
    `<button data-play="${c.id}" data-mode="clean">${icon("play")}降噪</button>` +
    (c.has_original ? `<button data-play="${c.id}" data-mode="original">${icon("play")}原声</button>` : "");
  const emptyText = c.done ? "<small>这一段没有当天的转写文字，可直接回听。</small>" : "";
  return `<section class="clip">
    <div class="bar">
      <span>${clock(c.start_ms)} · ${dur(c.end_ms - c.start_ms)}${session}</span>
      <div class="actions">${audio}${c.done ? refineAction("clip", c) : ""}${removals.clipButton(c)}</div>
    </div>
    ${refineError(c)}
    <div class="transcript-head">
      ${draftControl("clip", c)}
      ${!refined && list.length ? speakerAction(c) : ""}
    </div>
    ${!refined && c.speaker_error ? `<small class="warn">${text(c.speaker_error)}</small>` : ""}
    ${!refined && list.length && !c.speaker_state && c.engine === "qwen" ? "<small>这段旧录音的讲话人编号仅在段内有效。</small>" : ""}
    ${refined ? cloudLines("clip", c) : list.map(utterance).join("") || emptyText}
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
  if (!data.recordings.length && data.hidden_clips?.length)
    return empty(
      "当天录音已移除",
      "原录音、已有高光和收藏都保留着，随时可以恢复片段。",
      '<button data-tab="removed">查看已移除</button>',
    );
  if (!data.recordings.length)
    return empty(
      "留下一段今天的声音",
      data.asr
        ? "手机录音或导入文件后，本地千问将离线转写。日记只保存降噪音频，方便逐句回听。"
        : "本地千问尚未就绪。可以先导入录音，降噪后会保留音频，等模型就绪后再转写。",
      imp,
    );
  const notice = data.asr
    ? familyEnabled()
      ? "点播放键回听，点文字编辑或复转本句，点讲话人更正或登记声音样本。"
      : "点文字回听，点讲话人更正。"
    : "本地千问尚未就绪。新录音降噪后将等待转写，不会自动上传给云端语音服务。";
  // Session numbers only describe the current day's ordering, not a saved identity.
  const groups = new Map(),
    byClip = new Map(),
    byRecording = new Map();
  for (const line of data.lines) {
    if (!byClip.has(line.clip)) byClip.set(line.clip, []);
    byClip.get(line.clip).push(line);
  }
  for (const c of data.clips) {
    if (!byRecording.has(c.parent)) byRecording.set(c.parent, []);
    byRecording.get(c.parent).push(c);
    const id = c.session_id || byClip.get(c.id)?.[0]?.session_id;
    if (!id) continue;
    if (!groups.has(id)) groups.set(id, { number: groups.size + 1, positions: new Map() });
    const group = groups.get(id);
    group.positions.set(c.id, group.positions.size + 1);
  }
  function renderClip(c) {
    const lines = byClip.get(c.id) || [],
      group = groups.get(c.session_id || lines[0]?.session_id);
    const session =
      group?.positions.size > 1
        ? ` · 会话 ${group.number}（${group.positions.get(c.id)}/${group.positions.size}）`
        : "";
    return clipHTML(c, lines, session);
  }
  return (
    `<p class="guide${data.asr ? "" : " warn"}">${notice}</p>` +
    data.recordings
      .map((r) => {
        const clips = byRecording.get(r.id) || [];
        const retry = ["waiting", "error"].includes(r.state) && (r.state === "error" || data.asr);
        return `<article class="paper">
        <div class="bar">
          <div>
            <h3>${text(recordingName(r))}</h3>
            <small>${clock(r.start_ms)} 开始 · ${r.raw_ms ? dur(r.raw_ms) + " · " : ""}${clips.length} 个片段</small>
          </div>
          <span class="pill${r.state === "error" ? " muted-badge" : ""}">${status[r.state]}</span>
        </div>
        ${r.error ? `<p class="warn">${text(r.error)}</p>` : ""}
        ${r.state === "waiting" ? `<p>${data.asr ? "本地千问已就绪，可以开始转写。" : "请在服务器上检查本地千问模型与运行环境。"}</p>` : ""}
        ${retry ? `<button class="retry" data-retry="${r.id}">${r.state === "error" ? "重新处理" : "开始本地转写"}</button>` : ""}
        ${clips.map(renderClip).join("")}
      </article>`;
      })
      .join("")
  );
}
function highlightCard(h) {
  return `<article class="paper moment">
    <div class="bar">
      <div>
        <small>${clock(h.start_ms)} · ${text(h.category)} · ${dur(h.end_ms - h.start_ms)}</small>
        <h3>${text(h.title)}</h3>
      </div>
      <button class="plain ${h.favorite ? "fav" : ""}" aria-label="${h.favorite ? "取消收藏" : "收藏"}" data-fav="${h.id}">${icon("star")}</button>
    </div>
    <p>${text(h.reason)}</p>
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
  const fav = tab === "stars",
    list = data.highlights.filter((h) => !fav || h.favorite);
  const s = data.daily;
  const info = s.error || dailyState[s.state] || recapTime()+"的高光。";
  const head = fav
    ? ""
    : `<div class="bar lead">
        <div>
          <p${s.error ? ' class="warn"' : ""}>${text(info)}</p>
          <small>整理时会将转写文字发给已配置的文字模型，不发送录音。</small>
        </div>
        ${data.lines.length ? (data.llm ? `<button id="run" ${busy(s.state) ? "disabled" : ""}>${s.state ? "重新整理" : "整理高光"}</button>` : "<button data-config>配置文字模型</button>") : ""}
      </div>`;
  if (!list.length)
    return (
      head +
      empty(
        fav ? "还没有收藏" : "还没有高光",
        fav
          ? "在每日高光中点击星标，保留喜欢的片段。"
          : data.lines.length
            ? "入选的故事可以单独回听，也能只对这一小段重新转写。"
            : "请先完成录音转写。",
        `<button data-tab="${fav ? "cards" : "clips"}">${fav ? "查看每日高光" : "查看录音与文字"}</button>`,
      )
    );
  return head + list.map(highlightCard).join("");
}
function render() {
  const [yr, mo, dy] = data.day.split("-"),
    dt = new Date(data.day + "T00:00:00Z");
  $("#year").textContent = yr + " 年 · 星期" + "日一二三四五六"[dt.getUTCDay()];
  $("#date-title").textContent = Number(mo) + " 月 " + Number(dy) + " 日";
  $("#day").value = data.day;
  $("#history").innerHTML = data.days
    .filter((d) => d !== data.day)
    .slice(0, 8)
    .map((d) => `<button data-date="${d}">${d.slice(5).replace("-", " / ")}</button>`)
    .join("");
  const lo = dt.getTime() - 28800000,
    total = data.clips.reduce((s, c) => s + Math.min(c.end_ms, lo + 86400000) - Math.max(lo, c.start_ms), 0);
  const vals = [
    [data.recordings.length, "录音数量"],
    [dur(total), "保留时长"],
    [data.highlights.length, "精彩片段"],
  ];
  $("#stats").innerHTML =
    vals.map(([v, l]) => `<div class="stat"><b>${v}</b><small>${l}</small></div>`).join("") +
    `<div class="song" aria-hidden="true">${Array.from({ length: 35 }, (_, i) => `<i style="height:${Math.round(6 + 47 * Math.pow(Math.sin(0.49 * i), 2) * Math.sin(i * 0.09) ** 2 + 10 * Math.abs(Math.sin(i * 1.6)))}px"></i>`).join("")}</div>`;
  removals.updateTab();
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
    $("#connection").textContent = "新版离线转写尚未启动";
    return;
  }
  $("#stage").innerHTML = tab === "clips" ? recordings() : tab === "removed" ? removals.list() : cards();
  if (familyEnabled()) sentenceEditor.refresh();
  if ($("#recap-time")) $("#recap-time").textContent = recapTime() + " · 北京时间";
  $("#connection").textContent =
    `本地转写${data.asr ? "已就绪" : "未就绪"}  ·  文字分析${data.llm ? "已配置" : "待配置"}  ·  云端复转${data.cloud_asr ? "已配置" : "待配置"}`;
  syncPlayer();
}
async function load(d) {
  const id = ++seq;
  clearTimeout(poll);
  const fresh = await api("day" + (d ? "?day=" + d : ""));
  if (id !== seq) return;
  if (data?.day !== fresh.day) {
    preferredDraft.clear();
    removals.reset();
  }
  data = fresh;
  $("#logout").hidden = Boolean(data.lan);
  $("#login").hidden = true;
  $("#workspace").hidden = false;
  render();
  const waiting = busy(data.daily.state) || data.recordings.some((r) => busy(r.state)) || transcriptBusy(data);
  if (waiting) poll = setTimeout(() => load(data.day).catch(say), 1600);
}

const player = $("#audio");
function stop() {
  player.pause();
  player.removeAttribute("src");
  player.load();
  $("#player").hidden = true;
  playing = null;
  endAt = null;
  syncPlayer();
}
function syncPlayer() {
  $$("[data-play]").forEach((b) =>
    b.classList.toggle(
      "playing",
      Boolean(
        playing &&
        playing.id === b.dataset.play &&
        playing.mode === b.dataset.mode &&
        playing.line === b.dataset.line &&
        !player.paused,
      ),
    ),
  );
}
function play(b) {
  const { play: id, mode, line } = b.dataset;
  if (playing && playing.id === id && playing.mode === mode && playing.line === line && !player.paused) {
    player.pause();
    return;
  }
  const clip = data.clips.find((c) => c.id === id),
    h = data.highlights.find((h) => h.id === id),
    owner = h || clip,
    s = line?.startsWith("cloud-")
      ? owner.refine.lines[Number(line.slice(6))]
      : data.lines.find((s) => s.id == line);
  const exact = familyEnabled() && s && !line.startsWith("cloud-");
  let start = 0;
  endAt = null;
  if (s && !exact) {
    start = Math.max(0, (s.start_ms - owner.start_ms) / 1000 - 0.3);
    endAt = (s.end_ms - owner.start_ms) / 1000 + 0.45;
  }
  playing = { id, mode, line };
  $("#now").textContent = h ? h.title : data.recordings.find((r) => r.id === clip.parent).name;
  $("#now-sub").textContent =
    clock((s || h || clip).start_ms) + " · " + (h ? "高光" : mode === "clean" ? "降噪" : "原声");
  $("#player").hidden = false;
  player.src = exact ? "/api/audio/line/" + s.id : "/api/audio/" + id + "/" + mode;
  player.currentTime = start;
  player.play().catch((e) => {
    if (e.name !== "AbortError") toast("播放失败，请检查音频文件与登录状态。");
  });
}
player.ontimeupdate = () => {
  if (endAt !== null && player.currentTime >= endAt) {
    player.pause();
    endAt = null;
  }
};
player.onpause = player.onplay = syncPlayer;
$("#stop").onclick = stop;
async function settings() {
  const { values: v, fixed } = await api("config");
  const field = (k, label, placeholder, pass = false) =>
    `<label>${label}${fixed.includes(k) ? " · 环境指定" : ""}<input name="${k}" ${fixed.includes(k) ? "disabled" : ""} type="${pass ? "password" : "text"}" autocomplete="off" value="${pass ? "" : text(v[k])}" placeholder="${pass && v[k] ? "已设置，留空保留" : placeholder}"></label>`;
  const group = (pre, title) =>
    `<h3>${title}</h3>${field(pre + "BASE_URL", "接口地址", "https://…/v1")}${field(pre + "MODEL", "模型 ID", "填写平台实际 ID")}${field(pre + "API_KEY", "API Key", "输入密钥", true)}`;
  $("#fields").innerHTML = `
    <section class="preview">
      <strong>本地千问 · ${data.asr ? "已就绪" : "未就绪"}</strong>
      <small>新录音默认降噪并在本机转写，仅保存降噪音频。本地模型不可用时，录音会等待处理。</small>
      <small>本机讲话人匹配${data.speaker_ready ? "已就绪" : "暂不可用"}。${familyEnabled() ? "已登记成员可跨会话匹配，其他声音沿用会话内编号。" : "仅在同一场对话中区分讲话人。"}</small>
    </section>
    <h3>手动复转 · 千问 3.1</h3>
    <small>确认后，只有选中的${familyEnabled() ? "单句、" : ""}录音片段或高光会发送给阿里云百炼。</small>
    ${field("DASHSCOPE_API_KEY", "北京地域 API Key", "可选，留空仍可本地转写", true)}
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
    tab = "clips";
    stop();
    await load(result.day);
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
      tab = a.tab;
      render();
    } else if (a.date) {
      stop();
      await load(a.date);
    } else if (a.play) play(b);
    else if (a.removeClip) removals.open("clip", a.removeClip);
    else if (a.restore) await removals.restore(a.restoreKind, a.restore);
    else if (a.editLine && familyEnabled()) sentenceEditor.open(a.editLine);
    else if (a.refine || a.draft || a.speaker || a.match) await transcriptAction(b);
    else if (b.id === "reload-day") await load(data.day);
    else if (a.fav) {
      const h = data.highlights.find((h) => h.id === a.fav);
      await api("highlight/" + h.id + "/favorite", { favorite: !h.favorite });
      await load(data.day);
    } else if (a.retry) {
      await api("retry/" + a.retry, {});
      await load(data.day);
    } else if (b.id === "run") {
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
  load().catch((e) => {
    if (!$("#login").hidden) return;
    say(e);
  });
});
