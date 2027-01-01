"use strict";

// Run with node --test tests/diary_ui.cjs. No network, secrets or real recordings.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { join } = require("node:path");
const vm = require("node:vm");
const read = (name) => fs.readFileSync(join(__dirname, "../app/static", name), "utf8");
const html = read("index.html");
const scripts = Array.from(html.matchAll(/<script src="\/static\/([^"]+)"/g), (m) => read(m[1]));
const at = Date.UTC(2026, 11, 29, 4);
function page(storage) {
  const controls = {};
  for (const [, id] of html.matchAll(/\bid="([^"]+)"/g)) {
    assert.ok(!(id in controls));
    controls[id] = {
      id,
      paused: true,
      open: false,
      hidden: true,
      classList: { toggle() {} },
      dataset: {},
      append() {},
      load() {},
      removeAttribute() {},
      replaceChildren() {},
      querySelectorAll() {
        return this.id === "refine-panel" ? [controls["confirm-refine"]] : [];
      },
      showModal() {
        this.open = true;
      },
      close() {
        this.open = false;
        this.onclose?.();
      },
      pause() {
        this.paused = true;
      },
      play() {
        this.paused = false;
        return Promise.resolve();
      },
      addEventListener() {},
      focus() {},
      scrollIntoView() {},
    };
  }
  const calls = [];
  const clip = {
    id: "c1",
    parent: "r",
    start_ms: at,
    end_ms: at + 180000,
    engine: "local",
    done: 1,
    refine: {},
    speaker_state: "done",
  };
  const high = {
    id: "h1",
    title: "积木",
    quote: "选中的一小段",
    favorite: 1,
    start_ms: at + 8000,
    end_ms: at + 15000,
    refine: {},
  };
  const line = {
    id: 5,
    clip: "c1",
    text: "一块<积木>",
    start_ms: at + 10000,
    end_ms: at + 11500,
    speaker: "讲话人 1",
    session_id: "day/1",
    speaker_options: ["讲话人 1", '"><x>'],
  };
  const day = {
    day: "2026-12-29",
    today: "2026-12-29",
    days: [],
    asr: true,
    cloud_asr: true,
    speaker_ready: true,
    llm: true,
    lan: true,
    daily: {},
    clips: [clip],
    lines: [line],
    highlights: [high],
    recordings: [{ id: "r", name: "客厅", state: "ready", start_ms: at, raw_ms: 180000 }],
  };
  const familyData = { members: [], available: true };
  const ctx = vm.createContext({
    confirm: () => false,
    document: {
      body: { append() {} },
      clicks: [],
      addEventListener(name, fn) { if (name === "click") this.clicks.push(fn); },
      querySelectorAll() {
        return [];
      },
      querySelector(s) {
        return controls[s.slice(1)] || null;
      },
    },
    day,
    localStorage: storage,
    URLSearchParams,
    FormData,
    clearTimeout() {},
    setTimeout() {},
    async fetch(path, opts) {
      if (path.startsWith("/api/day?")) return { ok: true, json: async () => day };
      if (path === "/api/members" && !opts.method) return { ok: true, json: async () => familyData };
      if (path === "/api/config") return { ok: true, json: async () => ({ values: {}, fixed: [] }) };
      assert.equal(opts.method, "POST");
      calls.push([path, JSON.parse(opts.body)]);
      return { ok: true, json: async () => ({ ok: true }) };
    },
  });
  const js = (code) => vm.runInContext(code, ctx);
  scripts.forEach(js);
  js("data=day;render()");
  return { u: controls, calls, clip, line, day, high, js, familyData, ctx };
}

test("new recording notice and queue show the forwarding path without claiming local inference", () => {
  const { u, day, js } = page();
  day.voice_compute = "relay";
  js("render()");
  assert.match(u.connection.textContent, /语音转发已配置/);
  assert.match(js("recordingNotice()"), /电脑转发给 Qwen3 语音服务器/);
  day.voice_compute = "waiting";
  day.recordings[0].state = "queued";
  js("render()");
  assert.match(u.stage.innerHTML, /等待语音转发恢复/);
  assert.doesNotMatch(u.stage.innerHTML, /本地转写|电脑转写中/);
  day.asr = false;
  js("render()");
  assert.match(u.connection.textContent, /语音转发待配置/);
});

test("keep the recap error and retry time visible alongside previous highlights", () => {
  const { day, js } = page();
  day.daily = { state: "error", error: "整理超时" };
  day.failed_recordings = [{ id: "a1", start_ms: at }];
  const out = js('tab="cards";cards()');
  assert.match(out, /已保留 1 条高光 · 整理超时/);
  assert.match(out, /data-retry="a1"/);
  assert.match(out, /重新处理 12:00:00/);
});

test("new recordings are clean-only, old originals remain accessible", async () => {
  const { u, clip, day, js } = page();
  assert.match(u.stage.innerHTML, /点文字回听/);
  assert.doesNotMatch(u.stage.innerHTML, /本地千问初稿|0\.6B|data-edit-line/);
  assert.match(u.stage.innerHTML, /data-mode="clean"/);
  assert.match(u.stage.innerHTML, /&lt;积木&gt;/);
  assert.doesNotMatch(u.stage.innerHTML, /data-mode="original"/);
  clip.has_original = true;
  clip.engine = "qwen";
  assert.match(js("recordings()"), /data-mode="original"/);
  day.asr = false;
  clip.done = 0;
  day.recordings[0].state = "waiting";
  assert.doesNotMatch(js("recordings()"), /data-refine=/);
  assert.match(js("recordings()"), /等待转写/);
  assert.doesNotMatch(html + scripts.join(""), /compare-panel|讯飞|豆包|腾讯|SenseVoice|IFLY_/);
  await js("settings()");
  assert.match(u.fields.innerHTML, /Qwen4/);
  assert.match(u.fields.innerHTML, /DeepSeek Flash/);
});

test("both scopes require confirmation, duplicate clicks are coalesced, retry is manual", async () => {
  const { u, js, clip, calls } = page();
  await js('transcriptAction({dataset:{kind:"clip",refine:"c1"}})');
  assert.equal(u["refine-panel"].open, true);
  assert.equal(u["refine-audio"].src, "/api/audio/c1/clean");
  assert.match(u["refine-range"].textContent, /3分0秒/);
  assert.deepEqual(calls, []);
  u["refine-panel"].close();
  await js('transcriptAction({dataset:{kind:"highlight",refine:"h1"}})');
  assert.match(u["refine-range"].textContent, /7秒/);
  assert.equal(u["refine-audio"].src, "/api/audio/h1/highlight");
  await Promise.all([u["confirm-refine"].onclick(), u["confirm-refine"].onclick()]);
  assert.deepEqual(calls, [["/api/refine/highlight/h1", { confirm: true }]]);
  clip.refine = { state: "working" };
  assert.equal(js("transcriptBusy(data)"), true);
  assert.doesNotMatch(js("recordings()"), /data-refine=/);
  clip.refine = { state: "error", error: "连接中断" };
  await js('transcriptAction({dataset:{kind:"clip",refine:"c1"}})');
  assert.equal(u["refine-warning"].hidden, false);
  assert.equal(calls.length, 1);
  await u["confirm-refine"].onclick();
  assert.deepEqual(calls[1], ["/api/refine/clip/c1", { confirm: true }]);
});

test("missing key opens settings and never posts audio", async () => {
  const { u, day, calls, js } = page();
  day.cloud_asr = false;
  await js('transcriptAction({dataset:{kind:"highlight",refine:"h1"}})');
  assert.equal(u["confirm-refine"].textContent, "去配置百炼");
  await u["confirm-refine"].onclick();
  assert.equal(u.config.open, true);
  assert.equal(calls.length, 0);
});

test("refined playback uses the highlight offset and never substitutes speaker numbers", async () => {
  const { js, u, high } = page();
  high.refine = {
    state: "done",
    lines: [{ text: "云端稿", speaker: "本次编号", start_ms: at + 10000, end_ms: at + 12000 }],
  };
  assert.match(js('tab="stars";cards()'), /选中的一小段/);
  await js('transcriptAction({dataset:{item:"h1",draft:"cloud"}})');
  assert.match(u.stage.innerHTML, /云端稿/);
  assert.doesNotMatch(u.stage.innerHTML, /本次编号|data-refine=/);
  js('play({dataset:{mode:"highlight",play:"h1",line:"cloud-0"}})');
  assert.equal(u.audio.currentTime, 1.7);
  assert.equal(js("endAt"), 4.45);
  await js('transcriptAction({dataset:{item:"h1",draft:"initial"}})');
  assert.match(u.stage.innerHTML, /选中的一小段/);
});

