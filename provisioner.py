import os, shutil, subprocess, sys, signal, time, secrets, hashlib, sqlite3, requests, hmac, base64
from pathlib import Path
from cryptography.fernet import Fernet
import config, database as db

def _fernet():
    try: return Fernet(config.MASTER_INSTANCE_KEY.encode())
    except Exception as e: raise RuntimeError("MASTER_INSTANCE_KEY must be a valid Fernet key.") from e

def encrypt_token(token): return _fernet().encrypt(token.encode()).decode()
def decrypt_token(value): return _fernet().decrypt(value.encode()).decode()

def validate_token(token):
    if ":" not in token or len(token)<20: return None
    try:
        r=requests.get(f"https://api.telegram.org/bot{token}/getMe",timeout=12)
        if r.ok and r.json().get("ok"): return r.json()["result"]
    except Exception: pass
    return None

def _premium_key():
    return "PX-CUSTOM-"+secrets.token_urlsafe(20).upper().replace("-","_")

def _seed_premium(instance, raw, user_limit, revenue_limit, days, created_by):
    # Import the original PX9V database module inside the provisioned environment.
    env=os.environ.copy()
    env["BOT_TOKEN"]="000000000:PROVISIONING_PLACEHOLDER"
    env["PERMANENT_ADMIN"]=str(created_by)
    env["DB_NAME"]="bot_database.db"
    subprocess.run([sys.executable,"-c",(
        "import database,hashlib,sqlite3; database.init_db(); "
        "h=hashlib.sha256(%r.encode()).hexdigest(); c=sqlite3.connect('bot_database.db'); "
        "c.execute('INSERT INTO premium_keys(key_hash,key_hint,plan,created_by,custom_user_limit,custom_revenue_limit,custom_days) VALUES(?,?,?,?,?,?,?)',"
        "(h,%r,'CUSTOM',%d,%d,%d,%d)); c.commit(); c.close()"
    )%(raw,raw[-6:],int(created_by),int(user_limit),int(revenue_limit),int(days))],
      cwd=instance,env=env,check=True)

