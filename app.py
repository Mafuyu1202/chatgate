import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Form, Cookie, Response, UploadFile, File, Request
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from typing import List, Optional
import sqlite3
import uuid
import json
import urllib.parse
import os
import hashlib
import shutil
import datetime
import glob
from pathlib import Path

# ==========================================
# ★★★ 設定エリア ★★★
# ==========================================
ADMIN_ID = "admin"
ADMIN_PASSWORD = "1202"
RESET_ON_START = False
# ==========================================

BASE_DIR = Path(__file__).resolve().parent
USER_DB = BASE_DIR / "users.db"
CHAT_DB = BASE_DIR / "chat.db"
STATIC_DIR = BASE_DIR / "static"
UPLOAD_DIR = STATIC_DIR / "uploads"

STATIC_DIR.mkdir(parents=True, exist_ok=True)
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

DEFAULT_ICON = "https://placehold.co/100x100/374151/ffffff?text=User"

if RESET_ON_START:
    for pattern in ("*.db", "*.db-shm", "*.db-wal"):
        for f in BASE_DIR.glob(pattern):
            try:
                f.unlink()
            except Exception:
                pass

# --- DB Helpers ---
def get_jst():
    return datetime.datetime.now(
        datetime.timezone(datetime.timedelta(hours=9))
    ).strftime("%Y-%m-%d %H:%M:%S")


