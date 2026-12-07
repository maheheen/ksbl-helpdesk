const chat = document.getElementById("chat");
const form = document.getElementById("form");
const input = document.getElementById("input");
const send = document.getElementById("send");
const chipsEl = document.getElementById("chips");
let history = [];
let convId = null;
let user = null;

const QUESTIONS = {
  all: ["What are the fees per credit hour?", "When is the last date to apply for Spring 2027?", "Which undergraduate programs does KSBL offer?",
        "What scholarships are available?", "Where is KSBL located?"],
  admissions: ["What is the admission schedule for Spring 2027?", "What is KUAT and who needs to take it?", "How long are KUAT scores valid?",
               "What is the KMAT test?", "Can I get exemption from KUAT with an SAT score?"],
  fees: ["What is the application fee?", "What is the admission fee for fresh students?", "What is the per credit hour fee for graduate programs?",
         "What merit scholarships does KSBL offer?", "How can I pay my fees?"],
  programs: ["What programs does KSBL offer?", "Tell me about the BS Artificial Intelligence program", "What is the BS Computer Science program about?",
             "Tell me about the MS Business Analytics program", "What executive education programs are available?"],
  campus: ["What facilities are on the KSBL campus?", "What does the Wellness Centre offer?", "Are counselling sessions confidential?",
           "What societies and clubs are there?", "Tell me about KSBL student achievements"],
  policies: ["What is the attendance policy?", "How do I contact the admissions office?", "What are the office hours?",
             "What is the KSBL code of conduct about?", "When does the Fall 2026 semester start?"],
};

function esc(s){return String(s).replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]))}
// links to sources: only real web addresses (never javascript: or data: links)
function safeUrl(u){ return /^https?:\/\//i.test(u||"") ? u : "#"; }

// Minimal, safe markdown: escape first, then **bold**, bullets, paragraphs, [n] citations.
function render(text, sources, refs){
  // models sometimes write [1](https://...) or *italic* / footnote asterisks: normalise first
  text = text.replace(/\[(\d+)\]\((?:https?:\/\/)[^)\s]*\)/g,"[$1]").replace(/\*(?=\d)/g,"");
  let h = esc(text);
  h = h.replace(/\*\*(.+?)\*\*/g,"<b>$1</b>");
  h = h.replace(/^\s*\*(?!\s)(.+?)\*\s*$/gm,"<i>$1</i>");
  h = h.replace(/\[(\d+)\]/g,(m,n)=>{
    const si = refs && refs[n]; if(!si || !sources[si-1]) return "";
    return `<sup><a href="${esc(safeUrl(sources[si-1].url))}" target="_blank" rel="noopener" title="${esc(sources[si-1].title)}">${si}</a></sup>`;
  });
  h = h.replace(/(<sup>(?:(?!<\/sup>).)*<\/sup>)(?:\1)+/g,"$1");
  const out=[]; let list=false;
  for(const line of h.split("\n")){
    const li = line.match(/^\s*[\*\-•]\s+(.*)/);
    if(li){ if(!list){out.push("<ul>");list=true} out.push("<li>"+li[1]+"</li>"); }
    else { if(list){out.push("</ul>");list=false} if(line.trim()) out.push("<p>"+line+"</p>"); }
  }
  if(list) out.push("</ul>");
  return out.join("");
}

function addMsg(role, html, extra){
  const d = document.createElement("div"); d.className = "msg "+role;
  d.innerHTML = (role==="bot"?'<div class="avatar"><img src="/static/img/ksbl-logo.png" alt="KSBL"></div>':"") + `<div class="bubble">${html}</div>`;
  chat.appendChild(d);
  if(extra) d.querySelector(".bubble").appendChild(extra);
  // long answers: show the start of the new message, not the end
  chat.scrollTop = role==="bot" ? Math.max(0, d.offsetTop - 12) : chat.scrollHeight;
  return d;
}

function setChips(cat){
  chipsEl.innerHTML = "";
  (QUESTIONS[cat]||QUESTIONS.all).forEach(q=>{
    const b=document.createElement("button"); b.className="chip"; b.type="button"; b.textContent=q;
    b.onclick=()=>ask(q); chipsEl.appendChild(b);
  });
}

