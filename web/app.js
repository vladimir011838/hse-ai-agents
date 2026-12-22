function replace(container, ...children) {
  container.textContent = "";
  container.append(...children);
}
const el = id => document.getElementById(id);
const form = document.querySelector("form");
let sid, busy = false, token = "";
function node(tag, text, cls) {
  const x = document.createElement(tag);
  x.textContent = text;
  if (cls) x.className = cls;
  return x;
}
function bubble(text, role="agent") {
  const x = node("div", text, "bubble " + role);
  el("thread").append(x);
  el("thread").scrollTop = el("thread").scrollHeight;
  return x;
}
function controls() {
  const locked = busy || Boolean(token);
  el("question").disabled = el("send").disabled = locked;
  el("restart").disabled = busy;
  document.querySelectorAll("#examples button").forEach(b=>b.disabled=locked);
}
function details(r) {
  const box = el("steps");
  const usage = r.tokens === null ? "расход неизвестен" : r.tokens + " ток. LLM";
  replace(box, node("p", r.steps+" шаг. · "+usage+" · "+(r.seconds*1000).toFixed(1)+" мс"));
  for (const e of r.trace) {
    const row = node("details","");
    row.append(node("summary", e.step+" · "+e.tool),
      node("pre", JSON.stringify({args:e.args, result:e.result},null,2)));
    box.append(row);
  }
  if (!r.trace.length) box.append(node("p","Вызовов инструментов не было."));
}
async function request(path, data) {
  if(busy) return;
  busy = true;
  controls();
  const waiting = bubble("Секунду…");
  try {
    const resp = await fetch("/api/"+path, {method:"POST",
      headers:{"Content-Type":"application/json"}, body:JSON.stringify({sid,...data})});
    const r = await resp.json();
    if(!resp.ok) throw Error(r.error);
    waiting.remove();
    token = r.token || "";
    if (path === "new") {
      sid = r.sid;
      replace(el("thread"));
      replace(el("examples"));
      el("mode").textContent = r.mode;
      replace(el("steps"), node("p","Здесь появятся вызовы инструментов."));
      for (const [label, text] of r.examples) {
        const b = node("button",label);
        b.onclick = ()=>send(text);
        el("examples").append(b);
      }
    } else details(r);
    el("account").textContent = r.email || "Email не указан";
    if(path === "confirm"){
      document.querySelectorAll(".ask button").forEach(b=>b.remove());
      bubble(data.approve ? "Подтверждаю" : "Отменить","user");
    }
    const answer = bubble(r.answer, token ? "ask" : "agent");
    if (token) {
      answer.append(node("br",""));
      for (const [label,approve] of [["Подтвердить",true],["Отменить",false]]) {
        const b = node("button",label);
        const id = token;
        b.onclick = ()=>request("confirm",{token:id, approve});
        answer.append(b);
      }
      el("thread").scrollTop = el("thread").scrollHeight;
    }
  } catch(e) {
    waiting.textContent = "Не удалось выполнить запрос. "+e.message;
  } finally {
    busy = false;
    controls();
    if(!token && innerWidth>740) el("question").focus();
  }
}
function send(text) {
  if (!text.trim() || busy || token) return;
  bubble(text.trim(),"user");
  el("question").value="";
  request("chat",{text:text.trim()});
}
form.onsubmit = e=>{e.preventDefault(); send(el("question").value);};
el("question").onkeydown = e=>{
  if(e.key==="Enter" && !e.shiftKey && !e.isComposing){e.preventDefault();send(el("question").value);}
};
el("restart").onclick = ()=>request("new",{});
el("toggle").onclick = ()=>{
  el("trace").hidden=!el("trace").hidden;
  el("toggle").setAttribute("aria-expanded",String(!el("trace").hidden));
};
el("close").onclick = ()=>el("toggle").click();
request("new",{});
