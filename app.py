"""Voice agent as a tray app: say its name to wake it, give commands, say "go to sleep" to rest it."""
import difflib, json, os, queue, re, subprocess, sys, threading, time, tkinter as tk
from multiprocessing.connection import Listener
import ctypes, winsound
import numpy as np
import sounddevice as sd
import core
from faster_whisper.vad import VadOptions, get_speech_timestamps
from core import HERE, CREDS, log

CONFIG = os.path.join(HERE, "config.json")
DEFAULTS = {"name": "Jarvis", "language": "en", "model": "sonnet", "auto_sleep_seconds": 120}
RATE, BLOCK = 16000, 512
ASLEEP, AWAKE, WORKING = "asleep", "awake", "working"
COLORS = {ASLEEP: "#6b7280", AWAKE: "#22c55e", WORKING: "#f59e0b"}
NOISE = {"you", "thank you", "thanks for watching", "bye", "thank you for watching", "okay", "ok", "hmm", "yeah", "so", "oh"}
FILLER = {"hey", "hi", "hello", "ok", "okay", "yo", "please", "bro"}
REST = {"sleep", "rest", "jao", "ja"}
REST_WORDS = REST | set("go to and now you can just please a take again back okay ok so good night i will i'll tell when wake up for some time the until call hope want need".split())
THANKS = {"thank", "you", "thanks", "so", "very", "much", "okay", "ok", "bye", "good"}


def wants_rest(text):
    """True for "go to sleep", "go and sleep", "you sleep, I will tell you when to wake up", but not "put the laptop to sleep"."""
    w = words(text)
    return bool(w) and set(w) <= REST_WORDS and bool(REST & set(w[:5])) and (not {"jao", "ja"} & set(w) or "so" in w)


STOP = re.compile(r"^(stop|cancel|stop it|stop that|stop now|leave it|ruko|ruk jao)$")
RENAME = re.compile(r"^(?:change your name to|your (?:new )?name is(?: now)?|i will call you|i'll call you|rename yourself to)\s+(.+)$")


def words(text):
    return re.findall(r"[^\W_]+(?:'[^\W_]+)?", text.lower())


def split_name(text, name):
    """Return (was the name said near the start or as the last word, the rest of the sentence)."""
    w, n = words(text), words(name)
    k = len(n)
    for i in range(len(w) - k + 1):
        if (i <= 2 or i + k == len(w)) and difflib.SequenceMatcher(None, " ".join(w[i:i + k]), " ".join(n)).ratio() >= 0.8:
            rest = w[:i] + w[i + k:]
            while rest and rest[0] in FILLER:
                rest = rest[1:]
            return True, " ".join(rest)
    while w and w[0] in FILLER:
        w = w[1:]
    return False, " ".join(w)


def decide(state, text, name, asking=False):
    """Turn what was heard into (action, detail). Pure, so it can be tested without a microphone."""
    named, rest = split_name(text, name)
    if asking:                          # needs the name, so a video or another person can't approve
        if named and re.fullmatch(r"(yes|yeah|yep|haan|allow|yes (allow|do it|go ahead|please)|go ahead|do it)", rest):
            return "yes", ""
        # Anything else said to it by name means no: "no" is easily misheard as "know"
        return ("no", "") if (named and rest) or STOP.match(rest) else ("ignore", "")
    if state == WORKING:
        return ("stop", "") if STOP.match(rest) or (named and not rest) else ("ignore", "")
    if state == ASLEEP:
        if not named or wants_rest(rest):
            return "ignore", ""
        if not rest or re.fullmatch(r"(wake up|are you there|uth jao?|get up)", rest):
            return "wake", ""
    elif (named and not rest) or wants_rest(rest):
        return "sleep", ""
    m = RENAME.match(rest)
    if m:
        return "rename", " ".join(m.group(1).split()[:2]).title()
    if not named and (rest in NOISE or set(rest.split()) <= THANKS):
        return "ignore", ""
    return "run", text.strip()


