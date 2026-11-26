import socket
import threading
import json
import pyautogui
import keyboard
import queue
import tkinter as tk
from tkinter import messagebox, simpledialog
import io
from PIL import Image, ImageTk, ImageGrab
import base64
import secrets
import flask
from flask import Flask, request, jsonify, render_template_string

USERNAME = simpledialog.askstring("Felhasználónév", "Add meg a felhasználóneved:")
UDP_PORT = 50000
TCP_PORT = 50001
HTTP_PORT = 5000
BROADCAST_ADDR = "255.255.255.255"

AUTH_CODE = secrets.token_hex(4).upper()

known_clients = {}
allowed_control = set()
message_queue = queue.Queue()

# ─────────────────────────────────────────────
#  FLASK HTML
# ─────────────────────────────────────────────
HTML_PAGE = """
<!DOCTYPE html>
<html lang="hu">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Remote Payload — LAN Control</title>
<link href="https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;700&family=Syne:wght@400;800&display=swap" rel="stylesheet">
<style>
  *, *::before, *::after { box-sizing: border-box; margin: 0; padding: 0; }
  :root {
    --bg: #0a0a0f; --surface: #12121a; --border: #1e1e2e;
    --accent: #e8ff47; --accent2: #47ffe8;
    --text: #e8e8f0; --muted: #5a5a7a;
    --danger: #ff4757; --success: #2ed573;
  }
  body {
    background: var(--bg); color: var(--text);
    font-family: 'Syne', sans-serif;
    min-height: 100vh; display: flex;
    align-items: center; justify-content: center; overflow: hidden;
  }
  body::before {
    content: ''; position: fixed; inset: 0;
    background-image:
      linear-gradient(rgba(232,255,71,0.03) 1px, transparent 1px),
      linear-gradient(90deg, rgba(232,255,71,0.03) 1px, transparent 1px);
    background-size: 40px 40px;
    animation: gridDrift 20s linear infinite; pointer-events: none; z-index: 0;
  }
  @keyframes gridDrift { 0% { transform: translate(0,0); } 100% { transform: translate(40px,40px); } }
  body::after {
    content: ''; position: fixed; width: 600px; height: 600px;
    background: radial-gradient(circle, rgba(232,255,71,0.06) 0%, transparent 70%);
    top: 50%; left: 50%; transform: translate(-50%,-50%);
    pointer-events: none; z-index: 0; animation: pulse 4s ease-in-out infinite;
  }
  @keyframes pulse {
    0%,100% { opacity:1; transform:translate(-50%,-50%) scale(1); }
    50%      { opacity:.6; transform:translate(-50%,-50%) scale(1.1); }
  }
  .container { position:relative; z-index:1; width:100%; max-width:520px; padding:20px; }
  .header { margin-bottom:40px; }
  .header .tag {
    font-family:'JetBrains Mono',monospace; font-size:11px; color:var(--accent);
    letter-spacing:.2em; text-transform:uppercase;
    border:1px solid rgba(232,255,71,.3); display:inline-block;
    padding:4px 10px; margin-bottom:16px; animation:fadeIn .5s ease;
  }
  .header h1 { font-size:42px; font-weight:800; line-height:1; letter-spacing:-.02em; animation:slideUp .5s ease .1s both; }
  .header h1 span { color:var(--accent); }
  .header p { margin-top:10px; color:var(--muted); font-size:14px; font-family:'JetBrains Mono',monospace; animation:slideUp .5s ease .2s both; }
  @keyframes slideUp { from{opacity:0;transform:translateY(16px)} to{opacity:1;transform:translateY(0)} }
  @keyframes fadeIn  { from{opacity:0} to{opacity:1} }
  .card { background:var(--surface); border:1px solid var(--border); padding:32px; position:relative; animation:slideUp .5s ease .3s both; }
  .card::before { content:''; position:absolute; top:0;left:0;right:0; height:2px; background:linear-gradient(90deg,var(--accent),var(--accent2),transparent); }
  .field { margin-bottom:24px; }
  .field label { display:block; font-family:'JetBrains Mono',monospace; font-size:11px; color:var(--muted); letter-spacing:.15em; text-transform:uppercase; margin-bottom:8px; }
  .field input { width:100%; background:var(--bg); border:1px solid var(--border); color:var(--text); font-family:'JetBrains Mono',monospace; font-size:16px; padding:14px 16px; outline:none; transition:border-color .2s,box-shadow .2s; letter-spacing:.05em; }
  .field input:focus { border-color:var(--accent); box-shadow:0 0 0 3px rgba(232,255,71,.08); }
  .field input::placeholder { color:var(--muted); font-size:13px; }
  .field input.auth-input { letter-spacing:.4em; text-transform:uppercase; font-size:20px; text-align:center; }
  .chips { display:flex; flex-wrap:wrap; gap:6px; margin-top:10px; min-height:30px; }
  .chip { background:rgba(232,255,71,.1); border:1px solid rgba(232,255,71,.3); color:var(--accent); font-family:'JetBrains Mono',monospace; font-size:12px; padding:4px 10px; animation:popIn .15s ease; }
  @keyframes popIn { from{opacity:0;transform:scale(.8)} to{opacity:1;transform:scale(1)} }
  .hint { font-family:'JetBrains Mono',monospace; font-size:11px; color:var(--muted); margin-top:8px; }
  .presets { display:flex; flex-wrap:wrap; gap:6px; margin-top:10px; }
  .preset-btn { background:transparent; border:1px solid var(--border); color:var(--muted); font-family:'JetBrains Mono',monospace; font-size:11px; padding:5px 10px; cursor:pointer; transition:all .15s; }
  .preset-btn:hover { border-color:var(--accent2); color:var(--accent2); background:rgba(71,255,232,.05); }
  .submit-btn { width:100%; background:var(--accent); color:#0a0a0f; border:none; font-family:'Syne',sans-serif; font-size:15px; font-weight:800; letter-spacing:.05em; text-transform:uppercase; padding:16px; cursor:pointer; transition:all .2s; position:relative; overflow:hidden; margin-top:8px; }
  .submit-btn::before { content:''; position:absolute; inset:0; background:linear-gradient(90deg,transparent,rgba(255,255,255,.2),transparent); transform:translateX(-100%); transition:transform .4s; }
  .submit-btn:hover::before { transform:translateX(100%); }
  .submit-btn:hover { background:#f0ff60; transform:translateY(-1px); box-shadow:0 8px 24px rgba(232,255,71,.3); }
  .submit-btn:active { transform:translateY(0); }
  .submit-btn:disabled { opacity:.4; cursor:not-allowed; transform:none; box-shadow:none; }
  .status { margin-top:16px; padding:12px 16px; font-family:'JetBrains Mono',monospace; font-size:13px; display:none; animation:fadeIn .3s ease; }
  .status.success { border:1px solid var(--success); color:var(--success); background:rgba(46,213,115,.06); display:block; }
  .status.error   { border:1px solid var(--danger);  color:var(--danger);  background:rgba(255,71,87,.06);   display:block; }
  .divider { border:none; border-top:1px solid var(--border); margin:24px 0; }
  .footer-info { font-family:'JetBrains Mono',monospace; font-size:11px; color:var(--muted); text-align:center; margin-top:20px; animation:slideUp .5s ease .4s both; }
  .footer-info span { color:var(--accent2); }
</style>
</head>
<body>
<div class="container">
  <div class="header">
    <div class="tag">&#9889; HTTP Remote</div>
    <h1>PAYLOAD<br><span>INJECT</span></h1>
    <p>// billentyuparancs kuldese HTTP-n at</p>
  </div>
  <div class="card">
    <div class="field">
      <label>Auth kod</label>
      <input type="text" id="auth" class="auth-input" placeholder="XXXXXXXX" maxlength="8" autocomplete="off" spellcheck="false">
      <div class="hint">// az egyszeri kod ami a programban lathato</div>
    </div>
    <hr class="divider">
    <div class="field">
      <label>Billentyuk (szokozzel elvalasztva)</label>
      <input type="text" id="keys" placeholder="pl: ctrl alt t   vagy   win d" autocomplete="off" spellcheck="false" oninput="updateChips()">
      <div class="chips" id="chips"></div>
      <div class="hint">// ugyanaz a formatum mint a Python kliensben</div>
    </div>
    <div class="field">
      <label>Gyors elobealliatasok</label>
      <div class="presets">
        <button class="preset-btn" onclick="setPreset('ctrl c')">Ctrl+C</button>
        <button class="preset-btn" onclick="setPreset('ctrl v')">Ctrl+V</button>
        <button class="preset-btn" onclick="setPreset('ctrl z')">Ctrl+Z</button>
        <button class="preset-btn" onclick="setPreset('alt f4')">Alt+F4</button>
        <button class="preset-btn" onclick="setPreset('win d')">Win+D</button>
        <button class="preset-btn" onclick="setPreset('win l')">Win+L</button>
        <button class="preset-btn" onclick="setPreset('ctrl shift esc')">Task Manager</button>
        <button class="preset-btn" onclick="setPreset('win')">Win</button>
      </div>
    </div>
    <button class="submit-btn" id="sendBtn" onclick="sendPayload()">&#9654; Parancs vegrehajtasa</button>
    <div class="status" id="status"></div>
  </div>
  <div class="footer-info">
    gepcim: <span>{{ hostname }}</span> &nbsp;|&nbsp; port: <span>{{ port }}</span> &nbsp;|&nbsp; user: <span>{{ username }}</span>
  </div>
</div>
<script>
function updateChips() {
  const keys = document.getElementById('keys').value.trim().split(/\\s+/).filter(k => k);
  document.getElementById('chips').innerHTML = keys.map(k => '<span class="chip">' + k + '</span>').join('');
}
function setPreset(val) {
  document.getElementById('keys').value = val;
  updateChips();
}
async function sendPayload() {
  const auth = document.getElementById('auth').value.trim().toUpperCase();
  const keysRaw = document.getElementById('keys').value.trim();
  const keys = keysRaw.split(/\\s+/).filter(k => k);
  const btn = document.getElementById('sendBtn');
  if (!auth)        { showStatus('Kerlek add meg az auth kodot!', 'error'); return; }
  if (!keys.length) { showStatus('Kerlek adj meg legalabb egy billentyut!', 'error'); return; }
  btn.disabled = true; btn.textContent = 'Kuldes...';
  try {
    const resp = await fetch('/execute', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ auth: auth, command: 'press_keys', keys: keys })
    });
    const data = await resp.json();
    if (resp.ok) showStatus('OK - Vegrehajtva: ' + keys.join(' + '), 'success');
    else         showStatus('HIBA: ' + (data.error || 'Ismeretlen hiba'), 'error');
  } catch(e) {
    showStatus('Kapcsolodasi hiba: ' + e.message, 'error');
  } finally {
    btn.disabled = false; btn.textContent = 'Parancs vegrehajtasa';
  }
}
function showStatus(msg, type) {
  const s = document.getElementById('status');
  s.className = 'status ' + type; s.textContent = msg;
  clearTimeout(s._t);
  if (type === 'success') s._t = setTimeout(function(){ s.className = 'status'; }, 4000);
}
document.addEventListener('keydown', function(e) {
  if (e.key === 'Enter') sendPayload();
});
</script>
</body>
</html>
"""

