"""PX-9 Father PADMIN web panel and per-Son-Bot configuration builder."""
import os, hmac, hashlib, secrets, threading, time, datetime, html, sqlite3, urllib.request, urllib.parse, json, base64, io, zipfile, shutil, signal
from pathlib import Path
from flask import Flask, request, session, redirect, url_for, render_template_string, abort, send_from_directory
from waitress import serve
import config, database as db, provisioner

app=Flask(__name__)
app.config['MAX_CONTENT_LENGTH']=750*1024*1024  # multi-upload request cap
_LOGIN_ATTEMPTS={}
_BUILDER_ATTEMPTS={}
app.secret_key=os.getenv('FATHER_WEB_SECRET','')
app.config.update(SESSION_COOKIE_HTTPONLY=True,SESSION_COOKIE_SECURE=True,SESSION_COOKIE_SAMESITE='Lax',PERMANENT_SESSION_LIFETIME=datetime.timedelta(minutes=30))

STYLE=r'''<style>
@import url('https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;500;600;700;800&family=Space+Grotesk:wght@500;600;700&display=swap');
:root{--bg:#071b2a;--surface:#102b3b;--line:#245367;--txt:#eafaff;--muted:#91b4c1;--a:#18b99a;--b:#4bd4e8;--good:#45d6a2;--bad:#ff718e;--gold:#f4c56b;--shadow:0 18px 60px #00121f66}
*{box-sizing:border-box}html{scroll-behavior:smooth;scroll-padding-top:84px}body{margin:0;min-height:100vh;background:radial-gradient(ellipse at 8% 0%,#0b897255,transparent 34%),radial-gradient(ellipse at 100% 100%,#1675b855,transparent 38%),linear-gradient(145deg,#061724,#092638 55%,#071b2a);color:var(--txt);font:14px 'DM Sans',system-ui,sans-serif;background-attachment:fixed}
button,input,select,textarea{font:inherit}a{color:var(--b);text-decoration:none}a:hover{color:#fff}h1,h2,h3,.metric{font-family:'Space Grotesk',sans-serif}h1{font-size:20px;margin:0}h2{font-size:18px;margin:0 0 14px}h3{font-size:15px;margin:0 0 12px}
header{position:sticky;top:0;z-index:30;display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;padding:15px 22px;border-bottom:1px solid #2a6475;background:#091e2bea;backdrop-filter:blur(18px);box-shadow:0 8px 28px #00131d55}
header h1{display:flex;align-items:center;gap:10px;letter-spacing:.02em}header h1:before{content:"";width:10px;height:28px;border-radius:8px;background:linear-gradient(#42e6c0,#328fe8);box-shadow:0 0 18px #20d5ad88}
.layout{display:grid;grid-template-columns:238px minmax(0,1fr);min-height:calc(100vh - 66px);max-width:1800px;margin:auto}
nav{position:sticky;top:66px;align-self:start;height:calc(100vh - 66px);overflow:auto;padding:18px 13px;background:#091e2bdc;border-right:1px solid var(--line);backdrop-filter:blur(18px)}
nav:before{content:"BOT CONTROL CENTER";display:block;color:#6e9ba8;font-size:9px;font-weight:900;letter-spacing:.19em;padding:8px 12px 12px}
nav a{display:flex;align-items:center;gap:10px;padding:11px 12px;margin:4px 0;border:1px solid transparent;border-radius:12px;text-decoration:none;color:#a9c8d0;font-weight:650;transition:background .2s,color .2s,transform .2s}
nav a:hover{background:#ffffff0d;color:#fff;transform:translateX(3px)}nav a.active{background:linear-gradient(100deg,#19bd9a30,#2389d51b);border-color:#32c7ad55;color:#fff;box-shadow:inset 3px 0 #37d9b8}
.main{padding:25px;max-width:1550px;width:100%;margin:0 auto}
#overview{margin-bottom:18px}#overview>h2{font-size:24px;margin-bottom:5px}#overview:after{content:"Monitor every connected Son Bot from one place.";display:block;color:var(--muted);font-size:12px;margin-bottom:18px}
.cards{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:13px}
.card,.section,.panel{background:linear-gradient(145deg,#153647ed,#0e2938f2);border:1px solid #285367;border-radius:18px;padding:17px;box-shadow:0 10px 30px #00141f44}
.card{position:relative;overflow:hidden;transition:transform .25s,box-shadow .25s}.card:after{content:"";position:absolute;width:100px;height:100px;border-radius:50%;right:-48px;top:-48px;background:#18b99a;filter:blur(38px);opacity:.2}.card:hover{transform:translateY(-4px);box-shadow:0 16px 34px #00141f66}
.metric{font-size:29px;font-weight:800;margin-top:8px;color:#6ce5d0}.muted{color:var(--muted)}.section{margin-top:17px}.two{display:grid;grid-template-columns:1.35fr 1fr;gap:14px}.fields{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}.fields label,.field{font-size:12px;color:#a9c8d0}
label{display:block;font-size:12px;color:#a9c8d0;margin:10px 0}
input,select,textarea{width:100%;padding:11px 12px;margin-top:6px;background:#071e2b;border:1px solid #2a5264;border-radius:11px;color:var(--txt);font:inherit;transition:border-color .2s,box-shadow .2s}
input:focus,select:focus,textarea:focus{outline:0;border-color:#36d6c2;box-shadow:0 0 0 3px #35d7bf22}select option{background:#102b3b;color:#fff}textarea{min-height:100px;resize:vertical}
button{border:0;border-radius:11px;padding:10px 15px;background:linear-gradient(110deg,#20c9a5,#43bde5);color:#04221c;font-weight:850;cursor:pointer;transition:transform .18s,filter .2s,box-shadow .2s;box-shadow:0 7px 20px #13c99b2e}
button:hover{filter:brightness(1.1);transform:translateY(-2px)}button:active{transform:scale(.97)}button.danger{background:#4a2034;color:#ff9bad;border:1px solid #814057;box-shadow:none}button.secondary{background:#1b3a49;color:#d8eeeb;border:1px solid #31586a;box-shadow:none}button.small{padding:7px 10px;font-size:11px}
.tablewrap{overflow:auto;border:1px solid var(--line);border-radius:12px}table{width:100%;border-collapse:collapse;min-width:640px;background:#102b3b}td,th{text-align:left;padding:11px 12px;border-bottom:1px solid #294b5b;vertical-align:top;font-size:11px}th{color:#91b4c1;background:#173747;font-size:9px;text-transform:uppercase;letter-spacing:.1em}tbody tr:hover{background:#ffffff08}
.pill{padding:4px 9px;border-radius:30px;background:#ffffff12;font-size:10px;font-weight:800}.pill.ok{background:#38d9a51c;color:var(--good)}.pill.off{background:#ff718e1c;color:var(--bad)}
.flash{padding:12px 14px;border:1px solid #32c7ad66;background:#0e665344;border-radius:12px;margin-bottom:12px;white-space:pre-wrap;word-break:break-word}
.row{display:flex;gap:8px;align-items:center;flex-wrap:wrap}.bottom{color:var(--muted);font-size:11px;margin:20px 0}.keybox{font-family:monospace;background:#061923;padding:12px;border-radius:9px;word-break:break-all}
.dynamic-row{display:grid;grid-template-columns:55px 1fr 1fr 100px auto;gap:8px;align-items:center;margin:9px 0}.dynamic-row.menu{grid-template-columns:55px 1fr 2fr 100px auto}
.tabs{display:flex;gap:7px;flex-wrap:wrap;margin-bottom:14px}.tabs a{padding:9px 12px;border:1px solid #2a5264;border-radius:30px;color:#b8d6dc;text-decoration:none;background:#0b2533;transition:.2s}.tabs a:hover{background:#147c6a;color:#fff}
.tab-section{scroll-margin-top:84px}.hint{font-size:11px;color:#8eb0bb;line-height:1.5}.brand-footer{color:#85a9b5;text-align:center;font-size:11px;margin:24px 0 10px;letter-spacing:.04em}.brand-footer strong{color:#5ce0c8;letter-spacing:.14em}.uploadbox{border:1px dashed #397487;border-radius:13px;padding:12px;margin-top:10px;background:#ffffff08}.media-preview{max-width:220px;max-height:150px;border-radius:10px;display:block;margin-top:8px}
#mobile-menu{display:none}
@media(max-width:900px){.layout{grid-template-columns:205px minmax(0,1fr)}.cards{grid-template-columns:repeat(2,minmax(0,1fr))}.main{padding:17px}}
@media(max-width:720px){header{padding:13px}.layout{display:block}nav{position:fixed;z-index:50;top:62px;left:0;bottom:0;width:270px;height:auto;transform:translateX(-105%);transition:transform .25s;box-shadow:var(--shadow)}nav.open{transform:none}#mobile-menu{display:inline-flex}.main{padding:14px}.cards{gap:9px}.card{padding:13px}.metric{font-size:24px}.two,.fields{grid-template-columns:1fr}.dynamic-row,.dynamic-row.menu{grid-template-columns:42px 1fr 1fr}.dynamic-row select{grid-column:2}.dynamic-row button{grid-column:3}.brand-footer{padding-bottom:10px}}
@media(prefers-reduced-motion:reduce){*,*:before,*:after{animation-duration:.01ms!important;transition-duration:.01ms!important;scroll-behavior:auto!important}}
.login-scene{min-height:100vh;display:grid;place-items:center;padding:24px;position:relative;overflow:hidden;background:radial-gradient(ellipse at 20% 15%,#14b8a633,transparent 34%),radial-gradient(ellipse at 85% 80%,#2563eb44,transparent 40%),linear-gradient(145deg,#061724,#0b3045 55%,#062235)}
.login-scene:before,.login-scene:after{content:"";position:absolute;inset:-30%;pointer-events:none;background:repeating-radial-gradient(ellipse at 50% 100%,transparent 0 34px,#4bd4e822 35px 36px,transparent 37px 70px);animation:sea-drift 18s linear infinite;opacity:.55}
.login-scene:after{transform:rotate(180deg);animation-duration:26s;opacity:.25}@keyframes sea-drift{to{transform:translate3d(2%,-2%,0) rotate(8deg)}}
.sea-orb{position:absolute;border-radius:50%;border:1px solid #54e5d455;box-shadow:inset 0 0 30px #14b8a622,0 0 50px #2563eb22;animation:float-sea 9s ease-in-out infinite;pointer-events:none}.sea-orb.one{width:230px;height:230px;left:7%;top:12%}.sea-orb.two{width:140px;height:140px;right:10%;bottom:12%;animation-delay:-4s}@keyframes float-sea{50%{transform:translate(28px,-32px) scale(1.08)}}
.login-card{width:min(470px,100%);position:relative;z-index:2;padding:34px;border:1px solid #4bd4c066;border-radius:25px;background:linear-gradient(145deg,#103648ed,#071c2bef);box-shadow:0 25px 80px #00101dcc,0 0 55px #18b99a20;backdrop-filter:blur(20px);animation:login-rise .75s cubic-bezier(.2,.8,.2,1)}
.login-card:before{content:"";position:absolute;left:22px;right:22px;top:0;height:3px;border-radius:0 0 8px 8px;background:linear-gradient(90deg,#18b99a,#4bd4e8,#3288e8);background-size:200%;animation:beam 4s linear infinite}
@keyframes beam{to{background-position:200%}}@keyframes login-rise{from{opacity:0;transform:translateY(28px) scale(.97);filter:blur(5px)}to{opacity:1;transform:none;filter:none}}
.login-mark{width:58px;height:58px;border-radius:18px;display:grid;place-items:center;font-size:25px;background:linear-gradient(135deg,#16c9a5,#277fca);box-shadow:0 9px 28px #18b99a55;margin-bottom:20px}
.login-kicker{font-size:10px;font-weight:900;letter-spacing:.2em;color:#67e5ce}.login-card h1{font-size:28px;margin:10px 0 8px}.login-card p{font-size:12px;line-height:1.7;margin:0 0 20px;color:#9fc1ca}.login-card label{margin:14px 0;font-size:10px;font-weight:850;letter-spacing:.1em}.login-card input{height:47px}.login-card button{width:100%;height:49px;margin-top:12px}.login-foot{display:flex;justify-content:space-between;gap:10px;flex-wrap:wrap;color:#7fa7b2;font-size:9px;letter-spacing:.1em;margin-top:23px}
</style>'''

