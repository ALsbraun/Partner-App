"""Erzeugt app/static/index.html aus dem Prototyp-Template (einmalige Entwicklungshilfe).

Der Container braucht dieses Skript nicht; es dokumentiert nur, wie index.html entstanden ist.
Aufruf: python3 tools/build_frontend.py frontend-src/template.html frontend-src app/static/index.html
"""
import re
import sys

src, imgdir, dst = sys.argv[1:4]
s = open(src, encoding="utf-8").read()


def rep(a, b):
    global s
    assert a in s, a[:80]
    s = s.replace(a, b, 1)


def cut_const(name):
    """Entfernt 'const NAME=...;' (stringbewusste Klammerzaehlung)."""
    global s
    i = s.index(f"const {name}=")
    j = i + len(f"const {name}=")
    depth, k, ins = 0, j, None
    while k < len(s):
        c = s[k]
        if ins:
            if c == "\\":
                k += 1
            elif c == ins:
                ins = None
        elif c in "\"'`":
            ins = c
        elif c in "[{(":
            depth += 1
        elif c in "]})":
            depth -= 1
            if depth == 0:
                k += 1
                break
        k += 1
    while s[k] in ";\n":
        k += 1
    s = s[:i] + s[k:]


# 1. Demo-Leiste entfernen
s = re.sub(r'  <div class="demo" id="demo">.*?</div>\n(?=  <header)', '', s, flags=re.S)
rep('''  document.getElementById("clockLabel").textContent=f(S.min);
  document.getElementById("clock").value=S.min;
  document.querySelectorAll("#demo .daybtn").forEach(b=>b.setAttribute("aria-pressed",String(+b.dataset.v===S.day)));
''', '')
rep('  if(e.target.id==="clock"){S.min=+e.target.value;render()}\n', '')

# 2. Inhalte kommen vom Server
for n in ("AG", "TALKS", "MENU", "INFO", "WX", "PEOPLE"):
    cut_const(n)
s = re.sub(r'/\* Agenda per website.*?\*/\n', '', s)
s = re.sub(r'/\* Menu: lunches.*?\*/\n', '', s)
s = re.sub(r'/\* Weather: example.*?\*/\n', '', s)

# 3. Zustand, API, Uhr
a = s.index('const S={tab:"home"')
b = s.index('function groupSel')
state = r'''let AG=[],TALKS=[],MENU=[],INFO=[],WX=[];
const EVENT_DAYS=["2027-01-26","2027-01-27"];
const S={tab:"home",day:1,min:0,phase:"pre",mine:false,panel:null,open:null,
  me:{name:"",company:"",role:"",listed:false},sel:{},qs:[],ann:[],chat:[],dir:null,rev:"",
  fb:{stars:0,sent:false},askMode:"speakers",err:""};
async function api(method,url,body){
  const o={method,headers:{"X-Requested-With":"fetch"}};
  if(body!==undefined){o.body=JSON.stringify(body);o.headers["Content-Type"]="application/json"}
  const r=await fetch(url,o);
  if(r.status===401){location.reload();throw new Error("login")}
  let d=null;try{d=await r.json()}catch(e){}
  if(!r.ok)throw new Error((d&&d.error)||r.status);
  return d;
}
const tm=iso=>{try{return new Date(iso).toLocaleTimeString("en-GB",{timeZone:"Europe/Zurich",hour:"2-digit",minute:"2-digit"})}catch(e){return ""}};
const dy=iso=>{try{return new Date(iso).toLocaleDateString("en-GB",{timeZone:"Europe/Zurich",weekday:"short"})}catch(e){return ""}};
function applyLive(d){
  S.ann=d.announcements.map(a=>({id:a.id,t:a.text,at:`Event team, ${dy(a.created)} ${tm(a.created)}`}));
  S.qs=d.questions;
  S.chat=d.chat.map(c=>({me:!c.from_team,t:c.text,at:(c.from_team?"Event team":"You")+", "+tm(c.created)}));
}
function setContent(c){AG=c.agenda;TALKS=c.talks;MENU=c.menu;INFO=c.info;WX=c.weather;
  S.sel=Object.fromEntries(AG.filter(x=>x.type==="group").map(x=>[x.group,new Set()]))}
function zurichNow(){
  const h=(location.hash.match(/t=(\d{4}-\d{2}-\d{2})T(\d{2}):(\d{2})/)||[]);
  if(h.length)return {d:h[1],min:+h[2]*60+ +h[3]};
  const p=Object.fromEntries(new Intl.DateTimeFormat("en-CA",{timeZone:"Europe/Zurich",year:"numeric",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",hourCycle:"h23"}).formatToParts(new Date()).map(x=>[x.type,x.value]));
  return {d:`${p.year}-${p.month}-${p.day}`,min:+p.hour*60+ +p.minute};
}
function setClock(){
  const n=zurichNow(),[d1,d2]=EVENT_DAYS;
  if(n.d<d1){S.phase="pre";S.day=1;S.min=0}
  else if(n.d===d1){S.phase="live";S.day=1;S.min=n.min}
  else if(n.d===d2){S.phase="live";S.day=2;S.min=n.min}
  else{S.phase="post";S.day=2;S.min=1440}
}

'''
s = s[:a] + state + s[b:]
rep('function groupSel(it){return S.sel[it.group]}', 'function groupSel(it){return S.sel[it.group]||new Set()}')
rep('function until(n){const d=n-S.min;', 'function until(n){if(S.phase!=="live")return "";const d=n-S.min;')