def start_process(instance_root, bot_token, admin_id, instance_id=None):
    root=Path(instance_root)
    log=open(root/"runtime.log","a",encoding="utf-8")
    # Derive a unique Fernet key per customer bot from the landing master key.
    # The derived key is injected at runtime and is not written into the bot .env.
    instance_id = str(instance_id or root.parent.name)
    derived = base64.urlsafe_b64encode(hmac.new(config.MASTER_INSTANCE_KEY.encode(), instance_id.encode(), hashlib.sha256).digest()).decode()
    child_env={**os.environ,"BOT_TOKEN":bot_token,"PERMANENT_ADMIN":str(admin_id),"DB_NAME":"bot_database.db","FATHER_ADMIN_IDS":",".join(str(x) for x in getattr(config, "ADMIN_IDS", [config.ADMIN_ID])),"PAYMENT_ENCRYPTION_KEY":derived,"PX9_INSTANCE_ID":instance_id,"FATHER_BOT_WEB_URL":os.getenv("FATHER_BOT_WEB_URL",os.getenv("FATHER_WEB_URL","")),"FATHER_BUILDER_API_SECRET":os.getenv("FATHER_BUILDER_API_SECRET",config.MASTER_INSTANCE_KEY)}
    proc=subprocess.Popen([sys.executable,"main.py"],cwd=root,env=child_env,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
    return proc

def resume_running():
    for row in db.list_bots():
        if row["status"]!="RUNNING": continue
        try:
            os.kill(int(row["pid"]),0)
            continue
        except Exception: pass
        try:
            token=decrypt_token(row["bot_token_enc"])
            proc=start_process(row["instance_path"],token,row["admin_id"],Path(row["instance_path"]).parent.name)
            c=db.conn(); c.execute("UPDATE bots SET pid=? WHERE id=?",(proc.pid,row["id"])); c.commit(); c.close()
        except Exception:
            pass

def monitor_running():
    # Lightweight supervisor for customer PX9V processes.
    while True:
        time.sleep(20)
        for row in db.list_bots():
            if row["status"]!="RUNNING": continue
            try: os.kill(int(row["pid"]),0)
            except Exception:
                try:
                    token=decrypt_token(row["bot_token_enc"])
                    proc=start_process(row["instance_path"],token,row["admin_id"],Path(row["instance_path"]).parent.name)
                    c=db.conn(); c.execute("UPDATE bots SET pid=? WHERE id=?",(proc.pid,row["id"])); c.commit(); c.close()
                except Exception: pass

def provision(owner_id, admin_id, bot_token, key_row):
    me=validate_token(bot_token)
    if not me: raise ValueError("Invalid Telegram bot token or Telegram API unavailable.")
    username=me.get("username") or ""
    if not username: raise ValueError("The supplied bot token has no public username.")
    iid=secrets.token_hex(8)
    instance=Path(config.INSTANCE_ROOT)/iid
    instance.mkdir(parents=True,exist_ok=True)
    shutil.copytree(config.TEMPLATE_ROOT,instance/"bot",dirs_exist_ok=True)
    root=instance/"bot"
    env=(root/".env")
    lines=[
      f"BOT_TOKEN={bot_token}", f"PERMANENT_ADMIN={int(admin_id)}",
      f"DB_NAME=bot_database.db",
      f"FATHER_ADMIN_IDS={','.join(str(x) for x in getattr(config, 'ADMIN_IDS', [config.ADMIN_ID]))}"
    ]
    env.write_text("\n".join(lines)+"\n",encoding="utf-8")
    premium_raw=None
    if key_row["premium_enabled"]:
        premium_raw=_premium_key()
        _seed_premium(str(root),premium_raw,key_row["premium_user_limit"],key_row["premium_revenue_limit"],key_row["premium_days"],admin_id)
    proc=start_process(root,bot_token,admin_id,iid)
    time.sleep(3)
    if proc.poll() is not None:
        try:
            proc.kill()
        except Exception:
            pass
        raise RuntimeError("PX9V process exited during startup. Check runtime.log.")
    bid=db.add_bot((int(owner_id),int(me["id"]),username,encrypt_token(bot_token),int(key_row["id"]),int(admin_id),premium_raw,
        key_row["premium_user_limit"],key_row["premium_revenue_limit"],key_row["premium_days"],str(root),proc.pid,"RUNNING"))
    return bid,username,premium_raw

def stop_bot(row):
    pid=row["pid"]
    if pid:
        try: os.killpg(int(pid),signal.SIGTERM)
        except Exception:
            try: os.kill(int(pid),signal.SIGTERM)
            except Exception: pass
    db.revoke_bot(row["id"])
    if config.REVOKE_DELETE_FILES:
        shutil.rmtree(Path(row["instance_path"]).parents[0],ignore_errors=True)


def broadcast_text_all_son_bots(text):
    """Broadcast to all users across active Son Bots without blocking the Father Bot.

    Uses a bounded worker pool, short network timeouts and Telegram flood-wait
    handling. Database files are opened read-only and are never migrated/rewritten.
    """
    from concurrent.futures import ThreadPoolExecutor
    import time

    message = str(text or '').strip()
    if not message:
        raise ValueError('Broadcast message is empty.')
    if not message.startswith('🔊 BROADCAST'):
        message = '🔊 BROADCAST\\n\\n' + message
    if len(message) > 4096:
        raise ValueError('Broadcast text plus header must be 4096 characters or fewer.')

    jobs = []
    details = []
    for row in db.list_bots():
        if row['status'] != 'RUNNING':
            continue
        db_path = Path(row['instance_path']) / 'bot_database.db'
        if not db_path.exists():
            details.append(f"@{row['bot_username']}: database missing")
            continue
        try:
            conn = sqlite3.connect(f'file:{db_path}?mode=ro', uri=True, timeout=5)
            try:
                users = [int(r[0]) for r in conn.execute('SELECT user_id FROM users').fetchall()]
            finally:
                conn.close()
            token = decrypt_token(row['bot_token_enc'])
            jobs.extend((token, uid) for uid in users)
            details.append(f"@{row['bot_username']}: queued {len(users)} users")
        except Exception as exc:
            details.append(f"@{row['bot_username']}: skipped ({str(exc)[:80]})")

    def deliver(job):
        token, uid = job
        url = f'https://api.telegram.org/bot{token}/sendMessage'
        for attempt in range(3):
            try:
                response = requests.post(url, data={'chat_id': uid, 'text': message}, timeout=10)
                payload = response.json()
                if payload.get('ok'):
                    return True
                description = str(payload.get('description', '')).lower()
                retry_after = (payload.get('parameters') or {}).get('retry_after')
                if retry_after and attempt < 2:
                    time.sleep(min(int(retry_after) + 1, 30))
                    continue
                if 'too many requests' in description and attempt < 2:
                    time.sleep(2 ** (attempt + 1))
                    continue
                return False
            except Exception:
                if attempt < 2:
                    time.sleep(2 ** attempt)
        return False

    # Bounded concurrency keeps the parent event loop responsive (callers may
    # still run this function in a worker thread) and limits API pressure.
    with ThreadPoolExecutor(max_workers=12) as pool:
        results = list(pool.map(deliver, jobs))
    sent = sum(1 for ok in results if ok)
    total = len(jobs)
    return {'total': total, 'sent': sent, 'failed': total - sent, 'details': details}