document.querySelectorAll(".tab").forEach(t=>t.onclick=()=>{
  document.querySelectorAll(".tab").forEach(x=>x.classList.remove("active"));
  t.classList.add("active"); setChips(t.dataset.cat);
});

function extras(data){
  const wrap=document.createElement("div");
  if(data.sources && data.sources.length){
    const s=document.createElement("div"); s.className="sources";
    s.innerHTML="<b>Sources</b>"+data.sources.map((x,i)=>
      `<a href="${esc(safeUrl(x.url))}" target="_blank" rel="noopener">${i+1}. ${esc(x.title)} <small>· ${esc(x.category)}</small></a>`).join("");
    wrap.appendChild(s);
  }
  const fb=document.createElement("div"); fb.className="fb";
  fb.innerHTML='Was this helpful? <button data-v="1" aria-label="Helpful">👍</button><button data-v="-1" aria-label="Not helpful">👎</button>';
  fb.querySelectorAll("button").forEach(b=>b.onclick=async()=>{
    fb.querySelectorAll("button").forEach(x=>x.classList.remove("on")); b.classList.add("on");
    fetch("/api/feedback",{method:"POST",headers:{"Content-Type":"application/json"},
      body:JSON.stringify({chat_id:data.chat_id,value:+b.dataset.v,vote_token:data.vote_token||null})});
  });
  wrap.appendChild(fb);
  return wrap;
}

async function ask(q){
  q=q.trim(); if(!q) return;
  addMsg("user", esc(q)); input.value=""; send.disabled=true;
  const typing = addMsg("bot",'<span class="typing"><span></span><span></span><span></span></span>');
  try{
    const r = await fetch("/api/chat",{method:"POST",headers:{"Content-Type":"application/json"},
      body:JSON.stringify({message:q,history:history.slice(-6),conversation_id:convId})});
    const data = await r.json();
    typing.remove();
    if(!r.ok){ addMsg("bot", esc(data.detail||"Something went wrong. Please try again.")); }
    else{
      addMsg("bot", render(data.answer,data.sources,data.refs), extras(data));
      history.push({role:"user",content:q},{role:"assistant",content:data.answer});
      if(data.conversation_id){ const isNew = convId!==data.conversation_id; convId = data.conversation_id; if(isNew) refreshHistory(); else markActive(); }
    }
  }catch(e){ typing.remove(); addMsg("bot","I couldn't reach the server. Please check that it is running and try again."); }
  send.disabled=false; input.focus();
}

form.addEventListener("submit",e=>{e.preventDefault();ask(input.value)});

function welcome(){
  addMsg("bot", "<p><b>Assalam-o-Alaikum!</b> Welcome to the KSBL Student Helpdesk.</p><p>Ask me about admissions, fees and scholarships, programs, campus life or university policies. Pick a suggestion above or type your own question.</p>");
}
function newChat(){ chat.innerHTML=""; history=[]; convId=null; welcome(); markActive(); if(isMobile()) setSidebar(false); }
welcome();
setChips("all");

// ---- light / dark theme ----
const themeBtn = document.getElementById("themeToggle");
function applyTheme(t){
  document.documentElement.dataset.theme = t;
  themeBtn.setAttribute("aria-label", t==="dark" ? "Switch to light theme" : "Switch to dark theme");
  try{ localStorage.setItem("ksbl-theme", t); }catch(e){}
}
applyTheme(document.documentElement.dataset.theme || "light");
themeBtn.addEventListener("click", ()=>applyTheme(document.documentElement.dataset.theme==="dark" ? "light" : "dark"));


// ---- accounts: guest or email sign-in, saved history ----
const $ = id => document.getElementById(id);
const modal=$("authModal"), authForm=$("authForm"), authErr=$("authErr"), authSubmit=$("authSubmit");
let authMode="login";

async function api(path, opts={}){
  const r = await fetch(path, Object.assign({headers:{"Content-Type":"application/json"}}, opts));
  let data = {}; try{ data = await r.json(); }catch(e){}
  if(!r.ok) throw new Error(data.detail || "Something went wrong. Please try again.");
  return data;
}