# ─────────────────────────────────────────────
#  FLASK APP
# ─────────────────────────────────────────────
flask_app = Flask(__name__)

@flask_app.route("/")
def index():
    hostname = socket.gethostname()
    return render_template_string(HTML_PAGE, hostname=hostname, port=HTTP_PORT, username=USERNAME)

@flask_app.route("/execute", methods=["POST"])
def execute():
    data = request.get_json(silent=True)
    if not data:
        return jsonify({"error": "Ervénytelen JSON"}), 400
    if data.get("auth", "").strip().upper() != AUTH_CODE:
        return jsonify({"error": "Hibas auth kod!"}), 403
    command = data.get("command")
    keys = data.get("keys", [])
    if command != "press_keys" or not keys:
        return jsonify({"error": "Ervénytelen parancs"}), 400
    message_queue.put(("http_payload", None, {"command": command, "keys": keys}))
    return jsonify({"ok": True, "keys": keys}), 200

def run_flask():
    flask_app.run(host="0.0.0.0", port=HTTP_PORT, debug=False, use_reloader=False)

# ─────────────────────────────────────────────
#  HÁLÓZAT
# ─────────────────────────────────────────────
def lan_discovery():
    udp_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    udp_sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    udp_sock.settimeout(1)
    msg = json.dumps({"type": "hello", "username": USERNAME}).encode()
    while True:
        try:
            udp_sock.sendto(msg, (BROADCAST_ADDR, UDP_PORT))
        except Exception as e:
            print("Discovery hiba:", e)
        threading.Event().wait(5)