LOGIN=r'''<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover"><meta name="theme-color" content="#071b2a"><title>PX-9 PADMIN · Secure Login</title>''' + STYLE + r'''</head><body><main class="login-scene"><i class="sea-orb one"></i><i class="sea-orb two"></i><form class="login-card" method="post"><div class="login-mark">⚡</div><div class="login-kicker">HEXAZONE · FATHER CONTROL</div><h1>PX-9 PADMIN</h1><p>Secure owner access. Manage connected Son Bots, premium keys, users and support from one ocean-inspired control center.</p>{% if error %}<div class="flash">{{error}}</div>{% endif %}<input type="hidden" name="csrf" value="{{csrf}}"><label>ADMIN USERNAME<input name="username" autocomplete="username" placeholder="Enter username" required></label><label>ACCESS PASSWORD<input type="password" name="password" autocomplete="current-password" placeholder="Enter password" required></label><button type="submit">LOGIN TO CONTROL CENTER&nbsp; →</button><div class="login-foot"><span>● SECURE SESSION</span><span>HEXAZONE PANEL</span></div><div class="brand-footer"><strong>HEXAZONE PANEL</strong><br>Powered by Hexazonexhere</div></form></main></body></html>'''

DASH=r'''<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"><title>PX-9 PADMIN</title>''' + STYLE + r'''</head><body><header><div class="row"><button id="mobile-menu" class="secondary small" type="button" aria-label="Open navigation">☰</button><h1>⚡ PX-9 PADMIN</h1></div><div class="row"><span class="muted">OWNER CONSOLE · {{web_username}}</span><span class="pill ok">● CONTROL ACTIVE</span><a href="{{url_for('logout')}}">Logout ↗</a></div></header><div class="layout"><nav id="sidebar"><a href="#overview">▦ Overview</a><a href="#actions">⚡ Quick Actions</a><a href="#data-transfer">🗄 ALL DATA / IMPORT</a><a href="#bots">🤖 Active Bots</a><a href="#keys">🎟 Premium Keys</a><a href="#premium">💎 Premium Users</a><a href="#login">🔐 Login</a></nav><main class="main">{% for message in messages %}<div class="flash"><span>{{message}}</span> <button class="small secondary" type="button" onclick="navigator.clipboard.writeText(this.previousElementSibling.innerText)">COPY</button></div>{% endfor %}
<section id="overview"><h2>Dashboard</h2><div class="cards"><div class="card"><div class="muted">TOTAL BOT</div><div class="metric">{{stats.bots}}</div></div><div class="card"><div class="muted">TOTAL USER · ALL SON BOTS</div><div class="metric">{{stats.users}}</div></div><div class="card"><div class="muted">TOTAL REVENUE</div><div class="metric">₹{{stats.revenue}}</div></div><div class="card"><div class="muted">TODAY REVENUE</div><div class="metric">₹{{stats.today_revenue}}</div></div></div></section>
<section class="section" id="bots"><h2>🤖 Active Son Bots</h2><p class="muted">Sorted by recorded bot users, highest first. Each bot has a separate builder page.</p><div class="tablewrap"><table><thead><tr><th>Bot</th><th>Admin</th><th>Users</th><th>Payments</th><th>Revenue</th><th>Status</th><th>Builder Password</th><th>Action</th></tr></thead><tbody>{% for b in bots %}<tr><td><b>@{{b.bot_username or 'unknown'}}</b><br><span class="muted">#{{b.id}}</span></td><td>{{b.admin_id}}</td><td>{{b.users}}</td><td>{{b.payments}}</td><td>₹{{b.revenue}}</td><td><span class="pill {% if b.status=='RUNNING' %}ok{% else %}off{% endif %}">{{b.status}}</span></td><td>{% if b.status!='REVOKED' %}<form method="post" action="{{url_for('builder_password',bot_id=b.id)}}"><input type="hidden" name="csrf" value="{{csrf}}"><button class="small">Generate 5-min Password</button></form>{% else %}—{% endif %}</td><td>{% if b.status!='REVOKED' %}<form method="post" action="{{url_for('revoke_bot',bot_id=b.id)}}"><input type="hidden" name="csrf" value="{{csrf}}"><button class="small danger" onclick="return confirm('Revoke this bot?')">Revoke</button></form>{% endif %}</td></tr>{% endfor %}</tbody></table></div></section>
<section class="section" id="actions"><h2>⚡ Quick Actions</h2><div class="two"><form class="panel" method="post" action="{{url_for('create_premium_key')}}"><input type="hidden" name="csrf" value="{{csrf}}"><h3>Generate key</h3><div class="fields"><label>Plan<input name="plan" value="ELITE" maxlength="50" required></label><label>Redeem users<input type="number" name="users" value="1" min="1" required></label><label>Bots per user<input type="number" name="bots" value="1" min="1" required></label><label>Duration days<input type="number" name="days" value="30" min="1" required></label><label>Price ₹<input type="number" name="price" value="0" min="0" required></label></div><p><button>GENERATE PREMIUM KEY</button></p></form><form class="panel" method="post" action="{{url_for('remove_premium')}}"><input type="hidden" name="csrf" value="{{csrf}}"><h3>Remove premium access</h3><label>User Telegram ID<input name="user_id" type="number" min="1" required></label><button class="danger" style="margin-top:10px">REMOVE PREMIUM</button></form></div></section>
<section class="section" id="data-transfer"><h2>🗄 ALL DATA / DATA IMPORT</h2><p class="muted">Export or restore the Father Bot database and every Son Bot folder, including tokens, user/payment databases, media, UPI and builder configuration. Backup files are encrypted with MASTER_INSTANCE_KEY; keep that key unchanged and store the backup securely. Copy LANDING_ADMIN_ID, LANDING_ADMIN_IDS and other deployment secrets to the new host separately.</p><div class="two"><form class="panel" method="post" action="{{url_for('export_all_data')}}"><input type="hidden" name="csrf" value="{{csrf}}"><h3>ALL DATA</h3><p class="muted">Create one encrypted backup archive containing all hosted Son Bots and Father Bot records.</p><button>DOWNLOAD ALL DATA BACKUP</button></form><form class="panel" method="post" enctype="multipart/form-data" action="{{url_for('import_all_data')}}"><input type="hidden" name="csrf" value="{{csrf}}"><h3>DATA IMPORT</h3><p class="muted">Import a backup made by this Father Bot build. Existing data is replaced after a safety copy is made.</p><label>Select encrypted backup<input type="file" name="backup_file" accept=".pxbackup,.bin" required></label><button class="danger" onclick="return confirm('Import will replace the current Father Bot and Son Bot data. Continue?')">IMPORT ALL DATA</button></form></div></section><section class="section" id="keys"><h2>🎟 Premium Keys</h2><div class="tablewrap" style="margin-top:14px"><table><thead><tr><th>Key ID</th><th>Key hint</th><th>Plan</th><th>Usage</th><th>Bot slots</th><th>Duration</th><th>Price</th><th>Status</th><th>Toggle</th></tr></thead><tbody>{% for k in keys %}<tr><td>#{{k.id}}</td><td>••••{{k.key_hint}}</td><td>{{k.plan_name}}</td><td>{{k.redeemed_count}}/{{k.max_users}}</td><td>{{k.bots_per_user}}</td><td>{{k.duration_days}} days</td><td>₹{{k.price}}</td><td><span class="pill {% if k.status=='ACTIVE' %}ok{% else %}off{% endif %}">{{k.status}}</span></td><td><form method="post" action="{{url_for('key_toggle',key_id=k.id)}}"><input type="hidden" name="csrf" value="{{csrf}}"><button class="small secondary">{% if k.status=='ACTIVE' %}Deactivate{% else %}Activate{% endif %}</button></form></td></tr>{% endfor %}</tbody></table></div></section>
<section class="section" id="premium"><h2>💎 Premium Users</h2><div class="tablewrap" style="margin-top:14px"><table><thead><tr><th>User</th><th>Plan</th><th>Bot limit</th><th>Expiry</th><th>Status</th><th>Remove</th></tr></thead><tbody>{% for s in subs %}<tr><td>{{s.user_id}}</td><td>{{s.plan_name}}</td><td>{{s.bot_limit}}</td><td>{{s.expires_at}}</td><td>{{s.status}}</td><td><form method="post" action="{{url_for('remove_premium')}}"><input type="hidden" name="csrf" value="{{csrf}}"><input type="hidden" name="user_id" value="{{s.user_id}}"><button class="small danger">Remove</button></form></td></tr>{% endfor %}</tbody></table></div></section>
<section class="section" id="broadcast"><h2>📢 Broadcast to All Son Bots</h2><p class="muted">Sends a plain-text announcement to every recorded user of each RUNNING Son Bot.</p><form method="post" action="{{url_for('broadcast_all_son_bots')}}"><input type="hidden" name="csrf" value="{{csrf}}"><textarea name="message" maxlength="4096" required placeholder="Write announcement (max 4096 characters)"></textarea><button onclick="return confirm('Send this announcement to users across every RUNNING Son Bot?')">SEND TO ALL SON BOTS</button></form></section>
<section class="section" id="chat"><h2>💬 Unified Chat Center</h2><p class="muted">Contact messages from connected Son Bots appear here. Replies are delivered using the matching Son Bot.</p><form method="post" action="{{url_for('chat_auto_delete')}}" class="row"><input type="hidden" name="csrf" value="{{csrf}}"><label>Auto-delete stored chat history (hours; 0 = never)<input name="hours" type="number" min="0" max="8760" value="{{chat_delete_hours}}"></label><button>Save</button></form>{% for ch in chats %}<div class="panel" style="margin-top:12px"><b>@{{ch.bot_username}} · {{ch.first_name}} {{ch.last_name}}</b><p class="muted">User ID: {{ch.user_id}} · {% if ch.username %}@{{ch.username}}{% endif %} · Chat #{{ch.id}}</p><div style="max-height:230px;overflow:auto">{% for m in chat_messages.get(ch.id,[]) %}<p><b>{{m.sender}}</b> · {{m.created_at}}<br>{{m.text or ('['+m.media_type+']' if m.media_type else '[media]')}} {% if m.telegram_file_id %}<small>File ID: {{m.telegram_file_id}}</small>{% endif %}</p>{% endfor %}</div><form method="post" enctype="multipart/form-data" action="{{url_for('chat_reply',chat_id=ch.id)}}"><input type="hidden" name="csrf" value="{{csrf}}"><textarea name="text" placeholder="Reply text or media caption"></textarea><label>Attach media (optional)<input type="file" name="media" accept="image/*,video/*,audio/*,.pdf,.zip,.txt"></label><button>Send Reply</button></form></div>{% else %}<p class="muted">No contact messages yet.</p>{% endfor %}</section>
<section class="section" id="login"><h2>🔐 PADMIN Login</h2><p class="muted">Change the web login username and password. The password is stored as a hash.</p><form method="post" action="{{url_for('change_login')}}" class="panel"><input type="hidden" name="csrf" value="{{csrf}}"><div class="fields"><label>New username<input name="username" minlength="3" maxlength="60" value="{{web_username}}" required></label><label>New password<input type="password" name="password" minlength="12" placeholder="12+ characters" required></label><label>Confirm password<input type="password" name="confirm" minlength="12" required></label></div><button style="margin-top:12px">SAVE LOGIN</button></form><form method="post" action="{{url_for('reset_login')}}" class="panel" style="margin-top:12px"><input type="hidden" name="csrf" value="{{csrf}}"><h3>Reset login from web</h3><p class="muted">Generates new default credentials for recovery.</p><button class="secondary">GENERATE DEFAULT CREDENTIALS</button></form></section><div class="bottom">Payment credentials and bot tokens are not exposed. Bot statistics are aggregated from each bot's own database.</div><div class='brand-footer'><strong>HEXAZONE PANEL</strong> · Powered by Hexazonexhere</div></main></div><script>
(function(){
 const nav=document.getElementById('sidebar'),toggle=document.getElementById('mobile-menu');
 if(toggle)toggle.addEventListener('click',()=>nav.classList.toggle('open'));
 const links=[...nav.querySelectorAll('a')];
 function mark(){let id=(location.hash||'#overview').slice(1);links.forEach(a=>a.classList.toggle('active',a.getAttribute('href')==='#'+id));}
 links.forEach(a=>a.addEventListener('click',()=>{nav.classList.remove('open');}));
 addEventListener('hashchange',mark);mark();
 document.addEventListener('click',e=>{if(innerWidth<=720&&nav.classList.contains('open')&&!nav.contains(e.target)&&e.target!==toggle)nav.classList.remove('open');});
})();
</script></body></html>'''