function stitchedStory() {
  const fixture = page();
  const { day, high } = fixture;
  day.auto_highlight_asr = true;
  Object.assign(high, {
    day: day.day, clip: "c1", first_line: 5, end_ms: at + 105000, duration_ms: 7000,
    sources: [
      { clip: "c1", first_line: 5, start_ms: at + 8000, end_ms: at + 10000 },
      { clip: "c2", first_line: 8, start_ms: at + 100000, end_ms: at + 105000 },
    ],
    original_dialogue: [
      { id: 8, clip: "c2", start_ms: at + 100100, end_ms: at + 102100, speaker: "旧编号", text: "原话合句" },
    ],
    dialogue: [
      { id: 8, clip: "c2", start_ms: at + 100100, end_ms: at + 101100, speaker: "讲话人 2", text: "要拼吗？",
        audio_start_ms: 2100, audio_end_ms: 3100 },
      { id: 8, clip: "c2", start_ms: at + 101100, end_ms: at + 102100, speaker: "小<花>", member_role: "孩子", text: "要<拼>。",
        audio_start_ms: 3100, audio_end_ms: 4100 },
      { start_ms: at + 103000, end_ms: at + 104000, speaker: "待确认", text: "嗯。",
        audio_start_ms: 5000, audio_end_ms: 6000 },
    ],
  });
  high.refine = { state: "done", enhanced: true, match_state: "done", lines: high.dialogue };
  return fixture;
}

test("enhanced highlights default to named turns and use stitched audio offsets without extra padding", async () => {
  const { u, js, high, calls } = stitchedStory();
  const card = js('tab="cards";cards()');
  assert.match(card, /千问 3.1 自动精转已启用/);
  assert.match(card, /讲话人 2/);
  assert.match(card, /小&lt;花&gt;/);
  assert.match(card, /要&lt;拼&gt;。/);
  assert.doesNotMatch(card, /选中的一小段|小<花>|data-refine=/);
  await js('play({dataset:{mode:"highlight",play:"h1",line:"cloud-1"}})');
  assert.equal(u.audio.src, "/api/audio/h1/highlight");
  assert.equal(u.audio.currentTime, 3.1);
  assert.equal(js("endAt"), 4.1);
  u.audio.currentTime = 4.1;
  u.audio.ontimeupdate();
  assert.equal(u.audio.paused, true);
  await js('transcriptAction({dataset:{item:"h1",draft:"initial"}})');
  assert.match(u.stage.innerHTML, /选中的一小段/);
  assert.doesNotMatch(u.stage.innerHTML, /小&lt;花&gt;/);
  await js('transcriptAction({dataset:{item:"h1",draft:"cloud"}})');
  assert.match(u.stage.innerHTML, /小&lt;花&gt;/);
  high.refine.lines[2].audio_end_ms = 9000;
  assert.match(js("cards()"), /data-line="cloud-2" disabled/);
  await js('play({dataset:{mode:"highlight",play:"h1",line:"cloud-2"}})');
  assert.equal(u.audio.currentTime, 4.1);
  assert.deepEqual(calls, []);
});

test("reader keeps distinct same-source highlights and independent original links", async () => {
  const { u, day, high, js, ctx, calls } = stitchedStory();
  const flags = [false, false, false];
  const rows = flags.map((_, i) => ({
    dataset: { spoken: String(i) },
    classList: { toggle(name, value) { if (name === "sounding") flags[i] = value; } },
  }));
  const preview = { innerHTML: "" };
  const story = { querySelector: () => null, querySelectorAll: () => rows };
  ctx.document.getElementById = id => id === "moment-h1" ? story : id === "dialogue-h1" ? preview : u[id];
  ctx.window = { matchMedia: () => ({ matches: true, addEventListener() {} }) };
  ctx.document.body.classList = { add() {}, toggle() {} };
  u.reader.style = { setProperty() {} };
  u.viewport.setAttribute = () => {};
  day.reader = day.paged = true;
  js('reader.enable();tab="cards";reader.render(false)');
  assert.match(u.stream.innerHTML, /data-spoken="0"/);
  assert.match(u.stream.innerHTML, /data-spoken="1"/);
  assert.equal((u.stream.innerHTML.match(/data-do="source" data-id="8"/g) || []).length, 2);
  assert.match(u.stream.innerHTML, /data-do="source" data-id="5"/);
  assert.doesNotMatch(u.stream.innerHTML, /data-id="undefined"|原话合句/);
  await js('play({dataset:{mode:"highlight",play:"h1"}})');
  u.audio.currentTime = 2.2;
  js("reader.syncPlayback()");
  assert.deepEqual(flags, [true, false, false]);
  u.audio.currentTime = 3.1;
  js("reader.syncPlayback()");
  assert.deepEqual(flags, [false, true, false]);
  const button = {dataset: {draft:"initial",item:high.id}};
  u.reader.onclick({target: {closest: () => button}, stopPropagation() {}});
  assert.match(preview.innerHTML, /原话合句/);
  assert.doesNotMatch(preview.innerHTML, /要&lt;拼&gt;/);
  assert.deepEqual(flags, [true, false, false]);
  assert.deepEqual(calls, []);
});

test("automatic precision notices, protected audio and local-only voice retry", async () => {
  const { day, js, high, ctx, calls, u } = stitchedStory();
  assert.match(js("recordingNotice()"), /自动发送给阿里云百炼.*计费/);
  day.cloud_asr = false;
  assert.match(js("highlightMode()"), /待配置/);
  day.auto_highlight_asr = false;
  assert.match(js("recordingNotice()"), /未启用/);
  day.cloud_asr = true;
  for (const state of ["queued","working"]) {
    high.refine = {state};
    assert.equal(js("transcriptBusy(data)"), true);
    assert.doesNotMatch(js("highlightCard(data.highlights[0])"), /data-refine=/);
  }
  high.refine = {state:"blocked", error:"保护<说明>"};
  assert.match(js("highlightCard(data.highlights[0])"), /保护&lt;说明&gt;/);
  assert.doesNotMatch(js("highlightCard(data.highlights[0])"), /data-refine=|data-rematch-highlight=/);
  await js('transcriptAction({dataset:{kind:"highlight",refine:"h1"}})');
  assert.equal(u["refine-panel"].open, false);
  high.refine = {state:"error",error:"未完成"};
  assert.match(js("highlightCard(data.highlights[0])"), /核对调用记录/);
  assert.deepEqual(calls, []);
  day.auto_highlight_asr = true;
  high.refine = {state:"working",match_state:"pending"};
  assert.equal(js("transcriptBusy(data)"), true);
  assert.match(js("highlightCard(data.highlights[0])"), /正在本地匹配讲话人/);
  high.refine = {state:"done",match_state:"error",lines:[],text:"精转原句"};
  const failed = js("highlightCard(data.highlights[0])");
  assert.match(failed, /精转原句/);
  assert.match(failed, /仅重试本地声纹匹配/);
  assert.doesNotMatch(failed, /data-refine=/);
  const retry = 'transcriptAction({dataset:{rematchHighlight:"h1"}})';
  await js(retry);
  assert.deepEqual(calls, []);
  ctx.confirm = () => true;
  await Promise.all([js(retry), js(retry)]);
  assert.deepEqual(calls, [["/api/highlight/h1/rematch", { confirm: true }]]);
});

test("session continuity, one-line edits, undo and local rematch", async () => {
  const { js, day, clip, line, u, calls } = page();
  day.clips.push({ ...clip, id: "c2" });
  day.lines.push({ ...line, id: 6, clip: "c2" });
  assert.match(js("recordings()"), /会话 1（2\/2）/);
  await js('transcriptAction({dataset:{speaker:"5"}})');
  assert.doesNotMatch(u["speaker-options"].innerHTML, /<x>/);
  assert.equal(u["speaker-audio"].src, "/api/audio/c1/clean");
  await js('saveSpeaker("妈妈")');
  assert.deepEqual(calls[0], ["/api/line/5/speaker", { label: "妈妈" }]);
  line.speaker_manual = true;
  await js('transcriptAction({dataset:{speaker:"5"}})');
  assert.equal(u["undo-speaker"].hidden, false);
  await u["undo-speaker"].onclick();
  assert.deepEqual(calls[1], ["/api/line/5/speaker", { label: "" }]);
  await js('transcriptAction({dataset:{match:"c1"}})');
  assert.deepEqual(calls[2], ["/api/speakers/c1", {}]);
});

test("member choices precede session numbers and submit an ID without enrolling a sample", async () => {
  const { day, line, u, js, calls } = page();
  day.family = true;
  line.member_options = [{ id: 16, name: "小<雨>", role: "孩子" }];
  await js('transcriptAction({dataset:{speaker:"5"}})');
  assert.equal(u["speaker-family"].hidden, false);
  assert.match(u["speaker-members"].innerHTML, /小&lt;雨&gt;.*孩子/);
  assert.ok(html.indexOf('id="speaker-members"') < html.indexOf('id="speaker-options"'));
  const pick = () => u["speaker-members"].onclick({ target: { closest: () => ({ dataset: { memberId: "16" } }) } });
  pick();
  assert.equal(u["speaker-name"].value, "小<雨>");
  await u["speaker-form"].onsubmit({preventDefault(){}});
  await js('transcriptAction({dataset:{speaker:"5"}})');
  pick();
  u["speaker-name"].oninput();
  await u["speaker-form"].onsubmit({preventDefault(){}});
  assert.deepEqual(calls, [["/api/line/5/speaker",{member_id:16}],["/api/line/5/speaker",{label:"小<雨>"}]]);
});