def udp_listener():
    udp_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    udp_sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    udp_sock.bind(("", UDP_PORT))
    while True:
        data, addr = udp_sock.recvfrom(1024)
        try:
            msg = json.loads(data.decode())
        except:
            continue
        if msg.get("type") == "hello":
            ip = addr[0]
            if ip != socket.gethostbyname(socket.gethostname()):
                known_clients[ip] = msg.get("username", "Ismeretlen")
                send_message(ip, {"type": "hello_reply", "username": USERNAME})

def tcp_listener():
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("", TCP_PORT))
    srv.listen()
    while True:
        conn, addr = srv.accept()
        threading.Thread(target=handle_client, args=(conn, addr)).start()

def send_message(ip, obj):
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.connect((ip, TCP_PORT))
        s.sendall(json.dumps(obj).encode())
        s.close()
    except Exception as e:
        print(f"[HIBA] Kuldes sikertelen {ip}-nek:", e)

def handle_client(conn, addr):
    try:
        header = b""
        while not header.endswith(b"\n"):
            chunk = conn.recv(1)
            if not chunk:
                break
            header += chunk
        if not header:
            conn.close()
            return
        msg = json.loads(header.decode().strip())
        ip = addr[0]
        mtype = msg.get("type")
        if mtype == "hello_reply":
            known_clients[ip] = msg.get("username", "Ismeretlen")
        elif mtype in ["chat", "permission_request", "payload",
                       "permission_granted", "permission_denied", "screenshot_request"]:
            message_queue.put((mtype, ip, msg))
        elif mtype == "screenshot_data":
            handle_screenshot_data(conn, msg.get("size", 0))
    except Exception as e:
        print(f"[HIBA] handle_client: {e}")
    finally:
        conn.close()

