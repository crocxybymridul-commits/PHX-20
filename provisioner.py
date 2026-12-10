import os, shutil, subprocess, sys, signal, time, secrets, hashlib, sqlite3, requests, hmac, base64, threading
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


_father_broadcast_lock = threading.Lock()


def broadcast_text_all_son_bots(text):
    """Broadcast once to each unique user in each RUNNING Son Bot database."""
    from concurrent.futures import ThreadPoolExecutor, as_completed

    message = str(text or "").strip()
    if not message:
        raise ValueError("Broadcast message is empty.")
    if not message.startswith("🔊 BROADCAST"):
        message = "🔊 BROADCAST\\n\\n" + message
    if len(message) > 4096:
        raise ValueError("Broadcast text plus header must be 4096 characters or fewer.")

    # Prevent the web panel and Father Bot command from launching overlapping
    # copies of the same campaign inside this Father Bot process.
    if not _father_broadcast_lock.acquire(blocking=False):
        raise RuntimeError("A Father Bot broadcast is already running.")

    try:
        jobs = []
        details = []
        seen = set()

        for row in db.list_bots():
            if row["status"] != "RUNNING":
                continue
            db_path = Path(row["instance_path"]) / "bot_database.db"
            if not db_path.exists():
                details.append(f"@{row['bot_username']}: database missing")
                continue
            try:
                conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=10)
                try:
                    # users.user_id is a primary key, DISTINCT is an extra guard
                    users = [int(r[0]) for r in conn.execute(
                        "SELECT DISTINCT user_id FROM users"
                    ).fetchall()]
                finally:
                    conn.close()

                token = decrypt_token(row["bot_token_enc"])
                queued = 0
                for uid in users:
                    # A bot/user pair may only enter the queue once.
                    key = (token, uid)
                    if key in seen:
                        continue
                    seen.add(key)
                    jobs.append((token, uid, str(db_path)))
                    queued += 1
                details.append(f"@{row['bot_username']}: queued {queued} users")
            except Exception as exc:
                details.append(f"@{row['bot_username']}: skipped ({str(exc)[:80]})")

        def deliver(job):
            token, uid, db_path = job
            url = f"https://api.telegram.org/bot{token}/sendMessage"
            try:
                response = requests.post(
                    url, data={"chat_id": uid, "text": message}, timeout=(5, 20)
                )
                try:
                    payload = response.json()
                except Exception:
                    return "failed", uid, db_path

                if payload.get("ok"):
                    return "sent", uid, db_path

                description = str(payload.get("description", "")).lower()
                retry_after = (payload.get("parameters") or {}).get("retry_after")
                if retry_after:
                    # Telegram explicitly says this attempt was rejected.
                    time.sleep(min(float(retry_after) + 0.5, 60))
                    try:
                        retry = requests.post(
                            url, data={"chat_id": uid, "text": message},
                            timeout=(5, 20)
                        )
                        retry_payload = retry.json()
                        if retry_payload.get("ok"):
                            return "sent", uid, db_path
                        retry_desc = str(retry_payload.get("description", "")).lower()
                        if any(x in retry_desc for x in (
                            "chat not found", "bot was blocked", "user is deactivated",
                            "user not found"
                        )):
                            return "dead", uid, db_path
                    except Exception:
                        pass
                    return "failed", uid, db_path

                if any(x in description for x in (
                    "chat not found", "bot was blocked", "user is deactivated",
                    "user not found"
                )):
                    return "dead", uid, db_path
                return "failed", uid, db_path

            except Exception:
                # Network timeout/connection loss is ambiguous: Telegram may
                # already have accepted the message. Do not retry and duplicate.
                return "failed", uid, db_path

        sent = failed = dead = 0
        dead_by_db = {}
        # The pool overlaps network waits while Telegram's per-bot flood
        # control is respected through explicit 429 handling.
        with ThreadPoolExecutor(max_workers=24) as pool:
            futures = [pool.submit(deliver, job) for job in jobs]
            for future in as_completed(futures):
                status, uid, db_path = future.result()
                if status == "sent":
                    sent += 1
                elif status == "dead":
                    dead += 1
                    dead_by_db.setdefault(db_path, set()).add(uid)
                else:
                    failed += 1

        # Prune only the dead IDs from the exact Son Bot database that owned
        # the recipient. Never touch another Son Bot's users table.
        for db_path, dead_ids in dead_by_db.items():
            try:
                conn = sqlite3.connect(db_path, timeout=15)
                try:
                    conn.execute("PRAGMA busy_timeout=15000")
                    conn.executemany(
                        "DELETE FROM users WHERE user_id = ?",
                        [(uid,) for uid in dead_ids]
                    )
                    conn.executemany(
                        "DELETE FROM user_status WHERE user_id = ?",
                        [(uid,) for uid in dead_ids]
                    )
                    conn.commit()
                finally:
                    conn.close()
            except Exception as exc:
                details.append(f"Dead-user cleanup warning: {str(exc)[:80]}")

        total = len(jobs)
        return {
            "total": total, "sent": sent, "failed": failed,
            "dead": dead, "details": details
        }
    finally:
        _father_broadcast_lock.release()

