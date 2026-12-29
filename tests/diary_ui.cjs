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
function page() {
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
      addEventListener() {},
      querySelectorAll() {
        return [];
      },
      querySelector(s) {
        return controls[s.slice(1)] || null;
      },
    },
    day,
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
  return { u: controls, calls, clip, line, day, high, js, familyData };
}

test("new recordings are clean-only and offline, old originals remain accessible", async () => {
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

function upgraded() {
  const p = page();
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
