"""MCP tools that let Claude see and use this desktop through NOCA's computer controller."""
import ctypes, io, json, os, ssl, subprocess, threading, time
from ctypes import wintypes
from multiprocessing.connection import Client
import httpx
from mcp.server.fastmcp import FastMCP, Image
from PIL import ImageChops, ImageGrab

ctypes.windll.user32.SetProcessDPIAware()
HERE = os.path.dirname(os.path.abspath(__file__))
C = os.path.join(HERE, "creds")
api = httpx.Client(
    base_url="https://localhost:18005", timeout=45,
    verify=ssl.create_default_context(cafile=os.path.join(C, "server-cert.pem")),
    headers={"Authorization": "Bearer " + open(os.path.join(C, "token")).read().strip()})
WIDTH = 1280                      # screenshots are shrunk to this width to save usage
scale = ctypes.windll.user32.GetSystemMetrics(0) / WIDTH
lock = threading.Lock()           # one action at a time; also freezes input while a popup is open
BLOCKED = {"claude.exe", "windowsterminal.exe", "openconsole.exe", "conhost.exe",
           "cmd.exe", "powershell.exe", "pwsh.exe", "wsl.exe", "regedit.exe",
           "python.exe", "pythonw.exe"}      # the last two: its own permission window
u32, k32 = ctypes.windll.user32, ctypes.windll.kernel32
u32.WindowFromPoint.argtypes = [wintypes.POINT]
u32.WindowFromPoint.restype = u32.GetForegroundWindow.restype = u32.GetAncestor.restype = wintypes.HWND
u32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
u32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
k32.OpenProcess.restype = wintypes.HANDLE
k32.CloseHandle.argtypes = [wintypes.HANDLE]
k32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
mcp = FastMCP("hands")


def owner(hwnd):
    pid = wintypes.DWORD()
    u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    h = k32.OpenProcess(0x1000, False, pid.value)
    if not h:
        return ""
    buf, n = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
    k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n))
    k32.CloseHandle(h)
    return os.path.basename(buf.value).lower()


def guard(hwnd):
    name = owner(hwnd)
    if name in BLOCKED:
        raise ValueError(f"Blocked: {name} is off limits. Use another app or tell the user.")


def grab():
    return ImageGrab.grab(include_layered_windows=True)


def picture(im):
    im = im.resize((WIDTH, round(im.height / scale)))
    out = io.BytesIO()
    im.save(out, "JPEG", quality=70)
    return Image(data=out.getvalue(), format="jpeg")


def settled(least=0.25, most=2.5):
    """Wait until the screen stops changing (or `most` seconds), then return it."""
    time.sleep(least)
    end, last = time.time() + most, None
    while True:
        im = grab()
        small = im.convert("L").resize((320, 180))
        if last is not None:
            changed = sum(ImageChops.difference(small, last).histogram()[12:])
            if changed < 60:            # a blinking cursor or clock is fine
                return im
        if time.time() > end:
            return im
        last = small
        time.sleep(0.15)


def do(action):
    """Send one action to NOCA and make sure it was carried out."""
    r = api.get("/screenshot/", params={"media_type": "image/jpeg"})
    r.raise_for_status()
    state = r.json()["data"]["state"]["header"]["state_id"]
    r = api.post("/actions", json={"state_id": state, "actions": [action]})
    body = r.json()
    if r.status_code != 200 or not body.get("ok"):
        raise ValueError("NOCA refused: " + str(body.get("error") or body)[:600])
    res = body["data"]["results"][0]
    if res["execution"]["status"] != "dispatched":
        raise ValueError(f"NOCA action {res['execution']['status']}: {str(res.get('error'))[:500]}")


def at(x, y):
    p = wintypes.POINT(round(x * scale), round(y * scale))
    guard(u32.GetAncestor(u32.WindowFromPoint(p), 2))
    return {"point": {"space": "capture_px", "x": p.x, "y": p.y}}