// The Admin dashboard link exists in the page only for admins and owners. (The server refuses /admin to
// everyone else anyway; this just keeps the menu clean.)
function adminLink(show){
  const old=$("menuAdmin"); if(old) old.remove();
  if(!show) return;
  const a=document.createElement("a"); a.href="/admin"; a.id="menuAdmin"; a.className="acct-admin"; a.textContent="Admin dashboard";
  $("menuHistory").after(a);
}

function paintUser(){
  const btn=$("acctBtn");
  if(user){
    btn.innerHTML='<span class="dot">'+esc(user.email[0].toUpperCase())+'</span>Account';
    $("acctEmail").textContent=user.email;
    adminLink(user.role==="admin" || user.role==="owner");
    $("who").innerHTML='Signed in as <b>'+esc(user.email)+'</b> · your chats are saved';
  }else{
    btn.textContent="Sign in"; adminLink(false);
    $("who").innerHTML='Chatting as <b>guest</b> · history is not saved. <a href="#" id="whoSignin">Sign in</a> to keep your chats.';
    const l=$("whoSignin"); if(l) l.onclick=e=>{e.preventDefault();openModal()};
  }
  $("acctMenu").hidden=true;
  if(typeof refreshHistory==="function") refreshHistory();
}

function setMode(m){
  authMode=m; authErr.textContent="";
  document.querySelectorAll(".auth-tabs button").forEach(b=>b.classList.toggle("on",b.dataset.mode===m));
  authSubmit.textContent = m==="login" ? "Sign in" : "Create account";
  $("authPass").autocomplete = m==="login" ? "current-password" : "new-password";
  $("forgotLink").hidden = m!=="login";
}
function resetEye(){ const i=$("authPass"); i.type="password"; $("pwEye").classList.remove("show"); }
function openModal(){ showPane("signin"); setMode("login"); modal.hidden=false; setTimeout(()=>$("authEmail").focus(),50); }
function closeModal(){ modal.hidden=true; resetEye(); try{ if(!user) sessionStorage.setItem("ksbl-guest","1"); }catch(e){} }
document.querySelectorAll(".auth-tabs button").forEach(b=>b.onclick=()=>setMode(b.dataset.mode));
$("guestBtn").onclick=closeModal; $("authClose").onclick=closeModal;
modal.addEventListener("mousedown",e=>{ if(e.target===modal) closeModal(); });
document.addEventListener("keydown",e=>{ if(e.key==="Escape"){ if(!modal.hidden) closeModal(); $("acctMenu").hidden=true; if(isMobile()) setSidebar(false); }});

authForm.addEventListener("submit", async e=>{
  e.preventDefault(); authErr.textContent="";
  const email=$("authEmail").value.trim(), password=$("authPass").value;
  if(!email||!password){ authErr.textContent="Please enter your email and password."; return; }
  authSubmit.disabled=true;
  try{
    const d = await api("/api/auth/"+authMode,{method:"POST",body:JSON.stringify({email,password})});
    user={email:d.email, role:d.role}; $("authPass").value=""; resetEye(); modal.hidden=true; paintUser(); newChat();
  }catch(err){ authErr.textContent=err.message; }
  authSubmit.disabled=false;
});