test("day and all-history voice matching use distinct scopes and never rerun ASR", async () => {
  const { day, u, js, calls } = page();
  day.family = true;
  await u["identify-all"].onclick();
  assert.equal(calls.length, 0);
  js("confirm=()=>true");
  await u["identify-day"].onclick();
  await u.members.onclick();
  await u["identify-all"].onclick();
  assert.deepEqual(calls, [
    ["/api/members/rematch", {scope:"day",day:day.day}],
    ["/api/members/rematch", {scope:"all"}],
  ]);
  const job = {...backfill("done", 10), scope:"all", corrected:2, revoked:1, unchanged:3};
  day.backfill = job;
  js("memberManager.progress(day.backfill)");
  assert.match(u["family-counts"].textContent, /修正 2 句.*撤销误配 1 句/);
});

test("member roles can be chosen explicitly when a member is added", async () => {
  const { day, u, calls } = page();
  day.family = true;
  await u.members.onclick();
  u["member-name"].value = "称呼";
  u["member-role"].value = "爸爸";
  await u["family-new"].onsubmit({preventDefault(){}});
  assert.deepEqual(calls, [["/api/members", {name:"称呼",role:"爸爸"}]]);
});

test("a multi-clip highlight links both original lines, favorites stay separately accessible", () => {
  const { day, high, js } = page();
  day.paged = true;
  high.sources = [{first_line:5,start_ms:at},{first_line:12,start_ms:at+5000}];
  day.highlights.push({...high,id:"archived",title:"已收藏旧版",active:0});
  const out = js('tab="cards";cards()');
  assert.match(out,/data-source-line="5".*data-source-line="12"/);
  assert.doesNotMatch(out,/已收藏旧版/);
  assert.match(js('tab="stars";cards()'),/已收藏旧版/);
});

test("older cloud-only server must not advertise local processing", () => {
  const { js, day, u } = page();
  delete day.cloud_asr;
  js("render()");
  assert.match(u.stage.innerHTML, /本机服务等待重启/);
  assert.doesNotMatch(u.stage.innerHTML, /data-refine|本地千问初稿/);
  day.cloud_asr = false;
  js("render()");
  assert.match(u.stage.innerHTML, /点文字回听/);
  assert.doesNotMatch(u.stage.innerHTML, /本地千问初稿|0\.6B|data-edit-line/);
});

function upgraded(storage) {
  const p = page(storage);
  p.day.family = true;
  Object.assign(p.line, {
    text_version: 0,
    initial_text: p.line.text,
    refine: {},
    speaker_source: "auto",
    member_id: 7,
  });
  p.js("render()");
  return p;
}

test("profile controls stay hidden on 0.4 and direct text playback is still available", async () => {
  const { js, u, calls } = page();
  assert.equal(u.members.hidden, true);
  assert.equal(u["settings-members"].hidden, true);
  await u.members.onclick();
  await js("sentenceEditor.open(5)");
  assert.equal(u["line-panel"].open, false);
  assert.equal(u["family-panel"].open, false);
  js('play({dataset:{mode:"clean",play:"c1",line:"5"}})');
  assert.equal(u.audio.src, "/api/audio/c1/clean");
  assert.equal(u.audio.currentTime, 9.7);
  assert.deepEqual(calls, []);
});

test("0.5 separates playback, sentence editing, and profile enrollment; no repeated model or ellipsis", async () => {
  const { js, u, calls } = upgraded();
  assert.doesNotMatch(html, /童声日记/);
  assert.match(html, /拾音记/);
  assert.equal(u.members.hidden, false);
  assert.equal(u["settings-members"].hidden, false);
  const view = u.stage.innerHTML;
  assert.match(view, /class="line-play" .*data-line="5"/);
  assert.match(view, /data-edit-line="5"/);
  assert.match(view, />自动</);
  assert.doesNotMatch(view, /0\.6B|本地千问|千问 3\.1|…/);
  js('play({dataset:{mode:"clean",play:"c1",line:"5"}})');
  assert.equal(u.audio.src, "/api/audio/line/5");
  assert.equal(u["line-panel"].open, false);
  await js('transcriptAction({dataset:{speaker:"5"}})');
  assert.equal(u["speaker-audio"].src, "/api/audio/line/5");
  assert.equal(u["speaker-register"].hidden, false);
  await js('saveSpeaker("爸爸")');
  assert.deepEqual(calls, [["/api/line/5/speaker", { label: "爸爸" }]]);
});

test("one sentence submission needs confirmation, keeps drafts and never posts a clip", async () => {
  const { js, u, calls, line } = upgraded();
  js("sentenceEditor.open(5)");
  assert.equal(u["line-audio"].src, "/api/audio/line/5");
  assert.equal(u["line-range"].textContent, "12:00:10.000 – 12:00:11.500");
  const field = u["line-text"];
  field.value = "未保存的修改";
  field.oninput();
  u["request-line"].onclick();
  assert.equal(u["confirm-line"].open, true);
  assert.equal(u["confirm-audio"].src, "/api/audio/line/5");
  assert.equal(calls.length, 0);
  await Promise.all([u["submit-line"].onclick(), u["submit-line"].onclick()]);
  assert.deepEqual(calls, [["/api/refine/line/5", { confirm: true }]]);
  line.refine = { state: "working" };
  js("render()");
  assert.equal(js("transcriptBusy(data)"), true);
  assert.equal(u["request-line"].disabled, true);
  line.refine = { state: "done", text: "候选 <&> 文本" };
  js("render()");
  assert.equal(js("transcriptBusy(data)"), false);
  assert.equal(u["candidate"].hidden, false);
  assert.equal(u["line-initial"].textContent, line.initial_text);
  assert.equal(u["line-result"].textContent, line.refine.text);
  assert.equal(field.value, "未保存的修改");
  u["use-candidate"].onclick();
  assert.equal(field.value, "未保存的修改");
  js("confirm=()=>true");
  u["use-candidate"].onclick();
  assert.equal(field.value, line.refine.text);
  assert.equal(calls.length, 1);
  await u["save-line"].onclick();
  assert.deepEqual(calls[1], ["/api/line/5/text", { text: line.refine.text, version: 0 }]);
  assert.equal(u["line-panel"].open, false);
});

test("newer text revisions are never overwritten, including when a candidate is ready", async () => {
  const { js, u, calls, line } = upgraded();
  js("sentenceEditor.open(5)");
  const field = u["line-text"];
  field.value = "本人修改";
  field.oninput();
  Object.assign(line, { text_version: 2, text: "其他版本", refine: { state: "done", text: "返回较晚的候选" } });
  js("render()");
  assert.equal(field.value, "本人修改");
  assert.equal(u["line-conflict"].hidden, false);
  assert.equal(u["line-latest"].textContent, "其他版本");
  await u["save-line"].onclick();
  u["reload-line"].onclick();
  assert.equal(field.value, "本人修改");
  assert.equal(calls.length, 0);
  js("confirm=()=>true");
  u["reload-line"].onclick();
  assert.equal(field.value, "其他版本");
  u["use-initial"].onclick();
  await u["save-line"].onclick();
  assert.deepEqual(calls, [["/api/line/5/text", { text: line.initial_text, version: 2 }]]);
});

test("invalid sentence bounds cannot trigger a cloud fallback", async () => {
  const { js, u, calls, line } = upgraded();
  line.end_ms = line.start_ms;
  js("sentenceEditor.open(5)");
  assert.equal(u["line-audio"].hidden, true);
  assert.equal(u["request-line"].disabled, true);
  u["request-line"].onclick();
  await u["submit-line"].onclick();
  assert.equal(u["confirm-line"].open, false);
  assert.deepEqual(calls, []);
});