FOCUS = {"focused": True}
u32.OpenClipboard.argtypes = [wintypes.HWND]
u32.GetClipboardData.restype = u32.SetClipboardData.restype = wintypes.HANDLE
u32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
k32.GlobalAlloc.restype = k32.GlobalLock.restype = ctypes.c_void_p
k32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
k32.GlobalLock.argtypes = k32.GlobalUnlock.argtypes = [ctypes.c_void_p]


def clipboard(new=None):
    """Return the clipboard's text (None if it holds no text); if new is given, replace it."""
    for _ in range(20):
        if u32.OpenClipboard(None):
            break
        time.sleep(0.05)
    else:
        raise ValueError("The clipboard is busy. Try again.")
    try:
        old, h = None, u32.GetClipboardData(13)      # 13 = CF_UNICODETEXT
        if h:
            old = ctypes.wstring_at(k32.GlobalLock(h))
            k32.GlobalUnlock(h)
        if new is not None:
            data = ctypes.create_unicode_buffer(new)
            m = k32.GlobalAlloc(2, ctypes.sizeof(data))
            ctypes.memmove(k32.GlobalLock(m), data, ctypes.sizeof(data))
            k32.GlobalUnlock(m)
            u32.EmptyClipboard()
            u32.SetClipboardData(13, m)
        return old
    finally:
        u32.CloseClipboard()


def paste(text):
    """Fast simulated typing garbles text in some apps (Windows 11 Notepad), so paste instead."""
    old = clipboard(text.replace("\r\n", "\n").replace("\n", "\r\n"))
    try:
        do({"action": "hotkey", "target": FOCUS, "keys": ["ctrl", "v"]})
        time.sleep(0.4)                 # let the app read the clipboard before it is restored
    finally:
        if old is not None:
            clipboard(old)


def step(kind, x=None, y=None, x2=None, y2=None, text=None, keys=None, button="left", count=1, direction="down", amount=5):
    if kind == "click":
        do({"action": "click", "target": at(x, y), "button": button, "count": count})
    elif kind == "type":
        guard(u32.GetForegroundWindow())
        paste(text)
    elif kind == "keys":
        k = [i.lower() for i in keys]
        # The Windows key and window switching must work even when a blocked app is in front.
        if k not in (["win"], ["alt", "tab"], ["win", "d"]):
            guard(u32.GetForegroundWindow())
        do({"action": "key_press", "target": FOCUS, "key": k[0]} if len(k) == 1 else {"action": "hotkey", "target": FOCUS, "keys": k})
    elif kind == "scroll":
        if amount < 0:                  # "down -5" means up 5
            direction = {"up": "down", "down": "up", "left": "right", "right": "left"}.get(direction, direction)
        amount = max(1, abs(int(amount)))
        do({"action": "scroll", "target": at(x, y), "direction": direction, "amount": amount})
    elif kind == "drag":
        do({"action": "drag", "from": at(x, y), "to": at(x2, y2)})
    else:
        raise ValueError("Unknown step: " + str(kind))


@mcp.tool()
def look() -> Image:
    """Take a screenshot. All x,y values in other tools are pixels in this 1280-wide image."""
    with lock:
        return picture(grab())


@mcp.tool()
def click(x: float, y: float, button: str = "left", count: int = 1) -> Image:
    """Click at x,y (button left/right/middle, count 2 = double, 3 = triple click). Returns the new screen."""
    with lock:
        step("click", x, y, button=button, count=count)
        return picture(settled())


@mcp.tool()
def type_text(text: str) -> Image:
    """Enter text of any length, including new lines, at the cursor. It is pasted in one go."""
    with lock:
        step("type", text=text)
        return picture(settled(0.1))


@mcp.tool()
def press_keys(keys: list[str]) -> Image:
    """Press one key or a shortcut, e.g. ["enter"] or ["ctrl","s"]."""
    with lock:
        step("keys", keys=keys)
        return picture(settled())


@mcp.tool()
def scroll(x: float, y: float, direction: str, amount: int = 5) -> Image:
    """Scroll up/down/left/right with the pointer at x,y."""
    with lock:
        step("scroll", x, y, direction=direction, amount=amount)
        return picture(settled())