BUILDER_LOGIN=r'''<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"><title>Son Bot Login</title>''' + STYLE + r'''</head><body style="min-height:100vh;display:grid;place-items:center"><form class="panel" method="post" style="width:min(440px,94vw);padding:28px"><h1>🛠 Son Bot Builder</h1><p class="muted">@{{bot_username}} · Bot-specific login</p>{% if error %}<div class="flash">{{error}}</div>{% endif %}<input type="hidden" name="csrf" value="{{csrf}}"><label>Username<input name="username" required></label><label>Password<input type="password" name="password" required></label><button style="width:100%;margin-top:14px">LOGIN</button><div class="brand-footer"><strong>HEXAZONE PANEL</strong><br>Powered by Hexazonexhere</div></form></body></html>'''

BUILDER=r'''<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"><title>Son Bot Builder</title>''' + STYLE + r'''</head><body><header><h1>🛠 Son Bot Builder</h1><div>@{{bot_username}} · Owner {{admin_name}} ({{admin_id}}) · <a href="{{url_for('builder_logout',bot_id=bot_id)}}">Logout</a></div></header><main class="main" style="max-width:1400px;margin:auto">{% for message in messages %}<div class="flash"><span>{{message}}</span> <button class="small secondary" type="button" onclick="navigator.clipboard.writeText(this.previousElementSibling.innerText)">COPY</button></div>{% endfor %}<div class="tabs"><a href="#dashboard">Dashboard</a><a href="#theme">Theme</a><a href="#welcome">Welcome</a><a href="#premium-message">Set Premium</a><a href="#plans">Premium</a><a href="#menu">Menu Buttons</a><a href="#approval">Approval Media</a><a href="#proof">Proof Channel & Note</a><a href="#upi">UPI</a><a href="#gateway">Payment Gateway</a><a href="#colors">Colors</a><a href="#protect">Protection</a><a href="#password">Change Password</a></div><form method="post" enctype="multipart/form-data" action="{{url_for('builder_save',bot_id=bot_id)}}"><input type="hidden" name="csrf" value="{{csrf}}">
<section class="section tab-section" id="dashboard"><h2>Dashboard Statistics</h2><div class="cards"><div class="card"><div class="muted">TOTAL USER</div><div class="metric">{{stats.users}}</div></div><div class="card"><div class="muted">TODAY JOIN</div><div class="metric">{{stats.today_join}}</div></div><div class="card"><div class="muted">ORDERS / APPROVED PAYMENTS</div><div class="metric">{{stats.orders}}</div></div><div class="card"><div class="muted">TOTAL REVENUE</div><div class="metric">₹{{stats.revenue}}</div></div><div class="card"><div class="muted">TODAY REVENUE</div><div class="metric">₹{{stats.today_revenue}}</div></div></div></section>
<section class="section tab-section" id="theme"><h2>🎨 Theme</h2><label>Theme<select name="theme" id="theme-select" onchange="document.getElementById('theme-changed').hidden=false"><option value="1" {% if theme=='1' %}selected{% endif %}>Theme 1</option><option value="2" {% if theme=='2' %}selected{% endif %}>Theme 2</option><option value="3" {% if theme=='3' %}selected{% endif %}>Theme 3</option></select></label><p class="hint">Theme 1 displays the Premium Message and premium plans as a submenu; Theme 2/3 display plans directly. Save Configuration to apply the selected theme.</p><small id="theme-changed" hidden>Theme changed — press SAVE CONFIGURATION to apply.</small></section>
<section class="section tab-section" id="welcome"><h2>👋 Welcome Message</h2><div class="fields"><label>Current media type<input value="{{welcome_type}}" readonly></label><label>Auto-delete seconds (0 = off)<input name="welcome_delete" type="number" min="0" max="86400" value="{{welcome_delete}}"></label><label style="grid-column:1/-1">Upload welcome image (10 MB max) or video (50 MB max)<input type="file" name="welcome_upload" accept="image/*,video/*"></label><label style="grid-column:1/-1">Upload up to 7 welcome videos (50 MB max each)<input type="file" name="welcome_videos" accept="video/*" multiple></label><div class="uploadbox" style="grid-column:1/-1">Current media: {{welcome_url.split('/')[-1] if welcome_url else 'None'}} · Uploaded video count: {{welcome_video_count}}/7 · 750 MB total request cap; 10 MB per image / 50 MB per video.</div><label><input type="checkbox" name="clear_welcome_videos" value="1" style="width:auto"> Clear welcome video set</label></div><label>Welcome text<textarea name="welcome_text" placeholder="Hello {username}\nWelcome to {botname}\nYour text...">{{welcome_text}}</textarea><small>Placeholders: {username}, {botname}, {user_id}. Premium custom emoji can be entered as Telegram HTML: &lt;tg-emoji emoji-id=&quot;CUSTOM_EMOJI_ID&quot;&gt;✨&lt;/tg-emoji&gt;.</small></label><button type="button" class="secondary" onclick="document.querySelector('[name=remove_welcome_media]').checked=true">REMOVE MEDIA</button><label><input type="checkbox" name="remove_welcome_media" value="1" style="width:auto"> Clear uploaded welcome media</label></section>
<section class="section tab-section" id="premium-message"><h2>💎 Set Premium Message (Theme 1 only)</h2><div class="fields"><label>Current media type<input value="{{premium_type}}" readonly></label><label>Upload image (10 MB max) or video (50 MB max)<input type="file" name="premium_upload" accept="image/*,video/*"></label><div class="uploadbox">Current media: {{premium_url.split('/')[-1] if premium_url else 'None'}}</div></div><label>Premium message<textarea name="premium_text">{{premium_text}}</textarea></label><button type="button" class="secondary" onclick="document.querySelector('[name=remove_premium_media]').checked=true">REMOVE MEDIA</button><label><input type="checkbox" name="remove_premium_media" value="1" style="width:auto"> Clear uploaded premium media</label></section>
<section class="section tab-section" id="plans"><h2>💎 Premium Plans</h2><p class="hint">Six plan slots are shown by default. Add rows at any time, up to 30. Row colors cycle Red → Green → Blue.</p><div id="plans-list">{% for row in plans %}<div class="dynamic-row plan"><input value="{{loop.index}}" disabled><input name="plan_name_{{loop.index}}" value="{{row.name}}" placeholder="Plan name"><input name="plan_price_{{loop.index}}" type="number" min="0" value="{{row.price}}" placeholder="Price ₹"><select name="plan_color_{{loop.index}}"><option value="R" {% if row.color=='R' %}selected{% endif %}>Red</option><option value="G" {% if row.color=='G' %}selected{% endif %}>Green</option><option value="B" {% if row.color=='B' %}selected{% endif %}>Blue</option></select><button type="button" class="danger small" onclick="this.parentElement.remove();renumber('plans-list','plan')">Remove</button></div>{% endfor %}</div><button id="add-plan" type="button" class="secondary" onclick="addRow('plans-list','plan')" style="display:none">+ ADD PLAN</button></section>
<section class="section tab-section" id="menu"><h2>🔘 Menu Buttons</h2><p class="hint">Six rows are displayed. Add rows at any time, up to 30. Row colors cycle Red → Green → Blue.</p><div id="menu-list">{% for row in menu %}<div class="dynamic-row menu"><input value="{{loop.index}}" disabled><input name="menu_name_{{loop.index}}" value="{{row.name}}" placeholder="Button name"><input name="menu_link_{{loop.index}}" value="{{row.link}}" placeholder="URL or link"><select name="menu_color_{{loop.index}}"><option value="R" {% if row.color=='R' %}selected{% endif %}>Red</option><option value="G" {% if row.color=='G' %}selected{% endif %}>Green</option><option value="B" {% if row.color=='B' %}selected{% endif %}>Blue</option></select><button type="button" class="danger small" onclick="this.parentElement.remove();renumber('menu-list','menu')">Remove</button></div>{% endfor %}</div><button id="add-menu" type="button" class="secondary" onclick="addRow('menu-list','menu')" style="display:none">+ ADD BUTTON</button></section>
<section class="section tab-section" id="approval"><h2>🖼 Approval Media</h2><div class="fields"><label>Current media type<input value="{{approve_type}}" readonly></label><label>Upload image (10 MB max) or video (50 MB max)<input type="file" name="approve_upload" accept="image/*,video/*"></label><div class="uploadbox">Current media: {{approve_url.split('/')[-1] if approve_url else 'None'}}</div></div><label>Approval text (links allowed as plain URL)<textarea name="approve_text">{{approve_text}}</textarea></label><button type="button" class="secondary" onclick="document.querySelector('[name=remove_approval_media]').checked=true">REMOVE MEDIA</button><label><input type="checkbox" name="remove_approval_media" value="1" style="width:auto"> Clear uploaded approval media</label></section>
<section class="section tab-section" id="proof"><h2>📡 Proof Channel & Note</h2><label>Proof / Log Channel<input name="proof_channel" value="{{proof_channel}}" placeholder="@channel or -100..."></label><label>Note<textarea name="proof_note">{{proof_note}}</textarea></label></section>
<section class="section tab-section" id="upi"><h2>🏦 UPI</h2><div class="fields"><label>UPI ID<input name="upi" value="{{upi}}"></label><label>UPI Name<input name="upi_name" value="{{upi_name}}" placeholder="Name shown to payer"></label><label>Permanent UPI ID<input name="permanent_upi" value="{{permanent_upi}}"></label><label>Demo link<input name="demo" value="{{demo}}"></label><label>Contact link<input name="contact" value="{{contact}}"></label></div></section>
<section class="section tab-section" id="gateway"><h2>💳 Payment Gateway</h2><p>Current status: <b>{{gateway_status}}</b>. Enter credentials only if you are setting them now. Stored credentials are never read back into the form.</p><div class="fields"><label>Merchant ID (MID)<input name="gateway_mid" value="" autocomplete="off"></label><label>Merchant Key<input name="gateway_key" value="" type="password" autocomplete="new-password"></label><label>Website name<input name="gateway_website" value="DEFAULT" placeholder="DEFAULT"></label><label>Environment<select name="gateway_environment"><option value="TEST">TEST</option><option value="PRODUCTION">PRODUCTION</option></select></label></div><p class="hint">Automatic payment verification is not enabled in this build. This form stores Paytm credentials encrypted for the Son Bot only.</p><label><input type="checkbox" name="remove_gateway" value="1" style="width:auto"> Remove stored gateway credentials</label></section>
<section class="section tab-section" id="colors"><h2>🎨 Button Colors</h2><p class="hint">Plan and menu row colors are set in their respective sections. Default colors apply if a row is left blank.</p></section>
<section class="section tab-section" id="protect"><h2>🛡 Content Protection</h2><label>Protect bot-sent content<select name="restrict"><option value="0" {% if restrict!='1' %}selected{% endif %}>OFF</option><option value="1" {% if restrict=='1' %}selected{% endif %}>ON</option></select></label></section>
<section class="section tab-section" id="password"><h2>🔑 Change Builder Password</h2><p class="hint">Generate a new single-use login password valid for five minutes. It invalidates any previous un-used password.</p><button class="secondary" type="submit" formmethod="post" formaction="{{url_for('builder_password_change',bot_id=bot_id)}}">GENERATE NEW 5-MIN PASSWORD</button></section><section class="section"><h2>💾 Apply Settings</h2><p>Settings are written to this Son Bot's database. Dynamic bot settings are used on the next interaction; media URLs require Telegram to be able to fetch them.</p><button> SAVE CONFIGURATION</button></section></form><div class="brand-footer"><strong>HEXAZONE PANEL</strong> · Powered by Hexazonexhere</div><script>
function isFilled(container,type){return Array.from(document.querySelectorAll('#'+container+' .dynamic-row')).every(r=>{let inputs=Array.from(r.querySelectorAll('input:not([disabled])'));return inputs.length&&inputs[0].value.trim()!==''&&(type==='plan'||inputs[1].value.trim()!=='' )})}
function refreshAdd(container,type){let btn=document.getElementById(type==='plan'?'add-plan':'add-menu');if(btn)btn.style.display=(document.querySelectorAll('#'+container+' .dynamic-row').length<30)?'inline-block':'none'}
function renumber(container,type){let rows=document.querySelectorAll('#'+container+' .dynamic-row');rows.forEach((r,i)=>{let idx=i+1;r.querySelector('input[disabled]').value=idx;r.querySelectorAll('input,select').forEach(el=>{if(el.name){let base=el.name.replace(/_\d+$/,'');el.name=base+'_'+idx}})});refreshAdd(container,type)}
function addRow(container,type){let rows=document.querySelectorAll('#'+container+' .dynamic-row');if(rows.length>=30)return;let idx=rows.length+1;let d=document.createElement('div');d.className='dynamic-row '+type;if(type==='plan'){d.innerHTML=`<input value="${idx}" disabled><input name="plan_name_${idx}" placeholder="Plan name"><input name="plan_price_${idx}" type="number" min="0" placeholder="Price ₹"><select name="plan_color_${idx}"><option value="R">Red</option><option value="G">Green</option><option value="B">Blue</option></select><button type="button" class="danger small" onclick="this.parentElement.remove();renumber('${container}','${type}')">Remove</button>`}else{d.innerHTML=`<input value="${idx}" disabled><input name="menu_name_${idx}" placeholder="Button name"><input name="menu_link_${idx}" placeholder="URL or link"><select name="menu_color_${idx}"><option value="R">Red</option><option value="G">Green</option><option value="B">Blue</option></select><button type="button" class="danger small" onclick="this.parentElement.remove();renumber('${container}','${type}')">Remove</button>`}document.getElementById(container).appendChild(d);d.querySelectorAll('input,select').forEach(el=>el.addEventListener('input',()=>refreshAdd(container,type)));refreshAdd(container,type)}
document.addEventListener('DOMContentLoaded',()=>{['plans-list','menu-list'].forEach(id=>{document.querySelectorAll('#'+id+' input:not([disabled]), #'+id+' select').forEach(el=>el.addEventListener('input',()=>refreshAdd(id,id==='plans-list'?'plan':'menu')))});refreshAdd('plans-list','plan');refreshAdd('menu-list','menu')});
document.addEventListener('DOMContentLoaded',()=>{const theme=document.getElementById('theme-select');const section=document.getElementById('premium-message');function toggle(){section.style.display=theme.value==='1'?'':'none'}toggle();theme.addEventListener('change',toggle)});
</script><script>setInterval(()=>{if(location.hash==='#chat'&&!document.hidden)location.reload()},15000);</script></main></body></html>'''

