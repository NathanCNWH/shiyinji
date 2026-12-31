"use strict";

// Pairing secrets are held only while this dialog is open.
(() => {
  const panel = $("#recorders"),
    address = $("#pair-address");
  const labels = {
    paired: "已配对",
    listening: "等待声音",
    recording: "录音中",
    paused: "定时暂停",
    stopped: "已停止",
    error: "录音异常",
    waiting: "等待上传",
  };
  let timer,
    generation = 0,
    known,
    expires = 0;

  function clearPair(note = "") {
    expires = 0;
    address.value = "";
    $("#pair-help").textContent = "";
    $("#pair-info").hidden = true;
    $("#new-pair").textContent = "生成配对码";
    if (note) toast(note);
  }

  function row(phone) {
    const last = phone.last_seen * 1000;
    const stamp = last ? ts(last).replace("T", " ") : "尚未上报";
    const stale = last && Date.now() - last > 300000;
    const mode = micModes[phone.mode] || "尚未录制";
    const state = labels[phone.state] || "状态未知";
    return `<section class="phone-entry">
      <div class="bar">
        <strong>${text(phone.name)}</strong>
        <span class="pill ${stale || phone.state === "error" ? "muted-badge" : ""}">${stale ? "最近状态 · " : ""}${state}</span>
      </div>
      <div class="readings"><span>${text(mode)}</span><span>电量 ${phone.battery >= 0 ? phone.battery + "%" : "未知"}</span><span>待传 ${phone.pending} 段</span></div>
      <div class="bar"><small>上次上报 ${stamp}</small>
      ${typeof phone.diary_access === "boolean" ? `<button class="plain" data-access="${text(phone.id)}" data-state="${phone.diary_access}">${phone.diary_access ? "仅允许上传" : "允许访问日记"}</button>` : ""}
      <button class="plain warn" data-revoke="${text(phone.id)}">撤销</button></div>
    </section>`;
  }

  async function refresh() {
    clearTimeout(timer);
    const ticket = ++generation;
    try {
      const result = await api("recorders");
      if (ticket !== generation || !panel.open) return;
      const { devices, apk } = result;
      if (expires && devices.some((phone) => !known.has(phone.id))) clearPair("新手机已配对");
      else if (expires && expires <= Date.now()) clearPair("配对码已过期，可重新生成。");
      known = new Set(devices.map((x) => x.id));
      $("#new-pair").disabled = false;
      $("#phone-error").textContent = "";
      $("#apk-note").hidden = apk;
      $("#download-apk").hidden = !apk;
      $("#phone-list").innerHTML = devices.length
        ? devices.map(row).join("")
        : '<p class="no-devices">还没有手机。安装后在应用里粘贴配对信息即可连接。</p>';
    } catch {
      if (ticket === generation && panel.open) $("#phone-error").textContent = "设备状态暂时不可用，请刷新。";
    } finally {
      if (panel.open && generation === ticket) timer = setTimeout(refresh, 6000);
    }
  }

  async function openRecorders() {
    if (panel.open) return;
    if (/^100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d+\.\d+$/.test(location.hostname)) {
      $("#phone-network").textContent =
        "手机先连接 Tailscale。在应用的「设置」中选择「切换服务器」，切换到 " +
        location.origin + "。未保存此地址时，请用下方配对码重新连接。旧地址有待传录音时请保留应用数据，不要卸载。";
    }
    panel.showModal();
    panel.scrollTop = 0;
    $("#new-pair").disabled = true;
    $("#reload-phones").disabled = false;
    $("#download-apk").hidden = true;
    $("#apk-note").hidden = true;
    $("#phone-error").textContent = "";
    $("#phone-list").textContent = "正在读取设备…";
    $("#phone-disclosure").textContent = recordingNotice();
    await refresh();
  }

  document.addEventListener("click", (event) => {
    if (event.target.closest("#phones, [data-phones]")) openRecorders().catch(say);
  });
  panel.addEventListener("close", () => {
    generation++;
    clearTimeout(timer);
    clearPair();
    $("#phone-list").replaceChildren();
    if (data) load(data.day).catch(say);
  });
  $("#reload-phones").onclick = refresh;
  $("#new-pair").onclick = async (event) => {
    const button = event.currentTarget;
    button.disabled = true;
    $("#reload-phones").disabled = true;
    clearTimeout(timer);
    const ticket = ++generation;
    try {
      const pair = await api("recorders/new", {});
      if (ticket !== generation || !panel.open) return;
      expires = Date.now() + 600000;
      address.value = location.origin + "#" + pair.code;
      $("#pair-info").hidden = false;
      $("#pair-help").textContent = "配对码 " + pair.code + "，10 分钟内可用一次。仅在自己的手机上使用。";
      button.textContent = "重新生成";
    } catch (e) {
      if (panel.open) say(e);
    } finally {
      if (panel.open && ticket === generation) {
        button.disabled = false;
        $("#reload-phones").disabled = false;
        timer = setTimeout(refresh, 3500);
      }
    }
  };
  address.onfocus = () => address.select();
  $("#copy-pair").onclick = async () => {
    if (Date.now() >= expires) return clearPair("配对码已过期，请重新生成。");
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(address.value);
      } else {
        address.focus();
        address.select();
        if (!document.execCommand("copy")) throw new Error();
      }
      toast("已复制服务器地址和配对码");
    } catch {
      address.focus();
      address.select();
      toast("已选中配对信息，请长按或按 Ctrl+C 复制。");
    }
  };
  $("#phone-list").onclick = async (event) => {
    const access=event.target.closest("[data-access]");
    if(access){
      const allowed=access.dataset.state!=="true";
      if(!confirm(allowed?"允许这台手机在 App 查看和编辑日记、登记成员、手动复转并修改整理设置？":"只保留这台手机的录音上传权限？已允许免登录的内网页面仍可访问。"))return;
      access.disabled=true;
      try{await api("recorders/"+encodeURIComponent(access.dataset.access)+"/access",{allowed});await refresh()}
      catch(e){say(e);access.disabled=false}
      return;
    }
    const button = event.target.closest("[data-revoke]");
    if (!button) return;
    const name = button.closest(".phone-entry").querySelector("strong").textContent;
    if (!confirm("撤销「" + name + "」的上传权限？已上传的录音会保留，手机需重新配对。")) return;
    button.disabled = true;
    try {
      await api("recorders/" + encodeURIComponent(button.dataset.revoke) + "/revoke", {});
      if (panel.open) await refresh();
    } catch (e) {
      say(e);
    } finally {
      button.disabled = false;
    }
  };
})();