# ─────────────────────────────────────────────
#  PAYLOAD
# ─────────────────────────────────────────────
def execute_payload(msg):
    command = msg.get("command")
    keys = msg.get("keys", [])
    if command == "press_keys":
        if keys == ["win"]:
            keyboard.press("windows")
            keyboard.release("windows")
        else:
            pyautogui.hotkey(*keys)

# ─────────────────────────────────────────────
#  KÉPERNYŐKÉP
# ─────────────────────────────────────────────
def capture_and_send(ip):
    try:
        img = ImageGrab.grab()
        buffer = io.BytesIO()
        img.save(buffer, format="PNG")
        img_bytes = buffer.getvalue()
        header = json.dumps({"type": "screenshot_data", "size": len(img_bytes)}).encode()
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.connect((ip, TCP_PORT))
        s.sendall(header + b"\n")
        s.sendall(img_bytes)
        s.close()
    except Exception as e:
        print(f"[HIBA] capture_and_send: {e}")

def handle_screenshot_data(conn, size):
    try:
        received = b""
        while len(received) < size:
            chunk = conn.recv(4096)
            if not chunk:
                break
            received += chunk
        with open("received_screenshot.png", "wb") as f:
            f.write(received)
        img = Image.open(io.BytesIO(received))
        win = tk.Toplevel(root)
        win.title("Beerkezett kepernyo")
        tk_img = ImageTk.PhotoImage(img)
        label = tk.Label(win, image=tk_img)
        label.image = tk_img
        label.pack()
    except Exception as e:
        print(f"[HIBA] handle_screenshot_data: {e}")