// ---- forgotten password: email link (students), recovery code (owners), reset link (students and admins) ----
let resetToken = null;
const PANES = {signin:"Welcome to the KSBL Helpdesk", forgot:"Forgot your password?", code:"Owner recovery", reset:"Choose a new password"};
function showPane(name){
  $("signinPane").hidden = name!=="signin";
  $("recoverPane").hidden = name==="signin";
  $("forgotForm").hidden = name!=="forgot"; $("codeForm").hidden = name!=="code"; $("resetForm").hidden = name!=="reset";
  $("authTitle").textContent = PANES[name];
  ["forgotMsg","codeMsg","resetMsg","authErr"].forEach(id=>{ $(id).textContent=""; $(id).classList.remove("ok"); });
  const first = {forgot:"forgotEmail", code:"codeEmail", reset:"resetPass"}[name];
  if(first) setTimeout(()=>$(first).focus(),50);
}
function say(id, text, ok){ $(id).textContent=text; $(id).classList.toggle("ok", !!ok); }
async function submitOnce(form, fn){
  const b=form.querySelector("button[type=submit]"); b.disabled=true;
  try{ await fn(); } finally{ b.disabled=false; }
}
$("forgotLink").onclick=e=>{ e.preventDefault(); $("forgotEmail").value=$("authEmail").value.trim(); showPane("forgot"); };
$("codeLink").onclick=e=>{ e.preventDefault(); $("codeEmail").value=$("forgotEmail").value.trim(); showPane("code"); };
$("backToSignin").onclick=e=>{ e.preventDefault(); resetToken=null; showPane("signin"); };

$("forgotForm").addEventListener("submit", e=>{ e.preventDefault(); submitOnce(e.target, async()=>{
  const email=$("forgotEmail").value.trim();
  if(!email) return say("forgotMsg","Please enter your email.");
  try{ const d=await api("/api/auth/forgot",{method:"POST",body:JSON.stringify({email})}); say("forgotMsg", d.message, true); }
  catch(err){ say("forgotMsg", err.message); }
});});

$("codeForm").addEventListener("submit", e=>{ e.preventDefault(); submitOnce(e.target, async()=>{
  const email=$("codeEmail").value.trim(), code=$("codeValue").value.trim(), new_password=$("codePass").value;
  if(!email||!code||!new_password) return say("codeMsg","Please fill in all three fields.");
  try{
    const d=await api("/api/auth/recover",{method:"POST",body:JSON.stringify({email,code,new_password})});
    $("codeValue").value=$("codePass").value=""; showPane("signin"); $("authEmail").value=email; say("authErr", d.message, true);
  }catch(err){ say("codeMsg", err.message); }
});});

$("resetForm").addEventListener("submit", e=>{ e.preventDefault(); submitOnce(e.target, async()=>{
  const p1=$("resetPass").value, p2=$("resetPass2").value;
  if(!p1) return say("resetMsg","Please type a new password.");
  if(p1!==p2) return say("resetMsg","The two passwords do not match.");
  try{
    const d=await api("/api/auth/reset",{method:"POST",body:JSON.stringify({token:resetToken,new_password:p1})});
    resetToken=null; $("resetPass").value=$("resetPass2").value=""; showPane("signin"); say("authErr", d.message, true);
  }catch(err){ say("resetMsg", err.message); }
});});