def _csrf():
    if 'csrf' not in session: session['csrf']=secrets.token_urlsafe(32)
    return session['csrf']
def _check_csrf(): return hmac.compare_digest(str(request.form.get('csrf','')),str(session.get('csrf','')))
def _auth(): return bool(session.get('father_admin_authenticated'))
def _default_username(): return os.getenv('FATHER_WEB_USERNAME','ADMIN').strip() or 'ADMIN'
def _password(): return os.getenv('FATHER_WEB_PASSWORD','')
def _login_hash(): return db.setting('father_web_password_hash')
def _current_username(): return db.setting('father_web_username') or _default_username()
def reset_web_credentials():
    username='ADMIN'; password=secrets.token_urlsafe(16)
    db.setting('father_web_username',username)
    db.setting('father_web_password_hash',hashlib.sha256(password.encode()).hexdigest())
    return username,password
def _login_limiter(ip):
    now=time.time(); bucket=_LOGIN_ATTEMPTS.get(ip,[])
    bucket=[t for t in bucket if now-t<600]
    _LOGIN_ATTEMPTS[ip]=bucket
    return len(bucket)<8
def _login_fail(ip):
    now=time.time(); bucket=[t for t in _LOGIN_ATTEMPTS.get(ip,[]) if now-t<600]; bucket.append(now); _LOGIN_ATTEMPTS[ip]=bucket
def _login_ok(user,pw):
    stored=_login_hash()
    if stored:
        return user==_current_username() and hmac.compare_digest(hashlib.sha256(pw.encode()).hexdigest(),stored)
    return user==_default_username() and hmac.compare_digest(pw,_password())

def _flash(msg): session.setdefault('flash_messages',[]).append(str(msg))
def _valid_post(): return _auth() and _check_csrf()
def _bots_with_metrics():
    output=[]
    for row in db.list_bots():
        b=dict(row); users=payments=revenue=today_revenue=0
        try:
            path=Path(row['instance_path'])/'bot_database.db'
            c=sqlite3.connect(path,timeout=3)
            users=c.execute('SELECT COUNT(*) FROM users').fetchone()[0]
            payments=c.execute("SELECT COUNT(*) FROM payment_records WHERE status='approved'").fetchone()[0]
            revenue=c.execute("SELECT COALESCE(SUM(amount),0) FROM payment_records WHERE status='approved'").fetchone()[0]
            today_revenue=c.execute("SELECT COALESCE(SUM(amount),0) FROM payment_records WHERE status='approved' AND date(approved_at,'+5 hours','+30 minutes')=date('now','+5 hours','+30 minutes')").fetchone()[0]
            c.close()
        except Exception: pass
        b.update(users=int(users),payments=int(payments),revenue=int(revenue),today_revenue=int(today_revenue))
        output.append(b)
    output.sort(key=lambda x:(x['status']=='RUNNING',x['users']),reverse=True)
    return output

def _father_stats(bots):
    return {'bots':sum(1 for b in bots if b['status']!='REVOKED'),'users':sum(b['users'] for b in bots if b['status']!='REVOKED'),'revenue':sum(b['revenue'] for b in bots if b['status']!='REVOKED'),'today_revenue':sum(b['today_revenue'] for b in bots if b['status']!='REVOKED')}


_ALLOWED_MEDIA_EXT={'.jpg','.jpeg','.png','.webp','.mp4','.mov','.m4v','.webm'}
def _builder_media_dir(row):
    # The Son Bot runs with its own instance directory as cwd. Store absolute
    # paths so media uploaded by the Father web process is readable by that process.
    path=(Path(row['instance_path']).resolve()/'builder_media')
    path.mkdir(parents=True,exist_ok=True)
    return path