# ─────────────────────────────────────────────
#  GUI – DESIGN TOKENS
# ─────────────────────────────────────────────
C_BG       = "#0e0e14"
C_SURFACE  = "#16161f"
C_SURFACE2 = "#1c1c28"
C_BORDER   = "#252535"
C_ACCENT   = "#e8ff47"
C_ACCENT2  = "#47ffe8"
C_TEXT     = "#ddddf0"
C_MUTED    = "#55556a"
C_SUCCESS  = "#2ed573"
C_DANGER   = "#ff4757"

FONT_MONO    = ("Courier New", 10)
FONT_MONO_SM = ("Courier New", 9)
FONT_BOLD    = ("Courier New", 10, "bold")
FONT_TITLE   = ("Courier New", 12, "bold")

# ─────────────────────────────────────────────
#  GUI – WIDGET HELPERS
# ─────────────────────────────────────────────
def section_label(parent, text):
    f = tk.Frame(parent, bg=C_BG)
    tk.Label(f, text=text, bg=C_BG, fg=C_MUTED,
             font=FONT_MONO_SM, anchor="w").pack(side=tk.LEFT)
    tk.Frame(f, bg=C_BORDER, height=1).pack(
        side=tk.LEFT, fill=tk.X, expand=True, padx=(8, 0), pady=6)
    return f

def styled_entry(parent, width=28):
    return tk.Entry(
        parent, width=width, font=FONT_MONO,
        bg=C_SURFACE2, fg=C_TEXT, insertbackground=C_ACCENT,
        relief=tk.FLAT, bd=0,
        highlightthickness=1,
        highlightbackground=C_BORDER,
        highlightcolor=C_ACCENT
    )

def styled_button(parent, text, command, accent=False, small=False):
    return tk.Button(
        parent, text=text, command=command,
        bg=C_ACCENT if accent else C_SURFACE2,
        fg=C_BG    if accent else C_TEXT,
        font=FONT_BOLD if accent else (FONT_MONO_SM if small else FONT_MONO),
        relief=tk.FLAT, bd=0,
        padx=10, pady=4 if small else 6,
        activebackground=C_ACCENT2 if accent else C_BORDER,
        activeforeground=C_BG      if accent else C_TEXT,
        cursor="hand2"
    )

def styled_listbox(parent):
    return tk.Listbox(
        parent,
        bg=C_SURFACE, fg=C_TEXT, font=FONT_MONO,
        selectbackground=C_ACCENT, selectforeground=C_BG,
        relief=tk.FLAT, bd=0,
        highlightthickness=1,
        highlightbackground=C_BORDER,
        highlightcolor=C_ACCENT,
        activestyle="none"
    )

def styled_text(parent):
    return tk.Text(
        parent,
        bg=C_SURFACE, fg=C_TEXT, font=FONT_MONO_SM,
        relief=tk.FLAT, bd=0,
        highlightthickness=1,
        highlightbackground=C_BORDER,
        highlightcolor=C_ACCENT,
        insertbackground=C_ACCENT,
        wrap=tk.WORD
    )

# ─────────────────────────────────────────────
#  GUI – LOGIKA
# ─────────────────────────────────────────────
def update_gui():
    while not message_queue.empty():
        mtype, ip, msg = message_queue.get()

        if mtype == "chat":
            sender = known_clients.get(ip, ip)
            chat_box.config(state=tk.NORMAL)
            chat_box.insert(tk.END, f"{sender}  ", "sender")
            chat_box.insert(tk.END, msg.get("message", "") + "\n", "msg")
            chat_box.config(state=tk.DISABLED)
            chat_box.see(tk.END)

        elif mtype == "permission_request":
            target_user = known_clients.get(ip, ip)
            ans = messagebox.askyesno(
                "Engedelykeres",
                f"{target_user} vezerelni szeretne a gepedet. Engedelyezed?"
            )
            if ans:
                allowed_control.add(ip)
                send_message(ip, {"type": "permission_granted"})
            else:
                send_message(ip, {"type": "permission_denied"})

        elif mtype == "payload":
            if ip in allowed_control:
                execute_payload(msg)

        elif mtype == "http_payload":
            execute_payload(msg)

        elif mtype == "permission_granted":
            messagebox.showinfo("Vezérles", f"{known_clients.get(ip, ip)} engedelyezte a vezertest.")

        elif mtype == "permission_denied":
            messagebox.showwarning("Vezérles", f"{known_clients.get(ip, ip)} megtagadta a vezertest.")

        elif mtype == "screenshot_request":
            capture_and_send(ip)

    update_client_list()
    root.after(100, update_gui)

