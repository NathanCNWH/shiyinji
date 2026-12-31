"use strict";

// Text windows are scoped to a single date and filter. No audio is prefetched.
const timeline = (() => {
  const size = 100;
  let current = null;
  function path(day, filters, location) {
    const params = new URLSearchParams({limit:size, order:filters.order});
    if (day) params.set("day",day);
    if (filters.q) params.set("q", filters.q);
    if (filters.speaker) params.set("speaker",filters.speaker);
    if (filters.starred) params.set("starred","true");
    if (location.last) params.set("last","true");
    else if (location.line) params.set("target_line", location.line);
    else if (location.clip) params.set("target_clip",location.clip);
    else if (location.at != null) params.set("at_ms",location.at);
    else params.set("offset",location.offset || 0);
    return "timeline?" + params;
  }
  function windowFor(page, get, changed, failed) {
    const {day,total,timeline_revision}=page;
    let focus = Math.floor(page.offset / size), closed = false;
    const pages = new Map([[focus,page]]), pending = new Map();
    const last = Math.max(0, Math.ceil(page.total / size) - 1);
    const near = n => !closed && n >= 0 && n <= last && Math.abs(n-focus)<=1;
    async function fetchPage(n) {
      if (!near(n) || pending.has(n) || pages.has(n)) return;
      const abort = new AbortController();
      pending.set(n,abort);
      try {
        const part = await get(n*size, abort.signal);
        if (!near(n) || abort.signal.aborted) return;
        if (part.day !== day || part.offset !== n*size || part.total !== total ||
            part.timeline_revision !== timeline_revision) {
          failed(null,n);
          return;
        }
        pages.set(n,part);
        changed();
      } catch(e) {
        if (near(n) && !abort.signal.aborted) failed(e,n);
      } finally {
        if(pending.get(n)===abort) pending.delete(n);
      }
    }
    function move(n) {
      if(closed) return;
      n=Math.min(last,Math.max(0,n));
      const prev=focus;
      focus=n;
      for(const p of pages.keys()) if(!near(p)) pages.delete(p);
      for(const [p,request] of pending) if(!near(p)) {request.abort();pending.delete(p);}
      if(prev!==n)changed();
      return Promise.all([fetchPage(n),fetchPage(n-1),fetchPage(n+1)]);
    }
    return {
      move, retry:fetchPage, pages, focus:()=>focus, last,
      close() {
        closed=true;
        for(const p of pending.values())p.abort();
        pending.clear();
        pages.clear();
      },
    };
  }

  function close() {
    current?.close();
    current=null;
  }
  function anchor() {
    return current?.anchor() || null;
  }

  function open(model, row, update, empty) {
    close();
    const vp=$("#viewport"), feed=$("#stream");
    const {filters, total, position}=model;
    let stopped=false, busyFrame=0, refreshing=false, lastId=null;
    const first={...model}, pool=windowFor(first,
      (offset, signal)=>api(path(model.day,filters,{offset}),undefined,signal), paint, failure);
    const slots=new Map();
    const avg = 54;
    const estimate = n=>Math.max(0,Math.min(size,total-n*size))*avg;
    feed.innerHTML=total ? '<div id="before-pages"></div><div id="batches"></div><div id="after-pages"></div>' : empty;
    const container=$("#batches");
    function failure(err,n) {
      if(stopped || data!==model)return;
      if(!err) {
        if(!refreshing){
          refreshing=true;
          load(model.day,{quiet:true}).finally(()=>{refreshing=false;});
        }
        return;
      }
      const slot=slots.get(n);
      if(slot && !slot.ready)slot.node.innerHTML='<button class="again" data-reader-retry="'+n+'">接续失败，点击重试</button>';
    }
    const offset=el=>el.getBoundingClientRect().top - vp.getBoundingClientRect().top;
    function locate() {
      if(!container)return null;
      const lines=container.querySelectorAll(".utter");
      let left=0,right=lines.length;
      const top=vp.getBoundingClientRect().top;
      while(left<right) {
        const mid=(left+right)>>1;
        if(lines[mid].getBoundingClientRect().bottom<=top)left=mid+1;
        else right=mid;
      }
      const node=lines[left];
      if(!node || offset(node)>45) return null;
      return {line:Number(node.dataset.row),top:offset(node),index:Number(node.dataset.j)};
    }
    function restore(a) {
      const node=a && document.getElementById("line-"+a.line);
      if(!node) return false;
      vp.scrollTop+=offset(node)-a.top;
      return true;
    }
    function unique(parts,key){
      return [...new Map(parts.flatMap(p=>p[key]||[]).map(item=>[item.id,item])).values()];
    }
    function paint(){
      if(stopped || data!==model)return;
      const here=locate(), focus=pool.focus();
      const low=Math.max(0,focus-1),high=Math.min(pool.last,focus+1);
      const loaded=[...pool.pages.keys()].sort((a,b)=>a-b);
      const parts=loaded.map(n=>pool.pages.get(n));
      Object.assign(vp.dataset,{
        batch:String(size),page:String(focus),loaded:loaded.join(","),
        lengths:parts.map(p=>p.lines.length).join(",")
      });
      model.lines=parts.flatMap(p=>p.lines);
      model.recordings=unique(parts,"recordings");
      model.clips=unique(parts,"clips").concat(model.unlisted_clips||[]);
      if(!container) return;
      for(const [p,slot] of slots) if(p<low||p>high) {slot.node.remove();slots.delete(p);}
      $("#before-pages").style.height=low*size*avg+"px";
      $("#after-pages").style.height=Math.max(0,total-(high+1)*size)*avg+"px";
      for(let p=low;p<=high;p++){
        if(!slots.has(p)){
          const node=document.createElement("div");
          node.className="batch";
          node.dataset.batch=p;
          const next=[...container.children].find(el=>Number(el.dataset.batch)>p);
          container.insertBefore(node,next||null);
          slots.set(p,{node,ready:false});
        }
        const slot=slots.get(p), part=pool.pages.get(p);
        if(!slot.ready && part){
          slot.node.style.height="";
          slot.node.innerHTML=part.lines.map((line,j)=>row(line,part.offset+j,total)).join("");
          slot.ready=true;
        }else if(!part && !slot.node.firstChild) {
          slot.node.style.height=estimate(p)+"px";
          slot.node.innerHTML='<small class="batch-loading">正在接续对话…</small>';
        }
      }
      restore(here);
      syncPlayer();
      tick();
    }

    function read(){
      busyFrame=0;
      if(stopped || !total || data!==model)return;
      const a=locate();
      if(a && lastId!==a.line) {
        const line=model.lines.find(l=>l.id===a.line);
        if(line) {lastId=a.line;update(line);}
      }
      const tail=vp.scrollTop+vp.clientHeight>=vp.scrollHeight-2;
      const pane=container.getBoundingClientRect(),top=vp.getBoundingClientRect().top;
      let active;
      if(tail) active=pool.last;
      else if(a) active=Math.floor(a.index/size);
      else if(top>=pane.top && top<=pane.bottom){
        for(const [n,{node}] of slots){
          const rect=node.getBoundingClientRect();
          if(rect.top<=top+1 && rect.bottom>top+1){active=n;break;}
        }
      }else {
        const before=top<pane.top;
        const gap=before?vp.scrollTop:total*avg-vp.scrollHeight+vp.scrollTop;
        active=Math.floor(gap/(size*avg));
      }
      if(active!=null && active!==pool.focus())pool.move(active);
    }
    function tick(){if(!busyFrame)busyFrame=requestAnimationFrame(read);}
    vp.addEventListener("scroll",tick,{passive:true});
    current={
      anchor:locate,retry:pool.retry,
      close(){
        stopped=true;
        pool.close();
        vp.removeEventListener("scroll",tick);
        if(busyFrame)cancelAnimationFrame(busyFrame);
      }
    };
    paint();
    if(position.last)vp.scrollTop=vp.scrollHeight;
    else if(!restore(position.anchor)){
      const target=model.target_line && document.getElementById("line-"+model.target_line);
      if(target){
        vp.scrollTop+=offset(target)-vp.clientHeight*.22;
        if(position.line || position.at!=null)target.classList.add("located");
      }else vp.scrollTop=Math.max(0,pool.focus()*size*avg);
    }
    pool.move(pool.focus());
  }
  return {path,open,close,anchor,windowFor,retry:n=>current?.retry(n)};
})();