def get_db(path: Path):
    conn = sqlite3.connect(str(path), timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def db_write(path: Path, sql, params=()):
    with get_db(path) as conn:
        cur = conn.cursor()
        cur.execute(sql, params)
        conn.commit()
        return cur.lastrowid


def db_read(path: Path, sql, params=()):
    with get_db(path) as conn:
        return [dict(row) for row in conn.execute(sql, params).fetchall()]


def get_client_ip(req: Request) -> str:
    fwd = req.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[0].strip()
    return req.client.host


# --- Init ---
def init():
    # User
    db_write(
        USER_DB,
        "CREATE TABLE IF NOT EXISTS users (id TEXT PRIMARY KEY, name TEXT, password TEXT, is_admin INT, icon_url TEXT, last_ip TEXT, created_at TEXT)",
    )
    db_write(
        USER_DB,
        "CREATE TABLE IF NOT EXISTS bans (target_val TEXT PRIMARY KEY, type TEXT, reason TEXT, created_at TEXT)",
    )
    db_write(
        USER_DB,
        "CREATE TABLE IF NOT EXISTS appeals (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT, body TEXT, created_at TEXT)",
    )
    db_write(
        USER_DB,
        "CREATE TABLE IF NOT EXISTS dms (id TEXT PRIMARY KEY, u1 TEXT, u2 TEXT, updated_at TEXT)",
    )
    db_write(
        USER_DB,
        "CREATE TABLE IF NOT EXISTS dm_msgs (id INTEGER PRIMARY KEY AUTOINCREMENT, dm_id TEXT, uid TEXT, body TEXT, img TEXT, created_at TEXT)",
    )

    # Chat
    db_write(
        CHAT_DB,
        "CREATE TABLE IF NOT EXISTS threads (id TEXT PRIMARY KEY, title TEXT, owner_id TEXT, tags TEXT, pass TEXT, deleted INT DEFAULT 0, created_at TEXT)",
    )
    db_write(
        CHAT_DB,
        "CREATE TABLE IF NOT EXISTS msgs (id INTEGER PRIMARY KEY AUTOINCREMENT, tid TEXT, uid TEXT, body TEXT, img TEXT, r18 INT, created_at TEXT)",
    )

    # Admin
    pw = hashlib.sha256(ADMIN_PASSWORD.encode()).hexdigest()
    if not db_read(USER_DB, "SELECT * FROM users WHERE id=?", (ADMIN_ID,)):
        db_write(
            USER_DB,
            "INSERT INTO users (id, name, password, is_admin, icon_url, created_at) VALUES (?,?,?,?,?,?)",
            (ADMIN_ID, "管理者", pw, 1, DEFAULT_ICON, get_jst()),
        )


init()

app = FastAPI()
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


# --- WebSocket ---
class ConnectionManager:
    def __init__(self):
        self.c = {}

    async def conn(self, ws, rid):
        await ws.accept()
        if rid not in self.c:
            self.c[rid] = []
        self.c[rid].append(ws)

    def disc(self, ws, rid):
        if rid in self.c and ws in self.c[rid]:
            self.c[rid].remove(ws)

    async def cast(self, msg, rid):
        if rid in self.c:
            for w in self.c[rid]:
                try:
                    await w.send_text(json.dumps(msg))
                except Exception:
                    pass

    def cnt(self, rid):
        return len(self.c.get(rid, []))


mgr = ConnectionManager()


# --- Logic ---
def get_u(uid):
    if not uid:
        return None
    u = db_read(USER_DB, "SELECT * FROM users WHERE id=?", (urllib.parse.unquote(uid),))
    return u[0] if u else None


def is_ban(req, uid):
    ip = get_client_ip(req)
    if ip in ["127.0.0.1", "::1", "localhost"]:
        return False
    if db_read(USER_DB, "SELECT * FROM bans WHERE target_val=? AND type='IP'", (ip,)):
        return True
    if uid and db_read(
        USER_DB,
        "SELECT * FROM bans WHERE target_val=? AND type='USER'",
        (urllib.parse.unquote(uid),),
    ):
        return True
    return False


# --- HTML ---
HTML = """
<!DOCTYPE html>
<html lang="ja" class="dark">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no">
    <title>ChatGate v7.3</title>
    <script src="https://cdn.tailwindcss.com"></script>
    <script>tailwind.config={darkMode:'class',theme:{extend:{colors:{gray:{750:'#2d3748',850:'#1a202c',900:'#171923',950:'#0d1117'}}}}}</script>
    <style>
        body { background: #111; color: #eee; font-family: sans-serif; height: 100vh; display: flex; flex-direction: column; overflow: hidden; }
        .page { display: none; height: 100%; overflow-y: auto; padding: 16px; padding-bottom: 80px; width: 100%; }
        .page.active { display: block; }
        .tab-btn { flex: 1; text-align: center; padding: 12px; background: #222; color: #888; cursor: pointer; border-bottom: 2px solid #333; user-select: none; }
        .tab-btn.active { color: #3b82f6; border-color: #3b82f6; font-weight: bold; background: #1a1a1a; }
        .auth-box { display: none; }
        .auth-box.active { display: block; }
        .btm-nav { position: fixed; bottom: 0; left: 0; right: 0; height: 60px; background: #1a1a1a; border-top: 1px solid #333; display: flex; z-index: 50; }
        .nav-item { flex: 1; display: flex; flex-direction: column; align-items: center; justify-content: center; color: #666; cursor: pointer; user-select: none; }
        .nav-item.active { color: #3b82f6; }
        .fab { position: fixed; bottom: 80px; right: 20px; width: 60px; height: 60px; background: #3b82f6; border-radius: 50%; color: white; font-size: 32px; display: flex; align-items: center; justify-content: center; box-shadow: 0 4px 10px black; cursor: pointer; z-index: 60; user-select: none; }
        .modal-bg { display: none; position: fixed; inset: 0; background: rgba(0,0,0,0.85); z-index: 300; align-items: center; justify-content: center; }
        .modal-bg.open { display: flex; }
    </style>
</head>
<body>
    <div class="h-14 bg-gray-800 border-b border-gray-700 flex items-center justify-between px-4 shrink-0">
        <span class="font-bold text-blue-400 text-lg">ChatGate</span>
        <div class="text-xs [[NAV_HIDDEN]]">
            <span class="font-bold text-gray-400 mr-2">[[USER_NAME]]</span>
            <form action="/logout" method="post" class="inline"><button class="text-red-400 border border-red-900 px-2 py-1 rounded">OUT</button></form>
        </div>
    </div>

    <div class="flex-1 relative bg-black w-full">
        <div id="p-auth" class="page [[P_AUTH]]">
            <div class="max-w-md mx-auto mt-10 bg-gray-900 rounded-xl border border-gray-700 overflow-hidden">
                <div class="flex">
                    <div onclick="atab('login')" id="tb-login" class="tab-btn active">ログイン</div>
                    <div onclick="atab('reg')" id="tb-reg" class="tab-btn">新規登録</div>
                </div>
                <div class="p-6">
                    <form id="bx-login" action="/login" method="post" class="auth-box active space-y-4">
                        <input name="uid" placeholder="ID (admin)" class="w-full bg-black border border-gray-700 p-3 rounded text-white" required>
                        <input type="password" name="pw" placeholder="Pass (secret_password)" class="w-full bg-black border border-gray-700 p-3 rounded text-white">
                        <button class="w-full bg-blue-600 hover:bg-blue-500 text-white p-3 rounded font-bold">ログイン</button>
                    </form>
                    <form id="bx-reg" action="/register" method="post" enctype="multipart/form-data" class="auth-box space-y-4">
                        <input name="uid" placeholder="希望ID (半角英数)" class="w-full bg-black border border-gray-700 p-3 rounded text.white" required>
                        <input name="name" placeholder="表示名" class="w-full bg-black border border-gray-700 p-3 rounded text-white" required>
                        <input type="password" name="pw" placeholder="パスワード" class="w-full bg-black border border-gray-700 p-3 rounded text-white" required>
                        <label class="block text-sm text-gray-400 cursor-pointer border border-gray-700 p-2 rounded text.center hover:bg-gray-800">
                            アイコン画像を選択 (任意)
                            <input type="file" name="icon" class="hidden">
                        </label>
                        <button class="w-full bg-green-600 hover:bg-green-500 text-white p-3 rounded font-bold">登録</button>
                    </form>
                </div>
            </div>
        </div>

        <div id="p-home" class="page [[P_HOME]] space-y-3">[[THREADS]]</div>

        <div id="p-dm" class="page space-y-3">
            <h2 class="text-xs text-gray-500 font-bold uppercase mb-2">DM 履歴</h2>
            [[DMS]]
        </div>

        <div id="p-set" class="page">
            <div class="bg-gray-900 p-4 rounded border border-gray-700">
                <h2 class="text-xl font-bold mb-4">設定</h2>
                <form action="/upd_prof" method="post" enctype="multipart/form-data" class="space-y-4">
                    <input name="name" value="[[USER_NAME]]" class="w-full bg-black border border-gray-700 p-3 rounded text-white">
                    <input type="password" name="pw" placeholder="新パスワード (任意)" class="w-full bg-black border border-gray-700 p-3 rounded text-white">
                    <label class="block text-sm text-gray-400 border border-gray-700 p-2 rounded text.center hover:bg-gray-800">アイコン変更 <input type="file" name="icon" class="hidden"></label>
                    <button class="w-full bg-blue-600 p-3 rounded font-bold">保存</button>
                </form>
            </div>
            [[ADM_BTN]]
        </div>
    </div>

    <div id="fab" class="fab [[FAB_HIDDEN]]" onclick="openM('m-create')">+</div>

    <div class="btm-nav [[NAV_HIDDEN]]">
        <div onclick="go('home')" id="n-home" class="nav-item active"><span class="text-xl">🏠</span><span class="text-[10px]">スレッド</span></div>
        <div onclick="go('dm')" id="n-dm" class="nav-item"><span class="text-xl">✉️</span><span class="text-[10px]">DM</span></div>
        <div onclick="go('set')" id="n-set" class="nav-item"><span class="text-xl">⚙️</span><span class="text-[10px]">設定</span></div>
    </div>

    <div id="m-create" class="modal-bg">
        <div class="bg-gray-900 w-full max-w-sm p-6 rounded border border-gray-700">
            <h2 class="font-bold text-lg mb-4">スレッド作成</h2>
            <form action="/create" method="post" class="space-y-4">
                <input name="title" placeholder="タイトル" class="w-full bg-black border border-gray-700 p-3 rounded text.white" required>
                <input name="pass" placeholder="パスワード (任意)" class="w-full bg-black border border-gray-700 p-3 rounded text.white">
                <div class="flex gap-4 text-sm">
                    <label><input type="checkbox" name="tags" value="雑談"> 雑談</label>
                    <label><input type="checkbox" name="tags" value="ゲーム"> ゲーム</label>
                    <label class="text-red-400"><input type="checkbox" name="tags" value="R18"> R18</label>
                </div>
                <div class="flex gap-2">
                    <button type="button" onclick="closeM('m-create')" class="flex-1 bg-gray-700 py-2 rounded">中止</button>
                    <button class="flex-1 bg-blue-600 py-2 rounded font-bold">作成</button>
                </div>
            </form>
        </div>
    </div>

    <div id="p-chat" class="[[CHAT_HIDDEN]] fixed inset-0 z-[200] bg-gray-900 flex flex.col">
        <div class="bg-gray-800 h-14 flex items-center justify-between px-4 border-b border-gray-700 shrink-0">
            <button onclick="location.href='/'" class="text-gray-400">◀ 戻る</button>
            <div class="text-center">
                <div class="font-bold text-sm">[[TITLE]]</div>
                <div class="text-[10px] text-green-400">[[TAGS]] <span id="cnt"></span></div>
            </div>
            <div class="w-10 text-right">[[CTRL]]</div>
        </div>
        <div id="msgs" class="flex-1 overflow-y-auto p-4 space-y-4 bg-black"></div>
        <div class="bg-gray-800 p-2 border-t border-gray-700 shrink-0">
            <div id="prev" class="hidden mb-2 relative w-fit"><img id="prev-img" class="h-16 rounded border border-gray-600"><button onclick="clrImg()" class="absolute -top-2 -right-2 bg-red-500 text.white rounded-full w-5 h-5 text-xs">×</button></div>
            <form id="f-chat" class="flex gap-2 items-center">
                <label class="text-2xl cursor-pointer p-1">📷<input type="file" id="f-in" class="hidden" accept="image/*" onchange="fileSel(this)"></label>
                <input id="txt" class="flex-1 bg-black border border-gray-600 rounded-full px-4 py-2 text.white" placeholder="メッセージ">
                <label class="text-xs font-bold text-pink-500 border border-gray-600 px-2 py-1 rounded"><input type="checkbox" id="chk-r18"> R18</label>
                <button class="bg-blue-600 text.white rounded-full w-10 h-10 font-bold">></button>
            </form>
        </div>
    </div>

    <div id="p-adm" class="[[ADM_HIDDEN]] fixed inset-0 z-[200] bg-gray-900 p-4 overflow-y-auto">
        <div class="flex justify-between mb-4"><h2 class="text-red-500 font-bold text-xl">管理画面</h2><a href="/" class="bg-gray-700 px-3 py-1 rounded text-sm">閉じる</a></div>
        <div class="space-y-4">
            <div class="bg-black p-3 rounded border border-gray-700"><h3 class="font-bold mb-2">ユーザー</h3>[[ADM_U]]</div>
            <div class="bg-black p-3 rounded border.border-gray-700"><h3 class="font-bold mb-2">スレッド</h3>[[ADM_T]]</div>
            <div class="bg-black p-3 rounded border.border-gray-700"><h3 class="font-bold mb-2">DMログ</h3>[[ADM_D]]</div>
        </div>
    </div>

    <div id="m-r18" class="modal-bg"><div class="bg-gray-900 p-6 rounded border-2 border-red-600 text.center w-64"><h2 class="text-red-500 font-bold text-xl mb-4">WARNING</h2><p class="text-gray-400 mb-6 text-sm">R-18コンテンツです。<br>入室しますか？</p><div class="flex gap-2"><button onclick="closeM('m-r18')" class="flex-1 bg-gray-700 py-2 rounded">No</button><button id="r18-ok" class="flex-1 bg-red-600 py-2 rounded font-bold">Yes</button></div></div></div>
    <div id="m-user" class="modal-bg"><div class="bg-gray-800 p-6 rounded text.center w-64 border.border-gray-600"><button onclick="closeM('m-user')" class="block ml-auto text-gray-500 mb-2">×</button><img id="u-icon" class="w-20 h-20 rounded-full mx-auto mb-2 bg-gray-600 object-cover"><h3 id="u-name" class="font-bold text-lg"></h3><p id="u-id" class="text-sm text-gray-500 mb-4"></p><a id="u-dm" href="#" class="block bg-blue-600 py-2 rounded font-bold">DM開始</a></div></div>
    <div id="m-ban" class="modal-bg [[BAN_HIDDEN]]"><div class="bg-gray-900 w-full max-w-sm p-6 rounded border-2 border-red-600 text.center"><h1 class="text-2xl font-bold text.red-500 mb-4">BANNED</h1><form action="/appeal" method="post"><textarea name="body" class="w-full h-24 bg-black border.border-gray-700 rounded p-2 text.white text-sm" placeholder="申し立て..."></textarea><button class="mt-2 w-full bg-red-600 py-2 rounded font-bold">送信</button></form><div class="mt-4 text.left bg-black p-2 rounded h-32 overflow-y-auto text-xs text-gray-400">[[APPEALS]]</div></div></div>

    <script>
        const tid="[[TID]]", uid="[[UID]]";
        const hist = JSON.parse('[[HIST]]' || '[]');

        function atab(t) {
            document.querySelectorAll('.tab-btn').forEach(e=>e.classList.remove('active'));
            document.querySelectorAll('.auth-box').forEach(e=>e.classList.remove('active'));
            document.getElementById('tb-'+t).classList.add('active');
            document.getElementById('bx-'+t).classList.add('active');
        }
        function go(p) {
            document.querySelectorAll('.page').forEach(e=>e.classList.remove('active'));
            document.querySelectorAll('.nav-item').forEach(e=>e.classList.remove('active'));
            document.getElementById('p-'+p).classList.add('active');
            document.getElementById('n-'+p).classList.add('active');
            document.getElementById('fab').style.display = (p==='home') ? 'flex' : 'none';
        }
        function openM(id){document.getElementById(id).classList.add('open');}
        function closeM(id){document.getElementById(id).classList.remove('open');}
        
        function clickTh(el, url) {
            if(el.dataset.r18 === "true") {
                openM('m-r18');
                document.getElementById('r18-ok').onclick = () => location.href = url;
            } else {
                location.href = url;
            }
        }

        function showU(id,n,i){
            document.getElementById('u-icon').src=i;
            document.getElementById('u-name').innerText=n;
            document.getElementById('u-id').innerText="@"+id;
            document.getElementById('u-dm').href="/dm/"+id;
            openM('m-user');
        }

        function delTh() {
            if(!confirm("本当にこのスレッドを削除しますか？")) return;
            const f = document.createElement('form');
            f.method = 'POST';
            f.action = '/delete_thread';
            const i = document.createElement('input');
            i.type = 'hidden';
            i.name = 'tid';
            i.value = tid;
            f.appendChild(i);
            document.body.appendChild(f);
            f.submit();
        }

        let ws=null, selImg=null;

        function add(d) {
            const b=document.getElementById('msgs'), v=document.createElement('div');
            if(d.t==='sys'){v.className='text-center text-gray-600 text-xs my-2';v.innerText=d.m;}
            else if(d.t==='cnt'){document.getElementById('cnt').innerText=`●${d.c}`;}
            else {
                const me=(d.u===uid);
                let c=me?'bg-blue-600 text.white':'bg-gray-800 text-gray-200';
                if(d.r){c="bg-red-900 border.border-red-600"; d.m=`<span class="text-xs text-red-300 font-bold block">R18</span>${d.m}`;}
                let img = d.i ? `<img src="${d.i}" class="max-h-40 rounded mb-1 cursor-pointer" onclick="window.open(this.src)">` : "";
                v.className=`flex w-full ${me?'justify-end':'justify-start'} mb-2`;
                v.innerHTML=`<div class="max-w-[80%]"><div class="flex items-center gap-1 mb-1 ${me?'justify-end':''}"><span class="text-[10px] text-gray-500">${d.n}</span><img src="${d.ic}" onclick="showU('${d.u}','${d.n}','${d.ic}')" class="w-4 h-4 rounded-full cursor.pointer"></div><div class="${c} px-3 py-2 rounded-lg text-sm break-all">${img}${d.m}</div><div class="text-[9px] text-gray-600 text-right">${d.tm}</div></div>`;
            }
            b.appendChild(v); b.scrollTop=b.scrollHeight;
        }

        function fileSel(i){if(i.files[0]){const r=new FileReader();r.onload=e=>{document.getElementById('prev-img').src=e.target.result;document.getElementById('prev').classList.remove('hidden');selImg=i.files[0];};r.readAsDataURL(i.files[0]);}}
        function clrImg(){selImg=null;document.getElementById('f-in').value="";document.getElementById('prev').classList.add('hidden');}

        async function send() {
            const t=document.getElementById('txt'), r=document.getElementById('chk-r18'), f=document.getElementById('f-in');
            if(!t.value && !selImg) return;
            let u=null;
            if(selImg){const d=new FormData();d.append("file",selImg);const z=await fetch("/upl",{method:"POST",body:d});const j=await z.json();u=j.url;}
            ws.send(JSON.stringify({m:t.value, i:u, r:r.checked}));
            t.value=''; r.checked=false; clrImg();
        }

        if(tid) {
            hist.forEach(add);
            const p = location.protocol==='https:'?'wss':'ws';
            ws = new WebSocket(`${p}://${location.host}/ws/${tid}/${uid}`);
            ws.onmessage = e => add(JSON.parse(e.data));
            document.getElementById('f-chat').onsubmit=e=>{e.preventDefault();send();};
        }
    </script>
</body>
</html>
"""


def render(h, **k):
    for x, y in k.items():
        h = h.replace(f"[[{x}]]", str(y) if y else "")
    for p in [
        "USER_NAME",
        "USER_ID",
        "USER_ICON",
        "TID",
        "UID",
        "TITLE",
        "TAGS",
        "THREADS",
        "DMS",
        "HIST",
        "ADM_BTN",
        "ADM_U",
        "ADM_T",
        "ADM_D",
        "NAV_HIDDEN",
        "P_AUTH",
        "P_HOME",
        "CHAT_HIDDEN",
        "FAB_HIDDEN",
        "LOCK",
        "CTRL",
        "AUTH_ID",
        "APPEALS",
        "BAN_HIDDEN",
        "ADM_HIDDEN",
    ]:
        h = h.replace(f"[[{p}]]", "")
    return HTMLResponse(h)


@app.get("/")
async def index(req: Request, user_id: Optional[str] = Cookie(None)):
    if is_ban(req, user_id):
        return HTMLResponse("You are banned")  # 簡易版
    u = get_u(user_id)
    if not u:
        return render(
            HTML,
            P_AUTH="active",
            NAV_HIDDEN="hidden",
            FAB_HIDDEN="hidden",
            CHAT_HIDDEN="hidden",
            ADM_HIDDEN="hidden",
            BAN_HIDDEN="hidden",
        )

    ts = db_read(CHAT_DB, "SELECT * FROM threads WHERE deleted=0 ORDER BY created_at DESC")
    tl = ""
    for t in ts:
        tags = t["tags"].split(",") if t["tags"] else []
        tg = "".join(
            [
                f"<span class='bg-gray-700 text-[10px] px-1 rounded mr-1 {'text-red-400' if 'R18' in x else ''}'>{x}</span>"
                for x in tags
            ]
        )
        r18 = "true" if "R18" in tags else "false"
        lock = "🔒" if t["pass"] else ""
        cnt = mgr.cnt(t["id"])
        tl += f"""<div onclick="clickTh(this, '/t/{t['id']}')" data-r18="{r18}" class="bg-gray-800 p-3 rounded border.border-gray-700 active:bg-gray-700 transition cursor-pointer"><div class="flex.justify-between mb-1"><h3 class="font-bold text-blue-400">{t['title']} <span class="text-xs">{lock}</span></h3><span class="text-[10px] text-gray-500">{t['created_at'][11:16]}</span></div><div class="flex.justify-between"><div>{tg}</div><div class="text-xs text.green-400">● {cnt}</div></div></div>"""

    uid = u["id"]
    ds = db_read(
        USER_DB, "SELECT * FROM dms WHERE u1=? OR u2=? ORDER BY updated_at DESC", (uid, uid)
    )
    dl = ""
    for d in ds:
        oid = d["u2"] if d["u1"] == uid else d["u1"]
        ou = get_u(oid)
        on = ou["name"] if ou else oid
        oi = ou["icon_url"] if ou else DEFAULT_ICON
        if d["u1"] == d["u2"]:
            on = "メモ"
            oi = u["icon_url"]
        dl += f"""<div onclick="location.href='/t/{d['id']}'" class="flex.items-center gap-3 p-3 bg-gray-800 rounded border.border-gray-700 active:bg-gray-700 transition"><img src="{oi}" class="w-10 h-10 rounded-full bg-gray-700 object-cover"><div><p class="font-bold text-sm">{on}</p><p class="text-[10px] text-gray-500">{d['updated_at'][11:16]}</p></div></div>"""

    ab = (
        '<a href="/admin" class="block text-center mt-4 text-red-500 border.border-red-900 py-2 rounded">管理画面</a>'
        if u.get("is_admin")
        else ""
    )
    return render(
        HTML,
        P_HOME="active",
        CHAT_HIDDEN="hidden",
        ADM_HIDDEN="hidden",
        BAN_HIDDEN="hidden",
        USER_NAME=u["name"],
        USER_ID=uid,
        USER_ICON=u["icon_url"] or DEFAULT_ICON,
        THREADS=tl,
        DMS=dl,
        ADM_BTN=ab,
    )


@app.post("/login")
async def login(req: Request, uid: str = Form(...), pw: str = Form("")):
    u = db_read(
        USER_DB,
        "SELECT * FROM users WHERE id=? AND password=?",
        (uid, hashlib.sha256(pw.encode()).hexdigest()),
    )
    if not u:
        return HTMLResponse("ID/Pass Error <a href='/'>Back</a>")
    db_write(USER_DB, "UPDATE users SET last_ip=? WHERE id=?", (get_client_ip(req), uid))
    r = RedirectResponse("/", 303)
    r.set_cookie("user_id", urllib.parse.quote(uid))
    return r


@app.post("/register")
async def register(
    req: Request,
    uid: str = Form(...),
    name: str = Form(...),
    pw: str = Form(...),
    icon: UploadFile = File(None),
):
    if uid == ADMIN_ID:
        return HTMLResponse("NG ID")
    iu = DEFAULT_ICON
    if icon and icon.filename:
        fn = f"{uuid.uuid4()}.{icon.filename.split('.')[-1]}"
        with open(UPLOAD_DIR / fn, "wb") as f:
            shutil.copyfileobj(icon.file, f)
        iu = f"/static/uploads/{fn}"
    if db_read(USER_DB, "SELECT id FROM users WHERE id=?", (uid,)):
        return HTMLResponse("Exists <a href='/'>Back</a>")
    db_write(
        USER_DB,
        "INSERT INTO users (id, name, password, icon_url, last_ip, created_at) VALUES (?,?,?,?,?,?)",
        (uid, name, hashlib.sha256(pw.encode()).hexdigest(), iu, get_client_ip(req), get_jst()),
    )
    r = RedirectResponse("/", 303)
    r.set_cookie("user_id", urllib.parse.quote(uid))
    return r


@app.post("/create")
async def create(
    req: Request,
    title: str = Form(...),
    user_id: Optional[str] = Cookie(None),
    tags: List[str] = Form([]),
    pw: str = Form(""),
):
    if not user_id:
        return RedirectResponse("/")
    tid = str(uuid.uuid4())[:8]
    db_write(
        CHAT_DB,
        "INSERT INTO threads (id, title, owner_id, tags, pass, created_at) VALUES (?,?,?,?,?,?)",
        (tid, title, urllib.parse.unquote(user_id), ",".join(tags), pw, get_jst()),
    )
    return RedirectResponse("/", 303)


@app.get("/t/{tid}")
async def chat(req: Request, tid: str, user_id: Optional[str] = Cookie(None)):
    if not user_id:
        return RedirectResponse("/")
    uid = urllib.parse.unquote(user_id)
    is_dm = len(tid) > 8

    if not is_dm:
        t = db_read(CHAT_DB, "SELECT * FROM threads WHERE id=?", (tid,))
        if not t or t[0]["deleted"]:
            return RedirectResponse("/")
        msgs = db_read(CHAT_DB, "SELECT * FROM msgs WHERE tid=? ORDER BY id ASC", (tid,))
        tit = t[0]["title"]
        tg = t[0]["tags"]
        own = t[0]["owner_id"]
    else:
        d = db_read(USER_DB, "SELECT * FROM dms WHERE id=?", (tid,))
        if not d:
            return RedirectResponse("/")
        if uid != d[0]["u1"] and uid != d[0]["u2"]:
            return RedirectResponse("/")
        msgs = db_read(USER_DB, "SELECT * FROM dm_msgs WHERE dm_id=? ORDER BY id ASC", (tid,))
        tit = "DM"
        tg = ""
        own = ""
        pid = d[0]["u2"] if d[0]["u1"] == uid else d[0]["u1"]
        pu = get_u(pid)
        if pu:
            tit = pu["name"]
        if d[0]["u1"] == d[0]["u2"]:
            tit = "メモ"

    uids = list(set([m["uid"] for m in msgs]))
    umap = {}
    if uids:
        ph = ",".join("?" * len(uids))
        urs = db_read(
            USER_DB,
            f"SELECT id, name, icon_url FROM users WHERE id IN ({ph})",
            uids,
        )
        for r in urs:
            umap[r["id"]] = {"n": r["name"], "i": r["icon_url"]}

    h = []
    for m in msgs:
        u = umap.get(m["uid"], {"n": "?", "i": DEFAULT_ICON})
        h.append(
            {
                "t": "msg",
                "u": m["uid"],
                "n": u["n"],
                "ic": u["i"],
                "m": m["body"],
                "i": m["img"],
                "r": m.get("r18"),
                "tm": m["created_at"][11:16],
            }
        )

    hist_json = json.dumps(h) if h else "[]"

    ctrl = (
        '<button onclick="delTh()" class="text-red-500 text-xs border.border-red-800 px-2 rounded">削除</button>'
        if uid == own
        else ""
    )
    return render(
        HTML,
        CHAT_HIDDEN="",
        NAV_HIDDEN="hidden",
        FAB_HIDDEN="hidden",
        ADM_HIDDEN="hidden",
        BAN_HIDDEN="hidden",
        TID=tid,
        UID=uid,
        TITLE=tit,
        TAGS=tg,
        HIST=hist_json,
        CTRL=ctrl,
        AUTH_ID=tid,
    )


@app.post("/delete_thread")
async def delete_thread(tid: str = Form(...), user_id: Optional[str] = Cookie(None)):
    uid = urllib.parse.unquote(user_id) if user_id else None
    if not uid:
        return RedirectResponse("/")

    row = db_read(CHAT_DB, "SELECT owner_id FROM threads WHERE id=?", (tid,))
    if row and row[0]["owner_id"] == uid:
        db_write(CHAT_DB, "UPDATE threads SET deleted=1 WHERE id=?", (tid,))

    return RedirectResponse("/", 303)


@app.get("/dm/{oid}")
async def dm_start(oid: str, user_id: Optional[str] = Cookie(None)):
    uid = urllib.parse.unquote(user_id)
    ex = db_read(
        USER_DB,
        "SELECT id FROM dms WHERE (u1=? AND u2=?) OR (u1=? AND u2=?)",
        (uid, oid, oid, uid),
    )
    if ex:
        return RedirectResponse(f"/t/{ex[0]['id']}")
    did = uuid.uuid4().hex
    db_write(
        USER_DB,
        "INSERT INTO dms (id, u1, u2, updated_at) VALUES (?,?,?,?)",
        (did, uid, oid, get_jst()),
    )
    return RedirectResponse(f"/t/{did}")


@app.post("/upl")
async def upl(file: UploadFile = File(...)):
    fn = f"{uuid.uuid4()}.{file.filename.split('.')[-1]}"
    with open(UPLOAD_DIR / fn, "wb") as f:
        shutil.copyfileobj(file.file, f)
    return {"url": f"/static/uploads/{fn}"}


@app.post("/upd_prof")
async def upd(
    name: str = Form(...),
    pw: str = Form(""),
    icon: UploadFile = File(None),
    user_id: Optional[str] = Cookie(None),
):
    uid = urllib.parse.unquote(user_id)
    if icon and icon.filename:
        fn = f"{uuid.uuid4()}.{icon.filename.split('.')[-1]}"
        with open(UPLOAD_DIR / fn, "wb") as f:
            shutil.copyfileobj(icon.file, f)
        db_write(USER_DB, "UPDATE users SET icon_url=? WHERE id=?", (f"/static/uploads/{fn}", uid))
    db_write(USER_DB, "UPDATE users SET name=? WHERE id=?", (name, uid))
    if pw:
        db_write(
            USER_DB,
            "UPDATE users SET password=? WHERE id=?",
            (hashlib.sha256(pw.encode()).hexdigest(), uid),
        )
    return RedirectResponse("/", 303)


@app.get("/admin")
async def adm(user_id: Optional[str] = Cookie(None)):
    u = get_u(user_id)
    if not u or not u.get("is_admin"):
        return RedirectResponse("/")
    us = db_read(USER_DB, "SELECT * FROM users ORDER BY created_at DESC")
    ts = db_read(CHAT_DB, "SELECT * FROM threads WHERE deleted=0")
    ds = db_read(USER_DB, "SELECT * FROM dms")
    uh = "".join(
        [
            f"<div class='text-xs mb-1'>{x['id']} / {x['last_ip']} <form action='/adm/ban' method='post' class='inline'><input type='hidden' name='ip' value='{x['last_ip']}'><button class='text-red-500 border.border-red-900 px-1'>BAN</button></form></div>"
            for x in us
        ]
    )
    th = "".join(
        [
            f"<div class='text-xs mb-1'>{x['title']} <form action='/adm/del' method='post' class='inline'><input type='hidden' name='tid' value='{x['id']}'><button class='text-red-500 border.border-red-900 px-1'>削</button></form></div>"
            for x in ts]
    )
    dh = "".join(
        [
            f"<div class='text-xs mb-1'>{x['u1']}⇔{x['u2']} <a href='/t/{x['id']}' class='text-blue-500'>見</a></div>"
            for x in ds
        ]
    )
    return render(
        HTML,
        ADM_HIDDEN="",
        NAV_HIDDEN="hidden",
        FAB_HIDDEN="hidden",
        CHAT_HIDDEN="hidden",
        BAN_HIDDEN="hidden",
        ADM_U=uh,
        ADM_T=th,
        ADM_D=dh,
    )


@app.post("/adm/ban")
async def aban(ip: str = Form(...)):
    db_write(USER_DB, "INSERT INTO bans VALUES (?, 'IP', 'Admin', ?)", (ip, get_jst()))
    return RedirectResponse("/admin", 303)


@app.post("/adm/del")
async def adel(tid: str = Form(...)):
    db_write(CHAT_DB, "UPDATE threads SET deleted=1 WHERE id=?", (tid,))
    return RedirectResponse("/admin", 303)


@app.websocket("/ws/{tid}/{uid}")
async def ws(ws: WebSocket, tid: str, uid: str):
    uid = urllib.parse.unquote(uid)
    await mgr.conn(ws, tid)
    await mgr.cast({"t": "cnt", "c": mgr.cnt(tid)}, tid)
    try:
        while True:
            d = json.loads(await ws.receive_text())
            msg = d.get("m")
            img = d.get("i")
            r18 = d.get("r")
            tm = get_jst()
            if not msg and not img:
                continue

            if len(tid) > 8:
                db_write(
                    USER_DB,
                    "INSERT INTO dm_msgs (dm_id, uid, body, img, created_at) VALUES (?,?,?,?,?)",
                    (tid, uid, msg, img, tm),
                )
                db_write(USER_DB, "UPDATE dms SET updated_at=? WHERE id=?", (tm, tid))
            else:
                db_write(
                    CHAT_DB,
                    "INSERT INTO msgs (tid, uid, body, img, r18, created_at) VALUES (?,?,?,?,?,?)",
                    (tid, uid, msg, img, 1 if r18 else 0, tm),
                )

            u = get_u(uid)
            await mgr.cast(
                {
                    "t": "msg",
                    "u": uid,
                    "n": u["name"],
                    "ic": u["icon_url"],
                    "m": msg,
                    "i": img,
                    "r": r18,
                    "tm": tm[11:16],
                },
                tid,
            )
    except Exception:
        mgr.disc(ws, tid)


@app.post("/logout")
async def lo():
    r = RedirectResponse("/", 303)
    r.delete_cookie("user_id")
    return r


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", 8000)))