def _store_upload(row, fileobj, prefix):
    if not fileobj or not getattr(fileobj,'filename',''): return ''
    filename=Path(fileobj.filename).name
    ext=Path(filename).suffix.lower()
    if ext not in _ALLOWED_MEDIA_EXT: raise ValueError('Unsupported media format. Use image or video files.')
    if prefix=='welcome_video' and ext not in {'.mp4','.mov','.m4v','.webm'}: raise ValueError('The welcome-video list accepts video files only.')
    # Keep filenames unique and avoid trusting client names.
    safe=f'{prefix}_{secrets.token_hex(8)}{ext}'
    dest=_builder_media_dir(row)/safe
    try:
        fileobj.save(dest)
        size=dest.stat().st_size
        if size==0:
            raise ValueError('The uploaded file is empty.')
        # Telegram Bot API sendPhoto has a 10 MB photo limit; sendVideo is 50 MB.
        limit=10*1024*1024 if ext in {'.jpg','.jpeg','.png','.webp'} else 50*1024*1024
        if size>limit:
            raise ValueError(f'This file is too large for Telegram delivery. Maximum: {limit//(1024*1024)} MB for this media type.')
    except Exception:
        dest.unlink(missing_ok=True)
        raise
    return str(dest)

@app.route('/builder-media/<int:bot_id>/<path:filename>')
def builder_media_serve(bot_id,filename):
    row=_active_bot(bot_id)
    if not row: abort(404)
    media_dir=_builder_media_dir(row)
    if not Path(filename).name==filename: abort(404)
    return send_from_directory(media_dir,filename)


def _builder_key(bot_id,suffix): return f'builder_{int(bot_id)}_{suffix}'
def _active_bot(bot_id):
    row=db.get_bot_by_id(int(bot_id)); return row if row and row['status']=='RUNNING' else None
def _bot_db_path(row): return Path(row['instance_path'])/'bot_database.db'
def _open_bot_db(row):
    path=_bot_db_path(row)
    if not path.exists(): raise RuntimeError('Bot database not found.')
    c=sqlite3.connect(path,timeout=30.0); c.row_factory=sqlite3.Row
    c.execute('PRAGMA busy_timeout=30000')
    c.execute('PRAGMA synchronous=NORMAL')
    return c
def _builder_read(row):
    c=_open_bot_db(row)
    try:
        settings={r['key']:r['value'] for r in c.execute('SELECT key,value FROM settings').fetchall()}
        # Earlier builder versions stored relative paths. Those paths were resolved
        # against the Father process cwd, but Son Bots run from their own cwd.
        # Upgrade them in place without touching users, payments, or other DB data.
        changed=False
        for media_key in ('welcome_media_url','premium_media_url','approval_media_url'):
            value=settings.get(media_key,'')
            if value and not Path(value).is_absolute():
                absolute=str(Path(value).resolve())
                if Path(absolute).is_file():
                    settings[media_key]=absolute
                    c.execute('INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)',(media_key,absolute))
                    changed=True
        raw_videos=settings.get('welcome_video_files','')
        if raw_videos:
            try:
                paths=json.loads(raw_videos)
                if isinstance(paths,list):
                    normalized=[str(Path(p).resolve()) if p and not Path(p).is_absolute() else p for p in paths]
                    if normalized != paths:
                        settings['welcome_video_files']=json.dumps(normalized)
                        c.execute('INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)',('welcome_video_files',settings['welcome_video_files']))
                        changed=True
            except Exception:
                pass
        if changed: c.commit()
        plans=[]; menus=[]
        max_plan=c.execute('SELECT COALESCE(MAX(btn_id),0) FROM buttons').fetchone()[0]
        max_menu=c.execute('SELECT COALESCE(MAX(btn_id),0) FROM menu_buttons').fetchone()[0]
        plan_count=max(6,min(30,max_plan)); menu_count=max(6,min(30,max_menu))
        for i in range(1,max(plan_count,menu_count)+1):
            p=c.execute('SELECT text,price FROM buttons WHERE btn_id=?',(i,)).fetchone()
            plans.append({'name':p['text'] if p else '', 'price':p['price'] if p else 0, 'color':settings.get(f'btn_color_{i}','RGB'[(i-1)%3])})
            m=c.execute('SELECT text,link FROM menu_buttons WHERE btn_id=?',(i,)).fetchone()
            menus.append({'name':m['text'] if m else '', 'link':m['link'] if m else '', 'color':settings.get(f'menu_color_{i}','RGB'[(i-1)%3])})
        try: users=c.execute('SELECT COUNT(*) FROM users').fetchone()[0]
        except Exception: users=0
        try: today_join=c.execute("SELECT COUNT(*) FROM users WHERE date(created_at,'+5 hours','+30 minutes')=date('now','+5 hours','+30 minutes')").fetchone()[0]
        except Exception: today_join=0
        try: orders=c.execute("SELECT COUNT(*) FROM payment_records WHERE status='approved'").fetchone()[0]
        except Exception: orders=0
        try: revenue=c.execute("SELECT COALESCE(SUM(amount),0) FROM payment_records WHERE status='approved'").fetchone()[0]
        except Exception: revenue=0
        try: today_revenue=c.execute("SELECT COALESCE(SUM(amount),0) FROM payment_records WHERE status='approved' AND date(approved_at,'+5 hours','+30 minutes')=date('now','+5 hours','+30 minutes')").fetchone()[0]
        except Exception: today_revenue=0
        stats={'users':users,'today_join':today_join,'orders':orders,'revenue':revenue,'today_revenue':today_revenue}
        return settings,plans,menus,stats
    finally:
        c.close()

def _valid_url_or_empty(v,maxlen=600):
    v=(v or '').strip()[:maxlen]
    if v and not (v.startswith('https://') or v.startswith('http://') or v.startswith('tg://')): raise ValueError('Links must start with https://, http://, or tg://')
    return v

def _builder_write_once(row,form):
    c=_open_bot_db(row)
    try:
        c.execute('CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT)')
        c.execute('CREATE TABLE IF NOT EXISTS buttons(btn_id INTEGER PRIMARY KEY,text TEXT,price INTEGER)')
        c.execute('CREATE TABLE IF NOT EXISTS menu_buttons(btn_id INTEGER PRIMARY KEY,text TEXT,link TEXT)')
        existing_settings={r['key']:r['value'] for r in c.execute('SELECT key,value FROM settings').fetchall()}
        theme=str(form.get('theme','1'))
        if theme not in {'1','2','3'}: raise ValueError('Theme must be 1, 2, or 3.')
        def setv(k,v): c.execute('INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)',(k,str(v)))
        media_settings={}
        created_media=[]
        for field,prefix,key,type_key in [('welcome_upload','welcome','welcome_media_url','welcome_media_type'),('premium_upload','premium','premium_media_url','premium_media_type'),('approve_upload','approval','approval_media_url','approval_media_type')]:
            uploaded=request.files.get(field)
            if uploaded and uploaded.filename:
                stored=_store_upload(row,uploaded,prefix)
                created_media.append(stored)
                media_settings[key]=stored
                media_settings[type_key]='video' if Path(stored).suffix.lower() in {'.mp4','.mov','.m4v','.webm'} else 'photo'
        videos=request.files.getlist('welcome_videos')
        video_paths=[]
        if len([v for v in videos if v and v.filename])>7: raise ValueError('Upload a maximum of seven welcome videos at a time.')
        if videos:
            for v in videos[:7]:
                if v and v.filename:
                    stored_video=_store_upload(row,v,'welcome_video')
                    created_media.append(stored_video)
                    video_paths.append(stored_video)
        text_settings={'welcome_text':form.get('welcome_text','')[:3500], 'welcome_command_mode':'', 'welcome_msg_id':'', 'welcome_chat_id':'', 'welcome_command_type':'text', 'welcome_command_file_id':'', 'welcome_media_type':existing_settings.get('welcome_media_type','none'),'welcome_media_url':existing_settings.get('welcome_media_url',''),'welcome_auto_delete':str(max(0,min(86400,int(form.get('welcome_delete',0))))),'premium_text':form.get('premium_text','')[:3500], 'premium_command_file_id':'', 'premium_command_type':'text', 'premium_msg_id':'', 'premium_chat_id':'','premium_media_type':existing_settings.get('premium_media_type','none'),'premium_media_url':existing_settings.get('premium_media_url',''),'approval_text':form.get('approve_text','')[:3500], 'approve_msg_id':'', 'approve_chat_id':'','approval_media_type':existing_settings.get('approval_media_type','none'),'approval_media_url':existing_settings.get('approval_media_url',''),'proof_channel':form.get('proof_channel','')[:200],'proof_note':form.get('proof_note','')[:1000],'upi_id':form.get('upi','')[:160],'upi_name':form.get('upi_name','')[:80],'permanent_upi_id':form.get('permanent_upi','')[:160],'demo_link':_valid_url_or_empty(form.get('demo')),'contact_link':_valid_url_or_empty(form.get('contact'))}
        if form.get('remove_welcome_media')=='1': media_settings['welcome_media_url']=''; media_settings['welcome_media_type']='none'
        if form.get('remove_premium_media')=='1': media_settings['premium_media_url']=''; media_settings['premium_media_type']='none'
        if form.get('remove_approval_media')=='1': media_settings['approval_media_url']=''; media_settings['approval_media_type']='none'
        for k,v in media_settings.items(): text_settings[k]=v
        if video_paths: text_settings['welcome_video_files']=json.dumps(video_paths)
        elif form.get('clear_welcome_videos')=='1': text_settings['welcome_video_files']='[]'
        c.execute('BEGIN IMMEDIATE')
        setv('selected_theme',theme); setv('restrict_content','1' if form.get('restrict')=='1' else '0'); setv('setup_complete','1')
        for k,v in text_settings.items(): setv(k,v)
        setv('log_payment_note',text_settings['proof_note'])
        setv('approval_broadcast_note',text_settings['proof_note'])
        if form.get('remove_gateway')=='1':
            c.execute("DELETE FROM settings WHERE key IN ('payment_gateway_blob','payment_gateway_provider','payment_gateway_environment')")
        else:
            mid=form.get('gateway_mid','').strip(); merchant_key=form.get('gateway_key','').strip()
            if mid or merchant_key:
                if not mid or not merchant_key: raise ValueError('Both Merchant ID and Merchant Key are required to save gateway credentials.')
                if len(mid)>80 or len(merchant_key)>300: raise ValueError('Gateway credential field length is too long.')
                env=form.get('gateway_environment','TEST').upper()
                if env not in ('TEST','PRODUCTION'): raise ValueError('Invalid payment gateway environment.')
                payload={'mid':mid,'merchant_key':merchant_key,'website_name':(form.get('gateway_website','DEFAULT').strip() or 'DEFAULT'),'environment':env}
                instance_id=Path(row['instance_path']).parent.name
                derived=base64.urlsafe_b64encode(hmac.new(config.MASTER_INSTANCE_KEY.encode(),instance_id.encode(),hashlib.sha256).digest()).decode()
                try:
                    from cryptography.fernet import Fernet
                    encrypted=Fernet(derived.encode()).encrypt(json.dumps(payload).encode()).decode()
                except Exception as exc: raise ValueError('Gateway encryption failed. Check the master encryption key.') from exc
                setv('payment_gateway_blob',encrypted); setv('payment_gateway_provider','paytm'); setv('payment_gateway_environment',env)
        setv('approval_broadcast_note',text_settings['proof_note'])
        proof_channel=text_settings['proof_channel'].strip()
        if proof_channel.startswith('https://t.me/'):
            parts=proof_channel.rstrip('/').split('/')
            if len(parts)>=5 and parts[-2]=='c' and parts[-1].isdigit(): proof_channel='-100'+parts[-1]
            elif len(parts)>=4 and parts[-1] and not parts[-1].startswith('+'): proof_channel='@'+parts[-1]
            else: raise ValueError('Private/invite Telegram links are not valid log-channel targets. Use channel ID or @username.')
            setv('proof_channel',proof_channel)
        if proof_channel and not (proof_channel.startswith('@') or (proof_channel.startswith('-100') and proof_channel[4:].isdigit())): raise ValueError('Proof channel should be @channelusername or a numeric -100 chat ID')
        c.execute('CREATE TABLE IF NOT EXISTS admin_log_channels(user_id INTEGER PRIMARY KEY,channel TEXT NOT NULL,updated_at TEXT DEFAULT CURRENT_TIMESTAMP)')
        if proof_channel:
            c.execute('INSERT OR REPLACE INTO admin_log_channels(user_id,channel,updated_at) VALUES(?,?,CURRENT_TIMESTAMP)',(int(row['admin_id']),proof_channel))
        else:
            c.execute('DELETE FROM admin_log_channels WHERE user_id=?',(int(row['admin_id']),))
        # Rebuild the builder-managed button rows to make Remove truly remove and shift rows.
        c.execute('DELETE FROM buttons WHERE btn_id BETWEEN 1 AND 30')
        c.execute('DELETE FROM menu_buttons WHERE btn_id BETWEEN 1 AND 30')
        for i in range(1,31):
            name=form.get(f'plan_name_{i}','').strip()[:60]; price=form.get(f'plan_price_{i}','0').strip() or '0'; color=form.get(f'plan_color_{i}','R')
            if not price.isdigit(): raise ValueError('Plan prices must be non-negative integers.')
            if color not in {'R','G','B'}: color='R'
            if i<=6 or name:
                if name: c.execute('INSERT OR REPLACE INTO buttons(btn_id,text,price) VALUES(?,?,?)',(i,name,int(price)))
                else: c.execute('DELETE FROM buttons WHERE btn_id=?',(i,))
                setv(f'btn_color_{i}',color)
            mn=form.get(f'menu_name_{i}','').strip()[:80]; link=_valid_url_or_empty(form.get(f'menu_link_{i}')); mcolor=form.get(f'menu_color_{i}','R')
            if mcolor not in {'R','G','B'}: mcolor='R'
            if i<=6 or mn:
                if mn: c.execute('INSERT OR REPLACE INTO menu_buttons(btn_id,text,link) VALUES(?,?,?)',(i,mn,link))
                else: c.execute('DELETE FROM menu_buttons WHERE btn_id=?',(i,))
                setv(f'menu_color_{i}',mcolor)
        c.commit()
    except Exception:
        try: c.rollback()
        except Exception: pass
        for media_path in locals().get('created_media', []):
            try: Path(media_path).unlink(missing_ok=True)
            except Exception: pass
        raise
    finally:
        c.close()