# 4. Home
rep('<b>Welcome, Anna Example</b><span>Example Partner AG</span>', '<b>Welcome, ${esc(S.me.name)}</b><span>${esc(S.me.company||"Airlock Partner Event 2027")}</span>')
rep('''  <section class="card" aria-labelledby="nowH"><div class="eyebrow" id="nowH">Now · ${DAYN[S.day]} ${f(S.min)}</div>
    <div style="display:flex;flex-direction:column;gap:10px;margin-top:8px">${now.length?now.map(itemLine).join(""):'<div class="muted">Nothing scheduled right now.</div>'}</div></section>
  <section class="card" aria-labelledby="nextH"><div class="eyebrow" id="nextH">Up next${next[0]?" · "+until(next[0].s):""}</div>
    <div style="margin-top:8px">${next[0]?itemLine(next[0]):'<div class="muted">Nothing more planned for today.</div>'}</div></section>''',
    '''  ${S.phase==="live"?`<section class="card" aria-labelledby="nowH"><div class="eyebrow" id="nowH">Now · ${DAYN[S.day]} ${f(S.min)}</div>
    <div style="display:flex;flex-direction:column;gap:10px;margin-top:8px">${now.length?now.map(itemLine).join(""):'<div class="muted">Nothing scheduled right now.</div>'}</div></section>
  <section class="card" aria-labelledby="nextH"><div class="eyebrow" id="nextH">Up next${next[0]?" · "+until(next[0].s):""}</div>
    <div style="margin-top:8px">${next[0]?itemLine(next[0]):'<div class="muted">Nothing more planned for today.</div>'}</div></section>`:S.phase==="pre"?`<section class="card"><div class="eyebrow">Save the date</div><div style="margin-top:8px"><b>Tuesday, January 26, 2027</b><div class="muted">Shuttle from Zurich main station at 08:00. The program starts at 11:00 at Stoos Lodge.</div></div></section>`:`<section class="card"><b>Thank you for joining us.</b><div class="muted" style="margin-top:4px">The Partner Event 2027 is over. Feedback is welcome under More.</div></section>`}''')
rep('<section aria-labelledby="annH">', '${S.ann.length?`<section aria-labelledby="annH">')
rep('''</div></section>
  <div class="tiles">''', '''</div></section>`:""}
  <div class="tiles">''')
rep('Messages from the event team', 'Messages from the event team')
rep('<span class="muted">Speakers and event team</span>', '<span class="muted">Speakers and event team</span>')