@mcp.tool()
def drag(x1: float, y1: float, x2: float, y2: float) -> Image:
    """Drag from x1,y1 to x2,y2."""
    with lock:
        step("drag", x1, y1, x2, y2)
        return picture(settled())


@mcp.tool()
def do_steps(steps: list[dict]) -> Image:
    """Do several steps in a row and get one screenshot at the end. Much faster than separate calls.
    Use it when every step can already be decided from the current screen, e.g. click a field, type, press enter.
    Each step is one of: {"do":"click","x":1,"y":2,"button":"left","count":1}, {"do":"type","text":"..."},
    {"do":"keys","keys":["ctrl","s"]}, {"do":"scroll","x":1,"y":2,"direction":"down","amount":5}, {"do":"wait","seconds":1}."""
    with lock:
        for n, one in enumerate(steps[:12], 1):
            one = dict(one)
            kind = one.pop("do", None)
            try:
                if kind == "wait":
                    time.sleep(min(float(one.get("seconds", 1)), 5))
                else:
                    step(kind, **one)
                    if n < len(steps):
                        settled(0.1, 1.0)
            except Exception as e:
                raise ValueError(f"Step {n} ({kind}) failed, later steps were not done: {e}")
        return picture(settled())


def start_menu():
    """Names of installed apps and how to launch each one."""
    out = subprocess.run(["powershell", "-NoProfile", "-Command",
                          "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json -Compress"],
                         capture_output=True, text=True, encoding="utf-8", creationflags=subprocess.CREATE_NO_WINDOW,
                         stdin=subprocess.DEVNULL).stdout
    return {a["Name"].lower(): a["AppID"] for a in json.loads(out or "[]")}


apps = {}
loading = threading.Thread(target=lambda: apps.update(start_menu()), daemon=True)


@mcp.tool()
def open_app(name: str) -> Image:
    """Open an installed app by its Start menu name. Check the screenshot to see what opened."""
    if any(w in name.lower() for w in ("cmd", "command prompt", "powershell", "terminal", "regedit", "registry", "claude")):
        raise ValueError("Blocked: that app is off limits.")
    with lock:
        loading.join(5)
        before, app = u32.GetForegroundWindow(), apps.get(name.lower().strip())
        if app:                         # exact name: launch it directly
            os.startfile("shell:AppsFolder\\" + app)
        else:                           # otherwise let Windows search for it
            step("keys", keys=["win"])
            settled(0.5, 1.5)
            guard(u32.GetForegroundWindow())
            do({"action": "type_text", "target": FOCUS, "text": name})
            settled(1.2, 1.5)
            guard(u32.GetForegroundWindow())
            before = u32.GetForegroundWindow()
            do({"action": "key_press", "target": FOCUS, "key": "enter"})
        end = time.time() + 6
        while u32.GetForegroundWindow() in (before, 0, None) and time.time() < end:
            time.sleep(0.1)
        return picture(settled(0.4, 3))


@mcp.tool()
def open_website(url: str) -> Image:
    """Open an http(s) address in the default browser."""
    if not url.lower().startswith(("https://", "http://")):
        raise ValueError("Only http(s) addresses are allowed.")
    with lock:
        os.startfile(url)
        return picture(settled(1.5, 4))


@mcp.tool()
def ask_permission(action: str) -> str:
    """Show the user a Yes/No popup. Required before anything risky or hard to undo."""
    with lock:
        try:
            with Client(("127.0.0.1", 18004), authkey=open(os.path.join(C, "token"), "rb").read().strip()) as c:
                c.send(action)
                return "User said YES to exactly this." if c.recv() else "User said NO. Do not do it."
        except ConnectionRefusedError:
            pass                      # the tray app is not running, so use a plain popup
        # Yes/No, warning icon, default No, always on top
        ok = u32.MessageBoxW(None, action + "\n\nAllow this?", "Voice agent needs your OK", 0x4 | 0x30 | 0x100 | 0x40000 | 0x10000)
        return "User said YES to exactly this." if ok == 6 else "User said NO. Do not do it."


if __name__ == "__main__":
    loading.start()
    mcp.run()