class Voice(threading.Thread):
    """Speaks replies with the built-in Windows voice."""
    def __init__(self):
        super().__init__(daemon=True)
        self.q, self.busy, self.cancel, self.quiet_until = queue.Queue(), False, False, 0

    def say(self, text):
        self.cancel = False
        self.q.put(re.sub(r"[*_#`>\[\]]", "", text)[:500])

    def hush(self):
        self.cancel = True

    def talking(self):
        return self.busy or not self.q.empty() or time.time() < self.quiet_until

    def run(self):
        import comtypes, comtypes.client
        comtypes.CoInitialize()
        sp = comtypes.client.CreateObject("SAPI.SpVoice")
        while True:
            text = self.q.get()
            self.busy = True
            try:
                sp.Speak(text, 1)
                while not sp.WaitUntilDone(50):
                    if self.cancel:
                        sp.Speak("", 3)
            except Exception as e:
                log("ERROR", f"voice: {e}")
            self.quiet_until = time.time() + 0.4
            self.busy = False


class App:
    def __init__(self):
        self.cfg = dict(DEFAULTS)
        if os.path.exists(CONFIG):
            with open(CONFIG, encoding="utf-8") as f:
                self.cfg.update(json.load(f))
        self.state, self.line, self.muted = ASLEEP, "Starting...", False
        self.last, self.server, self.pending = time.time(), None, None
        self.agent, self.voice = core.Agent(self.cfg["model"]), Voice()
        self.clips = queue.Queue()
        self.voice.start()

    # ---- hearing ----
    def load(self):
        site = os.path.join(HERE, ".venv", "Lib", "site-packages", "nvidia")
        for lib in ("cublas", "cudnn"):
            path = os.path.join(site, lib, "bin")
            if os.path.isdir(path):
                os.environ["PATH"] = path + os.pathsep + os.environ["PATH"]
                os.add_dll_directory(path)
        from faster_whisper import WhisperModel as Model

        def WhisperModel(name, **kw):
            try:                        # checking for updates online made loading take over a minute
                return Model(name, local_files_only=True, **kw)
            except Exception:           # not downloaded yet
                return Model(name, **kw)
        try:                            # graphics card: fast enough for the large, more accurate model
            self.good = WhisperModel("large-v3-turbo", device="cuda", compute_type="int8_float16")
            list(self.good.transcribe(np.zeros(RATE, "float32"), language="en")[0])
            # The large model invents sentences from noise, so the small one listens for the name.
            self.fast = WhisperModel("base.en" if self.cfg["language"] == "en" else "base", device="cuda", compute_type="int8_float16")
            list(self.fast.transcribe(np.zeros(RATE, "float32"), language=self.cfg["language"])[0])
            self.device = "graphics card"
        except Exception as e:          # no usable NVIDIA card: slower, but still works
            log("ERROR", f"graphics card not used for speech: {e}")
            self.fast = WhisperModel("base.en" if self.cfg["language"] == "en" else "base", device="cpu", compute_type="int8", cpu_threads=4)
            self.good = WhisperModel("small", device="cpu", compute_type="int8", cpu_threads=8)
            self.device = "processor"

    def hear(self, audio, good):
        # Silence at both ends, and no silence filter: that filter cut off a name said right at the start.
        pad = np.zeros(RATE // 2, "float32")
        audio = np.concatenate([pad, audio, pad])
        if not get_speech_timestamps(audio, VadOptions(threshold=0.4, min_speech_duration_ms=120)):
            return ""                   # no human voice in it
        hint = "{0}, hello. {0}, listen. {0}, okay.".format(self.cfg["name"])
        segs, _ = (self.good if good else self.fast).transcribe(
            audio, language=self.cfg["language"], beam_size=5 if good else 1, condition_on_previous_text=False,
            # Teaches it the name. Never put a command here: from noise, Whisper can repeat its hint word for word.
            initial_prompt=hint)
        text = " ".join(s.text.strip() for s in segs if s.no_speech_prob < 0.5).strip()
        said, hinted = " ".join(words(text)), " ".join(words(hint))
        return "" if len(said.split()) > 2 and said in hinted else text

    def microphone(self):
        """Cut the microphone into clips of speech and queue them."""
        while True:
            try:
                blocks = queue.Queue()
                with sd.InputStream(samplerate=RATE, blocksize=BLOCK, channels=1, dtype="float32",
                                    callback=lambda d, *_: blocks.put(d[:, 0].copy())):
                    floor, before, clip, loud, quiet = 0.004, [], [], 0, 0
                    while True:
                        b = blocks.get(timeout=5)
                        if self.muted or self.voice.talking():
                            before, clip, loud = [], [], 0
                            continue
                        level = float(np.sqrt(np.mean(b * b)))
                        speech = level > max(0.006, floor * 3)
                        if not clip:
                            floor = 0.97 * floor + 0.03 * min(level, 0.03)
                            before = (before + [b])[-12:]
                            loud = loud + 1 if speech else 0
                            if loud >= 3:
                                clip, quiet, loud = list(before), 0, 0
                        else:
                            clip.append(b)
                            quiet = 0 if speech else quiet + 1
                            seconds = len(clip) * BLOCK / RATE
                            if quiet * BLOCK / RATE > 0.9 or seconds > (25 if self.state == AWAKE else 8):
                                if seconds - quiet * BLOCK / RATE > 0.45:
                                    self.clips.put(np.concatenate(clip))
                                before, clip = [], []
            except Exception as e:              # microphone unplugged, laptop resumed from sleep...
                log("ERROR", f"microphone: {e}")
                time.sleep(3)

    # ---- deciding ----
    def brain(self):
        try:
            self.load()
            self.ensure_controller()
        except (Exception, SystemExit) as e:
            log("ERROR", f"start: {e}")
            self.line = "Could not start. See the log."
            self.voice.say("I could not start. Please check the log.")
            return
        self.line = f'Say "{self.cfg["name"]}" to wake me'
        self.voice.say(f"{self.cfg['name']} is ready. Say my name to wake me.")
        threading.Thread(target=self.microphone, daemon=True).start()
        while True:
            try:
                audio = self.clips.get(timeout=1)
            except queue.Empty:
                if self.state == AWAKE and not self.voice.talking() and time.time() - self.last > self.cfg["auto_sleep_seconds"]:
                    self.sleep(quiet=True)
                continue
            try:
                self.handle(audio)
            except Exception as e:
                log("ERROR", f"handling speech: {e}")

    def handle(self, audio):
        name = self.cfg["name"]
        text = self.hear(audio, good=self.state == AWAKE and not self.pending)
        action, detail = decide(self.state, text, name, bool(self.pending))
        if self.state == ASLEEP and action in ("run", "rename"):     # re-hear the whole command accurately
            threading.Thread(target=self.agent.warm, daemon=True).start()
            text = self.hear(audio, good=True)
            action, detail = decide(AWAKE, text, name)
            if action == "sleep":
                action = "wake"
        if action == "ignore":          # never logged: it was not meant for the agent
            return
        self.last = time.time()
        if action in ("yes", "no"):
            self.answer(action == "yes")
        elif action == "stop":
            self.agent.stop()
        elif action == "wake":
            self.wake()
        elif action == "sleep":
            self.sleep()
        elif action == "rename":
            self.rename(detail)
        elif action == "run":
            self.state, self.line = WORKING, "You: " + detail
            threading.Thread(target=self.work, args=(detail,), daemon=True).start()

    def wake(self):
        self.state, self.line, self.last = AWAKE, "Listening...", time.time()
        self.voice.say("Yes?")
        threading.Thread(target=self.agent.warm, daemon=True).start()

    def sleep(self, quiet=False):
        threading.Thread(target=self.agent.cool, daemon=True).start()
        self.state, self.line = ASLEEP, f'Say "{self.cfg["name"]}" to wake me'
        if quiet:
            winsound.MessageBeep(winsound.MB_OK)
        else:
            self.voice.say("Okay, going to sleep.")

    def rename(self, name):
        self.cfg["name"] = name
        with open(CONFIG, "w", encoding="utf-8") as f:
            json.dump(self.cfg, f, ensure_ascii=False, indent=2)
        self.state, self.line = AWAKE, f"My name is now {name}"
        self.voice.say(f"Okay, my name is now {name}.")

    def work(self, command):
        try:
            self.ensure_controller()
            reply = self.agent.run(command)
        except (Exception, SystemExit) as e:
            log("ERROR", str(e))
            reply = "Something went wrong. I saved the details in the log."
        self.answer(False)
        threading.Thread(target=self.agent.warm, daemon=True).start()
        if reply.strip(" .") == "IGNORE":       # it was not talking to us
            self.state, self.line = AWAKE, "Listening..."
            return
        self.state, self.line, self.last = AWAKE, reply, time.time() + min(len(reply), 500) / 14
        self.voice.say(reply)

    def ensure_controller(self):
        if not core.controller_ready():
            core.stop_tree(self.server)
            self.server = core.start_controller()

    # ---- permission: the agent's hands are frozen until this is answered ----
    def permissions(self):
        with open(os.path.join(CREDS, "token"), "rb") as f:
            key = f.read().strip()
        with Listener(("127.0.0.1", 18004), authkey=key) as server:
            while True:
                try:
                    with server.accept() as c:
                        p = {"text": c.recv(), "done": threading.Event(), "ok": False}
                        self.pending = p
                        log("ASK", p["text"])
                        self.voice.say(f"{p['text']}. Say {self.cfg['name']} yes, or {self.cfg['name']} no.")
                        p["done"].wait(90)
                        self.pending = None
                        log("ANSWER", "yes" if p["ok"] else "no")
                        c.send(p["ok"])
                except Exception as e:
                    self.pending = None
                    log("ERROR", f"permission: {e}")

    def answer(self, ok):
        p = self.pending
        if p and not p["done"].is_set():
            p["ok"] = ok
            p["done"].set()

    # ---- what you see ----
    def ui(self):
        import pystray
        from pystray import MenuItem as Item
        from PIL import Image, ImageDraw

        def icon_image(color):
            im = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
            ImageDraw.Draw(im).ellipse((6, 6, 58, 58), fill=color)
            return im

        def toggle():
            if self.state == ASLEEP:
                self.wake()
            elif self.state == AWAKE:
                self.sleep()
            else:
                self.agent.stop()

        def mute():
            self.muted = not self.muted

        def open_log():
            path = os.path.join(HERE, "logs", time.strftime("%Y-%m-%d") + ".txt")
            log("APP", "log opened")
            os.startfile(path)

        startup = os.path.join(os.environ["APPDATA"], "Microsoft", "Windows", "Start Menu", "Programs", "Startup", "Voice Agent.lnk")

        def autostart():
            if os.path.exists(startup):
                os.remove(startup)
            else:
                make_shortcut(startup)

        quitting = threading.Event()
        icon = pystray.Icon("voice-agent", icon_image(COLORS[ASLEEP]), "Voice Agent", pystray.Menu(
            Item(lambda i: {ASLEEP: "Wake up", AWAKE: "Go to sleep", WORKING: "Stop"}[self.state], toggle, default=True),
            Item("Microphone off", mute, checked=lambda i: self.muted),
            Item("Start with Windows", autostart, checked=lambda i: os.path.exists(startup)),
            Item("Open today's log", open_log),
            Item("Quit", quitting.set)))
        icon.run_detached()

        root = tk.Tk()
        root.overrideredirect(True)
        root.attributes("-topmost", True, "-alpha", 0.93)
        root.configure(bg="#111827")
        dot = tk.Label(root, text="●", bg="#111827", font=("Segoe UI", 14))
        dot.pack(side="left", padx=(12, 6), pady=8, anchor="n")
        label = tk.Label(root, fg="white", bg="#111827", font=("Segoe UI", 11), wraplength=330, justify="left")
        label.pack(side="left", padx=(0, 14), pady=10)
        root.update()
        u = ctypes.windll.user32
        hwnd = u.GetParent(root.winfo_id()) or root.winfo_id()
        # never takes focus, clicks pass through it, and it stays out of the agent's screenshots
        u.SetWindowLongW(hwnd, -20, u.GetWindowLongW(hwnd, -20) | 0x80000 | 0x20 | 0x8000000 | 0x80)
        u.SetWindowDisplayAffinity(hwnd, 0x11)
        shown, boxes = [None], {}

        def tick():
            if quitting.is_set():
                self.agent.cool()
                self.agent.stop()
                core.stop_tree(self.server)
                icon.stop()
                root.destroy()
                return
            name = self.cfg["name"]
            text = self.line if len(self.line) < 260 else self.line[:257] + "..."
            now = (self.state, text, name, self.muted)
            if now != shown[0]:
                shown[0] = now
                icon.icon = icon_image("#ef4444" if self.muted else COLORS[self.state])
                icon.title = f"{name}: {'microphone off' if self.muted else self.state}"
                icon.update_menu()
                dot.config(fg=COLORS[self.state])
                label.config(text=f"{name}\n{text}")
                root.update_idletasks()
                root.geometry(f"+{root.winfo_screenwidth() - root.winfo_reqwidth() - 20}+{root.winfo_screenheight() - root.winfo_reqheight() - 70}")
                hide = self.state == ASLEEP and text.startswith("Say ")
                root.after(4000 if hide else 0, lambda s=now: (root.withdraw() if hide else root.deiconify()) if shown[0] == s else None)
            p = self.pending
            if p and "box" not in boxes:
                b = boxes["box"] = tk.Toplevel(root)
                b.title(f"{name} needs your OK")
                b.attributes("-topmost", True)
                tk.Label(b, text=p["text"] + f'\n\nSay "{name} yes" or "{name} no".', font=("Segoe UI", 12), wraplength=420, justify="left").pack(padx=20, pady=16)
                for t, ok in (("Yes", True), ("No", False)):
                    tk.Button(b, text=t, width=12, command=lambda ok=ok: self.answer(ok)).pack(side="left", padx=20, pady=12)
                b.protocol("WM_DELETE_WINDOW", lambda: self.answer(False))
            elif not p and "box" in boxes:
                boxes.pop("box").destroy()
            root.after(150, tick)

        tick()
        root.mainloop()


def make_shortcut(path):
    """Shortcut that opens the app without a terminal."""
    q = lambda s: "'" + s.replace("'", "''") + "'"
    ps = (f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut({q(path)});$s.TargetPath='wscript.exe';"
          f"$s.Arguments={q(chr(34) + os.path.join(HERE, 'app.vbs') + chr(34))};$s.IconLocation='imageres.dll,189';"
          f"$s.Description='Voice Agent';$s.Save()")
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True, creationflags=core.HIDE)


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "--shortcut":
        return make_shortcut(sys.argv[2])
    ctypes.windll.kernel32.CreateMutexW(None, False, "noca-voice-agent")
    if ctypes.windll.kernel32.GetLastError() == 183:
        ctypes.windll.user32.MessageBoxW(None, "The voice agent is already running. Look for its icon near the clock.", "Voice Agent", 0x40)
        return
    ctypes.windll.user32.SetProcessDPIAware()
    app = App()
    threading.Thread(target=app.permissions, daemon=True).start()
    threading.Thread(target=app.brain, daemon=True).start()
    import keyboard
    keyboard.add_hotkey("f10", lambda: threading.Thread(target=app.agent.stop).start())
    app.ui()


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        log("ERROR", f"app: {e!r}")
        raise
