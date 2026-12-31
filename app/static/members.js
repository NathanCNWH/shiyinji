"use strict";

const memberManager = (() => {
  const panel = $("#family-panel"),
    list = $("#family-list"),
    select = $("#member-select"),
    consent = $("#member-consent"),
    audio = $("#enroll-audio"),
    name = $("#member-name"),
    message = $("#family-message"),
    submit = $("#submit-sample");
  let view = null;
  let posting = false;
  const roles = ["", "爸爸", "妈妈", "孩子", "爷爷", "奶奶", "外公", "外婆", "其他家人"];
  const roleOptions = (role) => roles.map((r) =>
    `<option value="${r}" ${r === role ? "selected" : ""}>${r || "角色未设"}</option>`
  ).join("");
  $("#member-role").innerHTML = roleOptions("");

  const active = (job) => ["queued", "running"].includes(job?.state);
  const scopeText = (job) => job?.scope === "day" ? job.day : "全部日期";
  function progressText(job) {
    return `已检查 ${job.scanned} / ${job.total} 句 · ${job.unchanged == null ? "新匹配" : "匹配"} ${job.matched} 句` +
      (job.corrected ? ` · 修正 ${job.corrected} 句` : "") + (job.revoked ? ` · 撤销误配 ${job.revoked} 句` : "") +
      (job.feature_added ? ` · 补提声纹 ${job.feature_added} 句` : "") +
      (job.pending ? ` · 待检查 ${job.pending} 句` : "");
  }
  function dayStatus(job) {
    const btn = $("#identify-day"), status = $("#identify-status");
    const show = data?.paged && tab === "clips" && familyEnabled();
    btn.hidden = !show;
    btn.disabled = posting || active(job);
    status.hidden = !show || !job || !["running","queued","error","done"].includes(job.state) ||
      (job.scope === "day" && job.day !== data.day && !active(job));
    if (status.hidden) return;
    const headline = { queued: "等待识别", running: "正在识别", done: "识别完成", error: "识别中断，请重试" };
    status.textContent = `${scopeText(job)} · ${headline[job.state]} · ${progressText(job)}`;
  }

  async function rematch(all) {
    if (!data || posting || view?.pending) return;
    const day = data.day;
    const scope = all ? "全部日期" : day;
    if (!confirm(`重识别${scope}的讲话人？将重新核对已有自动归属，保留手动更正和已登记样本。仅在日记服务器上匹配，不会重新转写。`)) return;
    posting = true;
    const current = view;
    try {
      progress(current?.backfill || data.backfill);
      const result = await api("members/rematch", all ? {scope:"all"} : {scope:"day", day});
      if (!data) return;
      progress(result.backfill);
      const note = ["idle","insufficient"].includes(result.backfill?.state) ? "至少一名启用的成员需有两句有效样本。" :
        result.existing ? "已有匹配任务在进行。" : "已提交讲话人重识别。";
      if (panel.open && view === current) message.textContent = note;
      else toast(note);
      await load(data.day);
    } catch (e) {
      if (panel.open && view === current) message.textContent = e.message;
      else say(e);
    } finally {
      posting = false;
      progress(view?.backfill || data?.backfill);
    }
  }
  $("#identify-selected").onclick = $("#identify-day").onclick = () => rematch(false);
  $("#identify-all").onclick = () => rematch(true);

  function display(member) {
    return `${member.name} · #${member.id}`;
  }

  const valid = (member) => member.valid_samples ?? member.sample_count;
  function state(member) {
    if (!member.enabled) return "已暂停";
    if (valid(member) < 2) return `还需 ${2 - valid(member)} 句有效样本`;
    if (!member.ready) return "样本待核验";
    return view.available ? "已启用匹配" : "等待本机模型";
  }

  // Polling updates this section only. Renames, consent and sample playback
  // belong to the open dialog and should not be reset by background work.
  function progress(job) {
    dayStatus(job);
    const progressLine = $("#reader-identify");
    if (data?.reader && progressLine) {
      const original = $("#identify-status");
      progressLine.hidden = original.hidden || job?.state === "done";
      progressLine.textContent = original.textContent;
      const button = $("#reader .rematchBtn");
      if (button) button.disabled = $("#identify-day").disabled;
    }
    $("#identify-selected").disabled = posting || active(job);
    $("#identify-all").disabled = posting || (active(job) && job.scope !== "day");
    if (data) $("#identify-selected").textContent = `重识别当天 · ${data.day}`;
    if (!panel.open || !view || view.line || !job) return;
    view.backfill = job;
    const stages = {
      insufficient: "尚无已启用的成员达到 2 条有效样本",
      queued: "历史录音等待匹配",
      running: "正在匹配历史录音",
      done: "历史录音匹配完成",
      error: "历史录音匹配未完成",
    };
    const title = stages[job.state];
    $("#family-progress").hidden = !title;
    if (!title) return;
    $("#family-stage").textContent = job.scope ? scopeText(job) + " · " + title : title;
    const meter = $("#family-meter");
    meter.hidden = job.state !== "running" || !job.total;
    meter.max = job.total || 1;
    meter.value = job.scanned;
    const counts = $("#family-counts"), skipped = $("#family-skipped");
    counts.textContent = skipped.textContent = "";
    if (job.state === "insufficient") return;
    counts.textContent = progressText(job);
    if (job.skipped) {
      const reasons = [];
      if (job.insufficient_voice) reasons.push(`${job.insufficient_voice} 句有效语音不足或缺少声音特征`);
      if (job.uncertain) reasons.push(`${job.uncertain} 句无法可靠判断身份`);
      if (job.unavailable) reasons.push(`${job.unavailable} 句暂时无法提取声纹`);
      skipped.textContent = `跳过 ${job.skipped} 句` + (reasons.length ? "，其中 " + reasons.join("，") : "");
    }
  }

  function checking() {
    const job = view?.backfill;
    return panel.open && job && (["queued", "running"].includes(job.state) || job.revision !== data?.backfill?.revision);
  }

  function sampleList(member) {
    if (!member.samples.length) return "";
    return `<details class="samples" ${view.expanded === member.id ? "open" : ""}>
      <summary>回听和管理 ${member.sample_count} 条样本</summary>
      ${member.samples
        .map(
          (s) => `<div class="sample">
        <div class="bar"><small>${ts(s.start_ms).replace("T", " ")} · ${(s.end_ms - s.start_ms) / 1000} 秒</small>
        <button class="plain warn" data-remove-sample="${s.line_id}">移除</button></div>
        <audio preload="none" controls aria-label="回听 ${text(display(member))} 的样本" src="/api/audio/line/${s.line_id}"></audio>
      </div>`,
        )
        .join("")}
    </details>`;
  }

  function memberCard(member) {
    return `<section class="member-card" data-profile="${member.id}">
      <div class="bar"><strong>${text(member.name)} <small>${text(member.role || "角色未设")} · #${member.id}</small></strong>
      <span class="pill${member.ready && view.available ? "" : " muted-badge"}">${state(member)}</span></div>
      <div class="member-tools">
        <small>${valid(member)} 条有效样本${valid(member) !== member.sample_count ? `（共 ${member.sample_count} 条）` : ""}</small>
        <button class="plain" data-member-action="rename">编辑称呼和角色</button>
        <button class="plain" data-member-action="toggle">${member.enabled ? "暂停" : "启用"}匹配</button>
        <button class="plain warn" data-member-action="delete">删除</button>
      </div>
      <form class="name-row" hidden>
        <input maxlength="16" autocomplete="off" aria-label="为 ${text(display(member))} 改名" value="${text(member.name)}" required/>
        <select aria-label="家庭角色">${roleOptions(member.role || "")}</select>
        <button type="button" class="plain" data-member-action="cancel">取消</button><button>保存</button>
      </form>
      ${sampleList(member)}
    </section>`;
  }

  function check() {
    const m = view?.members.find((m) => m.id === Number(select.value));
    submit.disabled = !(view?.line && m && consent.checked && !view.pending);
    submit.textContent = m ? `加入「${display(m)}」` : "确认加入样本";
  }

  function render(preselect) {
    const { line, members, available } = view;
    message.textContent = available ? "" : "本机讲话人模型暂不可用，自动匹配需要等模型就绪。";
    $("#family-new").hidden = false;
    list.hidden = !!line;
    if (!line) {
      for (const a of list.querySelectorAll("audio")) clearAudio(a);
      list.innerHTML =
        members.map(memberCard).join("") || '<p class="no-devices">还没有家庭成员，请先添加称呼。</p>';
      return;
    }
    const existing = members.find((m) => m.samples.some((s) => s.line_id === line.id));
    if (existing) {
      message.textContent = "这句话已登记给「" + display(existing) + "」。如需移除，请在「家庭成员」中管理样本。";
      $("#family-new").hidden = true;
      return;
    }
    $("#enroll-form").hidden = false;
    select.innerHTML =
      `<option value="">${members.length ? "选择已同意的成员" : "请先在上方新增成员"}</option>` +
      members
        .map(
          (m) =>
            `<option value="${m.id}">${text(display(m))} · 有效 ${valid(m)} 句${m.enabled ? "" : " · 已暂停"}</option>`,
        )
        .join("");
    select.value = preselect ? String(preselect) : "";
    consent.checked = false;
    check();
  }

  async function fetchMembers(current, preselect) {
    const response = await api("members");
    if (current !== view || !panel.open) return;
    current.members = response.members;
    current.available = response.available;
    render(preselect);
    progress(response.backfill);
    if (checking() && !data.busy) records.schedule();
  }

  async function open(line = null) {
    if (!familyEnabled() || panel.open) return;
    mainPlayback.pause();
    view = { line, members: [], pending: false, available: false };
    const current = view;
    $("#family-title").textContent = line ? "登记声音样本" : "家庭成员";
    $("#family-info").textContent = line
      ? "先回听确认只有一人讲话，建议选 3 至 10 秒的清晰语句。"
      : "声音特征只在本机使用。自动匹配仅供参考，优先保留手动更正。";
    $("#family-new").hidden = $("#enroll-form").hidden = true;
    $("#family-progress").hidden = true;
    $("#family-actions").hidden = !!line;
    $("#identify-selected").disabled = $("#identify-all").disabled = true;
    $("#enroll-preview").hidden = !line;
    $("#family-help").hidden = !!line;
    if (line) {
      $("#enroll-quote").textContent = line.text;
      $("#enroll-range").textContent =
        `${ts(line.start_ms).replace("T", " ")} · ${(line.end_ms - line.start_ms) / 1000} 秒`;
      audio.src = "/api/audio/line/" + line.id;
    }
    name.value = "";
    message.textContent = "正在读取家庭成员…";
    panel.showModal();
    panel.scrollTop = 0;
    try {
      await fetchMembers(current);
    } catch (e) {
      if (current === view) message.textContent = e.message;
    }
  }

  async function change(path, body, expanded) {
    const current = view;
    if (!current || current.pending || !familyEnabled()) return;
    current.pending = true;
    const controls = [...panel.querySelectorAll("button,input,select")];
    controls.forEach((b) => (b.disabled = true));
    message.textContent = path.endsWith("/samples") ? "正在本机检查样本质量…" : "正在保存…";
    try {
      const result = await api(path, body);
      if (view !== current) return;
      if (path.endsWith("/samples")) {
        panel.close();
        // Don't leave an old suggested name in the correction dialog after enrollment.
        if (speakerPanel.open) speakerPanel.close();
        toast("样本已登记。启用的成员满 2 条有效样本后，会自动匹配历史录音。");
      } else {
        current.expanded = expanded;
        if (path === "members") name.value = $("#member-role").value = "";
        await fetchMembers(current, result.id);
      }
      if (data) await load(data.day);
    } catch (e) {
      if (view === current && panel.open) {
        message.textContent = e.message;
        message.scrollIntoView?.({ block: "nearest" });
      } else say(e);
    } finally {
      controls.forEach((b) => (b.disabled = false));
      current.pending = false;
      if (view === current) {
        check();
        progress(view.backfill);
      }
    }
  }

  function selectedProfile(element) {
    const id = element.closest("[data-profile]")?.dataset.profile;
    return view?.members.find((m) => String(m.id) === id);
  }

  list.onclick = (event) => {
    const b = event.target.closest("button");
    if (!b || view?.pending) return;
    const m = selectedProfile(b);
    if (!m) return;
    const form = b.closest("[data-profile]").querySelector("form");
    const path = "members/" + m.id;
    const action = b.dataset.memberAction;
    if (action === "rename" || action === "cancel") {
      form.hidden = action === "cancel";
      const field = form.querySelector("input");
      field.value = m.name;
      form.querySelector("select").value = m.role || "";
      if (!form.hidden) field.select();
    } else if (action === "toggle") {
      if (m.enabled && !confirm(`暂停「${display(m)}」的匹配？现有自动匹配会撤销，样本和手动更正会保留。`)) return;
      return change(path, { enabled: !m.enabled });
    } else if (action === "delete") {
      if (
        !confirm(
          `删除「${display(m)}」和关联的 ${m.sample_count} 条声音样本？将撤销自动匹配，保留原录音和手动更正。`,
        )
      )
        return;
      return change(path + "/delete", { confirm: true });
    } else if (b.dataset.removeSample) {
      const lid = Number(b.dataset.removeSample);
      if (
        !m.samples.some((s) => s.line_id === lid) ||
        !confirm(`从「${display(m)}」移除这一句？现有自动匹配会撤销，原录音保留。`)
      )
        return;
      return change(`${path}/samples/${lid}/remove`, { confirm: true }, m.id);
    }
  };
  list.onsubmit = (event) => {
    event.preventDefault();
    const m = selectedProfile(event.target);
    const value = event.target.querySelector("input").value.trim();
    if (!m || !value) return toast("请输入成员称呼。");
    const role = event.target.querySelector("select").value;
    return change("members/" + m.id, roles.includes(role) && role !== (m.role || "") ? {name:value, role} : {name:value});
  };

  $("#family-new").onsubmit = (event) => {
    event.preventDefault();
    const value = name.value.trim();
    if (!value) return toast("请输入成员称呼。");
    const role = $("#member-role").value;
    return change("members", role ? {name:value, role} : { name: value });
  };
  $("#enroll-form").onsubmit = (event) => {
    event.preventDefault();
    check();
    if (submit.disabled) return;
    return change(`members/${Number(select.value)}/samples`, { line_id: view.line.id, confirm: true });
  };
  select.onchange = () => {
    consent.checked = false;
    check();
  };
  consent.onchange = check;
  panel.addEventListener(
    "play",
    (event) => {
      for (const a of panel.querySelectorAll("audio")) if (a !== event.target) a.pause();
    },
    true,
  );
  panel.oncancel = (event) => {
    if (view?.pending) event.preventDefault();
  };
  panel.onclose = () => {
    view = null;
    clearAudio(audio);
    for (const a of list.querySelectorAll("audio")) clearAudio(a);
    list.replaceChildren();
    select.replaceChildren();
    consent.checked = false;
    submit.disabled = true;
    name.value = "";
    $("#member-role").value = "";
    $("#enroll-quote").textContent = "";
    message.textContent = "";
  };
  $("#members").onclick = $("#settings-members").onclick = () => open();
  return { open, progress, checking };
})();
