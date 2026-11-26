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

USERNAME = simpledialog.askstring("Felhasználónév", "Add meg a felhasználóneved:")
UDP_PORT = 50000
TCP_PORT = 50001
BROADCAST_ADDR = "255.255.255.255"

known_clients = {}
allowed_control = set()
message_queue = queue.Queue()

# ---------- HÁLÓZAT ----------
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
        print(f"[HIBA] Küldés sikertelen {ip}-nek:", e)

def handle_client(conn, addr):
    try:
        # először olvassunk be egy sort (header)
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

        elif mtype in ["chat", "permission_request", "payload", "permission_granted", "permission_denied", "screenshot_request"]:
            message_queue.put((mtype, ip, msg))

        elif mtype == "screenshot_data":
            size = msg.get("size", 0)
            handle_screenshot_data(conn, size)

    except Exception as e:
        print(f"[HIBA] handle_client hiba: {e}")
    finally:
        conn.close()

# ---------- PAYLOAD ----------
def execute_payload(msg):
    command = msg.get("command")
    keys = msg.get("keys", [])

    if command == "press_keys":
        if keys == ["win"]:
            keyboard.press("windows")
            keyboard.release("windows")
        else:
            pyautogui.hotkey(*keys)

# ---------- KÉPERNYŐKÉP FUNKCIÓK ----------
def capture_and_send(ip):
    try:
        img = ImageGrab.grab()
        buffer = io.BytesIO()
        img.save(buffer, format="PNG")
        img_bytes = buffer.getvalue()

        # először üzenjük meg, hogy screenshot jön
        header = json.dumps({"type": "screenshot_data", "size": len(img_bytes)}).encode()
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.connect((ip, TCP_PORT))
        s.sendall(header + b"\n")  # header + newline
        s.sendall(img_bytes)       # nyers kép
        s.close()
        print(f"[DEBUG] Képernyőkép elküldve ({len(img_bytes)} byte)")
    except Exception as e:
        print(f"[HIBA] capture_and_send hiba: {e}")


def handle_screenshot_data(conn, size):
    try:
        received = b""
        while len(received) < size:
            chunk = conn.recv(4096)
            if not chunk:
                break
            received += chunk

        if len(received) == size:
            print(f"[DEBUG] Teljes kép megérkezett ({len(received)} byte)")
        else:
            print(f"[HIBA] Hiányos kép érkezett ({len(received)}/{size} byte)")

        # fájlba mentés debug miatt
        with open("received_screenshot.png", "wb") as f:
            f.write(received)
        print("[DEBUG] Kép fájlba mentve: received_screenshot.png")

        # megnyitás GUI ablakban
        img = Image.open(io.BytesIO(received))
        win = tk.Toplevel(root)
        win.title("Beérkezett képernyőkép")
        tk_img = ImageTk.PhotoImage(img)
        label = tk.Label(win, image=tk_img)
        label.image = tk_img
        label.pack()
    except Exception as e:
        print(f"[HIBA] handle_screenshot_data hiba: {e}")


# ---------- GUI FUNKCIÓK ----------
def update_gui():
    while not message_queue.empty():
        mtype, ip, msg = message_queue.get()

        if mtype == "chat":
            chat_box.insert(tk.END, f"[{known_clients.get(ip, ip)}] {msg.get('message')}\n")
            chat_box.see(tk.END)

        elif mtype == "permission_request":
            target_user = known_clients.get(ip, ip)
            ans = messagebox.askyesno("Engedélykérés", f"{target_user} vezérelni szeretné a gépedet. Engedélyezed?")
            if ans:
                allowed_control.add(ip)
                send_message(ip, {"type": "permission_granted"})
            else:
                send_message(ip, {"type": "permission_denied"})

        elif mtype == "payload":
            if ip in allowed_control:
                execute_payload(msg)

        elif mtype == "permission_granted":
            messagebox.showinfo("Vezérlés", f"{known_clients.get(ip, ip)} engedélyezte a vezérlést.")

        elif mtype == "permission_denied":
            messagebox.showwarning("Vezérlés", f"{known_clients.get(ip, ip)} megtagadta a vezérlést.")

        elif mtype == "screenshot_request":
            capture_and_send(ip)

        elif mtype == "screenshot_data":
            show_screenshot(msg["image"])

    update_client_list()
    root.after(100, update_gui)