def _builder_write(row,form):
    """Save a builder form with SQLite lock waiting and bounded retry."""
    last_error = None
    for attempt in range(4):
        try:
            return _builder_write_once(row, form)
        except sqlite3.OperationalError as exc:
            last_error = exc
            if 'locked' not in str(exc).lower() and 'busy' not in str(exc).lower():
                raise
            if attempt == 3:
                raise RuntimeError('Database is busy. No settings were partially saved; wait a moment and retry.') from exc
            time.sleep(0.35 * (attempt + 1))
    if last_error:
        raise last_error

def _csrf_guard(): return _auth() and _check_csrf()
def _admin_username(admin_id):
    try:
        token=config.BOT_TOKEN; url=f'https://api.telegram.org/bot{token}/getChat?chat_id={urllib.parse.quote(str(admin_id))}'
        with urllib.request.urlopen(url,timeout=3) as resp: data=json.loads(resp.read().decode('utf-8'))
        return data.get('result',{}).get('username','') or ''
    except Exception: return ''
def _admin_display_name(admin_id):
    try:
        token=config.BOT_TOKEN
        url=f'https://api.telegram.org/bot{token}/getChat?chat_id={urllib.parse.quote(str(admin_id))}'
        with urllib.request.urlopen(url,timeout=3) as resp: data=json.loads(resp.read().decode('utf-8'))
        chat=data.get('result',{}); name=' '.join(x for x in (chat.get('first_name',''),chat.get('last_name','')) if x).strip()
        return ('@'+chat['username']) if chat.get('username') else (name or str(admin_id))
    except Exception: return str(admin_id)

@app.route('/',methods=['GET','POST'])
def index():
    if _auth(): return redirect(url_for('dashboard'))
    error=''
    if request.method=='POST':
        if not _check_csrf(): return 'Invalid CSRF',403
        ip=request.remote_addr or 'unknown'
        if not _login_limiter(ip): return 'Too many login attempts. Try again after 10 minutes.',429
        if _login_ok(request.form.get('username','').strip(),request.form.get('password','')):
            _LOGIN_ATTEMPTS.pop(ip,None); session.clear(); session['father_admin_authenticated']=True; session['csrf']=secrets.token_urlsafe(32); session.permanent=True; return redirect(url_for('dashboard'))
        _login_fail(ip); error='Username or password incorrect.'
    return render_template_string(LOGIN,error=error,csrf=_csrf())
@app.errorhandler(413)
def upload_too_large(_error):
    return 'Upload too large. Each file is limited to 100 MB; welcome-video sets can contain up to 7 files. Check the combined upload size and try again.', 413


@app.post('/broadcast/all')
def broadcast_all_son_bots():
    if not _csrf_guard(): return 'Unauthorized',403
    message=request.form.get('message','').strip()
    try:
        result=provisioner.broadcast_text_all_son_bots(message)
        _flash(f"Broadcast complete: {result['sent']} sent, {result['failed']} failed, {result['total']} total recipients.\n"+'\n'.join(result['details'][:25]))
    except Exception as e: _flash('Broadcast failed: '+str(e)[:200])
    return redirect(url_for('dashboard')+'#broadcast')

@app.post('/api/chat/incoming')
def chat_incoming_api():
    secret=os.getenv('FATHER_BUILDER_API_SECRET','') or config.MASTER_INSTANCE_KEY
    if not secret or not hmac.compare_digest(request.headers.get('X-PX9-Builder-Key',''),secret): return {'error':'unauthorized'},401
    data=request.get_json(silent=True) or {}; iid=str(data.get('instance_id',''))
    if not iid or any(ch not in '0123456789abcdef' for ch in iid.lower()): return {'error':'invalid instance'},400
    row=next((r for r in db.list_bots() if Path(r['instance_path']).parent.name==iid and r['status']=='RUNNING'),None)
    if not row: return {'error':'bot unavailable'},404
    try:
        cid=db.support_add_message(iid,int(row['id']),row['bot_username'],int(data['user_id']),data.get('username',''),data.get('first_name',''),data.get('last_name',''),'USER',data.get('text',''),data.get('file_id',''),data.get('media_type',''),data.get('message_id'))
        return {'ok':True,'chat_id':cid}
    except Exception as e: return {'error':str(e)[:180]},400

@app.post('/chat/reply/<int:chat_id>')
def chat_reply(chat_id):
    if not _csrf_guard(): return 'Unauthorized',403
    chat,msgs=db.support_get_chat(chat_id)
    if not chat: return 'Chat not found',404
    text=request.form.get('text','').strip(); upload=request.files.get('media'); media_id=''; media_type=''
    if upload and upload.filename:
        name=upload.filename.lower(); media_type='photo' if name.endswith(('.jpg','.jpeg','.png','.webp')) else ('video' if name.endswith(('.mp4','.mov','.m4v')) else ('audio' if name.endswith(('.mp3','.wav','.ogg')) else 'document'))
    if not text and not (upload and upload.filename): _flash('Enter a message or attach media.'); return redirect(url_for('dashboard')+'#chat')
    row=db.get_bot_by_id(chat['bot_id'])
    if not row or row['status']!='RUNNING': _flash('The Son Bot is not active.'); return redirect(url_for('dashboard')+'#chat')
    try:
        token=provisioner.decrypt_token(row['bot_token_enc']); base=f'https://api.telegram.org/bot{token}/'
        import requests as _rq
        payload={'chat_id':int(chat['user_id'])}
        files=None
        if upload and upload.filename:
            method={'photo':'sendPhoto','video':'sendVideo','document':'sendDocument','audio':'sendAudio'}[media_type]
            field=media_type; payload.update({'caption':text[:1024]}); files={field:(upload.filename,upload.stream,upload.mimetype or 'application/octet-stream')}
        else: method='sendMessage'; payload.update({'text':text[:4096]})
        resp=_rq.post(base+method,data=payload,files=files,timeout=60); result=resp.json()
        if not result.get('ok'): raise RuntimeError(result.get('description','Telegram delivery failed'))
        sent=result.get('result',{}); fid=''; mtype=''
        if upload and upload.filename:
            mtype=media_type; media_obj=sent.get(media_type) or sent.get('document') or sent.get('audio') or []
            if isinstance(media_obj,list): media_obj=media_obj[-1] if media_obj else {}
            fid=media_obj.get('file_id','') if isinstance(media_obj,dict) else ''
        db.support_add_message(chat['instance_id'],chat['bot_id'],chat['bot_username'],chat['user_id'],chat['username'],chat['first_name'],chat['last_name'],'ADMIN',text,fid,mtype,sent.get('message_id'))
        _flash('Reply sent to Telegram user.')
    except Exception as e: _flash('Reply failed: '+str(e)[:180])
    return redirect(url_for('dashboard')+'#chat')

@app.post('/chat/auto-delete')
def chat_auto_delete():
    if not _csrf_guard(): return 'Unauthorized',403
    try: hours=int(request.form.get('hours','0')); db.support_set_auto_delete(hours); _flash('Chat auto-delete setting saved.')
    except Exception: _flash('Invalid auto-delete time.')
    return redirect(url_for('dashboard')+'#chat')

@app.route('/health')
def health(): return 'ok',200
@app.route('/logout')
def logout(): session.clear(); return redirect(url_for('index'))
def _backup_fernet():
    from cryptography.fernet import Fernet
    try:
        return Fernet((config.MASTER_INSTANCE_KEY or '').encode())
    except Exception as exc:
        raise RuntimeError('MASTER_INSTANCE_KEY must be the same valid Fernet key on both Father Bot installations.') from exc