# 5. Now-Ansicht
rep('<p class="muted" style="margin:0">${DAYN[S.day]}, ${f(S.min)} (demo time)</p>',
    '<p class="muted" style="margin:0">${S.phase==="live"?DAYN[S.day]+", "+f(S.min):S.phase==="pre"?"The event has not started yet. First day: Tuesday, January 26.":"The event is over."}</p>')
rep('<section class="card"><span class="pill live">Happening now</span>', '${S.phase!=="live"?"":`<section class="card"><span class="pill live">Happening now</span>')
i = s.index('Happening now')
j = s.index('</section>', i) + len('</section>')
s = s[:j] + '`}' + s[j:]
rep('${i===0?"Next, ":""}${until(it.s)}', '${i===0&&S.phase==="live"?"Next, ":""}${until(it.s)}')
rep('<div class="eyebrow" style="margin-bottom:8px">Coming up</div>', '<div class="eyebrow" style="margin-bottom:8px">${S.phase==="live"?"Coming up":S.phase==="pre"?"First on the program":"Program"}</div>')

# 6. Wetter
a = s.index('function wxCard')
b = s.index('function viewHome')
s = s[:a] + '''function wxCard(day,compact){
  const w=WX.find(x=>x.day===day);
  if(!w)return compact?"":`<section class="card"><div class="eyebrow">Weather · ${DAYN[day]}</div><p class="muted" style="margin:6px 0 0">The forecast will be added a few days before the event.</p></section>`;
  return `<section class="card" aria-labelledby="wxH${compact?"c":""}"><div class="eyebrow" id="wxH${compact?"c":""}">Weather · ${DAYN[day]}</div>
  <div class="list" style="margin-top:6px">${w.rows.map(r=>`<div class="li row" style="align-items:center;justify-content:space-between"><div><b>${esc(r.p)}</b> <span class="muted">${esc(r.w)}</span><div class="muted">${esc(r.c)} · wind ${esc(r.wind)}</div></div><div style="font-size:22px;font-weight:700">${esc(r.t)}</div></div>`).join("")}</div></section>`;
}
''' + s[b:]
rep('return back+`<h2>Weather</h2>`+wxCard(1,false)+wxCard(2,false);',
    'return back+`<h2>Weather</h2>`+wxCard(1,false)+wxCard(2,false)+`<a class="btn" style="text-align:center;text-decoration:none" href="https://www.google.com/search?q=Wetter+Stoos" target="_blank" rel="noopener">Current forecast for Stoos</a>`;')

# 7. Chat und Fragen
a = s.index('function viewChat')
b = s.index('function viewAsk')
s = s[:a] + '''function viewChat(){
  return `<h2>Chat with the event team</h2>
  <p class="muted" style="margin:0">Only you and the event team can see this conversation. We usually answer within a few minutes.</p>
  <div class="card" style="display:flex;flex-direction:column;gap:8px" id="chatbox">${S.chat.length?S.chat.map(c=>`<div class="bub ${c.me?"me":""}"><div>${esc(c.t)}</div><div class="muted" style="font-size:12px">${esc(c.at)}</div></div>`).join(""):'<div class="muted">No messages yet. Ask us anything about logistics, such as shuttle, rooms or schedule.</div>'}</div>
  <form id="cform" style="display:flex;gap:8px"><input type="text" id="ctxt" placeholder="Message to the event team" maxlength="500" aria-label="Message" required><button class="btn" type="submit">Send</button></form>`;
}
''' + s[b:]
rep('<label style="display:flex;gap:8px;align-items:center;font-size:14px"><input type="checkbox" id="qanon"> Ask anonymously</label>',
    '<label style="display:flex;gap:8px;align-items:center;font-size:14px"><input type="checkbox" id="qanon"> Ask anonymously (other guests will not see your name)</label>')
rep('<div class="muted">${esc(q.who)}</div></div></div>`', '<div class="muted">${esc(q.who)}${q.own?` · <a href="#" data-act="delq" data-q="${q.id}">Delete</a>`:""}</div></div></div>`')
rep('const sid=S.askSid||"a2";', 'const sid=S.askSid||(TALKS[0]||[""])[0];')