def update_client_list():
    sel = client_list.curselection()
    idx = sel[0] if sel else None
    client_list.delete(0, tk.END)
    for ip, name in known_clients.items():
        client_list.insert(tk.END, f"  {name}  ({ip})")
    if idx is not None and idx < client_list.size():
        client_list.select_set(idx)

def get_selected_ip():
    sel = client_list.curselection()
    if not sel:
        return None
    return list(known_clients.keys())[sel[0]]

def send_chat():
    ip = get_selected_ip()
    if not ip:
        return
    text = chat_entry.get().strip()
    if text:
        send_message(ip, {"type": "chat", "message": text})
        chat_box.config(state=tk.NORMAL)
        chat_box.insert(tk.END, "Te  ", "self_sender")
        chat_box.insert(tk.END, text + "\n", "self_msg")
        chat_box.config(state=tk.DISABLED)
        chat_box.see(tk.END)
        chat_entry.delete(0, tk.END)

def send_req():
    ip = get_selected_ip()
    if ip:
        send_message(ip, {"type": "permission_request"})

def send_payload_gui():
    ip = get_selected_ip()
    if not ip:
        return
    keys = payload_entry.get().split()
    if keys:
        send_message(ip, {"type": "payload", "command": "press_keys", "keys": keys})
        payload_entry.delete(0, tk.END)

def send_payload_all():
    keys = payload_entry.get().split()
    if not keys:
        return
    for ip in known_clients:
        send_message(ip, {"type": "payload", "command": "press_keys", "keys": keys})
    payload_entry.delete(0, tk.END)

def request_screenshot():
    ip = get_selected_ip()
    if ip:
        send_message(ip, {"type": "screenshot_request"})

def hide_to_tray():
    root.withdraw()

def copy_auth():
    root.clipboard_clear()
    root.clipboard_append(AUTH_CODE)

# ─────────────────────────────────────────────
#  GUI – FELÉPÍTÉS
# ─────────────────────────────────────────────
root = tk.Tk()
root.title("LAN Remote Control")
root.configure(bg=C_BG)
root.resizable(False, False)

PAD = 12
GAP = 6

# ── Title bar ───────────────────────────────
title_bar = tk.Frame(root, bg=C_SURFACE2, pady=10)
title_bar.grid(row=0, column=0, columnspan=2, sticky="ew")
tk.Label(title_bar, text="◈ LAN REMOTE CONTROL",
         bg=C_SURFACE2, fg=C_ACCENT, font=FONT_TITLE, padx=PAD).pack(side=tk.LEFT)
tk.Label(title_bar, text=f"user: {USERNAME}",
         bg=C_SURFACE2, fg=C_MUTED, font=FONT_MONO_SM, padx=PAD).pack(side=tk.RIGHT)

# ── Left column ─────────────────────────────
left = tk.Frame(root, bg=C_BG, padx=PAD, pady=PAD)
left.grid(row=1, column=0, sticky="ns")

section_label(left, "KLIENSEK").pack(fill=tk.X, pady=(0, 4))

client_list = styled_listbox(left)
client_list.config(width=22, height=16)
client_list.pack(fill=tk.BOTH)

tk.Frame(left, bg=C_BG, height=6).pack()