@app.post('/data/export')
def export_all_data():
    if not _csrf_guard(): return 'Unauthorized',403
    try:
        db_path=Path(config.DB_PATH).resolve()
        root=Path(config.INSTANCE_ROOT).resolve()
        if not db_path.is_file(): raise RuntimeError('Father Bot database was not found.')
        payload=io.BytesIO()
        with zipfile.ZipFile(payload,'w',zipfile.ZIP_DEFLATED,allowZip64=True) as archive:
            archive.write(db_path,'father/landing_bot.db')
            if root.exists():
                for item in root.rglob('*'):
                    if item.is_file() and not any(part in {'__pycache__','.git'} for part in item.parts):
                        archive.write(item,'instances/'+item.relative_to(root).as_posix())
            manifest={'format':'PX9-FATHER-FULL-BACKUP','version':1,'created_at':datetime.datetime.utcnow().isoformat()+'Z','father_admin_id':config.ADMIN_ID,'father_admin_ids':list(getattr(config,'ADMIN_IDS',[config.ADMIN_ID]))}
            archive.writestr('manifest.json',json.dumps(manifest))
        encrypted=_backup_fernet().encrypt(payload.getvalue())
        from flask import send_file
        return send_file(io.BytesIO(encrypted),mimetype='application/octet-stream',as_attachment=True,download_name='father_all_data.pxbackup')
    except Exception as exc:
        _flash('Backup failed: '+str(exc)[:180])
        return redirect(url_for('dashboard')+'#data-transfer')

@app.post('/data/import')
def import_all_data():
    if not _csrf_guard(): return 'Unauthorized',403
    upload=request.files.get('backup_file')
    if not upload or not upload.filename:
        _flash('Choose a .pxbackup file first.')
        return redirect(url_for('dashboard')+'#data-transfer')
    rollback=None
    target_root=None
    target_db=None
    stage=None
    try:
        encrypted=upload.read()
        if not encrypted or len(encrypted)>700*1024*1024:
            raise ValueError('Backup is empty or exceeds the 700 MB import limit.')
        raw=_backup_fernet().decrypt(encrypted)
        target_root=Path(config.INSTANCE_ROOT).resolve()
        target_db=Path(config.DB_PATH).resolve()
        stage=target_root.parent/('px_restore_'+secrets.token_hex(6))
        stage.mkdir(parents=True)
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            names=archive.namelist()
            if 'manifest.json' not in names or 'father/landing_bot.db' not in names:
                raise ValueError('This is not a supported Father Bot full backup.')
            manifest=json.loads(archive.read('manifest.json'))
            if manifest.get('format')!='PX9-FATHER-FULL-BACKUP':
                raise ValueError('Unsupported backup format.')
            for name in names:
                part=Path(name)
                if part.is_absolute() or '..' in part.parts or '\\\\' in name:
                    raise ValueError('Unsafe path in backup.')
            archive.extractall(stage)
        new_db=stage/'father'/'landing_bot.db'
        check=sqlite3.connect(f'file:{new_db}?mode=ro',uri=True)
        integrity=check.execute('PRAGMA quick_check').fetchone()
        check.close()
        if not integrity or integrity[0]!='ok': raise ValueError('Backup database failed integrity validation.')
        current=db.list_bots()
        for row in current:
            pid=int(row['pid'] or 0)
            if pid:
                try: os.killpg(pid,signal.SIGTERM)
                except Exception:
                    try: os.kill(pid,signal.SIGTERM)
                    except Exception: pass
        time.sleep(1)
        target_root.parent.mkdir(parents=True,exist_ok=True)
        target_db.parent.mkdir(parents=True,exist_ok=True)
        rollback=stage/'rollback'
        rollback.mkdir()
        if target_db.exists(): shutil.copy2(target_db,rollback/'landing_bot.db')
        if target_root.exists(): shutil.copytree(target_root,rollback/'instances',dirs_exist_ok=True)
        new_instances=stage/'instances'
        if target_root.exists(): shutil.rmtree(target_root)
        if new_instances.exists(): shutil.copytree(new_instances,target_root,dirs_exist_ok=True)
        shutil.copy2(new_db,target_db)
        db.init_db()
        conn=db.conn()
        imported=conn.execute('SELECT id,instance_path,admin_id,bot_token_enc,status FROM bots').fetchall()
        conn.close()
        for row in imported:
            iid=Path(row['instance_path']).parent.name
            new_instance=target_root/iid/'bot'
            if not new_instance.is_dir():
                raise RuntimeError(f'Son Bot folder missing from backup (record {row["id"]}).')
            conn=db.conn()
            conn.execute('UPDATE bots SET instance_path=?,pid=NULL WHERE id=?',(str(new_instance),row['id']))
            conn.commit()
            conn.close()
        for row in db.list_bots():
            if row['status']!='RUNNING': continue
            token=provisioner.decrypt_token(row['bot_token_enc'])
            proc=provisioner.start_process(row['instance_path'],token,row['admin_id'],Path(row['instance_path']).parent.name)
            conn=db.conn()
            conn.execute('UPDATE bots SET pid=? WHERE id=?',(proc.pid,row['id']))
            conn.commit()
            conn.close()
        # Send each Son Bot admin a small migration hand-off pack when that admin has opened the bot before.
        for row in db.list_bots():
            if row['status']!='RUNNING': continue
            try:
                token=provisioner.decrypt_token(row['bot_token_enc'])
                botdb=Path(row['instance_path'])/'bot_database.db'
                handoff=stage/'handoff'/str(row['id'])
                handoff.mkdir(parents=True,exist_ok=True)
                cfgfile=handoff/'bot_config.json'
                read=sqlite3.connect(f'file:{botdb}?mode=ro',uri=True)
                settings={k:v for k,v in read.execute('SELECT key,value FROM settings').fetchall() if k not in {'payment_gateway_blob'}}
                plans=read.execute('SELECT btn_id,text,price FROM buttons ORDER BY btn_id').fetchall()
                menus=read.execute('SELECT btn_id,text,link FROM menu_buttons ORDER BY btn_id').fetchall()
                read.close()
                cfgfile.write_text(json.dumps({'settings':settings,'plans':plans,'menu_buttons':menus},ensure_ascii=False,indent=2),encoding='utf-8')
                userdb=handoff/'user_database.db'
                shutil.copy2(botdb,userdb)
                api=f'https://api.telegram.org/bot{token}/sendDocument'
                for file_path,caption in [(cfgfile,'Son Bot configuration export (UPI, messages, theme and buttons).'),(userdb,'Son Bot database export (users, payments and dashboard records).')]:
                    with open(file_path,'rb') as handle:
                        requests.post(api,data={'chat_id':row['admin_id'],'caption':caption},files={'document':(file_path.name,handle)},timeout=60).raise_for_status()
                requests.post(f'https://api.telegram.org/bot{token}/sendMessage',data={'chat_id':row['admin_id'],'text':'✅ Father Bot migration completed. Your Son Bot configuration and user database files are attached. The bot has already been restored; no manual setup is required. Keep these files private.'},timeout=20)
            except Exception:
                # Delivery can fail if the admin has not opened the Son Bot or Telegram is unavailable.
                pass
        _flash(f'Import complete: restored {len(imported)} Son Bot records, databases, media and configuration. Admin hand-off files were sent where Telegram delivery was available.')
    except Exception as exc:
        recovery=''
        try:
            if rollback and rollback.exists() and target_root and target_db:
                for row in db.list_bots():
                    pid=int(row['pid'] or 0)
                    if pid:
                        try: os.killpg(pid,signal.SIGTERM)
                        except Exception: pass
                if target_root.exists(): shutil.rmtree(target_root)
                if (rollback/'instances').exists(): shutil.copytree(rollback/'instances',target_root,dirs_exist_ok=True)
                if (rollback/'landing_bot.db').exists(): shutil.copy2(rollback/'landing_bot.db',target_db)
                db.init_db()
                for row in db.list_bots():
                    if row['status']=='RUNNING':
                        try:
                            token=provisioner.decrypt_token(row['bot_token_enc'])
                            proc=provisioner.start_process(row['instance_path'],token,row['admin_id'],Path(row['instance_path']).parent.name)
                            conn=db.conn(); conn.execute('UPDATE bots SET pid=? WHERE id=?',(proc.pid,row['id'])); conn.commit(); conn.close()
                        except Exception: pass
                recovery=' Previous data was restored from the safety copy.'
        except Exception as recovery_exc:
            recovery=' Automatic rollback failed: '+str(recovery_exc)[:100]
        _flash('Import failed: '+str(exc)[:180]+'.'+recovery)
    finally:
        if stage: shutil.rmtree(stage,ignore_errors=True)
    return redirect(url_for('dashboard')+'#data-transfer')

@app.route('/dashboard')
def dashboard():
    if not _auth(): return redirect(url_for('index'))
    bots=_bots_with_metrics(); stats=_father_stats(bots); subs=db.premium_users()
    c=db.conn(); keys=c.execute('SELECT * FROM father_premium_keys ORDER BY id DESC LIMIT 200').fetchall(); c.close()
    chats=db.support_list_chats(); chat_messages={ch['id']:db.support_get_chat(ch['id'])[1] for ch in chats}
    c=db.conn(); setting=c.execute("SELECT value FROM father_settings WHERE name='chat_auto_delete_hours'").fetchone(); c.close()
    return render_template_string(DASH,bots=bots,stats=stats,subs=subs,keys=keys,csrf=_csrf(),messages=list(session.pop('flash_messages',[])),web_username=_current_username(),chats=chats,chat_messages=chat_messages,chat_delete_hours=(setting['value'] if setting else '0'))
@app.post('/keys/create')
def create_premium_key():
    if not _csrf_guard(): return 'Unauthorized',403
    try:
        plan=request.form.get('plan','ELITE').strip()[:50]; users=int(request.form.get('users',1)); slots=int(request.form.get('bots',1)); days=int(request.form.get('days',30)); price=int(request.form.get('price',0))
        if not (1<=users<=10000 and 1<=slots<=100 and 1<=days<=3650 and 0<=price<=10000000): raise ValueError('Values out of range.')
        raw=db.create_premium_key(config.ADMIN_ID,plan,users,slots,days,price)
        _flash('NEW KEY (copy it now — full key is shown only at creation):\n'+raw)
    except Exception as e: _flash('Key creation failed: '+str(e)[:160])
    return redirect(url_for('dashboard')+'#keys')
@app.post('/keys/<int:key_id>/toggle')
def key_toggle(key_id):
    if not _csrf_guard(): return 'Unauthorized',403
    c=db.conn(); row=c.execute('SELECT status FROM father_premium_keys WHERE id=?',(key_id,)).fetchone()
    if row: c.execute('UPDATE father_premium_keys SET status=? WHERE id=?',('INACTIVE' if row['status']=='ACTIVE' else 'ACTIVE',key_id)); c.commit()
    c.close(); _flash('Key status updated.'); return redirect(url_for('dashboard')+'#keys')
@app.post('/premium/remove')
def remove_premium():
    if not _csrf_guard(): return 'Unauthorized',403
    try: uid=int(request.form.get('user_id',0)); ok=db.remove_premium(uid); _flash(f'Premium removed for user {uid}.' if ok else 'No active premium found for that ID.')
    except Exception: _flash('Invalid user ID.')
    return redirect(url_for('dashboard')+'#premium')