def update_client_list():
    selection = client_list.curselection()
    selected_index = selection[0] if selection else None

    client_list.delete(0, tk.END)
    for ip, name in known_clients.items():
        client_list.insert(tk.END, f"{name} ({ip})")

    if selected_index is not None and selected_index < client_list.size():
        client_list.select_set(selected_index)

def send_chat():
    selection = client_list.curselection()
    if not selection:
        return
    ip = list(known_clients.keys())[selection[0]]
    text = chat_entry.get()
    if text:
        send_message(ip, {"type": "chat", "message": text})
        chat_entry.delete(0, tk.END)

def send_req():
    selection = client_list.curselection()
    if not selection:
        return
    ip = list(known_clients.keys())[selection[0]]
    send_message(ip, {"type": "permission_request"})

def send_payload():
    selection = client_list.curselection()
    if not selection:
        return
    ip = list(known_clients.keys())[selection[0]]
    keys = payload_entry.get().split()
    if keys:
        send_message(ip, {"type": "payload", "command": "press_keys", "keys": keys})
        payload_entry.delete(0, tk.END)

def send_payload_all():
    keys = payload_entry.get().split()
    if not keys:
        return
    for ip in known_clients:  # csak az engedélyezett gépeknek
        send_message(ip, {"type": "payload", "command": "press_keys", "keys": keys})
    payload_entry.delete(0, tk.END)

def request_screenshot():
    selection = client_list.curselection()
    if not selection:
        return
    ip = list(known_clients.keys())[selection[0]]
    send_message(ip, {"type": "screenshot_request"})
def hide_to_tray():
    root.withdraw()
    messagebox.showinfo("Háttérbe küldve", "A program most a háttérben fut.\n"
                                           "A kliensek továbbra is tudják küldeni a billentyűket.\n"
                                           "Az ablak előhozásához indítsd újra a programot.")

# ---------- GUI FELÉPÍTÉS ----------
root = tk.Tk()
root.title("LAN Chat + Remote Control")

client_list = tk.Listbox(root, width=30)
client_list.grid(row=0, column=0, rowspan=5, sticky="ns")

chat_box = tk.Text(root, height=15, width=50)
chat_box.grid(row=0, column=1, columnspan=2)

chat_entry = tk.Entry(root, width=40)
chat_entry.grid(row=1, column=1)
tk.Button(root, text="Küldés", command=send_chat).grid(row=1, column=2)

tk.Button(root, text="Engedélykérés", command=send_req).grid(row=2, column=1)
payload_entry = tk.Entry(root, width=20)
payload_entry.grid(row=3, column=1)
tk.Button(root, text="Billentyűk küldése", command=send_payload).grid(row=3, column=2)
tk.Button(root, text="Mindenkinek", command=send_payload_all).grid(row=3, column=3)  # ÚJ GOMB
tk.Button(root, text="Háttérbe", command=hide_to_tray).grid(row=5, column=0, columnspan=3, pady=5)

# Új gomb képernyőkép lekéréshez
tk.Button(root, text="Képernyőkép kérése", command=request_screenshot).grid(row=4, column=1)

# ---------- HÁLÓZAT INDÍTÁS ----------
threading.Thread(target=udp_listener, daemon=True).start()
threading.Thread(target=lan_discovery, daemon=True).start()
threading.Thread(target=tcp_listener, daemon=True).start()

root.after(100, update_gui)
root.mainloop()