styled_button(left, "⚡ Engedelykeres", send_req,          small=True).pack(fill=tk.X, pady=2)
styled_button(left, "📷 Kepernyokep",  request_screenshot, small=True).pack(fill=tk.X, pady=2)

# HTTP info
tk.Frame(left, bg=C_BORDER, height=1).pack(fill=tk.X, pady=8)
local_ip = socket.gethostbyname(socket.gethostname())
tk.Label(left, text="HTTP REMOTE", bg=C_BG, fg=C_MUTED, font=FONT_MONO_SM).pack(anchor="w")
tk.Label(left, text=f"http://{local_ip}:{HTTP_PORT}",
         bg=C_BG, fg=C_ACCENT2, font=FONT_MONO_SM).pack(anchor="w")

auth_row = tk.Frame(left, bg=C_BG)
auth_row.pack(fill=tk.X, pady=(4, 0))
tk.Label(auth_row, text="kod: ", bg=C_BG, fg=C_MUTED, font=FONT_MONO_SM).pack(side=tk.LEFT)
tk.Label(auth_row, text=AUTH_CODE, bg=C_BG, fg=C_ACCENT,
         font=("Courier New", 11, "bold")).pack(side=tk.LEFT)
styled_button(auth_row, "⎘", copy_auth, small=True).pack(side=tk.RIGHT)

tk.Frame(left, bg=C_BG, height=6).pack()
styled_button(left, "Hattérbe →", hide_to_tray, small=True).pack(fill=tk.X)

# ── Right column ────────────────────────────
right = tk.Frame(root, bg=C_BG, padx=PAD, pady=PAD)
right.grid(row=1, column=1, sticky="nsew")

section_label(right, "CHAT").pack(fill=tk.X, pady=(0, 4))

chat_box = styled_text(right)
chat_box.config(width=48, height=14, state=tk.DISABLED)
chat_box.tag_config("sender",      foreground=C_ACCENT,  font=FONT_BOLD)
chat_box.tag_config("msg",         foreground=C_TEXT,    font=FONT_MONO_SM)
chat_box.tag_config("self_sender", foreground=C_ACCENT2, font=FONT_BOLD)
chat_box.tag_config("self_msg",    foreground=C_MUTED,   font=FONT_MONO_SM)
chat_box.pack(fill=tk.BOTH)

chat_row = tk.Frame(right, bg=C_BG, pady=GAP)
chat_row.pack(fill=tk.X)
chat_entry = styled_entry(chat_row, width=36)
chat_entry.pack(side=tk.LEFT)
chat_entry.bind("<Return>", lambda e: send_chat())
styled_button(chat_row, "Kuld", send_chat, accent=True).pack(side=tk.LEFT, padx=(GAP, 0))

tk.Frame(right, bg=C_BORDER, height=1).pack(fill=tk.X, pady=8)
section_label(right, "PAYLOAD").pack(fill=tk.X, pady=(0, 4))

payload_row = tk.Frame(right, bg=C_BG)
payload_row.pack(fill=tk.X)
payload_entry = styled_entry(payload_row, width=26)
payload_entry.pack(side=tk.LEFT)
payload_entry.bind("<Return>", lambda e: send_payload_gui())
styled_button(payload_row, "Kuld", send_payload_gui, accent=True).pack(side=tk.LEFT, padx=(GAP, 0))
styled_button(payload_row, "Mindenkinek", send_payload_all, small=True).pack(side=tk.LEFT, padx=(GAP, 0))

tk.Label(right,
         text="// szokozzel elvalasztva:  ctrl alt t  |  win d  |  alt f4",
         bg=C_BG, fg=C_MUTED, font=FONT_MONO_SM, anchor="w").pack(fill=tk.X, pady=(4, 0))

# ─────────────────────────────────────────────
#  HÁLÓZAT + FLASK INDÍTÁS
# ─────────────────────────────────────────────
threading.Thread(target=udp_listener, daemon=True).start()
threading.Thread(target=lan_discovery, daemon=True).start()
threading.Thread(target=tcp_listener, daemon=True).start()
threading.Thread(target=run_flask, daemon=True).start()

root.after(100, update_gui)
root.mainloop()