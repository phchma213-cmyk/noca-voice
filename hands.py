"""MCP tools that let Claude see and use this desktop through NOCA's computer controller."""
import ctypes, io, json, mmap, os, re, ssl, struct, subprocess, threading, time
from ctypes import wintypes
from multiprocessing.connection import Client
import httpx
from mcp.server.fastmcp import FastMCP, Image
from PIL import ImageChops, ImageGrab

ctypes.windll.user32.SetProcessDPIAware()
HERE = os.path.dirname(os.path.abspath(__file__))
C = os.path.join(HERE, "creds")
api = httpx.Client(
    base_url="https://127.0.0.1:18005", timeout=45,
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

# Shared with core.py: [is a command running, how often "stop" was said, how often new words came in,
#                       how many commands so far, the window in front when this command's picture was taken]
signals = mmap.mmap(-1, 20, tagname="noca-voice-hands")


def signal():
    return struct.unpack("5i", signals[:20])


def check(began):
    """Refuse to act once the user has said stop, even for steps that were already queued."""
    running, stops = signal()[:2]
    if not running or stops != began[1]:
        raise ValueError("Stopped by the user.")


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
    seen[:] = signal()[3], u32.GetForegroundWindow() or 0
    im = im.resize((WIDTH, round(im.height / scale)))
    out = io.BytesIO()
    im.save(out, "JPEG", quality=70)
    return Image(data=out.getvalue(), format="jpeg")


def settled(least=0.25, most=2.5):
    """Wait until the screen stops changing (or `most` seconds), then return it."""
    time.sleep(least)
    began, last = time.time(), None
    end = began + most
    while True:
        im = grab()
        small = im.convert("L").resize((320, 180))
        if last is not None:
            changed = sum(ImageChops.difference(small, last).histogram()[12:])
            # A blinking cursor or clock is fine. So is a small animation that never ends, after a second,
            # except while an app or website is still opening.
            if changed < 60 or (changed < 1200 and most <= 2.5 and time.time() > began + 1):
                return im
        if time.time() > end:
            return im
        last = small
        time.sleep(0.15)


state = None                      # NOCA wants to know which screen state an action follows; it returns the next one


seen = [0, None]                  # command number, and the window that was in front in the last picture Claude got


def front_window(typing=True):
    """The window in front. The user may be using the laptop too: if another window came to the front
    after the last picture, the action was not meant for it."""
    now, (_, _, _, command, first) = u32.GetForegroundWindow() or 0, signal()
    if seen[0] != command:
        seen[:] = command, first
    if seen[1] and now != seen[1]:
        raise ValueError("Nothing was done: a different window came to the front since the last screenshot. Look first.")
    if typing:                          # for the mouse, at() checks the window under it
        guard(now)
    return now


def do(action, front=None):
    """Send one action to NOCA and make sure it was carried out. `front` is the window that must still be in front."""
    global state
    for fresh in (False, True):
        if fresh or not state:          # costs a whole NOCA screenshot, so only when there is no usable state
            r = api.get("/screenshot/", params={"media_type": "image/jpeg"})
            r.raise_for_status()
            state = r.json()["data"]["state"]["header"]["state_id"]
        if front is not None and (u32.GetForegroundWindow() or 0) != front:
            raise ValueError("Nothing was done: a different window just came to the front. Look first.")
        used, state = state, None
        r = api.post("/actions", json={"state_id": used, "actions": [action]})
        body = r.json()
        # An old state, or one from before another window came to the front, is refused before anything
        # is done, so trying again cannot repeat the action.
        old = (body.get("error") or {}).get("code") in ("state_stale", "state_expired", "state_not_found")
        if r.status_code == 200 and body.get("ok"):
            old = body["data"]["results"][0]["execution"]["status"] == "refused"
        if fresh or not old:
            break
    if r.status_code != 200 or not body.get("ok"):
        raise ValueError("NOCA refused: " + str(body.get("error") or body)[:600])
    res = body["data"]["results"][0]
    state = body["data"].get("final_successor_state_id")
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


def paste(text, front):
    """Fast simulated typing garbles text in some apps (Windows 11 Notepad), so paste instead."""
    old = clipboard(text.replace("\r\n", "\n").replace("\n", "\r\n"))
    try:
        do({"action": "hotkey", "target": FOCUS, "keys": ["ctrl", "v"]}, front)
        time.sleep(0.4)                 # let the app read the clipboard before it is restored
    finally:
        if old is not None:
            clipboard(old)


def step(kind, x=None, y=None, x2=None, y2=None, text=None, keys=None, button="left", count=1, direction="down", amount=5):
    if kind == "click":
        do({"action": "click", "target": at(x, y), "button": button, "count": count}, front_window(False))
    elif kind == "type":
        paste(text, front_window())
    elif kind == "keys":
        k = [i.lower() for i in keys]
        # The Windows key and window switching must work even when a blocked app is in front.
        front = None if k in (["win"], ["alt", "tab"], ["win", "d"]) else front_window()
        do({"action": "key_press", "target": FOCUS, "key": k[0]} if len(k) == 1 else {"action": "hotkey", "target": FOCUS, "keys": k}, front)
    elif kind == "scroll":
        if amount < 0:                  # "down -5" means up 5
            direction = {"up": "down", "down": "up", "left": "right", "right": "left"}.get(direction, direction)
        amount = max(1, abs(int(amount)))
        do({"action": "scroll", "target": at(x, y), "direction": direction, "amount": amount}, front_window(False))
    elif kind == "drag":
        do({"action": "drag", "from": at(x, y), "to": at(x2, y2)}, front_window(False))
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
    began = signal()
    with lock:
        check(began)
        step("click", x, y, button=button, count=count)
        return picture(settled())


@mcp.tool()
def type_text(text: str) -> Image:
    """Enter text of any length, including new lines, at the cursor. It is pasted in one go."""
    began = signal()
    with lock:
        check(began)
        step("type", text=text)
        return picture(settled(0.1))


@mcp.tool()
def press_keys(keys: list[str]) -> Image:
    """Press one key or a shortcut, e.g. ["enter"] or ["ctrl","s"]."""
    began = signal()
    with lock:
        check(began)
        step("keys", keys=keys)
        return picture(settled())


@mcp.tool()
def scroll(x: float, y: float, direction: str, amount: int = 5) -> Image:
    """Scroll up/down/left/right with the pointer at x,y."""
    began = signal()
    with lock:
        check(began)
        step("scroll", x, y, direction=direction, amount=amount)
        return picture(settled())


@mcp.tool()
def drag(x1: float, y1: float, x2: float, y2: float) -> Image:
    """Drag from x1,y1 to x2,y2."""
    began = signal()
    with lock:
        check(began)
        step("drag", x1, y1, x2, y2)
        return picture(settled())


@mcp.tool()
def do_steps(steps: list[dict]) -> Image:
    """Do up to 30 steps in a row and get one screenshot at the end. Much faster than separate calls.
    Use it when every step can already be decided from the current screen, e.g. click a field, type, press enter,
    or draw a whole shape with many drags.
    Each step is one of: {"do":"click","x":1,"y":2,"button":"left","count":1}, {"do":"type","text":"..."},
    {"do":"keys","keys":["ctrl","s"]}, {"do":"scroll","x":1,"y":2,"direction":"down","amount":5},
    {"do":"drag","x1":1,"y1":2,"x2":3,"y2":4}, {"do":"wait","seconds":1}."""
    began = signal()
    if len(steps) > 30:
        raise ValueError("At most 30 steps at a time. Nothing was done.")
    with lock:
        for n, one in enumerate(steps, 1):
            one = dict(one)
            kind = one.pop("do", None)
            check(began)
            if signal()[2] != began[2]:
                raise ValueError(f"Paused after step {n - 1} of {len(steps)}: the user just said something new. Read it, then carry on.")
            if kind == "drag" and "x1" in one:
                one["x"], one["y"] = one.pop("x1"), one.pop("y1")
            try:
                if kind == "wait":
                    time.sleep(min(float(one.get("seconds", 1)), 5))
                else:
                    step(kind, **one)
                    if n < len(steps):
                        settled(0.1, 0.5 if kind == "drag" else 1.0)
                        seen[1] = u32.GetForegroundWindow() or 0    # a step may open a window of its own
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


def off_limits(name):
    return any(w in name.lower() for w in ("cmd", "command prompt", "powershell", "terminal", "regedit", "registry", "claude"))


def titled(hwnd, name):
    buf = ctypes.create_unicode_buffer(512)
    u32.GetWindowTextW(hwnd, buf, 512)
    return re.search(r"\b" + re.escape(name.lower()) + r"\b", buf.value.lower()) is not None


def in_front(name):
    """Is a window with this name in its title in front?"""
    return titled(u32.GetForegroundWindow(), name)


WINDOWS = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def bring_forward(app):
    """Windows only flashes the taskbar when an app is already open behind others, so bring its window to the front."""
    found = []

    @WINDOWS
    def each(h, _):
        hidden = wintypes.DWORD()
        ctypes.windll.dwmapi.DwmGetWindowAttribute(wintypes.HWND(h), 14, ctypes.byref(hidden), 4)
        if u32.IsWindowVisible(h) and not hidden.value and titled(h, app) and owner(h) not in BLOCKED:
            found.append(h)
        return True
    u32.EnumWindows(each, 0)
    if not found:
        return
    h, me = found[0], k32.GetCurrentThreadId()          # the topmost match
    front = u32.GetWindowThreadProcessId(u32.GetForegroundWindow(), None)
    if u32.IsIconic(wintypes.HWND(h)):
        u32.ShowWindow(wintypes.HWND(h), 9)
    # Windows allows this only for the program that sent the last input, so press a key that does nothing.
    u32.keybd_event(0xE8, 0, 0, 0)
    u32.keybd_event(0xE8, 0, 2, 0)
    u32.AttachThreadInput(me, front, True)
    u32.BringWindowToTop(wintypes.HWND(h))
    u32.SetForegroundWindow(wintypes.HWND(h))
    u32.AttachThreadInput(me, front, False)


SITES = {"youtube": "https://www.youtube.com", "gmail": "https://mail.google.com", 
         "github": "https://github.com", "whatsapp web": "https://web.whatsapp.com", "chatgpt": "https://chatgpt.com"}


def quick_open(command):
    """Do a plain "open Calculator" at once, without the AI. Returns what to say, or None to let the AI handle it.
    Only for an exact app name or a known site, and it says so only when that window is really in front."""
    m = re.fullmatch(r"(?:please |can you |could you |now )*(?:open|launch|start)(?: the| my)? (.+?)(?: app)?(?: for me| please| now)*",
                     re.sub(r"[^\w\s+]", "", command.lower()).strip())
    if not m or off_limits(m.group(1)):
        return None
    name = m.group(1)
    if name not in apps and name not in SITES:
        return None
    if name in apps:
        bring_forward(name)             # already open: use that window instead of a second one
        time.sleep(0.2)
    if not in_front(name):
        os.startfile("shell:AppsFolder\\" + apps[name] if name in apps else SITES[name])
    began = time.time()
    while time.time() < began + 4:
        if in_front(name):
            return f"{name.title()} is open."
        if time.time() > began + 0.8 and name in apps:
            bring_forward(name)
        time.sleep(0.1)
    return None


@mcp.tool()
def open_app(name: str) -> Image:
    """Open an installed app by its Start menu name, or bring it to the front if it is already open.
    Check the screenshot to see what opened."""
    if off_limits(name):
        raise ValueError("Blocked: that app is off limits.")
    began = signal()
    with lock:
        check(began)
        loading.join(5)
        before, app = u32.GetForegroundWindow(), apps.get(name.lower().strip())
        if app:
            bring_forward(name)
            time.sleep(0.2)
        if app and in_front(name):
            pass                        # it was already open
        elif app:                       # exact name: launch it directly
            os.startfile("shell:AppsFolder\\" + app)
        else:                           # otherwise let Windows search for it
            step("keys", keys=["win"])
            settled(0.5, 1.5)
            before = u32.GetForegroundWindow()
            guard(before)
            do({"action": "type_text", "target": FOCUS, "text": name}, before)
            settled(1.2, 1.5)
            guard(before)
            do({"action": "key_press", "target": FOCUS, "key": "enter"}, before)
        began_waiting = time.time()
        while u32.GetForegroundWindow() in (before, 0, None) and not in_front(name) and time.time() < began_waiting + 6:
            if time.time() > began_waiting + 0.8:
                bring_forward(name)
            time.sleep(0.1)
        return picture(settled(0.4, 3))


@mcp.tool()
def open_website(url: str) -> Image:
    """Open an http(s) address in the default browser."""
    if not url.lower().startswith(("https://", "http://")):
        raise ValueError("Only http(s) addresses are allowed.")
    began = signal()
    with lock:
        check(began)
        os.startfile(url)
        return picture(settled(1.5, 4))


@mcp.tool()
def ask_permission(action: str) -> str:
    """Show the user a Yes/No popup. Required before anything risky or hard to undo."""
    began = signal()
    with lock:
        check(began)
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