# 8. More: Verzeichnis, Feedback, Admin-Vorschau
rep('["people","Participant directory","people"],', '["people","Participant directory","people"],')
rep(',["admin","Event team (preview)","admin"]', '')
a = s.index('  if(p==="people"){')
b = s.index('  if(p==="floor")')
s = s[:a] + '''  if(p==="people"){const q=(S.pq||"").toLowerCase();const l=(S.dir||[]).filter(x=>[x.name,x.company,x.role].join(" ").toLowerCase().includes(q));
    return back+`<h2>Participant directory</h2><p class="muted" style="margin:0">Only people who agreed to be listed.</p>
    <label style="display:flex;gap:8px;align-items:center;font-size:14px"><input type="checkbox" data-act="listme" ${S.me.listed?"checked":""}> Show me in the directory (name, company, role)</label>
    <input type="search" id="pq" placeholder="Search by name or company" value="${esc(S.pq||"")}" data-act="pq" aria-label="Search"><div class="card list">${S.dir===null?'<div class="muted">Loading…</div>':l.map(x=>`<div class="li row" style="align-items:center"><div class="avatar">${esc((x.name||"?")[0])}</div><div><b>${esc(x.name)}</b><div class="muted">${esc([x.company,x.role].filter(Boolean).join(" · "))}</div></div></div>`).join("")||'<div class="muted">No results.</div>'}</div>`}
''' + s[b:]
a = s.index('  if(p==="admin")')
b = s.index('\n}\n\nfunction render')
s = s[:a].rstrip('\n') + s[b:]
rep('We received your feedback. (Prototype: nothing is saved)', 'We received your feedback.')

