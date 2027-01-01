"use strict";

// Real diary views share the controller and dialogs of the classic layout.
const reader = (() => {
  const paths={
    bottom: "<path d=\"M12 3v13m-5.5-5.5L12 16l5.5-5.5M4 21h16\"/>",
    file: "<path d=\"M6 3h8l4 4v14H6zM14 3v5h4M9 13v2m3-4v6m3-4v2\"/>",
    pen: "<path d=\"M4 16 16.8 3.2a1.6 1.6 0 0 1 2.3 0l1.7 1.7a1.6 1.6 0 0 1 0 2.3L8 20l-5 1zM14 6l4 4\"/>",
    lines: "<path d=\"M3 5h18M3 12h9M3 19h9M18 10v10m-3-7v4m6-5v6\"/>",
    star: "<path d=\"M12 2.7l2.92 5.9 6.52.95-4.72 4.6 1.12 6.49L12 17.6l-5.84 3.04 1.12-6.49-4.72-4.6 6.52-.95z\"/>",
    sparkle: "<path d=\"M10 3c.7 6.1 2.9 8.3 9 9-6.1.7-8.3 2.9-9 9-.7-6.1-2.9-8.3-9-9 6.1-.7 8.3-2.9 9-9Z\"/><path d=\"m19 1 .9 3.1L23 5l-3.1.9L19 9l-.9-3.1L15 5l3.1-.9L19 1Z\" stroke-width=\"1.2\" fill=\"currentColor\"/>",
    mic: "<rect x=\"8.1\" y=\"2\" width=\"7.8\" height=\"13\" rx=\"3.9\"/><path d=\"M4.5 10.2v1a7.5 7.5 0 0 0 15 0v-1M12 19v3M9 22h6\"/>",
    settings: "<path d=\"M9.5 2.5h5l.6 2.6 2 .95 2.5-.8 2.3 4-1.95 1.9v1.9l1.95 1.8-2.3 4-2.5-.8-2 .9-.6 2.6h-5l-.6-2.6-2-.9-2.5.8-2.3-4 1.95-1.8v-1.9L2.1 9.25l2.3-4 2.5.8 2-.95Z\"/><circle cx=\"12\" cy=\"12\" r=\"3.5\"/>",
    search: "<circle cx=\"10.4\" cy=\"10.4\" r=\"7.2\"/><path d=\"m16 16 5 5\"/>",
    more: "<g stroke=\"none\" fill=\"currentColor\"><circle cx=\"12\" cy=\"5\" r=\"1.8\"/><circle cx=\"12\" cy=\"12\" r=\"1.8\"/><circle cx=\"12\" cy=\"19\" r=\"1.8\"/></g>",
    down: "<path d=\"m6 9 6 6 6-6\"/>",
    right: "<path d=\"m9 6 6 6-6 6\"/>",
    back: "<path d=\"m11 5-7 7 7 7M4 12h16\"/>",
    x: "<path d=\"m6 6 12 12M6 18 18 6\"/>",
    tick: "<path d=\"m4.5 12 5 5L20 6\"/>",
    play: "<path d=\"M6 4.7v14.6a1 1 0 0 0 1.5.86l12-7.3a1 1 0 0 0 0-1.72l-12-7.3A1 1 0 0 0 6 4.7Z\" fill=\"currentColor\" stroke=\"none\"/>",
    pause: "<path stroke-width=\"4\" d=\"M8 5v14m8-14v14\"/>",
    list: "<path d=\"M3 6h.2M3 12h.2M3 18h.2M8 6h13M8 12h13M8 18h13\"/>",
    people: "<circle cx=\"9\" cy=\"8\" r=\"3.5\"/><path d=\"M2 20v-1a6 5 0 0 1 14 0v1M16 5a3.5 3.5 0 0 1 0 6.5M18 15q4 1 4 5\"/>",
    clock: "<circle cx=\"12\" cy=\"12\" r=\"9.5\"/><path d=\"M12 6v6l4 2\"/>",
    sort: "<path d=\"M6 3v18m-4-4 4 4 4-4m8 4V3m4 4-4-4-4 4\"/>",
    calendar: "<rect x=\"3\" y=\"5\" width=\"18\" height=\"16\" rx=\"3\"/><path d=\"M7 3v4m10-4v4M3 10h18m-13 5h3\"/>",
    hide: "<path d=\"m3 3 18 18M8 5q9-3 14 7l-3 4M6 6q-3 2-4 6 6 10 15 6M10 10a3 3 0 0 0 4 4\"/>",
    trash: "<path d=\"M3 6h18M5 6l1 14 1 1h10l1-1 1-14M9 6V3h6v3m-5 4v7m4-7v7\"/>",
    wave: "<path d=\"M3 10v4m4-8v12m5-16v20m5-16v12m4-8v4\"/>",
    sync: "<path d=\"M4 11a8 8 0 0 1 14-5l2 3M15 9h5V4M20 13a8 8 0 0 1-14 5l-2-3m5 0H4v5\"/>",
    device: "<rect x=\"6\" y=\"2\" width=\"12\" height=\"20\" rx=\"2.5\"/><path d=\"M10 18h4\"/>",
    font: "<path d=\"M2 19 8 4l6 15m-10-5h8m3-4h7m-3.5 0v9\"/>",
    voice: "<path d=\"M2 9v6h4l5 4V5L6 9H2zm13 0q3 3 0 6m3-9q6 6 0 12\"/>",
    plus: "<path d=\"M5 12h14m-7-7v14\"/>",
    importFile: "<path d=\"M12 16V3m-5 5 5-5 5 5M4 14v5a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-5\"/>",
    left: "<path d=\"m15 6-6 6 6 6\"/>",
    moon: '<path d="M20.8 15A9 9 0 0 1 9 3.2 9.2 9.2 0 0 0 20.8 15Z"/>',
    speed: '<path d="M4 18a10 10 0 1 1 16 0M12 14l5-6"/><circle cx="12" cy="14" r="1.5"/>',
  };

  const root=$("#reader"), vp=$("#viewport"), stream=$("#stream"), side=$("#companion"),
    top=$("#top"), panel=$("#reader-panel"), options=$("#reader-options");
  const ico=(key,filled=false)=>`<svg class="ic" viewBox="0 0 24 24" aria-hidden="true"${filled?' style="fill:currentColor"':""}>${paths[key]}</svg>`;
  const cmd=(action,value="")=>`data-do="${action}" data-id="${text(value)}"`;
  const ib=(key,label,action,id="",cls="",filled=false)=>`<button class="readerIcon ${cls}" ${cmd(action,id)} title="${text(label)}" aria-label="${text(label)}">${ico(key,filled)}</button>`;
  const pad=n=>String(Math.floor(n)).padStart(2,"0");
  const fmt=ms=>pad(ms/60000)+":"+pad((ms/1000)%60);
  const stamp=t=>clock(t).slice(0,5);
  const low=day=>Date.parse(day+"T00:00:00+08:00");
  const getStory=id=>data?.highlights.find(h=>h.id===id);
  const chosen=()=>data.highlights.filter(h=>tab==="stars"?h.favorite:h.active!==0 && h.active!==false);
  const listTabs=["cards","stars"];
  const expanded=new Set();
  let on=false, order="asc", density="normal", readingDay="", searchJob=0,
    favoriteDay=false, lastStory=null, allPlay=false, searchOpen=false, wide, jumpProgress=null;
  const readerViews=new Set(["cards","stars","clips","removed","trash","files","settings"]);
  function enable(){
    on=true;
    readPreferences();
    wide=window.matchMedia("(min-width:800px)");
    wide.addEventListener("change",()=>{
      if(!data?.reader)return;
      searchOpen=!wide.matches&&!!data.query;
      drawHeader();
    });
  }
  function clear(){
    timeline.close();
    expanded.clear();memory.clear();
    clearTimeout(searchJob);
    searchOpen=allPlay=false;
    readingDay="";
    root.hidden=true;
    document.body.classList.toggle("reading",false);
    document.body.classList.toggle("night-reader",false);
    $("#workspace").classList.toggle("inline-audio",false);
    for(const el of [top,stream,side,$("#sideTools"),options])el.replaceChildren();
  }
  function disable(){on=false;clear();}
  async function fetchPage(day,view,opts,same){
    if(!readerViews.has(view))throw new Error("日记页面不存在。");
    let fresh;
    const anchor=same && view==="clips" ? timeline.anchor() : null;
    if(view==="clips"){
      const unchanged=same && ["q","order","speaker","starred","line","clip","at","last","offset"].every(k=>opts[k]===undefined);
      const previous=same && !opts.reset ? data.filters : null;
      const filters={
        q:opts.q ?? previous?.q ?? "",
        speaker:opts.speaker ?? previous?.speaker ?? "",
        order:opts.order ?? previous?.order ?? order,
        starred:opts.starred ?? previous?.starred ?? false
      };
      let position=unchanged ? {line:sentenceEditor.current()||anchor?.line,anchor} : opts;
      if(!same && !opts.line && !opts.clip && opts.offset==null){
        if(preferences.entry==="resume" && memory.has(day)) position={line:memory.get(day)};
        else if(preferences.entry!=="resume")position={last:(preferences.entry==="new")===(order==="asc")};
      }
      fresh=await api(timeline.path(day,filters,position));
      if(unchanged && position.line && !fresh.target_line && anchor){
        // The previous anchor may just have been hidden or filtered out.
        fresh=await api(timeline.path(day,filters,{offset:Math.floor(anchor.index/100)*100}));
      }
      const reuse=same && !opts.refresh && data.day===fresh.day &&
        data.highlight_count===fresh.highlight_count && data.daily?.stamp===fresh.daily?.stamp &&
        data.daily?.state===fresh.daily?.state && data.revision===fresh.revision &&
        !data.highlights.some(highlightBusy);
      const high=reuse?data.highlights:(await records.fetchPage(fresh.day,"cards",{},false)).highlights;
      Object.assign(fresh,{position,filters,query:filters.q,highlights:high||[]});
    } else {
      const page=records.fetchPage(day,view==="files"?"clips":view,opts,same);
      if(view==="stars" && !favoriteDay) {
        const [summary,favorites]=await Promise.all([page,api("favorites")]);
        fresh={...summary,highlights:favorites.highlights};
      }else fresh=await page;
    }
    fresh.hidden??=[];
    fresh.hidden_clips??=[];
    fresh.reader=fresh.paged=true;
    return fresh;
  }

  function openPanel(title,body,kind=""){
    $("#reader-title").textContent=title;
    panel.dataset.kind=kind;
    delete panel.dataset.item;
    options.innerHTML=body;
    if(!panel.open)panel.showModal();
    panel.scrollTop=0;
  }
  function choice(label,action,value="",cls=""){
    return `<button class="${cls}" ${cmd(action,value)}>${text(label)}</button>`;
  }
  function sideBtn(k,icon,label,action="go"){
    const active=action==="go"&&k===tab;
    return `<button ${cmd(action,k)} class="${active?"chosen":""}" aria-current="${active?"page":"false"}">${ico(icon)}${text(label)}</button>`;
  }
  function calendar(day){
    const d=new Date(day+"T00:00:00Z");
    const m=d.getUTCMonth(),y=d.getUTCFullYear();
    const first=(new Date(Date.UTC(y,m,1)).getUTCDay()+6)%7;
    const days=new Date(Date.UTC(y,m+1,0)).getUTCDate();
    const weekdays=Array.from("一二三四五六日",v=>`<small>${v}</small>`).join("");
    const values=Array.from({length:days},(_,i)=>{
      const v=day.slice(0,8)+pad(i+1);
      const cls=v===data.day?"sel":data.days.includes(v)?"recorded":"";
      return `<button class="${cls}" aria-label="${v}" ${cmd("date",v)}>${i+1}</button>`;
    }).join("");
    return `<section class="sideCal"><button class="monthTop" ${cmd("calendar")}><b>${y} 年 ${m+1} 月</b>${ico("calendar")}</button>
      <div class="monthGrid">${weekdays}${'<span></span>'.repeat(first)}${values}</div></section>`;
  }
  function navigation(){
    $("#dnav").innerHTML=sideBtn("cards","sparkle","每日高光")+sideBtn("clips","lines","对话记录")+
      sideBtn("stars","star","我的收藏")+sideBtn("files","mic","录音");
    $("#sideTools").innerHTML=calendar(data.day)+`<div class="railUtility">
      ${familyEnabled()?sideBtn("members","people","家庭成员","tool"):""}
      ${sideBtn("phones","device","录音设备","tool")}
      ${sideBtn("removed","hide","已隐藏")}${sideBtn("trash","trash","回收站")}
      ${sideBtn("settings","settings","设置")}</div>
      <button class="upload" data-import>${ico("importFile")}导入录音</button>`;
    $("#nav").innerHTML=[["cards","sparkle","高光"],["clips","lines","记录"],["files","mic","录音"],["settings","settings","设置"]]
      .map(([k,i,label])=>`<button ${cmd(k==="menu"?"more":"go",k)} class="${(k==="cards"?listTabs.includes(tab):tab===k)?"chosen":""}"><i>${ico(i)}</i>${label}</button>`).join("");
  }
  function calendarSheet(){
    const days=data.days.filter(d=>d!==data.day).slice(0,20);
    openPanel("选择日期",`<input aria-label="日记日期" type="date" id="reader-day" value="${data.day}">
      <div class="reader-options-row">${choice("上一天","step","-1")}${choice("今天","date",data.today)}${choice("下一天","step","1")}</div>
      ${days.length?"<small>最近有记录的日期</small>":""}<div class="reader-options-row">${days.map(d=>choice(d,"date",d)).join("")}</div>`);
    $("#reader-day").onchange=ev=>{if(ev.target.value){panel.close();changeDate(ev.target.value);}};
  }
  function more(){
    const filters=tab==="clips", history=tab==="stars";
    const summary=[(data.recording_count||0)+" 段录音",dur(data.duration_ms||0), (data.highlight_count||0)+" 条高光"].join(" · ");
    openPanel("日记选项",`<small>${text(data.day)} · ${text(summary)}</small>
      <div class="reader-options-row">${choice("选择日期","calendar")}${choice("今天","date",data.today)}${choice("刷新","refresh")}</div>
      ${filters?`<div class="reader-options-row">${choice("筛选讲话人","filters")}${choice("只匹配讲话人","tool","identify-day")}${rerunButton()}${choice("只看标记与高光","starred")}</div>`:""}
      ${history?choice(favoriteDay?"所有日期收藏":"只看当天收藏","favorite-day"):""}
      ${tab==="cards"?arrange():""}
      <small>${text(recapTime())} · 北京时间</small>
      <div class="reader-options-row">${familyEnabled()?choice("家庭成员","tool","members"):""}${choice("录音设备与配对","tool","phones")}<button data-import>导入录音</button>
      ${choice("已隐藏","go","removed")}${choice("回收站","go","trash")}${choice("系统设置","tool","settings")}</div>
      <small>记录行距</small><div class="reader-options-row">${[["compact","紧凑"],["normal","标准"],["relax","宽松"]].map(([k,label])=>choice(label,"density",k,density===k?"primary":"")).join("")}</div>
      <div class="reader-options-row">${choice(enhanceQuiet?"关闭增强轻声":"开启增强轻声","enhance")}${playing?choice("显示播放控件","controls")+choice("停止播放","stop"):""}</div>
      <small>${text($("#connection").textContent)}</small>${data.lan?"":choice("退出登录","tool","logout")}`);
  }
  function arrange(){
    if(!data.llm)return '<button data-config>配置文字模型</button>';
    if(!data.line_count)return "";
    return `<button class="softBtn" ${cmd("arrange")} ${busy(data.daily?.state)?"disabled":""}>${ico("sparkle")}${busy(data.daily?.state)?"整理中":"整理高光"}</button>`;
  }
  function nameColor(name){
    if(["待确认","未确认","未知",""].includes(name))return "var(--s3)";
    const names=(data.speakers||[]).filter(x=>x!=="待确认");
    let i=names.indexOf(name);
    if(i<0)i=[...name].reduce((n,c)=>n+c.codePointAt(0),0);
    return "var(--s"+(i%3)+")";
  }
  function filters(){
    const list=data.speakers||[];
    openPanel("筛选记录",`<div class="reader-options-row">${["",...list].map((name,i)=>choice(name||"所有人","person",name,data.filters.speaker===name?"primary":"")).join("")}</div>
      ${choice(data.filters.starred?"查看全部原话":"只看高光和手动标记","starred")}${choice("清除筛选","reset")}`);
  }
  let rerunPosting=false;
  function rerunActive(job){
    return job && ["queued","running"].includes(job.state);
  }
  function rerunButton(){
    const job=data.rerun;
    if(!job?.available&&!rerunActive(job)&&!job?.failed)return "";
    return `<button class="rerunBtn" ${cmd("rerun",data.day)} title="重跑当天录音">${ico("wave")}${rerunActive(job)?"查看重跑进度":"重跑当天录音"}</button>`;
  }
  function rerunProgress(job,allowRetry=true){
    if(!job||job.state==="idle")return "";
    const running=rerunActive(job);
    const date=job.day===data.day?"":text(job.day)+" · ";
    const title=running?"重跑中":job.failed?"重跑结束":"重跑完成";
    const summary=`${date}${title} ${job.processed}/${job.total} 个片段 · 已拆 ${job.splits} 条 · 新标多人 ${job.multiple} 条`;
    return `<div class="rerunProgress" role="status"><span>${summary}${job.failed?" · 失败 "+job.failed+" 段":""}</span>
      ${running?`<progress aria-label="当天录音重跑进度" value="${job.processed}" max="${job.total}"></progress>`:
        `<span>新增 ${job.added} 句 · 匹配成员 ${job.matched} 句 · 保护 ${job.protected} 句 · 跳过 ${job.skipped} 个片段</span>`}
      ${allowRetry&&!running&&job.failed&&job.available?choice("重试失败片段","rerun-retry",job.day):""}</div>`;
  }
  function rerunDialog(day,retry){
    const job=data.rerun;
    if(!job||day!==data.day)return;
    if(rerunActive(job)){
      openPanel("重跑进度",rerunProgress(job)+"<p>可关闭窗口，任务会在后台继续。</p>","rerun-status");
      return;
    }
    if(!job.available)return toast("当前服务器未启用说话人分段。");
    if(retry&&!job.failed)return toast("当前没有待重试的录音。");
    const title=retry?"重试失败片段":"重跑当天录音";
    const scope=retry?`仅重试 ${job.failed} 个失败片段`:"处理当天全部可用录音，不受当前筛选影响";
    openPanel(title,`<div class="rerunConfirm">
      <strong>${text(day)} · 北京时间</strong>
      <p>${scope}。按最新参数重新分句并匹配讲话人，无法确定边界的多人对话会保留整句。</p>
      <p>不重新转文字，不改变原音。跳过隐藏、回收站、已校对及受保护的记录。关闭页面后继续处理。</p>
      ${job.state==="done"||job.failed?rerunProgress(job,!retry):""}
      <div class="reader-options-row"><button data-close>取消</button>${choice(retry?"确认重试":"确认重跑",retry?"rerunRetry":"rerunStart",day,"primary")}</div>
    </div>`,"rerun-confirm");
  }
  async function submitRerun(day,retry){
    if(rerunPosting||day!==data.day||rerunActive(data.rerun))return;
    rerunPosting=true;
    try{
      const result=await api("day/"+day+"/rerun",retry?{confirm:true,retry:true}:{confirm:true});
      if(!data||data.day!==day)return;
      data.rerun=result.rerun;
      data.busy=true;
      records.schedule();
      toast(result.existing?"这一天已经在重跑。":"已提交，任务会在后台继续。");
      if(!panel.open)rerunDialog(day,false);
      await load(day,{quiet:true,refresh:true});
    }finally{rerunPosting=false;}
  }
  function speakerStrip(){
    const f=data.filters;
    const rematch=familyEnabled()?`<button class="rematchBtn" ${cmd("tool","identify-day")} aria-label="重识别当天讲话人">${ico("sync")}重识别</button>`:"";
    const filters=wide.matches?`<div class="speakerRail" id="webPeople">
      ${["",...(data.speakers||[]).slice(0,4)].map((name,i)=>`<button ${cmd("person",name)} data-number="${i}" aria-pressed="${name===f.speaker}" title="${text(name||"所有人")}">
       ${i?`<i style="--who:${nameColor(name)}"></i>`:""}<span>${text(name||"所有人")}</span></button>`).join("")}
      ${ib("down","更多筛选","filters","","otherPeople")}</div>`:
      `<span class="vsep"></span><button class="whoFilter" ${cmd("filters")}><span>${text(f.speaker||"讲话人")}</span>${ico("down")}</button>`;
    return `<div class="strip"><button ${cmd("sort")}>${ico("sort")}<strong>${f.order==="asc"?"从早到晚":"从晚到早"}</strong></button>
      ${filters}${f.starred?choice("高光 ×","starred","","picked"):""}
      <span class="grow"></span>${wide.matches?rematch+rerunButton():""}
      ${ib("bottom","直达底部","bottom","","bottomBtn")}</div>`;
  }
  function ruler(){
    const bins=data.bins||[], high=data.highlight_bins||[];
    const peak=Math.max(1,...bins);
    return `<div class="index"><div id="ruler" class="ruler" role="slider" tabindex="0" aria-label="按时间定位原话" aria-valuemin="0" aria-valuemax="1439">
      <div class="bars" aria-hidden="true">${bins.map((n,i)=>`<i class="${high[i]?"star":""}" style="height:${Math.max(2,Math.round(23*Math.sqrt(n/peak)))}px"></i>`).join("")}</div>
      <i class="cursor"></i><div class="axis">${Array.from({length:11},(_,i)=>`<span class="hour" style="left:${100*(i+1)/12}%">${pad((i+1)*2)}</span>`).join("")}<span class="at"></span></div></div></div>`;
  }
  function cursor(ms){
    const el=$("#ruler"); if(!el)return;
    const minute=Math.min(1439,Math.max(0,Math.floor((ms-low(data.day))/60000)));
    const pct=minute/14.4, at=Math.min(94,Math.max(6,pct));
    const cursor=el.querySelector(".cursor"), label=el.querySelector(".at");
    cursor.style.left=pct+"%";
    label.style.left=at+"%";
    label.textContent=stamp(ms);
    el.setAttribute("aria-valuenow",String(minute));
    el.setAttribute("aria-valuetext",stamp(ms));
    for(const mark of el.querySelectorAll(".hour"))mark.hidden=Math.abs(parseFloat(mark.style.left)-at)<(wide.matches?7:10);
    el.querySelectorAll(".bars i").forEach((bar,i)=>bar.classList.toggle("before",i<minute/15));
  }
  function rulerEvents(){
    const el=$("#ruler");
    if(!el || !data.total)return;
    const start=low(data.day), pos=e=>{
      const box=el.getBoundingClientRect();
      return start+Math.round(Math.min(.999999,Math.max(0,(e.clientX-box.left)/box.width))*86400000);
    };
    const go=t=>load(data.day,{at:t}).catch(say);
    el.onpointerdown=e=>{
      el.setPointerCapture(e.pointerId);
      el.classList.add("focus");
      cursor(pos(e));
    };
    el.onpointermove=e=>{if(el.hasPointerCapture(e.pointerId))cursor(pos(e));};
    el.onpointerup=e=>{el.classList.remove("focus");go(pos(e));};
    el.onpointercancel=()=>el.classList.remove("focus");
    el.onkeydown=e=>{
      if(!["Home","End","ArrowLeft","ArrowRight"].includes(e.key))return;
      e.preventDefault();
      const m=Number(el.getAttribute("aria-valuenow"));
      go(start+60000*(e.key==="Home"?0:e.key==="End"?1439:Math.min(1439,Math.max(0,m+(e.key==="ArrowLeft"?-10:10)))));
    };
  }


  function drawHeader(){
    if(tab==="settings"){top.innerHTML='<div class="readerbar"><h1>设置</h1></div>';return;}
    const d=new Date(data.day+"T00:00:00Z");
    const focus=document.activeElement?.id==="desktopQuery" ? document.activeElement : null;
    const query=focus && readingDay===data.day ? focus.value : data.query||"";
    const tabs=tab==="cards"||tab==="stars";
    const showSearch=tab==="clips"||tab==="files";
    if(!showSearch)searchOpen=false;
    const controls=`<button class="date" ${cmd("calendar")}>${d.getUTCMonth()+1}月${d.getUTCDate()}日<small>周${"日一二三四五六"[d.getUTCDay()]}</small>${ico("down")}</button>
      <div class="dateTools">${ib("left","前一天","step","-1")}${ib("right","后一天","step","1")}</div>`;
    const search=`<label class="websearch">${ico("search")}<input type="search" id="desktopQuery" maxlength="100" placeholder="搜索对话、姓名或时间" aria-label="搜索当天记录" value="${text(query)}"><kbd>/</kbd></label>`;
    const sortBar=tab==="clips"?ruler()+speakerStrip() : tabs?`<div class="highTabs">
       <button ${cmd("go","cards")} class="${tab==="cards"?"selected":""}">当日高光</button>
       <button ${cmd("go","stars")} class="${tab==="stars"?"selected":""}">${favoriteDay?"当天收藏":"我的收藏"}</button>
       <button class="mini" ${cmd("playAll")} ${chosen().length?"":"disabled"}>${ico("play")}连播</button></div>`:"";
    const title=tab==="files"?"录音":tab==="trash"?"回收站":tab==="removed"?"已隐藏":"";
    const left=tab==="stars"&&!favoriteDay?'<h1>我的收藏</h1>':tab==="trash"?"<h1>回收站</h1>":controls;
    top.innerHTML=`<div class="readerbar">${!wide.matches&&searchOpen?ib("back","退出搜索","closeSearch")+search:
      left+'<div class="grow"></div>'+(showSearch?(wide.matches?search:ib("search","搜索当天记录","search")):tab==="cards"&&wide.matches?arrange():"")}
      ${ib("more","更多选项","more")}</div>${sortBar}
      <div id="body-note" hidden></div><div id="reader-identify" hidden></div>
      ${tab==="clips"&&data.rerun&&(rerunActive(data.rerun)||data.rerun.failed)?rerunProgress(data.rerun):""}`;
    if(panel.open&&panel.dataset.kind==="rerun-status"){
      options.innerHTML=rerunProgress(data.rerun)+(rerunActive(data.rerun)?"<p>可关闭窗口，任务会在后台继续。</p>":"");
    }
    vp.setAttribute("aria-label",title||(tabs?"高光":"对话记录"));
    const input=$("#desktopQuery");
    if(input){
      const find=()=>{clearTimeout(searchJob);load(data.day,{q:input.value.trim(),offset:0}).catch(say);};
      input.oninput=e=>{clearTimeout(searchJob);if(!e.isComposing)searchJob=setTimeout(find,260);};
      input.onkeydown=e=>{
        if(e.key==="Escape"){e.preventDefault();closeSearch();}
        if(e.key==="Enter"&&!e.isComposing){e.preventDefault();find();}
      };
      if(focus){
        input.focus({preventScroll:true});
        input.setSelectionRange(focus.selectionStart??input.value.length,focus.selectionEnd??input.value.length);
      }
    }
    if(tab==="clips"){
      cursor(data.lines[0]?.start_ms||low(data.day));
      rulerEvents();
      $(".bottomBtn").disabled=!data.total;
      const miss=data.recordings.filter(r=>r.state==="error"||r.state==="waiting");
      if(miss.length)note(`${choice(miss.length+" 段录音待处理 · 查看","go","files")}`);
    }else if(tabs){
      const state=data.daily||{}, failed=data.failed_recordings||[];
      const notes=[text(highlightMode())+(data.auto_highlight_asr && data.cloud_asr
        ?" · 入选高光的音频会发送给百炼，按用量计费":"")];
      if(tab==="cards" && (failed.length || !["ready","empty",undefined].includes(state.state))) {
        notes.push(`${text(state.error||dailyState[state.state])} · 已有 ${chosen().length} 条高光
          ${failed.map(r=>`<button data-retry="${text(r.id)}">重试 ${clock(r.start_ms)}</button>`).join("")}`);
      }
      note(notes.join("<br>"));
    }
  }
  function note(html){
    const el=$("#body-note");
    if(!el)return;
    el.hidden=!html;
    el.innerHTML=html;
  }
  function closeSearch(){
    clearTimeout(searchJob);
    searchOpen=false;
    $("#desktopQuery")?.blur();
    if(data.query)load(data.day,{q:"",offset:0}).catch(say);
    else drawHeader();
  }
  function row(line,index,total){
    const who=line.speaker||"待确认",time=clock(line.start_ms), lit=line.marked||line.is_highlight;
    const words=lit&&!data.query?`<mark>${text(line.text)}</mark>`:records.mark(line.text);
    const hint=line.speaker_manual?"已手动更正":line.speaker_source==="auto"?"自动匹配":line.speaker_source==="sample"?"已登记样本":"更正讲话人";
    const state=line.refine?.state;
    const flag=busy(state)?"复转中":state==="error"?"复转失败":state==="done"&&line.refine.text&&line.refine.text!==line.text&&!line.text_version?"有候选":"";
    const file=line.file_start ? `<div class="daycut"><button class="fileTag" ${cmd("file",line.clip)} aria-label="管理录音 ${line.file_number}">${ico("file")}录音 ${pad(line.file_number)}${ico("down")}</button></div>`:"";
    return file+`<article id="line-${line.id}" class="utter ${density} ${lit?"starline":""}" style="--who:${nameColor(who)}" aria-posinset="${index+1}" aria-setsize="${total}" data-j="${index}" data-row="${line.id}">
      <button class="speakerName" data-speaker="${line.id}" title="${text(who+" · "+hint)}" aria-label="更正讲话人 ${text(who)}，${time}"><b>${text(who)}</b><time>${time}</time></button>
      <button class="words" data-play="${text(line.clip)}" data-mode="clean" data-line="${line.id}" title="点击回听 · ${playbackTime(line.end_ms-line.start_ms)}">${words}${flag?`<small>${flag}</small>`:""}</button>
      <button class="rowAction${line.marked?" gold":""}" data-edit-line="${line.id}" aria-label="编辑 ${time} 这句话" title="编辑、标记、复转或隐藏">${ico("pen")}</button>
    </article>`;
  }
  function lineActions(line){
    const mark=$("#mark-line"), file=$("#file-line");
    mark.hidden=!data.reader||line.marked===undefined;
    file.hidden=!data.reader;
    if(!data.reader)return;
    mark.textContent=line.marked?"取消标记":"标记这句话";
    mark.onclick=async()=>{
      const current=data.lines.find(l=>l.id===line.id);
      if(!current||mark.disabled)return;
      mark.disabled=true;
      try{
        const result=await api("line/"+current.id+"/mark",{marked:!current.marked});
        current.marked=result.marked;
        mark.textContent=result.marked?"取消标记":"标记这句话";
        toast(result.marked?"已标记这句话":"已取消标记");
        await load(data.day);
      }catch(e){say(e);}finally{mark.disabled=false;}
    };
    file.onclick=()=>fileMenu(line.clip);
  }
  function fileMenu(cid,offset=0){
    const file=data.clips.find(c=>c.id===cid);
    if(!file)return toast("这段录音已变化，请刷新后重试。");
    file.cloudOffset=offset;
    const rec=data.recordings.find(r=>r.id===file.parent);
    const listen=mode=>`<button data-play="${text(cid)}" data-mode="${mode}">${icon("play")}${mode==="clean"?"播放整段":"原声"}</button>`;
    const detail=file.refine?.state==="done"?`<details ${panel.open?"open":""}><summary>查看整段复转稿</summary>${cloudLines("clip",file)}</details>`:"";
    openPanel("录音 "+(file.file_number?pad(file.file_number):""),
      `<strong>${text(rec?recordingName(rec):file.name)}</strong>
      <small>${clock(file.start_ms)} – ${clock(file.end_ms)} · ${dur(file.end_ms-file.start_ms)} · ${file.visible_line_count??file.line_count} 句</small>
      <div class="reader-options-row">${listen("clean")}${file.has_original?listen("original"):""}${refineAction("clip",file)}</div>
      ${refineError(file)}${detail}${file.done?speakerAction(file):""}
      ${file.speaker_error?`<small class="warn">${text(file.speaker_error)}</small>`:""}
      <div class="reader-options-row">${choice("查看本段记录","clip",cid)}${removals.clipButton(file)}</div>`,"file");
  }
  function storyLines(h){
    if(!h.refine?.enhanced)return h.dialogue||[];
    return showingRefined(h)?h.refine.lines:(h.original_dialogue||[]);
  }
  function storyDialogue(h){
    const lines=storyLines(h);
    const timed=h.refine?.enhanced && showingRefined(h);
    const toggle=h.refine?.enhanced?draftControl("highlight",h):"";
    if(!lines.length)return toggle+`<div class="original-quote">${text(h.quote)}</div>`;
    return toggle+lines.map((l,i)=>{
      const name=l.speaker||"待确认";
      const who=`<b style="color:${nameColor(name)}" title="${text(l.member_role || name)}">${text(name)}</b>`;
      if(!timed)return `<p data-spoken="${i}">${who}<span>${text(l.text)}</span></p>`;
      const when=clock(l.start_ms);
      const source=Number.isSafeInteger(l.id)&&l.id>0?ib("right","查看对应原话","source",l.id,"turn-source"):"";
      return `<div class="spoken-turn" data-spoken="${i}">
        <button class="turn-play" data-play="${text(h.id)}" data-mode="highlight" data-line="cloud-${i}"
          aria-label="回听 ${when} ${text(name)}，${text(l.text)}" ${highlightRange(h,l)?"":"disabled"}>
          <span class="turn-who">${who}<time>${when}</time></span><span class="turn-words">${text(l.text)}</span>
        </button>${source}</div>`;
    }).join("");
  }
  function storyMarkup(h,index){
    const id=text(h.id), opened=expanded.has(id);
    const duration=h.duration_ms??h.end_ms-h.start_ms, active=h.active!==0&&h.active!==false;
    const peaks=h.peaks||[];
    const wave=peaks.map(p=>`<i style="height:${Math.max(3,Math.round(27*Math.min(1,Number(p)||0)))}px"></i>`).join("");
    const status=highlightStatus(h);
    return `<article class="story ${!index?"heroquote":""}" id="moment-${id}" data-story="${id}">
      <div class="when">${tab==="stars"&&!favoriteDay?text(h.day)+" · ":""}${stamp(h.start_ms)}　·　${text(h.category)}
       <span class="grow"></span>${ib("more","高光详情与复转","storyMenu",id)}${ib("star",h.favorite?"取消收藏":"收藏","favorite",id,h.favorite?"gold":"",!!h.favorite)}
       ${active?ib("trash","从高光移除","removeStory",id,"deleteStory"):""}</div>
      <h2><button class="synopsis" aria-controls="dialogue-${id}" aria-expanded="${opened}" ${cmd("preview",id)}>${text(h.title||h.reason)}${ico("down")}</button></h2>
      ${status?`<small class="turn-state${h.refine.state==="error"||h.refine.match_state==="error"?" warn":""}">${text(status)}</small>`:""}
      <div id="dialogue-${id}" class="dialogue-preview" ${opened?"":"hidden"}>
        ${storyDialogue(h)}
      </div>
      <div class="playline">
        <button class="roundplay" data-play="${id}" data-mode="highlight" aria-label="播放高光">${ico("play")}</button>
        <div class="soundTrack${wave?"":" track-fallback"}" style="--percent:0%">
          <div class="wave" aria-hidden="true">${wave}</div><div class="wave passed" aria-hidden="true">${wave}</div>
          <i class="needle"></i>
          <input type="range" min="0" max="1000" value="0" class="scrubber" aria-label="拖动高光播放进度" data-seek="${id}">
        </div><span class="time">${fmt(duration)}</span>
        <button class="open" ${cmd("source",h.first_line)}>看原话${ico("right")}</button>
      </div>
    </article>`;
  }
  function storyMenu(h){
    if(!h)return;
    const links=h.sources?.length>1?h.sources.map((part,i)=>choice("第 "+(i+1)+" 段 · "+stamp(part.start_ms),"source",part.first_line)).join(""):choice("看原话","source",h.first_line);
    openPanel("高光详情",`<strong>${text(h.title)}</strong>
      <small>${text(h.day)} · ${clock(h.start_ms)} · ${text(h.category)} · ${playbackTime(h.duration_ms??h.end_ms-h.start_ms)}</small>
      <p>${text(h.reason)}</p><div class="reader-options-row">${links}</div>
      ${highlightStatus(h)?`<small>${text(highlightStatus(h))}</small>`:""}
      ${draftControl("highlight",h)}${showingRefined(h)?cloudLines("highlight",h):`<div class="quote">${text(h.quote)}</div>`}
      ${refineAction("highlight",h)}${refineError(h)}`,"story");
    panel.dataset.item=h.id;
  }
  function blank(title,msg,action=""){
    return `<div class="empty"><strong>${text(title)}</strong>${text(msg)}<div class="empty-actions">${action}</div></div>`;
  }
  function companion(){
    const log=tab==="clips", stories=chosen();
    side.hidden=!log&&!listTabs.includes(tab);
    if(side.hidden){side.replaceChildren();return;}
    const label=log?"当日高光":tab==="stars"?"收藏索引":"当天目录";
    const prev=side.scrollTop;
    const index=stories.map(h=>`<button ${cmd("locate",h.id)}><time>${tab==="stars"&&!favoriteDay?text(h.day?.slice(5))+" ":""}${stamp(h.start_ms)}</time><span>${text(h.title||h.reason)}</span></button>`).join("");
    side.innerHTML=`<div class="rightHeading"><h2>${ico(log?"sparkle":"list")}${label}</h2>${log?`<button ${cmd("go","cards")}>全部${ico("right")}</button>`:""}</div>
      <div class="${log?"storylist asideStories":"sections"}">${stories.length?(log?stories.map(storyMarkup).join(""):index):blank("暂无高光","")}</div>`;
    side.scrollTop=prev;
    lastStory=null;
  }
  function highlightIndex(id){
    if(!id || id===lastStory)return;
    lastStory=id;
    const log=tab==="clips";
    let active;
    for(const node of side.querySelectorAll(log?".story":"[data-do=locate]")){
      const current=(node.dataset.story||node.dataset.id)===id;
      node.classList.toggle(log?"heroquote":"pointed",current);
      if(current)active=node;
    }
    if(!active || !side.clientHeight || side.contains(document.activeElement)||side.matches(":hover"))return;
    const y=active.getBoundingClientRect().top-side.getBoundingClientRect().top;
    if(y<70||y+active.offsetHeight>side.clientHeight)side.scrollTop+=y-86;
  }
  function onLine(line){
    if(!data.filters.q && !data.filters.speaker && !data.filters.starred)memory.set(data.day,line.id);
    if(!$("#ruler")?.classList.contains("focus"))cursor(line.start_ms);
    const list=chosen();
    highlightIndex((list.findLast(h=>h.start_ms<=line.start_ms)||list[0])?.id);
    const btn=$(".bottomBtn");
    if(btn){
      const end=vp.scrollTop>0&&vp.scrollTop+vp.clientHeight>=vp.scrollHeight-2;
      btn.classList.toggle("to-top",end);
      btn.title=end?"返回顶部":"直达底部";
      btn.setAttribute("aria-label",btn.title);
    }
  }
  function paintStars(){
    const list=chosen();
    const saved=tab==="stars";
    stream.innerHTML=`<div class="section storylist">${list.length?list.map(storyMarkup).join(""):blank(saved?"还没有收藏":"当天没有高光",
       saved?"喜欢的高光可以点星标收藏。":data.line_count?"可以整理当天已转写的记录。":"请先完成录音转写。",
       saved?choice("查看每日高光","go","cards"):arrange()+choice("查看记录","go","clips"))}</div>`;
    markIndex();
  }
  function markIndex(){
    if(!data?.reader||!listTabs.includes(tab))return;
    const first=[...stream.querySelectorAll(".story")].find(el=>el.offsetTop+el.offsetHeight>vp.scrollTop+20);
    highlightIndex(first?.dataset.story);
  }


  const scales={
    density:[["compact","紧凑"],["normal","标准"],["relax","宽松"]],
    font:[15,16,18,20].map(n=>[n,n+" 号"]),
    order:[["asc","从早到晚"],["desc","从晚到早"]],
    entry:[["resume","接着上次读"],["start","当天第一句"],["new","最新一句"]],
    speed:[.75,1,1.25,1.5,1.75,2].map(n=>[n,n+"×"])
  };
  const memory=new Map();
  const preferences={density:"normal",font:16,order:"asc",entry:"resume",night:false,continuous:false,speed:1};
  const prefKey="diary.reader";
  function readPreferences(){
    try{
      const values=JSON.parse(localStorage.getItem(prefKey)||"{}");
      for(const key of Object.keys(preferences)){
        const v=values[key];
        if(scales[key]?scales[key].some(([item])=>item===v):typeof v==="boolean")preferences[key]=v;
      }
    }catch{}
    applyPreferences();
  }
  function applyPreferences(){
    density=preferences.density;order=preferences.order;
    root.classList.toggle("night",preferences.night);
    document.body.classList.toggle("night-reader",preferences.night);
    root.style.setProperty("--fs",preferences.font+"px");
    player.defaultPlaybackRate=player.playbackRate=preferences.speed;
  }
  function prefSheet(speed=false){
    const inputs=(name,label)=>`<small>${label}</small><div class="reader-options-row">${scales[name].map(([v,t])=>`<button data-pref="${name}" data-value="${v}" aria-pressed="${preferences[name]===v}" class="${preferences[name]===v?"primary":""}">${t}</button>`).join("")}</div>`;
    openPanel(speed?"播放速度":"记录显示",speed?inputs("speed","回听倍速"):inputs("density","阅读密度")+inputs("font","正文字号")+inputs("order","默认时间顺序")+inputs("entry","再次查看同一天")+choice("回到记录","go","clips","primary full"),"preferences");
  }
  function option(icon,label,action,id,detail="",enabled=null){
    return `<button class="option" ${cmd(action,id)} ${enabled===null?"":`aria-pressed="${enabled}"`}>${ico(icon)}<strong class="grow">${label}</strong>${detail?`<span class="detail">${text(detail)}</span>`:""}${enabled==null?ico("right"):`<i class="toggle ${enabled?"on":""}"></i>`}</button>`;
  }
  function settingsPage(){
    return `<div class="section">
      <div class="group"><div class="sectionTitle">家庭</div>
      ${option("people","家庭成员","tool","members")}${option("sync","重新识别当天讲话人","tool","identify-day",data.day)}
      ${option("sparkle","整理高光","go","cards",recapTime())}</div>
      <div class="group"><div class="sectionTitle">阅读与回听</div>
      ${option("font","记录显示","display","",scales.density.find(([k])=>k===density)[1]+" · "+preferences.font+" 号")}
      ${option("moon","夜间模式","toggle","night","",preferences.night)}
      ${option("voice","增强轻声","enhance","","",enhanceQuiet)}
      ${option("play","连续播放下一句","toggle","continuous","",preferences.continuous)}
      ${option("speed","播放速度","speed","",preferences.speed+"×")}</div>
      <div class="group"><div class="sectionTitle">设备与数据</div>
      ${option("device","录音设备与手机配对","tool","phones")}${option("settings","系统设置","tool","settings")}
      ${option("hide","已隐藏的句子","go","removed",""+(data.hidden_count||0))}${option("trash","回收站","go","trash",""+(data.trash_count||0))}
      ${data.lan?"":option("back","退出登录","tool","logout")}</div>
      <small>${text($("#connection").textContent)}</small></div>`;
  }
  function setPreference(name,value){
    if(!Object.hasOwn(preferences,name))return;
    preferences[name]=value;
    applyPreferences();
    try{localStorage.setItem(prefKey,JSON.stringify(preferences));}catch{}
    if(tab==="settings")stream.innerHTML=settingsPage();
    if(tab==="clips"&&name==="density")for(const row of stream.querySelectorAll(".utter")){row.classList.remove("normal","relax","compact");row.classList.add(density);}
  }
  function emptyRecords(){
    if(data.query||data.filters.speaker||data.filters.starred)
      return blank("没有符合条件的原话","试试其他关键词或讲话人。",choice("清除筛选","reset"));
    if(data.recordings.length||data.recording_count)
      return blank("还没有可显示的原话",data.voice_compute==="waiting"?(data.voice_route==="local"?"等待本地模型就绪。":"正在等待语音转发恢复。"):"可查看当天录音和转写进度。",choice("查看录音","go","files")+choice("已隐藏","go","removed"));
    return blank("留下一段今天的声音","从手机同步录音，或导入已有的录音文件。",imp);
  }
  function render(preserve){
    const before=vp.scrollTop, sameDay=readingDay===data.day;
    const newView=tab!==root.dataset.view;
    if(!sameDay){expanded.clear();searchOpen=false;side.scrollTop=0;}
    if(newView||!sameDay){
      if(playing)stop();
      allPlay=false;
      clearTimeout(searchJob);
      $("#workspace").classList.toggle("inline-audio",false);
    }
    root.hidden=false;
    document.body.classList.toggle("night-reader",preferences.night);
    document.body.classList.add("reading");
    root.dataset.view=tab;
    root.dataset.page=tab==="clips"?"log":listTabs.includes(tab)?"stars":"settings";
    $("#settings-members").hidden=$("#members").hidden=!familyEnabled();
    $("#connection").textContent=`${data.voice_route==="local"?(data.asr?"离线转写已就绪":"等待离线转写模型"):!data.asr?"语音转发待配置":data.voice_compute==="waiting"?"等待语音转发恢复":"语音转发已配置"} · 文字分析${data.llm?"已配置":"待配置"} · 云端复转${data.cloud_asr?"已配置":"待配置"}`;
    navigation();
    drawHeader();
    if(panel.open&&panel.dataset.kind==="story"){
      const item=getStory(panel.dataset.item),position=panel.scrollTop;
      if(item){storyMenu(item);panel.scrollTop=position;}
      else panel.close();
    }
    readingDay=data.day;
    companion();
    if(tab==="clips"){
      timeline.open(data,row,onLine,emptyRecords());
      if(data.position.line&&!data.target_line&&!data.position.anchor)toast("对应原句已隐藏或移除。");
    }else{
      timeline.close();
      if(listTabs.includes(tab))paintStars();
      else if(tab==="settings")stream.innerHTML=settingsPage();
      else {
        const files=tab==="files";
        const actions=files?`<div class="reader-options-row files-tools"><button data-import>${ico("importFile")}导入录音</button><button data-phones>${ico("device")}录音设备与配对</button></div>`:"";
        stream.innerHTML=`<div class="archive">${actions}${records.pager(data)}${files?recordings():removals.list()}${records.pager(data,"",true)}</div>`;
        const jump=$("#reader #jump-records");
        if(jump)jump.onchange=()=>records.changePage(Number(jump.value)).catch(say);
      }
      vp.scrollTop=preserve?before:0;
      markIndex();
    }
    sentenceEditor.refresh();
    syncPlayer();
  }
  function changeDate(day){
    stop();
    return load(day,{view:tab==="stars"&&!favoriteDay?"cards":tab}).catch(say);
  }
  function paintWave(node,ratio,time){
    const track=node.querySelector(".soundTrack");
    if(!track)return;
    const fraction=Math.min(1,Math.max(0,ratio||0));
    track.style.setProperty("--percent",fraction*100+"%");
    track.classList.toggle("started",fraction>0);
    track.querySelector("input").value=Math.round(1000*fraction);
    node.querySelector(".time").textContent=fmt(time);
  }
  function progress(){
    if(!data?.reader||!playing)return;
    const duration=player.duration;
    const ratio=duration>0?player.currentTime/duration:0;
    if(playing.mode==="highlight"){
      const item=getStory(playing.id),node=document.getElementById("moment-"+playing.id);
      if(!node||!item||jumpProgress===item.id)return;
      const ms=item.duration_ms??item.end_ms-item.start_ms;
      paintWave(node,ratio,ratio?player.currentTime*1000:ms);
      let elapsed=0;
      const sources=item.sources||[item];
      const parts=sources.map(x=>{
        const start=elapsed;
        elapsed+=x.end_ms-x.start_ms;
        return {...x,position:start};
      });
      const lines=storyLines(item);
      const timed=item.refine?.enhanced&&showingRefined(item);
      const position=player.currentTime*1000;
      for(const p of node.querySelectorAll("[data-spoken]")){
        const l=lines[Number(p.dataset.spoken)];
        if(timed){
          const span=l&&highlightRange(item,l);
          p.classList.toggle("sounding",!!span&&position>=span[0]&&position<span[1]&&mainPlayback.active());
          continue;
        }
        const src=parts.find(x=>x.clip===l?.clip);
        const wall=src?src.start_ms+position-src.position:0;
        p.classList.toggle("sounding",!!l&&wall>=l.start_ms&&wall<l.end_ms&&mainPlayback.active());
      }
    }else if(playing.line){
      document.getElementById("line-"+playing.line)?.style.setProperty("--heard",Math.min(100,ratio*100)+"%");
    }
  }
  function syncPlayback(){
    if(!data?.reader)return;
    for(const words of stream.querySelectorAll(".utter .words.playing,.utter.playing .words")){
      words.closest(".utter").classList.toggle("playing",words.classList.contains("playing"));
    }
    const fail=!$("#audio-retry").hidden;
    if(fail || !playing)$("#workspace").classList.toggle("inline-audio",false);
    for(const button of root.querySelectorAll(".roundplay")){
      const active=button.classList.contains("playing");
      const state=active?"pause":"play";
      if(button.dataset.state!==state){
        button.dataset.state=state;
        button.innerHTML=ico(state);
        button.setAttribute("aria-label",active?"暂停高光":"播放高光");
      }
      if(!sameSelection(button.dataset)){
        const node=button.closest(".story");
        if(node.querySelector(".soundTrack.started")){
          const item=getStory(button.dataset.play);
          if(item)paintWave(node,0,item.duration_ms??item.end_ms-item.start_ms);
          for(const p of node.querySelectorAll(".sounding"))p.classList.remove("sounding");
        }
      }
    }
    progress();
  }
  function listen(id,mode,line,position){
    const selected=sameSelection({play:id,mode,line});
    $("#workspace").classList.add("inline-audio");
    if(!selected||position==null||!mainPlayback.active())play({dataset:{play:id,mode,line}});
    if(position!=null)player.currentTime=position;
    if(selected&&position==null&&!mainPlayback.active()&&playing?.mode==="highlight")allPlay=false;
    syncPlayback();
  }
  function syncAll(active){
    allPlay=active;
    const btn=top.querySelector("[data-do=playAll]");
    if(btn)btn.innerHTML=ico(active?"pause":"play")+(active?"停止连播":"连播");
  }
  async function advance(){
    if(!data?.reader||!player.ended||!playing)return;
    const current=playing;
    if(allPlay&&current.mode==="highlight"){
      const cards=chosen();
      const index=cards.findIndex(h=>h.id===current.id);
      const next=index>=0?cards[index+1]:null;
      if(!next)return syncAll(false);
      listen(next.id,"highlight");
      document.getElementById("moment-"+next.id)?.scrollIntoView({block:"nearest"});
    }else if(preferences.continuous&&tab==="clips"&&current.line&&!current.line.startsWith("cloud-")){
      let index=data.lines.findIndex(l=>String(l.id)===current.line);
      if(index<0||index===data.lines.length-1){
        if(index>=0 && Number(document.getElementById("line-"+current.line)?.dataset.j)>=data.total-1)return;
        if(!await load(data.day,{line:Number(current.line)}))return;
        if(playing!==current||!data.target_line)return;
        index=data.lines.findIndex(l=>String(l.id)===current.line);
      }
      const next=index>=0?data.lines[index+1]:null;
      if(next){
        listen(next.clip,"clean",String(next.id));
        document.getElementById("line-"+next.id)?.scrollIntoView({block:"nearest"});
      }
    }
  }

  async function action(b){
    const {do:k,id}=b.dataset;
    const item=getStory(id);
    switch(k){
      case "go":{
        if(!readerViews.has(id))return;
        if(id==="stars")favoriteDay=false;
        if(id!==tab&&playing)stop();
        return load(data.day,{view:id});
      }
      case "date":return changeDate(id);
      case "step":return changeDate(new Date(Date.parse(data.day)+Number(id)*86400000).toISOString().slice(0,10));
      case "calendar":return calendarSheet();
      case "more":return more();
      case "rerun":return rerunDialog(id,false);
      case "rerun-retry":return rerunDialog(id,true);
      case "rerunStart":return submitRerun(id,false);
      case "rerunRetry":return submitRerun(id,true);
      case "tool":return document.getElementById(id)?.click();
      case "filters":return filters();
      case "person":return load(data.day,{speaker:id,offset:0});
      case "starred":return load(data.day,{starred:!data.filters.starred,offset:0});
      case "reset":return load(data.day,{offset:0,reset:true});
      case "sort":{
        const value=data.filters.order==="asc"?"desc":"asc";
        setPreference("order",value);
        return load(data.day,{order:value,offset:0});
      }
      case "bottom":return load(data.day,b.classList.contains("to-top")?{offset:0}:{last:true});
      case "refresh":return load(data.day,{refresh:true});
      case "search":searchOpen=true;drawHeader();$("#desktopQuery").focus();return;
      case "closeSearch":return closeSearch();
      case "favorite-day":favoriteDay=!favoriteDay;return load(data.day);
      case "file":return fileMenu(id);
      case "storyMenu":return storyMenu(item);
      case "clip":return load(data.day,{view:"clips",clip:id,reset:true});
      case "source":{
        const h=getStory(b.closest(".story")?.dataset.story||panel.dataset.item);
        stop();
        return load(h?.day||data.day,{view:"clips",line:Number(id),reset:true});
      }
      case "locate":{
        const el=document.getElementById("moment-"+id);
        if(el)vp.scrollTop=Math.max(0,el.offsetTop-10);
        return;
      }
      case "arrange":
        if(!confirm(highlightNotice()+"收藏会保留。继续整理当天高光？"))return;
        await api("day/"+data.day+"/run",{});
        return load(data.day,{refresh:true});
      case "preview":{
        const dialog=document.getElementById("dialogue-"+id);
        if(!dialog)return;
        dialog.hidden=!dialog.hidden;
        dialog.previousElementSibling.querySelector("button").setAttribute("aria-expanded",String(!dialog.hidden));
        if(dialog.hidden)expanded.delete(id);else expanded.add(id);
        return;
      }
      case "favorite":
        if(!item)return;
        await api("highlight/"+id+"/favorite",{favorite:!item.favorite});
        if(getStory(id)!==item)return;
        item.favorite=!item.favorite;
        if(tab==="stars"){
          const before=vp.scrollTop;
          companion();paintStars();vp.scrollTop=before;syncPlayer();
          if(playing?.id===id)stop();
        }else{
          b.classList.toggle("gold",!!item.favorite);
          b.innerHTML=ico("star",!!item.favorite);
          b.title=item.favorite?"取消收藏":"收藏";
          b.setAttribute("aria-label",b.title);
        }
        return;
      case "removeStory":
        if(!item||!confirm("从当日高光移除「"+item.title+"」？\n原始录音、对话和已有收藏都会保留。"))return;
        await api("highlight/"+id+"/remove",{confirm:true});
        if(!data)return;
        if(playing?.id===id)stop();
        await load(data.day,{refresh:true});
        return toast("已从当日高光移除，原记录和收藏已保留。");
      case "playAll":
        if(allPlay){syncAll(false);mainPlayback.pause();return;}
        if(!chosen().length)return;
        syncAll(true);
        listen(chosen()[0].id,"highlight",undefined,0);
        return;
      case "controls":$("#workspace").classList.remove("inline-audio");return;
      case "stop":syncAll(false);stop();return;
      case "display":return prefSheet();
      case "speed":return prefSheet(true);
      case "toggle":return setPreference(id,!preferences[id]);
      case "density":setPreference("density",id);return;
      case "enhance":{
        const btn=$("#audio-enhance");
        btn.checked=!enhanceQuiet;btn.onchange();
        if(tab==="settings")stream.innerHTML=settingsPage();
        return;
      }
    }
  }


  function click(e){
    const button=e.target.closest("button");
    if(!button){
      if(e.target.closest(".soundTrack,.playline,a,input,select,details,summary"))return;
      const item=e.target.closest(".story");
      if(item && !window.getSelection()?.toString())action({dataset:{do:"preview",id:item.dataset.story}}).catch(say);
      return;
    }
    if(button.disabled)return;
    const a=button.dataset;
    if(a.pref){
      setPreference(a.pref,scales[a.pref].find(([v])=>String(v)===a.value)[0]);
      prefSheet(a.pref==="speed");
      return;
    }
    if(a.sentences&&panel.open&&panel.dataset.kind==="file"){
      e.stopPropagation();fileMenu(a.sentences,Number(a.offset));return;
    }
    if(a.draft&&getStory(a.item)){
      e.stopPropagation();
      preferredDraft.set(a.item,a.draft);
      const item=getStory(a.item),preview=document.getElementById("dialogue-"+a.item);
      if(preview)preview.innerHTML=storyDialogue(item);
      const inMenu=panel.open&&panel.dataset.kind==="story";
      if(inMenu)storyMenu(item);
      (inMenu?options:preview)?.querySelector?.('[data-draft][aria-pressed="true"]')?.focus({preventScroll:true});
      syncPlayer();
      return;
    }
    if(panel.open&&!button.hasAttribute("data-close"))panel.close();
    if(a.play){
      syncAll(false);
      if(button.matches(".words,.roundplay,.turn-play")){
        e.stopPropagation();
        listen(a.play,a.mode,a.line);
      }else $("#workspace").classList.remove("inline-audio");
      return;
    }
    if(a.readerRetry){timeline.retry(Number(a.readerRetry));return;}
    if(!a.do)return;
    e.stopPropagation();
    if(["favorite","removeStory","arrange","rerunStart","rerunRetry"].includes(a.do))button.disabled=true;
    action(button).catch(say).finally(()=>{button.disabled=false;});
  }
  root.onclick=click;
  options.onclick=click;
  root.oninput=ev=>{
    const node=ev.target,id=node.dataset.seek;
    if(!id)return;
    const h=getStory(id);
    if(!h)return;
    jumpProgress=id;
    const ratio=Number(node.value)/1000;
    paintWave(node.closest(".story"),ratio,ratio*(h.duration_ms??h.end_ms-h.start_ms));
  };
  root.onchange=ev=>{
    const id=ev.target.dataset.seek;
    if(!id)return;
    const h=getStory(id);
    jumpProgress=null;
    if(!h)return;
    syncAll(false);
    listen(id,"highlight",undefined,Number(ev.target.value)*(h.duration_ms??h.end_ms-h.start_ms)/1000000);
  };
  root.onpointercancel=()=>{jumpProgress=null;};
  player.addEventListener("ended",()=>advance().catch(say));
  player.addEventListener("timeupdate",progress);
  player.addEventListener("loadedmetadata",()=>{
    if(data?.reader)player.playbackRate=preferences.speed;
  });
  vp.addEventListener("scroll",markIndex,{passive:true});
  document.addEventListener("keydown",e=>{
    if(!data?.reader || e.key!=="/" || !["clips","files"].includes(tab) || $("dialog[open]") || ["INPUT","TEXTAREA","SELECT"].includes(e.target.tagName))return;
    e.preventDefault();
    if(!$("#desktopQuery")){searchOpen=true;drawHeader();}
    $("#desktopQuery")?.focus();
  });
  return {enable,enabled:()=>on,disable,clear,fetchPage,render,syncPlayback,lineActions};
})();