test("voice enrollment is opt-in per member, works for old recordings and distinguishes same-name profiles", async () => {
  const { js, u, calls, line, clip, familyData } = upgraded();
  clip.engine = "qwen";
  clip.has_original = true;
  line.speaker_source = "session";
  familyData.members = [1, 2].map((id) => ({
    id,
    name: "小宝",
    enabled: true,
    samples: [],
    sample_count: 0,
    ready: false,
  }));
  await js("memberManager.open(day.lines[0])");
  assert.equal(u["family-panel"].open, true);
  assert.equal(u["enroll-audio"].src, "/api/audio/line/5");
  const members = u["member-select"],
    consent = u["member-consent"];
  const enroll = () => u["enroll-form"].onsubmit({ preventDefault() {} });
  assert.match(members.innerHTML, /小宝 · #1/);
  assert.match(members.innerHTML, /小宝 · #2/);
  assert.equal(members.value, "");
  members.value = "1";
  members.onchange();
  await enroll();
  consent.checked = true;
  consent.onchange();
  assert.equal(u["submit-sample"].disabled, false);
  members.value = "2";
  members.onchange();
  assert.equal(consent.checked, false);
  await enroll();
  assert.equal(calls.length, 0);
  consent.checked = true;
  consent.onchange();
  await Promise.all([enroll(), enroll()]);
  assert.deepEqual(calls, [["/api/members/2/samples", { line_id: 5, confirm: true }]]);
  assert.equal(u["family-panel"].open, false);
});

test("profile actions preserve originals and require explicit confirmation before removal", async () => {
  const { js, u, calls, familyData } = upgraded();
  familyData.members = [
    {
      id: 6,
      name: "<爸爸>",
      enabled: true,
      ready: false,
      sample_count: 1,
      samples: [{ line_id: 9, start_ms: at, end_ms: at + 2000 }],
    },
  ];
  await u.members.onclick();
  const list = u["family-list"];
  assert.doesNotMatch(list.innerHTML, /<爸爸>/);
  assert.match(list.innerHTML, /还需 1 句/);
  assert.match(list.innerHTML, /api\/audio\/line\/9/);
  const form = { querySelector: () => ({ value: "爸" }) };
  const parent = { dataset: { profile: "6" }, querySelector: () => form };
  const act = (dataset) => list.onclick({ target: { closest: () => ({ dataset, closest: () => parent }) } });
  const remove = { removeSample: "9" },
    del = { memberAction: "delete" };
  await act(remove);
  await act(del);
  assert.equal(calls.length, 0);
  js("confirm=()=>true");
  const event = { preventDefault() {}, target: { ...form, closest: () => parent } };
  u["member-name"].value = "妈妈";
  await u["family-new"].onsubmit(event);
  await list.onsubmit(event);
  await act({ memberAction: "toggle" });
  await act(remove);
  await act(del);
  assert.deepEqual(calls, [
    ["/api/members", { name: "妈妈" }],
    ["/api/members/6", { name: "爸" }],
    ["/api/members/6", { enabled: false }],
    ["/api/members/6/samples/9/remove", { confirm: true }],
    ["/api/members/6/delete", { confirm: true }],
  ]);
});

test("missing key opens settings without sending a sentence or losing draft text", async () => {
  const { js, u, calls, day } = upgraded();
  day.cloud_asr = false;
  js("sentenceEditor.open(5)");
  u["line-text"].value = "正在修改的文字";
  await u["request-line"].onclick();
  assert.equal(u["confirm-line"].open, false);
  assert.equal(u.config.open, true);
  assert.equal(u["line-text"].value, "正在修改的文字");
  assert.equal(calls.length, 0);
});

test("a stale edit rejected by the server never overwrites saved or pending text", async () => {
  const { js, u } = upgraded();
  js("sentenceEditor.open(5)");
  js(`const priorFetch=fetch;
    fetch=async(path,opts)=>{
      if (!path.endsWith("/text"))return priorFetch(path,opts);
      day.lines[0].text="远端更新";
      day.lines[0].text_version=1;
      return {ok:false,status:409,json:async()=>({detail:"请先核对最新版本"})};
    }`);
  const field = u["line-text"];
  field.value = "保留我的编辑";
  field.oninput();
  await u["save-line"].onclick();
  assert.equal(u["line-conflict"].hidden, false);
  assert.equal(u["line-latest"].textContent, "远端更新");
  assert.equal(field.value, "保留我的编辑");
  assert.equal(u["save-line"].disabled, true);
});

function deletionDay() {
  const p = upgraded(),
    { day, line, clip, js } = p;
  day.hidden = [];
  day.hidden_clips = [];
  day.clip_delete = true;
  clip.visible_line_count = clip.line_count = 1;
  day.clips.push({ ...clip, id: "c2", start_ms: at + 180000, end_ms: at + 360000 });
  day.lines.push({
    ...line,
    id: 6,
    clip: "c2",
    text: "下一段",
    initial_text: "下一段",
    start_ms: at + 180000,
    end_ms: at + 182000,
  });
  js(`const beforeRemoval=fetch;
      const originalLines=[...day.lines], originalClips=[...day.clips];
      const deletedLines=new Set(),deletedClips=new Set();
      fetch=async (path,opts)=>{
        const response=await beforeRemoval(path,opts);
        if (!opts.method) return response;
        const [, ,kind,id,action]=path.split("/");
        const marks=kind==="clip"?deletedClips:deletedLines;
        if(action==="delete")marks.add(id);
        if(action==="restore")marks.delete(id);
        day.clips=originalClips.filter(c=>!deletedClips.has(c.id));
        day.hidden_clips=originalClips.filter(c=>deletedClips.has(c.id)).map(c=>({...c,name:"客厅 <&>"}));
        day.hidden=originalLines.filter(l=>!deletedClips.has(l.clip)&&deletedLines.has(String(l.id)));
        day.lines=originalLines.filter(l=>!deletedClips.has(l.clip)&&!deletedLines.has(String(l.id)));
        for(const c of day.clips)c.visible_line_count=day.lines.filter(l=>l.clip===c.id).length;
        return response;
      }; render()`);
  return p;
}

test("0.6 offers single-line deletion only; earlier servers keep editing but no delete operations", () => {
  const { js, u, day, calls } = upgraded();
  js("sentenceEditor.open(5)");
  assert.equal(u["delete-line"].hidden, true);
  assert.equal(u["removed-tab"].hidden, true);
  day.hidden = [];
  js("render()");
  assert.equal(u["delete-line"].hidden, false);
  assert.equal(u["removed-tab"].hidden, false);
  assert.doesNotMatch(u.stage.innerHTML, /data-remove-clip|删除本段/);
  js('removals.open("clip","c1")');
  assert.equal(u["remove-panel"].open, false);
  assert.equal(calls.length, 0);
});

test("line deletion is explicit, preserves unsaved text on cancellation, and can be undone", async () => {
  const { js, u, calls, day } = deletionDay();
  js("sentenceEditor.open(5)");
  const field = u["line-text"];
  field.value = "尚未提交";
  field.oninput();
  u["delete-line"].onclick();
  assert.equal(u["remove-panel"].open, true);
  assert.equal(u["remove-item"].textContent, "一块<积木>");
  assert.equal(u["remove-unsaved"].hidden, false);
  assert.match(u["remove-range"].textContent, /12:00:10 – 12:00:11\.5 · 1\.5 秒 · 1 句/);
  u["remove-panel"].close();
  assert.equal(u["line-panel"].open, true);
  assert.equal(field.value, "尚未提交");
  assert.deepEqual(calls, []);
  u["delete-line"].onclick();
  await Promise.all([u["confirm-remove"].onclick(), u["confirm-remove"].onclick()]);
  assert.equal(u["line-panel"].open, false);
  assert.deepEqual(calls, [["/api/line/5/delete", { confirm: true }]]);
  assert.deepEqual(
    Array.from(day.lines, (l) => l.id),
    [6],
  );
  assert.equal(u["remove-undo"].hidden, false);
  js('tab="removed";render()');
  assert.match(u.stage.innerHTML, /恢复这句/);
  assert.match(u.stage.innerHTML, /一块&lt;积木&gt;/);
  await u["undo-remove"].onclick();
  assert.deepEqual(calls[1], ["/api/line/5/restore", { confirm: true }]);
  assert.equal(u["remove-undo"].hidden, true);
  assert.equal(day.lines.length, 2);
  assert.equal(day.highlights[0].favorite, 1);
});

test("a clip is independent of its session and restoring it keeps previously deleted lines hidden", async () => {
  const { js, u, calls, day } = deletionDay();
  assert.match(u.stage.innerHTML, /data-remove-clip="c1"/);
  assert.match(u.stage.innerHTML, /data-remove-clip="c2"/);
  js("sentenceEditor.open(5)");
  u["delete-line"].onclick();
  await u["confirm-remove"].onclick();
  js('removals.open("clip","c1")');
  assert.equal(u["remove-item"].textContent, "客厅");
  assert.match(u["remove-range"].textContent, /12:00:00 – 12:03:00 · 3 分 0 秒 · 0 句/);
  assert.match(u["remove-scope"].textContent, /其他片段不受影响/);
  await u["confirm-remove"].onclick();
  assert.equal(day.clips.length, 1);
  assert.equal(day.clips[0].id, "c2");
  assert.match(u.stage.innerHTML, /下一段/);
  assert.doesNotMatch(u.stage.innerHTML, /data-remove-clip="c1"/);
  js('tab="removed";render()');
  assert.match(u.stage.innerHTML, /客厅 &lt;&amp;&gt;/);
  assert.match(u.stage.innerHTML, /恢复本段/);
  assert.doesNotMatch(u.stage.innerHTML, /恢复这句/);
  await js('removals.restore("clip","c1")');
  assert.deepEqual(calls, [
    ["/api/line/5/delete", { confirm: true }],
    ["/api/clip/c1/delete", { confirm: true }],
    ["/api/clip/c1/restore", { confirm: true }],
  ]);
  assert.equal(day.clips.length, 2);
  assert.equal(day.lines.length, 1);
  assert.equal(day.hidden[0].id, 5);
  assert.match(u.stage.innerHTML, /恢复这句/);
  await js('removals.restore("line","5")');
  assert.equal(day.lines.length, 2);
});

test("unready clips, changed scope, and failed requests cannot produce false deletion feedback", async () => {
  const { js, u, clip, calls } = deletionDay();
  clip.done = 0;
  js('removals.open("clip","c1")');
  assert.equal(u["remove-panel"].open, false);
  clip.done = 1;
  clip.visible_line_count = 12;
  js('removals.open("clip","c1")');
  assert.match(u["remove-range"].textContent, /12 句/);
  clip.visible_line_count = 13;
  await u["confirm-remove"].onclick();
  assert.equal(calls.length, 0);
  js('fetch=async()=>({ok:false,status:409,json:async()=>({detail:"请稍后重试"})});removals.open("clip","c1")');
  await u["confirm-remove"].onclick();
  assert.equal(u["remove-error"].textContent, "请稍后重试");
  assert.equal(u["remove-undo"].hidden, true);
  assert.equal(u["confirm-remove"].disabled, false);
});

// Synthetic API. Only the current page is sent to this view, regardless of
// how many items there are in the recording or the rest of the day.
function pagedDiary(storage) {
  const p = upgraded(storage);
  const { day, ctx, u, js, clip, line, high } = p;
  const reads = [], timers = new Map();
  let counter = 0;
  ctx.setTimeout = (fn) => {
    timers.set(++counter, fn);
    return counter;
  };
  ctx.clearTimeout = (id) => timers.delete(id);
  const tick = () => timers.get(js("poll"))();
  ctx.document.getElementById = (id) => u[id] || null;
  ctx.document.createElement = () => ({ content: { children: [] } });
  u.stage.children = [];
  const base = {
    ...day, paged: true, revision: "first", busy: false, voice_compute: "relay",
    recording_count: 1441, duration_ms: 3600000, line_count: 6509, session_count: 230,
    highlight_count: 1, trash_count: 1227, hidden_count: 2169, clip_delete: true,
    recordings: [], highlights: [], lines: [], clips: [], hidden: [], hidden_clips: [],
  };
  const items = Array.from({length: 1441}, (_, i) => ({
    ...clip, id: "clip" + i, name: "客厅", preview: i === 1440 ? "最后一条 <积木>" : "摘要 " + i,
    speakers: ["妈妈"], session_number: 1, session_index: i + 1, session_size: 1441,
    line_count: 120, day_line_count: 120,
  }));
  const removed = {
    ...clip, name: "旧录音<&>", start_ms: at - 86400000, end_ms: at - 86400000 + 2000,
    line_count: 0, deleted_at: at / 1000, expires_at: at / 1000 + 30 * 86400, remaining_days: 29,
  };
  const api = ctx.fetch;
  ctx.fetch = async (path, opts) => {
    if (opts.method || path === "/api/members") return api(path, opts);
    const url = new URL(path, "http://localhost");
    reads.push(url);
    const get = (name) => url.searchParams.get(name);
    const offset = Number(get("offset")), limit = Number(get("limit"));
    const response = (value) => ({ ok: true, json: async () => structuredClone(value) });
    const head = { ...base, day: get("day") || day.day, limit, offset };
    switch (url.pathname) {
      case "/api/records": {
        const matched = get("q") ? [{ ...items[1440], match_line_id: 119 }] : items;
        const clips = matched.slice(offset, offset + limit);
        return response({ ...head, recordings: day.recordings, clips,
          total: matched.length, has_more: offset + limit < matched.length });
      }
      case "/api/records/lines": {
        const clip = items.find((item) => item.id === get("clip"));
        const start = get("target_line") ? Math.floor((Number(get("target_line")) - 1) / limit) * limit : offset;
        const lines = Array.from({length: 120}, (_, i) => ({
          ...line, id: i + 1, clip: clip.id, text: i === 118 ? "最后一条 <积木>" : "正文 " + i,
        })).slice(start, start + limit);
        return response({ day: head.day, clip, lines, offset: start, limit, total: 120, has_more: start + limit < 120 });
      }
      case "/api/day/status":
        return response({ revision: base.revision, busy: base.busy, voice_compute: base.voice_compute, backfill: base.backfill });
      case "/api/day":
        assert.equal(get("view"), "summary");
        return response({ ...head, highlights: [high] });
      case "/api/hidden":
        return response({ ...head, total: 1, hidden: [{ ...line, text: "system" }] });
      case "/api/trash":
        return response({ ...head, total: 1, hidden_clips: [removed] });
      default: assert.fail(path);
    }
  };
  js("data=null");
  return { ...p, base, items, reads, tick, timers };
}

test("large days start with bounded summaries and expand only a single page of requested sentences", async () => {
  const { u, js, reads } = pagedDiary();
  await js("load()");
  assert.deepEqual(reads.map((r) => r.pathname), ["/api/records"]);
  assert.equal(js("data.clips.length"), 20);
  assert.equal(js("data.lines.length"), 0);
  assert.match(u.stats.innerHTML, /1441.*1时0分.*1<\/b><small>精彩片段/);
  assert.match(u.stage.innerHTML, /展开 120 句/);
  assert.doesNotMatch(u.stage.innerHTML, /data-edit-line|正文 1/);
  assert.match(u["record-pages"].innerHTML, /第 73 \/ 73 页/);
  await js("records.changePage(20)");
  assert.match(u.stage.innerHTML, /会话 1（21\/1441）/);
  assert.doesNotMatch(u.stage.innerHTML, /data-expand="clip0"/);
  await js('records.expand("clip20")');
  assert.equal(reads.at(-1).searchParams.get("clip"), "clip20");
  assert.equal(js("data.lines.length"), 50);
  await js('records.expand("clip20", 50)');
  assert.equal(js("data.lines[0].id"), 51);
  assert.equal(js("data.lines.length"), 50);
  assert.match(js("recordings()"), /51–100 \/ 120 句/);
  await js('records.expand("clip20")');
  assert.equal(js("data.lines.length"), 0);
  assert.equal(reads.length, 4);
  await js('load(data.day,{view:"cards"})');
  assert.match(u.stage.innerHTML, /整理高光/);
  assert.match(u.stage.innerHTML, /选中的一小段/);
});

test("a search reaches the last clip and its last sentence page and escapes user text", async () => {
  const { js, u, reads } = pagedDiary();
  await js("load()");
  u["record-query"].value = "<积木>";
  await u["record-search"].onsubmit({ preventDefault() {} });
  assert.equal(reads.at(-1).searchParams.get("q"), "<积木>");
  assert.match(u.stage.innerHTML, /<mark>&lt;积木&gt;<\/mark>/);
  assert.doesNotMatch(u.stage.innerHTML, /<积木>/);
  await js('records.expand("clip1440")');
  assert.equal(reads.at(-1).searchParams.get("target_line"), "119");
  assert.equal(js("data.lines[0].id"), 101);
  assert.match(js("recordings()"), /data-edit-line="119"/);
  await u["clear-search"].onclick();
  assert.equal(js("data.total"), 1441);
  assert.equal(js("data.lines.length"), 0);
  assert.equal(u["record-query"].value, "");
});

test("unchanged task status does not reload records, a change preserves playback, editing and search input", async () => {
  const { js, u, base, tick, reads, line } = pagedDiary();
  base.busy = true;
  await js("load()");
  await js('records.expand("clip0", 50)');
  js('sentenceEditor.open(55);play({dataset:{mode:"clean",play:"clip0",line:"55"}})');
  u.audio.currentTime = 0.61;
  u["line-text"].value = "未保存";
  u["record-query"].value = "正在输入";
  await tick();
  assert.deepEqual(reads.map((r) => r.pathname), ["/api/records", "/api/records/lines", "/api/day/status"]);
  base.busy = false;
  base.revision = "second";
  line.refine = {state: "done", text: "候选"};
  await tick();
  assert.equal(reads.at(-2).searchParams.get("target_clip"), "clip0");
  assert.equal(reads.at(-1).searchParams.get("target_line"), "55");
  assert.equal(js("data.lines[0].id"), 51);
  assert.equal(u["line-panel"].open, true);
  assert.equal(u["line-text"].value, "未保存");
  assert.equal(u["line-result"].textContent, "候选");
  assert.equal(u["record-query"].value, "正在输入");
  assert.equal(u.audio.currentTime, 0.61);
  assert.equal(u.audio.paused, false);
});

test("only a clip confirmation that disclosed the retention period acknowledges 30-day deletion", async () => {
  const { js, u, calls } = pagedDiary();
  await js("load()");
  await js('records.expand("clip0")');
  js("sentenceEditor.open(5)");
  u["delete-line"].onclick();
  await u["confirm-remove"].onclick();
  js('removals.open("clip","clip0")');
  assert.match(u["remove-note"].textContent, /30 天内可恢复.*无法再恢复/);
  await u["confirm-remove"].onclick();
  assert.deepEqual(calls, [
    ["/api/line/5/delete", { confirm: true }],
    ["/api/clip/clip0/delete", { confirm: true, retention_days: 30 }],
  ]);
});

test("trash and hidden lists are separate, deletion explains expiry and restoration targets one item", async () => {
  const { js, u, calls } = pagedDiary();
  await js("load()");
  js('removals.open("clip","clip0")');
  assert.match(u["remove-note"].textContent, /30 天内可恢复.*降噪录音和原声/);
  u["remove-panel"].close();
  await js('records.expand("clip0")');
  js("sentenceEditor.open(5)");
  u["delete-line"].onclick();
  assert.match(u["remove-scope"].textContent, /整段录音会保留/);
  assert.doesNotMatch(u["remove-note"].textContent, /30 天/);
  u["remove-panel"].close();
  u["line-panel"].close();
  await js('load(data.day,{view:"trash"})');
  assert.match(u.stage.innerHTML, /全部日期/);
  assert.match(u.stage.innerHTML, /旧录音&lt;&amp;&gt;/);
  assert.match(u.stage.innerHTML, /2026-12-28.*12:00:00/);
  assert.match(u.stage.innerHTML, /删除于 2026-12-29 12:00:00 · 2027-01-28 12:00:00 到期/);
  assert.match(u.stage.innerHTML, /剩余 29 天/);
  assert.doesNotMatch(u.stage.innerHTML, /恢复这句/);
  await js('removals.restore("clip","c1")');
  await js('load(data.day,{view:"removed"})');
  assert.match(u.stage.innerHTML, /system/);
  assert.doesNotMatch(u.stage.innerHTML, /剩余|到期|恢复本段/);
  await js('removals.restore("line","5")');
  assert.deepEqual(calls, [["/api/clip/c1/restore", { confirm: true }], ["/api/line/5/restore", { confirm: true }]]);
});

test("a late detail response cannot appear after changing dates", async () => {
  const { js, ctx } = pagedDiary();
  await js("load()");
  const api = ctx.fetch;
  let finish;
  ctx.fetch = (path, opts) => path.startsWith("/api/records/lines")
    ? new Promise((resolve) => { finish = () => resolve(api(path, opts)); })
    : api(path, opts);
  const pending = js('records.expand("clip0")');
  await js('load("2026-12-30")');
  finish();
  await pending;
  assert.equal(js("data.day"), "2026-12-30");
  assert.equal(js("data.lines.length"), 0);
});

test("polling during a page turn preserves the reader's new page", async () => {
  const { js, ctx, tick, base } = pagedDiary();
  base.busy = true;
  await js("load()");
  await js('records.expand("clip0")');
  const api = ctx.fetch;
  let finish, started;
  const waiting = new Promise((resolve) => { started = resolve; });
  ctx.fetch = (path, opts) => path.startsWith("/api/records?")
    ? new Promise((resolve) => {
      finish = () => resolve(api(path, opts));
      started();
    })
    : api(path, opts);
  base.revision = "second";
  const polling = tick();
  await waiting;
  await js('records.expand("clip0", 50)');
  finish();
  await polling;
  assert.equal(js("data.lines[0].id"), 51);
  assert.equal(js("data.revision"), "second");
});

test("cloud draft pages keep their absolute playback index without reloading all sentences", async () => {
  const { js, items, reads, u } = pagedDiary();
  items[0].refine = {
    state: "done",
    lines: Array.from({ length: 110 }, (_, i) => ({
      start_ms: at + 1000 * i, end_ms: at + 1000 * (i + 1), text: "云端" + i,
    })),
  };
  await js("load()");
  await js('records.expand("clip0")');
  await js('transcriptAction({dataset:{item:"clip0",draft:"cloud"}})');
  assert.doesNotMatch(js("recordings()"), /data-line="cloud-50"/);
  await js('records.expand("clip0", 50)');
  assert.match(js("recordings()"), /data-line="cloud-50"/);
  assert.doesNotMatch(js("recordings()"), /data-line="cloud-0"/);
  js('play({dataset:{mode:"clean",play:"clip0",line:"cloud-50"}})');
  assert.equal(u.audio.currentTime, 49.7);
  assert.equal(reads.length, 2);
});

test("a refreshed page leaves an unchanged visible clip in place and compensates for movement above it", () => {
  const { ctx, js, u } = pagedDiary();
  const unchanged = { id: "clip-c1", isEqualNode: (other) => other.id === "clip-c1",
    getBoundingClientRect: () => ({ top: 150, bottom: 320 }) };
  const rect = { top: 150 };
  const before = { isEqualNode: () => false, replaceWith() { rect.top += 20; } };
  u.stage.children = [before, unchanged];
  u.stage.querySelectorAll = () => [unchanged];
  ctx.document.createElement = () => ({ content: { children: [{ dataset: {} }, { id: "clip-c1" }] } });
  ctx.document.getElementById = (id) => id === "clip-c1" ? { getBoundingClientRect: () => rect } : null;
  const shifts = [];
  ctx.window = { scrollBy(x, y) { shifts.push([x, y]); } };
  js('records.paint("",true)');
  assert.deepEqual(shifts, [[0, 20]]);
});

const listen = (js, line = "1") =>
  js(`play({dataset:{mode:"clean",play:"clip0",line:"${line}"}})`);

test("short sentences show fractional time and feedback immediately, then buffer, pause, resume and finish", async () => {
  const { js, u, line } = pagedDiary();
  line.end_ms = line.start_ms + 640;
  await js("load()");
  await js('records.expand("clip0")');
  assert.match(js("recordings()"), /<time>12:00:10<small>0\.64 秒<\/small>/);
  const state = u["audio-state"], audio = u.audio;
  const pending = listen(js);
  assert.equal(u.player.hidden, false);
  assert.equal(u["audio-enhance"].checked, true);
  assert.equal(audio.src, "/api/audio/line/1?enhance=1&format=mp3");
  assert.equal(u["audio-download"].href, "/api/audio/line/1");
  assert.equal(u["audio-download"].download, "line-1.wav");
  assert.match(u["now-sub"].textContent, /单句 · 0\.64 秒/);
  assert.match(state.textContent, /加载/);
  await pending;
  assert.equal(state.textContent, "播放中");
  audio.readyState = 1;
  audio.onwaiting();
  assert.match(state.textContent, /缓冲/);
  audio.onplaying();
  audio.currentTime = 0.31;
  await listen(js);
  assert.equal(audio.paused, true);
  assert.equal(state.textContent, "已暂停");
  await listen(js);
  assert.equal(audio.paused, false);
  assert.equal(audio.currentTime, 0.31);
  audio.paused = audio.ended = true;
  audio.onended();
  assert.equal(state.textContent, "已播完");
  await listen(js);
  assert.equal(audio.currentTime, 0);
});

test("only the listening preference persists and changing it keeps the position without unpausing", async () => {
  const values = new Map();
  const storage = {
    getItem: (key) => values.get(key),
    setItem: (key, value) => values.set(key, value),
  };
  const { js, u, calls } = pagedDiary(storage);
  await js("load()");
  await js('play({dataset:{mode:"clean",play:"clip0"}})');
  assert.equal(u.audio.src, "/api/audio/clip0/clean?enhance=1&format=mp3");
  assert.equal(u["audio-download"].href, "/api/audio/clip0/clean");
  u.audio.currentTime = 35.12;
  u["audio-enhance"].checked = false;
  u["audio-enhance"].onchange();
  assert.equal(u.audio.src, "/api/audio/clip0/clean?format=mp3");
  assert.equal(u.audio.paused, false);
  assert.equal(u.audio.currentTime, 35.12);
  assert.deepEqual([...values], [["diary.enhanceQuiet", "off"]]);
  const reopened = pagedDiary(storage);
  await reopened.js("load()");
  await reopened.js('records.expand("clip0")');
  await listen(reopened.js);
  assert.equal(reopened.u.audio.src, "/api/audio/line/1?format=mp3");
  u.audio.pause();
  u.audio.onpause();
  u["audio-enhance"].checked = true;
  u["audio-enhance"].onchange();
  assert.equal(u.audio.src, "/api/audio/clip0/clean?enhance=1&format=mp3");
  assert.equal(u.audio.paused, true);
  assert.equal(u.audio.currentTime, 35.12);
  assert.equal(u["audio-state"].textContent, "已暂停");
  await js('play({dataset:{mode:"original",play:"clip0"}})');
  assert.equal(u.audio.src, "/api/audio/clip0/original?format=mp3");
  assert.equal(u["audio-download"].href, "/api/audio/clip0/original");
  assert.equal(u["audio-option"].hidden, true);
  await js('load(data.day, {view:"cards"})');
  await js('play({dataset:{mode:"highlight",play:"h1"}})');
  assert.equal(u.audio.src, "/api/audio/h1/highlight?format=mp3");
  assert.equal(u["audio-download"].href, "/api/audio/h1/highlight");
  assert.equal(u["audio-option"].hidden, true);
  assert.deepEqual(calls, []);
});

test("editor and speaker use enhanced listening, paid review confirmations keep the untouched source", async () => {
  const { js, u, calls } = pagedDiary();
  await js("load()");
  await js('records.expand("clip0")');
  js("sentenceEditor.open(1)");
  assert.equal(u["line-audio"].src, "/api/audio/line/1?enhance=1&format=mp3");
  assert.equal(u["line-download"].href, "/api/audio/line/1");
  u["request-line"].onclick();
  assert.equal(u["confirm-audio"].src, "/api/audio/line/1");
  u["confirm-line"].close();
  u["line-speaker"].onclick();
  assert.equal(u["speaker-audio"].src, "/api/audio/line/1?enhance=1&format=mp3");
  await u["speaker-listen"].onclick();
  assert.equal(u["speaker-state"].textContent, "播放中");
  u["speaker-enhance"].checked = false;
  u["speaker-enhance"].onchange();
  assert.equal(u["line-audio"].src, "/api/audio/line/1?format=mp3");
  assert.equal(u["speaker-audio"].src, "/api/audio/line/1?format=mp3");
  assert.equal(u["line-enhance"].checked, false);
  u["speaker-panel"].close();
  u["line-enhance"].checked = true;
  u["line-enhance"].onchange();
  u["line-panel"].close();
  assert.equal(u["line-download"].hidden, true);
  await js('transcriptAction({dataset:{kind:"clip",refine:"clip0"}})');
  assert.equal(u["refine-audio"].src, "/api/audio/clip0/clean");
  assert.deepEqual(calls, []);
});

test("late play results cannot alter the new sentence or resume after a pause or close", async () => {
  const { js, u } = pagedDiary();
  await js("load()");
  await js('records.expand("clip0")');
  const pending = [], state = u["audio-state"];
  u.audio.play = function () {
    this.paused = false;
    return new Promise((resolve, reject) => pending.push({ resolve, reject }));
  };
  const first = listen(js), second = listen(js, "2");
  pending[0].reject(new Error("old source failed"));
  await first;
  assert.equal(u.audio.src, "/api/audio/line/2?enhance=1&format=mp3");
  assert.match(state.textContent, /加载/);
  assert.equal(u["audio-retry"].hidden, true);
  await listen(js, "2");
  pending[1].resolve();
  await second;
  assert.equal(state.textContent, "已暂停");
  assert.equal(u.audio.paused, true);
  const next = listen(js, "3");
  u.stop.onclick();
  pending[2].reject(new Error("closed"));
  await next;
  assert.equal(u.player.hidden, true);
  assert.equal(state.textContent, "");
  assert.equal(u["audio-retry"].hidden, true);
});

test("failed start and later media errors offer a retry for the same source even after paging", async () => {
  const { js, u } = pagedDiary();
  await js("load()");
  await js('records.expand("clip0")');
  const audio = u.audio, retry = u["audio-retry"], original = audio.play;
  audio.play = () => Promise.reject(new Error("offline"));
  await listen(js);
  assert.equal(u["audio-state"].textContent, "播放失败");
  assert.equal(retry.hidden, false);
  await js("records.changePage(20)");
  audio.play = original;
  await retry.onclick();
  assert.equal(audio.src, "/api/audio/line/1?enhance=1");
  assert.equal(u["audio-state"].textContent, "播放中");
  assert.equal(retry.hidden, true);
  audio.error = { code: 2 };
  audio.onerror();
  assert.equal(retry.hidden, false);
  audio.error = null;
  await retry.onclick();
  assert.equal(retry.hidden, true);
  assert.equal(u["audio-state"].textContent, "播放中");
});

test("a silent connection and repeated stalls have one timeout, then the same sentence retries as WAV", async () => {
  const { js, u, line, timers } = pagedDiary();
  line.end_ms = line.start_ms + 2440;
  await js("load()");
  await js('records.expand("clip0")');
  const audio = u.audio, retry = u["audio-retry"], original = audio.play;
  let abort;
  audio.play = function () {
    this.paused = false;
    return new Promise((resolve, reject) => { abort = reject; });
  };
  const request = listen(js);
  const [deadline] = timers.values();
  assert.match(u["now-sub"].textContent, /2\.44 秒/);
  audio.readyState = 0;
  audio.onwaiting();
  audio.onstalled();
  assert.deepEqual([...timers.values()], [deadline]);
  deadline();
  assert.equal(audio.paused, true);
  assert.equal(retry.hidden, false);
  assert.equal(retry.textContent, "用 WAV 重试");
  assert.equal(u["audio-state"].textContent, "加载超时");
  audio.play = original;
  await retry.onclick();
  abort(new Error("cancelled prior attempt"));
  await request;
  assert.equal(audio.src, "/api/audio/line/1?enhance=1");
  assert.equal(u["audio-state"].textContent, "播放中");
  assert.equal(timers.size, 0);
});

test("buffer deadline respects pauses and newer clips, and a long clip retries from the stall", async () => {
  const { js, u, timers } = pagedDiary();
  await js("load()");
  await js('records.expand("clip0")');
  const audio = u.audio;
  await listen(js);
  audio.readyState = 1;
  audio.onwaiting();
  const [old] = timers.values();
  await listen(js);
  assert.equal(timers.size, 0);
  await js('play({dataset:{mode:"clean",play:"clip0"}})');
  old();
  assert.equal(u["audio-state"].textContent, "播放中");
  audio.currentTime = 35.24;
  audio.onstalled();
  const [deadline] = timers.values();
  deadline();
  audio.currentTime = 0;
  await u["audio-retry"].onclick();
  assert.equal(audio.src, "/api/audio/clip0/clean?enhance=1");
  assert.equal(audio.currentTime, 35.24);
});

function backfill(state, scanned = 0) {
  return {
    state, revision: state + scanned, total: 10, pending: 10 - scanned, scanned,
    matched: Math.max(0, scanned - 3), skipped: Math.min(scanned, 3), insufficient_voice: 1, uncertain: 2,
  };
}

test("valid samples determine eligibility, and enrollment keeps the original untouched audio", async () => {
  const { js, u, familyData, base } = pagedDiary();
  base.backfill = familyData.backfill = backfill("insufficient");
  familyData.members = [{
    id: 9, name: "爸爸", enabled: true, sample_count: 3, valid_samples: 1,
    samples: [], ready: false,
  }];
  await js("load()");
  await js('records.expand("clip0")');
  await u.members.onclick();
  assert.match(u["family-stage"].textContent, /尚无已启用的成员/);
  assert.match(u["family-list"].innerHTML, /1 条有效样本（共 3 条）/);
  assert.match(u["family-list"].innerHTML, /还需 1 句有效样本/);
  u["family-panel"].close();
  await js("memberManager.open(data.lines[0])");
  assert.equal(u["family-progress"].hidden, true);
  assert.match(u["member-select"].innerHTML, /爸爸 · #9 · 有效 1 句/);
  assert.equal(u["enroll-audio"].src, "/api/audio/line/1");
  assert.equal(u["member-consent"].checked, false);
});

test("historical matching reports results without rebuilding profiles and refreshes open sentences on completion", async () => {
  const { js, u, base, line, tick, reads, familyData } = pagedDiary();
  base.busy = true;
  base.backfill = familyData.backfill = backfill("queued");
  familyData.members = [{ id: 1, name: "妈妈", enabled: true, sample_count: 2, valid_samples: 2, ready: true, samples: [] }];
  await js("load()");
  await js('records.expand("clip0", 50)');
  await u.members.onclick();
  assert.match(u["family-stage"].textContent, /等待匹配/);
  u["member-name"].value = "正在输入";
  u["family-list"].innerHTML = "编辑中的表单";
  base.backfill = backfill("running", 4);
  base.revision = "second";
  await tick();
  assert.equal(u["family-meter"].value, 4);
  assert.equal(u["family-meter"].max, 10);
  assert.match(u["family-counts"].textContent, /已检查 4 \/ 10 句/);
  assert.equal(reads.filter((r) => r.pathname === "/api/records/lines").length, 1);
  line.speaker = "妈妈";
  base.backfill = backfill("done", 10);
  base.revision = "third";
  base.busy = false;
  await tick();
  assert.equal(u["member-name"].value, "正在输入");
  assert.equal(u["family-list"].innerHTML, "编辑中的表单");
  assert.match(u["family-stage"].textContent, /匹配完成/);
  assert.match(u["family-counts"].textContent, /新匹配 7 句/);
  assert.match(u["family-skipped"].textContent, /1 句有效语音不足.*2 句无法可靠判断/);
  assert.equal(js("data.lines[0].id"), 51);
  assert.equal(js("data.lines[0].speaker"), "妈妈");
  assert.equal(reads.at(-1).searchParams.get("offset"), "50");
});

test("phone pairing on the new Tailscale address explains the switch and keeps the current origin", async () => {
  const { ctx, u } = page();
  ctx.location = new URL("http://100.96.1.2:18776");
  ctx.fetch = async (path) => ({
    ok: true, json: async () => path === "/api/recorders" ? { devices: [], apk: true } : { code: "123456" },
  });
  for (const handler of ctx.document.clicks)
    await handler({target: { closest: (s) => s === "#phones, [data-phones]" ? u.phones : null }});
  await new Promise((resolve) => setImmediate(resolve));
  assert.match(u["phone-network"].textContent, /Tailscale.*切换服务器.*待传录音/);
  await u["new-pair"].onclick({currentTarget: u["new-pair"]});
  assert.equal(u["pair-address"].value, "http://100.96.1.2:18776#123456");
});

test("continuous reader keeps 100 visible sentences per batch and discards distant pages both ways", async () => {
  const {js,ctx}=page();
  ctx.AbortController=AbortController;
  const {windowFor}=js("timeline");
  const source=Array.from({length:5825},(_,i)=>({id:i+1,start_ms:at+Math.floor(i/2)*10,clip:i%2?"a":"b"}));
  const batch=offset=>({
    day:"2026-12-29",total:source.length,offset,limit:100,
    lines:source.slice(offset,offset+100),timeline_revision:"fixed"
  });
  const calls=[];
  const view=windowFor(batch(0),async offset=>{
    calls.push(offset);return batch(offset);
  },()=>{},assert.fail);
  const points=()=>[...view.pages.keys()].sort((a,b)=>a-b);
  await view.move(0);
  assert.deepEqual(points(),[0,1]);
  assert.deepEqual(calls,[100]);
  await view.move(1);
  await view.move(2);
  assert.deepEqual(points(),[1,2,3]);
  assert.deepEqual(calls,[100,200,300]);
  await view.move(2);
  assert.equal(calls.length,3);
  const seen=[];
  for(let n=0;n<=view.last;n++){
    await view.move(n);
    assert.ok(points().length<=3);
    seen.push(...view.pages.get(n).lines);
  }
  assert.deepEqual(seen,source);
  assert.equal(view.pages.get(58).lines.length,25);
  assert.deepEqual(points(),[57,58]);
  for(let n=view.last;n>=0;n--) {
    await view.move(n);
    assert.ok(points().every(k=>Math.abs(k-n)<=1));
  }
  assert.deepEqual(points(),[0,1]);
  view.close();
  assert.equal(view.pages.size,0);
});

test("nearby requests are coalesced and a stale generation cannot populate a changed day",async()=>{
  const {js,ctx}=page();
  ctx.AbortController=AbortController;
  const {windowFor}=js("timeline");
  const first={day:"2026-12-29",offset:0,total:6500,timeline_revision:"A"};
  const resolvers=new Map(),signals=new Map(),errors=[];
  const view=windowFor(first,(offset,signal)=>new Promise(resolve=>{
    assert.ok(!resolvers.has(offset));
    resolvers.set(offset,resolve);signals.set(offset,signal);
  }),()=>{},(e,n)=>errors.push([e,n]));
  const initial=view.move(0);
  await view.move(0);
  assert.equal(resolvers.size,1);
  const jumped=view.move(41);
  assert.equal(signals.get(100).aborted,true);
  resolvers.get(100)({...first,offset:100});
  await initial;
  assert.equal(view.pages.size,0);
  resolvers.get(4100)({...first,offset:4100});
  resolvers.get(4000)({...first,offset:4000,timeline_revision:"B"});
  resolvers.get(4200)({...first,offset:4200,day:"2026-12-30"});
  await jumped;
  assert.deepEqual([...view.pages.keys()],[41]);
  assert.deepEqual(errors,[[null,40],[null,42]]);
  view.close();
});

test("timeline navigation sends one locator with the full date, search, speaker and order",()=>{
  const {js}=page();
  const fn=js("timeline.path");
  const filters={q:"你&我",speaker:"爸爸、妈妈",starred:true,order:"desc"};
  for(const [name,val,key] of [["line",996,"target_line"],["clip","file-1","target_clip"],["last",true,"last"],["at",at,"at_ms"],["offset",200,"offset"]]){
    const u=new URL(fn("2026-12-29",filters,{[name]:val}),"http://test.invalid/");
    assert.equal(u.pathname,"/timeline");
    assert.deepEqual(Object.fromEntries(u.searchParams),{
      day:"2026-12-29",limit:"100",q:"你&我",speaker:"爸爸、妈妈",starred:"true",order:"desc",[key]:String(val)
    });
  }
});

test("reading, filtering, and jumping reuse one day's highlight metadata. No audio is fetched",async()=>{
  const {js,ctx,day,high}=page();
  const calls=[];
  ctx.fetch=async(path)=>{
    calls.push(path);
    const value=path.startsWith("/api/timeline?")
      ? {...day,lines:[],highlights:[],total:0,offset:0,highlight_count:1}
      : {...day,highlights:[high]};
    return {ok:true,json:async()=>value};
  };
  const fresh=await js('reader.fetchPage("2026-12-29","clips",{},false)');
  assert.equal(calls.length,2);
  ctx.timelineData=fresh;
  js("data=timelineData");
  calls.length=0;
  await js('reader.fetchPage(data.day,"clips",{q:"对话"},true)');
  await js('reader.fetchPage(data.day,"clips",{last:true},true)');
  assert.equal(calls.length,2);
  assert.ok(calls.every(p=>p.startsWith("/api/timeline?")));
  await js('reader.fetchPage("2026-12-30","clips",{},false)');
  assert.equal(calls.length,4);
  assert.ok(calls[3].startsWith("/api/day?"));
  assert.ok(!calls.some(p=>p.includes("/audio/")));
});

test("reader refreshes in-flight highlight matching without initiating another transcription", async () => {
  const {js,ctx,day,high}=stitchedStory();
  const calls=[];
  day.highlight_count=1;
  day.filters={};
  day.revision="stable";
  high.refine={state:"working",match_state:"pending"};
  ctx.fetch=async(path,opts)=>{
    assert.equal(opts.method,undefined);
    calls.push(path);
    const value=path.startsWith("/api/timeline?")
      ? {...day,lines:[],highlights:[],total:0,offset:0}
      : {...day,highlights:[{...high,refine:{state:"done",match_state:"done",enhanced:true,lines:high.dialogue}}]};
    return {ok:true,json:async()=>value};
  };
  const fresh=await js('reader.fetchPage(data.day,"clips",{q:"积木"},true)');
  assert.equal(calls.length,2);
  assert.ok(calls[1].startsWith("/api/day?"));
  assert.equal(fresh.highlights[0].refine.match_state,"done");
  assert.ok(!calls.some(path=>path.includes("/audio/") || path.includes("/refine/")));
});

test("offline privacy notice does not claim forwarding", () => {
  const {day,js}=page();
  day.voice_route="local";
  day.voice_compute="local";
  assert.match(js("recordingNotice()"),/离线初转/);
  assert.doesNotMatch(js("recordingNotice()"),/转发给/);
});

test("day audio rerun is separate from naming and requires the displayed date",async()=>{
  const {u,ctx,day,js}=page();
  const invoke=(action,id=day.day)=>{
    const button={dataset:{do:action,id},hasAttribute:()=>false};
    u.reader.onclick({target:{closest:()=>button},stopPropagation(){}});
  };
  const idle={available:true,day:day.day,state:"idle",processed:0,total:0,failed:0};
  day.rerun=idle;
  const calls=[];
  ctx.fetch=async(path,opts)=>{
    assert.equal(opts.method,"POST");
    assert.equal(opts.headers["X-Diary"],"1");
    calls.push([path,JSON.parse(opts.body)]);
    return {ok:true,json:async()=>({ok:true,rerun:{...idle,state:"queued",total:6,splits:0,multiple:0}})};
  };
  js("load=async()=>true");
  invoke("rerun");
  assert.equal(u["reader-title"].textContent,"重跑当天录音");
  assert.match(u["reader-options"].innerHTML,/2026-12-29/);
  assert.match(u["reader-options"].innerHTML,/不重新转文字/);
  assert.deepEqual(calls,[]);
  invoke("rerunStart","2026-12-28");
  assert.deepEqual(calls,[]);
  invoke("rerunStart");
  invoke("rerunStart");
  await new Promise(setImmediate);
  assert.deepEqual(calls,[["/api/day/2026-12-29/rerun",{confirm:true}]]);
  assert.match(u["reader-options"].innerHTML,/0\/6 个片段/);
  assert.match(u["reader-options"].innerHTML,/progress/);
  day.rerun={...idle,state:"error",failed:1,processed:6,total:6,splits:2,multiple:3,matched:7,added:2,skipped:1,protected:2};
  invoke("rerun-retry");
  assert.match(u["reader-options"].innerHTML,/仅重试 1 个失败片段/);
  invoke("rerunRetry");
  await new Promise(setImmediate);
  assert.deepEqual(calls.at(-1),["/api/day/2026-12-29/rerun",{confirm:true,retry:true}]);
});