# 9. Handler komplett neu
a = s.index('document.addEventListener("click"')
b = s.index('</script>')
handlers = r'''const busy=()=>{const a=document.activeElement;return a&&/INPUT|TEXTAREA|SELECT/.test(a.tagName)};
const toBottom=()=>{const mn=document.getElementById("main");mn.scrollTop=mn.scrollHeight};
async function refreshLive(force){
  try{
    const d=await api("GET","/api/live");
    const before=JSON.stringify([S.ann,S.qs,S.chat]);
    applyLive(d);
    let changed=before!==JSON.stringify([S.ann,S.qs,S.chat]);
    if(d.content_rev!==S.rev){const c=await api("GET","/api/content");S.rev=c.content_rev;const sel=S.sel;setContent(c.content);for(const k in sel)if(S.sel[k])S.sel[k]=sel[k];changed=true}
    if(changed&&(force||!busy())){render();if(S.tab==="ask"&&S.askMode==="chat")toBottom()}
    else if(changed&&S.tab==="ask"&&S.askMode==="chat"){
      const box=document.getElementById("chatbox");
      if(box){box.innerHTML=S.chat.length?S.chat.map(c=>`<div class="bub ${c.me?"me":""}"><div>${esc(c.t)}</div><div class="muted" style="font-size:12px">${esc(c.at)}</div></div>`).join(""):"";toBottom()}}
  }catch(e){}
}
async function openDirectory(){try{S.dir=await api("GET","/api/directory");if(S.panel==="people"&&!busy())render()}catch(e){}}
document.addEventListener("click",async e=>{
  const t=e.target.closest("[data-act]");if(!t||t.tagName==="INPUT")return;
  const a=t.dataset.act,v=t.dataset.v;
  if(a==="delq")e.preventDefault();
  if(a==="tab"){S.tab=v;S.panel=null;render();toTop()}
  else if(a==="go"){const [tab,pan]=v.split(":");S.tab=tab;S.panel=pan||null;render();toTop();if(pan==="people")openDirectory()}
  else if(a==="day"){S.day=+v;render()}
  else if(a==="mine"){S.mine=v==="1";render()}
  else if(a==="opt"){const it=AG.find(x=>x.group===t.dataset.g),sel=S.sel[it.group],o=t.dataset.o;
    const prev=[...sel];
    if(sel.has(o))sel.delete(o);else{if(it.multi===1)sel.clear();if(sel.size<it.multi)sel.add(o)}
    render();
    try{await api("PUT","/api/selection",{group:it.group,options:[...sel]})}
    catch(err){S.sel[it.group]=new Set(prev);render();alert("Your choice could not be saved. Please check your connection and try again.")}}
  else if(a==="vote"){try{await api("POST",`/api/questions/${t.dataset.q}/vote`);await refreshLive(true)}catch(err){}}
  else if(a==="delq"){if(confirm("Delete your question?")){try{await api("DELETE","/api/questions/"+t.dataset.q);await refreshLive(true)}catch(err){}}}
  else if(a==="panel"){S.panel=v||null;S.open=null;render();toTop();if(v==="people")openDirectory()}
  else if(a==="open"){S.open=S.open===+v?null:+v;render()}
  else if(a==="amode"){S.askMode=v;render();if(v==="chat")toBottom()}
  else if(a==="star"){const el=document.getElementById("fbt");if(el)S.fb.txt=el.value;S.fb.stars=+v;render()}
});
document.addEventListener("input",e=>{
  if(e.target.id==="pq"){S.pq=e.target.value;const pos=e.target.selectionStart;render();const i=document.getElementById("pq");i.focus();i.setSelectionRange(pos,pos)}
});
document.addEventListener("change",async e=>{
  if(e.target.id==="sess"){S.askSid=e.target.value;render()}
  if(e.target.dataset&&e.target.dataset.act==="listme"){const on=e.target.checked;S.me.listed=on;try{await api("PUT","/api/me",{listed:on});await openDirectory()}catch(err){S.me.listed=!on;render()}}
});
document.addEventListener("submit",async e=>{
  e.preventDefault();
  try{
    if(e.target.id==="qform"){const txt=document.getElementById("qtxt").value.trim();if(!txt)return;
      await api("POST","/api/questions",{session_id:S.askSid||TALKS[0][0],text:txt,anonymous:document.getElementById("qanon").checked});
      await refreshLive(true)}
    if(e.target.id==="cform"){const inp=document.getElementById("ctxt"),txt=inp.value.trim();if(!txt)return;
      await api("POST","/api/chat",{text:txt});await refreshLive(true);toBottom();const n=document.getElementById("ctxt");if(n)n.focus()}
    if(e.target.id==="fbform"){const t=document.getElementById("fbt").value.trim();
      await api("POST","/api/feedback",{stars:S.fb.stars,text:t});S.fb.sent=true;render()}
  }catch(err){alert(err.message==="rate_limited"?"Too many messages in a short time. Please wait a moment.":"This could not be sent. Please try again.")}
});
(async function start(){
  try{
    const d=await api("GET","/api/bootstrap");
    S.me=d.me;S.rev=d.content_rev;setContent(d.content);
    for(const k in d.selections)if(S.sel[k])S.sel[k]=new Set(d.selections[k]);
    applyLive(d);
  }catch(e){document.getElementById("main").textContent="The app could not be loaded. Please reload.";return}
  setClock();render();
  setInterval(()=>{const o=S.min+"/"+S.day+"/"+S.phase;setClock();if(o!==S.min+"/"+S.day+"/"+S.phase&&!busy())render()},60000);
  setInterval(()=>{if(!document.hidden)refreshLive(false)},10000);
  document.addEventListener("visibilitychange",()=>{if(!document.hidden)refreshLive(false)});
})();
'''
s = s[:a] + handlers + s[b:]

rep('<title>Airlock Partner-Event App</title>', '<title>Airlock Partner-Event 2027</title>')

# 10. Bilder einbetten
for k, f in (("{{HERO}}", "hero.b64"), ("{{BADGE}}", "badge.b64"), ("{{FLOOR}}", "floor.b64")):
    s = s.replace(k, open(f"{imgdir}/{f}").read().strip())
open(dst, "w", encoding="utf-8").write(s)
print("ok", len(s))