// A reset link looks like https://site/#reset=TOKEN. The token is after '#', so it never reaches the server in a
// URL or its logs; we take it and remove it from the address bar (and browser history) straight away.
function takeResetToken(){
  const m = location.hash.match(/^#reset=([A-Za-z0-9_-]{20,200})$/);
  if(!m) return false;
  resetToken = m[1];
  window.history.replaceState(null, "", location.pathname + location.search);   // (app.js has its own "history" = chat)
  return true;
}

$("pwEye").onclick=()=>{
  const i=$("authPass"), show=i.type==="password";
  i.type=show?"text":"password";
  $("pwEye").classList.toggle("show",show);
  $("pwEye").setAttribute("aria-label",show?"Hide password":"Show password");
  $("pwEye").title=show?"Hide password":"Show password";
  i.focus();
};

$("acctBtn").onclick=e=>{ e.stopPropagation(); if(!user) return openModal(); $("acctMenu").hidden=!$("acctMenu").hidden; };
document.addEventListener("click",e=>{ if(!$("acct").contains(e.target)) $("acctMenu").hidden=true; });
$("menuLogout").onclick=async()=>{ try{ await api("/api/auth/logout",{method:"POST"}); }catch(e){} user=null; paintUser(); newChat(); };
$("menuHistory").onclick=()=>{ $("acctMenu").hidden=true; setSidebar(true); };
$("newChat").onclick=newChat;
$("sbNew").onclick=newChat;

// ---- history sidebar (like ChatGPT / Claude): always there, collapsible, remembered ----
const shell=$("shell");
function isMobile(){ return window.matchMedia("(max-width:980px)").matches; }
function setSidebar(open){
  shell.classList.toggle("closed",!open);
  $("sbBackdrop").hidden = !(open && isMobile());
  if(!isMobile()){ try{ sessionStorage.setItem("ksbl-sidebar", open?"open":"closed"); }catch(e){} }
}
$("sbClose").onclick=()=>setSidebar(false);
$("sbOpen").onclick=()=>setSidebar(true);
$("sbBackdrop").onclick=()=>setSidebar(false);
(function(){ let st=null; try{ localStorage.removeItem("ksbl-sidebar"); st=sessionStorage.getItem("ksbl-sidebar"); }catch(e){} setSidebar(isMobile()?false:st!=="closed");
  requestAnimationFrame(()=>requestAnimationFrame(()=>shell.classList.remove("no-anim")));  // animate only after the first paint
})();
window.addEventListener("resize",()=>{ if(isMobile()) $("sbBackdrop").hidden=shell.classList.contains("closed"); });

function markActive(){
  document.querySelectorAll(".sb-item").forEach(r=>r.classList.toggle("active", +r.dataset.id===convId));
}
function groupOf(ts){
  const d=new Date(ts*1000), now=new Date(), day=86400000;
  const start=new Date(now.getFullYear(),now.getMonth(),now.getDate()).getTime();
  if(d.getTime()>=start) return "Today";
  if(d.getTime()>=start-day) return "Yesterday";
  if(d.getTime()>=start-7*day) return "Previous 7 days";
  return "Older";
}
async function refreshHistory(){
  const list=$("sbList");
  if(!user){
    list.innerHTML='<div class="sb-empty">You are chatting as a guest, so this chat is not saved.<button type="button" id="sbSignin">Sign in to keep your history</button></div>';
    $("sbSignin").onclick=openModal; return;
  }
  try{
    const d=await api("/api/conversations");
    if(!d.items.length){ list.innerHTML='<div class="sb-empty">No saved chats yet. Ask a question and it will appear here.</div>'; return; }
    list.innerHTML=""; let last="";
    d.items.forEach(c=>{
      const g=groupOf(c.updated);
      if(g!==last){ const h=document.createElement("div"); h.className="sb-group"; h.textContent=g; list.appendChild(h); last=g; }
      const row=document.createElement("div"); row.className="sb-item"; row.dataset.id=c.id;
      row.innerHTML='<button type="button" class="open" title="'+esc(c.title||"Chat")+'">'+esc(c.title||"Chat")+'</button><button type="button" class="del" aria-label="Delete chat" title="Delete">&times;</button>';
      row.querySelector(".open").onclick=()=>loadConversation(c.id);
      row.querySelector(".del").onclick=async()=>{
        if(!confirm("Delete this chat?")) return;
        try{ await api("/api/conversations/"+c.id,{method:"DELETE"}); }catch(e){}
        if(convId===c.id) newChat();
        refreshHistory();
      };
      list.appendChild(row);
    });
    markActive();
  }catch(err){ list.innerHTML='<div class="sb-empty">'+esc(err.message)+'</div>'; }
}

async function loadConversation(id){
  try{
    const d=await api("/api/conversations/"+id);
    chat.innerHTML=""; history=[]; convId=id;
    d.messages.forEach(m=>{
      if(m.role==="user") addMsg("user", esc(m.content));
      else addMsg("bot", render(m.content,m.sources,m.refs), extras(m));
      history.push({role:m.role,content:m.content});
    });
    chat.scrollTop=chat.scrollHeight; markActive(); if(isMobile()) setSidebar(false);
  }catch(err){ addMsg("bot", esc(err.message)); }
}

(async function initAuth(){
  try{ const d=await api("/api/auth/me"); user=d.user; }catch(e){ user=null; }
  paintUser();
  if(takeResetToken()){ modal.hidden=false; showPane("reset"); return; }
  let seen=false; try{ seen=!!sessionStorage.getItem("ksbl-guest"); }catch(e){}
  if(!user && !seen) openModal();
})();