@app.post('/bots/<int:bot_id>/revoke')
def revoke_bot(bot_id):
    if not _csrf_guard(): return 'Unauthorized',403
    row=db.get_bot_by_id(bot_id)
    if row and row['status']!='REVOKED':
        try: provisioner.stop_bot(row); _flash(f'Bot @{row["bot_username"]} revoked.')
        except Exception: _flash('Bot could not be revoked; inspect runtime logs.')
    return redirect(url_for('dashboard')+'#bots')
@app.post('/login/change')
def change_login():
    if not _csrf_guard(): return 'Unauthorized',403
    username=request.form.get('username','').strip()[:60]; password=request.form.get('password',''); confirm=request.form.get('confirm','')
    if len(username)<3 or len(password)<12 or password!=confirm: _flash('Username must be 3+ chars; password 12+ chars and confirmation must match.')
    else: db.setting('father_web_username',username); db.setting('father_web_password_hash',hashlib.sha256(password.encode()).hexdigest()); _flash('Login updated. Use new credentials at next login.')
    return redirect(url_for('dashboard')+'#login')
@app.post('/login/reset')
def reset_login():
    if not _csrf_guard(): return 'Unauthorized',403
    username,password=reset_web_credentials()
    _flash(f'Generated recovery credentials (copy now): Username: {username} | Password: {password}')
    return redirect(url_for('dashboard')+'#login')
@app.post('/api/builder/password')
def builder_password_api():
    secret=os.getenv('FATHER_BUILDER_API_SECRET','') or config.MASTER_INSTANCE_KEY
    if not secret or secret.startswith('CHANGE_THIS'): return {'error':'builder API not configured'},503
    supplied=request.headers.get('X-PX9-Builder-Key','')
    if not hmac.compare_digest(supplied,secret): return {'error':'unauthorized'},401
    payload=request.get_json(silent=True) or {}; instance_id=str(payload.get('instance_id',''))
    if not instance_id or len(instance_id)>40 or any(ch not in '0123456789abcdef' for ch in instance_id.lower()): return {'error':'invalid instance'},400
    row=None
    for candidate in db.list_bots():
        try:
            if Path(candidate['instance_path']).parent.name==instance_id and candidate['status']=='RUNNING': row=candidate; break
        except Exception: continue
    if not row: return {'error':'bot unavailable'},404
    base=(os.getenv('FATHER_BOT_WEB_URL','') or os.getenv('FATHER_WEB_URL','')).strip().rstrip('/')
    if not base: return {'error':'FATHER_BOT_WEB_URL is not configured'},503
    if not base.startswith(('https://','http://')): return {'error':'FATHER_BOT_WEB_URL must include http:// or https://'},503
    raw=secrets.token_urlsafe(14); expiry=time.time()+300
    db.setting(_builder_key(row['id'],'password_hash'),hashlib.sha256(raw.encode()).hexdigest())
    db.setting(_builder_key(row['id'],'expires'),str(expiry))
    return {'url':f'{base}/builder/{row["id"]}','username':'ADMIN','admin_id':str(row['admin_id']),'admin_username':_admin_username(row['admin_id']),'bot_username':row['bot_username'],'password':raw,'expires_in':300}

@app.post('/bots/<int:bot_id>/builder-password')
def builder_password(bot_id):
    if not _csrf_guard(): return 'Unauthorized',403
    row=_active_bot(bot_id)
    if not row: _flash('Bot is inactive.'); return redirect(url_for('dashboard')+'#bots')
    raw=secrets.token_urlsafe(14); expiry=time.time()+300
    db.setting(_builder_key(bot_id,'password_hash'),hashlib.sha256(raw.encode()).hexdigest()); db.setting(_builder_key(bot_id,'expires'),str(expiry))
    _flash(f'Builder URL: {request.url_root.rstrip("/")}/builder/{bot_id}\nUsername: ADMIN or {row["admin_id"]}\n5-minute one-time password: {raw}')
    return redirect(url_for('dashboard')+'#bots')
@app.route('/builder/<int:bot_id>',methods=['GET','POST'])
def builder_login(bot_id):
    row=_active_bot(bot_id)
    if not row: return 'Bot inactive/not found',404
    if session.get('builder_auth_bot')==int(bot_id) and session.get('builder_session_exp',0)>time.time(): return redirect(url_for('builder_page',bot_id=bot_id))
    error=''
    if request.method=='POST':
        if not _check_csrf(): return 'Invalid CSRF',403
        ip=request.remote_addr or 'unknown'; attempt_key=f'{ip}:{bot_id}'
        bucket=[t for t in _BUILDER_ATTEMPTS.get(attempt_key,[]) if time.time()-t<600]; _BUILDER_ATTEMPTS[attempt_key]=bucket
        if len(bucket)>=5: return 'Too many login attempts. Wait 10 minutes.',429
        username=request.form.get('username','').strip(); pw=request.form.get('password','')
        expires=float(db.setting(_builder_key(bot_id,'expires')) or 0); stored=db.setting(_builder_key(bot_id,'password_hash')) or ''
        username_ok=username.upper()=='ADMIN' or username==str(row['admin_id']) or username.lstrip('@').lower()==str(row['bot_username'] or '').lower() or username.lstrip('@').lower()==_admin_username(row['admin_id']).lower()
        if username_ok and expires>time.time() and stored and hmac.compare_digest(hashlib.sha256(pw.encode()).hexdigest(),stored):
            _BUILDER_ATTEMPTS.pop(attempt_key,None)
            session['builder_auth_bot']=int(bot_id); session['builder_session_exp']=time.time()+1800; session['csrf']=secrets.token_urlsafe(32); session.permanent=True
            db.setting(_builder_key(bot_id,'password_hash'),''); db.setting(_builder_key(bot_id,'expires'),'0'); return redirect(url_for('builder_page',bot_id=bot_id))
        bucket.append(time.time()); _BUILDER_ATTEMPTS[attempt_key]=bucket
        error='Invalid username/password or the five-minute password has expired.'
    return render_template_string(BUILDER_LOGIN,error=error,csrf=_csrf(),bot_username=row['bot_username'],admin_id=row['admin_id'])
@app.route('/builder/<int:bot_id>/setup')
def builder_page(bot_id):
    if session.get('builder_auth_bot')!=int(bot_id) or session.get('builder_session_exp',0)<=time.time(): return redirect(url_for('builder_login',bot_id=bot_id))
    row=_active_bot(bot_id)
    if not row: return 'Bot inactive/not found',404
    try: s,plans,menu,stats=_builder_read(row)
    except Exception as e: return 'Bot database read failed: '+html.escape(str(e)),500
    try:
        from provisioner import _payment_gateway_status as _x
    except Exception: pass
    gateway=(f"Configured (encrypted · {s.get('payment_gateway_environment','unknown')})" if s.get('payment_gateway_blob') else 'Not configured')
    return render_template_string(BUILDER,bot_id=bot_id,bot_username=row['bot_username'],admin_id=row['admin_id'],admin_name=_admin_display_name(row['admin_id']),stats=stats,theme=s.get('selected_theme','1'),restrict=s.get('restrict_content','0'),welcome_type=s.get('welcome_media_type','none'),welcome_url=s.get('welcome_media_url',''),welcome_video_count=len(json.loads(s.get('welcome_video_files') or '[]')) if isinstance(json.loads(s.get('welcome_video_files') or '[]'),list) else 0,welcome_text=s.get('welcome_text',''),welcome_delete=s.get('welcome_auto_delete','0'),premium_type=s.get('premium_media_type','none'),premium_url=s.get('premium_media_url',''),premium_text=s.get('premium_text',''),approve_type=s.get('approval_media_type','none'),approve_url=s.get('approval_media_url',''),approve_text=s.get('approval_text',''),proof_channel=s.get('proof_channel',''),proof_note=s.get('proof_note',''),upi=s.get('upi_id',''),upi_name=s.get('upi_name',''),permanent_upi=s.get('permanent_upi_id',''),demo=s.get('demo_link',''),contact=s.get('contact_link',''),plans=plans,menu=menu,gateway_status=gateway,csrf=_csrf(),messages=list(session.pop('builder_flash',[])))
@app.post('/builder/<int:bot_id>/save')
def builder_save(bot_id):
    if session.get('builder_auth_bot')!=int(bot_id) or session.get('builder_session_exp',0)<=time.time(): return redirect(url_for('builder_login',bot_id=bot_id))
    if not _check_csrf(): return 'Invalid CSRF',403
    row=_active_bot(bot_id)
    if not row: return 'Bot inactive/not found',404
    try: _builder_write(row,request.form); session['builder_flash']=['Saved and applied configuration for this bot. Uploaded media is stored locally with this Son Bot.']
    except Exception as e: session['builder_flash']=['Save failed: '+str(e)[:180]]
    return redirect(url_for('builder_page',bot_id=bot_id))
@app.post('/builder/<int:bot_id>/password-change')
def builder_password_change(bot_id):
    if session.get('builder_auth_bot')!=int(bot_id) or session.get('builder_session_exp',0)<=time.time(): return redirect(url_for('builder_login',bot_id=bot_id))
    if not _check_csrf(): return 'Invalid CSRF',403
    row=_active_bot(bot_id)
    if not row: return 'Bot inactive/not found',404
    raw=secrets.token_urlsafe(14); db.setting(_builder_key(bot_id,'password_hash'),hashlib.sha256(raw.encode()).hexdigest()); db.setting(_builder_key(bot_id,'expires'),str(time.time()+300))
    session['builder_flash']=[f'New one-time login password (5 minutes): {raw}. Use ADMIN or {row["admin_id"]}.']
    return redirect(url_for('builder_page',bot_id=bot_id)+'#password')

@app.route('/builder/<int:bot_id>/logout')
def builder_logout(bot_id):
    if session.get('builder_auth_bot')==int(bot_id):
        session.pop('builder_auth_bot',None); session.pop('builder_session_exp',None)
    return redirect(url_for('builder_login',bot_id=bot_id))

def run_webpanel():
    pw=_password()
    if not pw: print('Father web panel disabled (FATHER_WEB_PASSWORD not set).'); return
    if len(pw)<12: print('WARNING: FATHER_WEB_PASSWORD should be at least 12 characters.')
    if not app.secret_key:
        key=config.MASTER_INSTANCE_KEY
        if not key or key.startswith('CHANGE_THIS'): raise RuntimeError('Set FATHER_WEB_SECRET or a strong MASTER_INSTANCE_KEY before enabling web panel.')
        app.secret_key=hashlib.sha256((key+'father-web-session').encode()).hexdigest()
    port=int(os.getenv('PORT','8080')); print(f'Father web panel listening on 0.0.0.0:{port}'); serve(app,host='0.0.0.0',port=port,threads=8)
def start_webpanel_thread():
    if not _password(): return None
    return threading.Thread(target=run_webpanel,daemon=True,name='father-webpanel').start()
