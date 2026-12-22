"""Voice agent as a tray app: tell it to wake up, give commands, tell it to go to sleep."""
import difflib, faulthandler, json, os, queue, re, subprocess, sys, threading, time, tkinter as tk
from multiprocessing.connection import Listener
import ctypes, winsound
import numpy as np
import sounddevice as sd
import core, hands
from faster_whisper.vad import VadOptions, get_speech_timestamps
from core import HERE, CREDS, log

CONFIG = os.path.join(HERE, "config.json")
DEFAULTS = {"name": "Jarvis", "language": "en", "model": "sonnet", "auto_sleep_seconds": 120}
RATE, BLOCK = 16000, 512
ASLEEP, AWAKE, WORKING = "asleep", "awake", "working"
COLORS = {ASLEEP: "#6b7280", AWAKE: "#22c55e", WORKING: "#f59e0b"}
NOISE = {"you", "thank you", "thanks for watching", "bye", "thank you for watching", "okay", "ok", "hmm", "yeah", "so", "oh"}
FILLER = {"hey", "hi", "hello", "ok", "okay", "yo", "please", "bro"}
WAKE = "wake up"
REST = {"sleep", "rest", "jao", "ja"}
REST_WORDS = REST | set("go to and now you can just please a take again back okay ok so good night i will i'll tell when wake up for some time the until call hope want need it's sleeping".split())
THANKS = {"thank", "you", "thanks", "so", "very", "much", "okay", "ok", "bye", "good"}


def wants_rest(text):
    """True when it plainly means "go to sleep", so it can be done at once. Claude decides the unclear ones: see SLEEP in core.py."""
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


def says_wake(text, name):
    """True when it plainly means "wake up", also repeated or slightly misheard. Claude decides the unclear ones: see asks_to_wake."""
    named, rest = split_name(text, name)
    if not named:
        return False
    while split_name(rest, name)[0]:
        rest = split_name(rest, name)[1]
    said, want = "".join(w for w in rest.split() if w not in ("please", "now", "it's", "waking", "time", "to")), WAKE.replace(" ", "")
    times = max(1, round(len(said) / len(want)))
    return difflib.SequenceMatcher(None, said, want * times).ratio() >= 0.8


def decide(state, text, name, asking=False):
    """Turn what was heard into (action, detail). Pure, so it can be tested without a microphone."""
    named, rest = split_name(text, name)
    if asking:                          # needs the name, so a video or another person can't approve
        if named and re.fullmatch(r"(yes|yeah|yep|haan|allow|yes (allow|do it|go ahead|please)|go ahead|do it)", rest):
            return "yes", ""
        # Anything else said to it by name means no: "no" is easily misheard as "know"
        return ("no", "") if (named and rest) or STOP.match(rest) else ("ignore", "")
    if state == WORKING:
        if STOP.match(rest) or (named and not rest):
            return "stop", ""
        if wants_rest(rest):
            return "sleep", ""
        # Anything else joins the running task: a correction, an addition or a question
        return ("ignore", "") if not named and (rest in NOISE or set(rest.split()) <= THANKS) else ("add", text.strip())
    if state == ASLEEP:
        if says_wake(text, name):
            return "wake", ""
        # Only words said to it by name are worth asking about; its name alone is not enough to wake it.
        return ("maybe wake", text.strip()) if named and rest and not wants_rest(rest) else ("ignore", "")
    if wants_rest(rest):
        return "sleep", ""
    if named and (not rest or says_wake(text, name)):   # already awake: it just answers
        return "wake", ""
    m = RENAME.match(rest)
    if m:
        return "rename", " ".join(m.group(1).split()[:2]).title()
    if not named and (rest in NOISE or set(rest.split()) <= THANKS):
        return "ignore", ""
    return "run", text.strip()


VERBS = set("open close play pause search save undo go scroll type click start show next back".split())
UNFINISHED = set("and or to the a an of for with in on at then but my is are so because if that into from by about like also i it's".split())


def pause_needed(text):
    """Seconds of silence that mean the sentence is over: longer when it stops in the middle."""
    w = words(text)
    return 1.1 if not w or w[-1] in UNFINISHED or text.rstrip().endswith(("...", "…", ",", "-")) else 0.6


def without_echo(text, spoken, name=""):
    """Remove the app's own voice, heard back through the microphone. Returns "" if nothing else was said."""
    heard, own = words(text), words(spoken)
    if not own:
        return text
    keep = [True] * len(heard)
    for m in difflib.SequenceMatcher(None, heard, own, autojunk=False).get_matching_blocks():
        if m.size >= 2 or (m.size and len(own) == 1):
            keep[m.a:m.a + m.size] = [False] * m.size
    left = [w for w, k in zip(heard, keep) if k]
    run = max((len(r) for r in "".join("x" if k else " " for k in keep).split()), default=0)
    if len(left) == len(heard):
        # Misheard echo still sounds alike. A clear "stop" always counts.
        same = difflib.SequenceMatcher(None, " ".join(heard), " ".join(own)).ratio()
        if STOP.match(" ".join(heard)) or name in heard:
            return text
        return text if same <= 0.6 and (len(heard) >= 3 or heard[0] in VERBS) else ""
    # One or two odd words are misheard echo ("km" comes back as "kilometers"); three in a row are a person.
    return " ".join(left) if run >= 3 or name in left or STOP.match(" ".join(left)) else ""


class Speech:
    """What the microphone heard up to a pause. It is dead if the person went on talking."""
    def __init__(self, audio, paused_at, over, final, peek=False):
        self.audio, self.paused_at, self.over, self.final, self.peek = audio, paused_at, over, final, peek
        self.dead = self.taken = False


class Voice(threading.Thread):
    """Speaks replies with the built-in Windows voice."""
    def __init__(self):
        super().__init__(daemon=True)
        self.q, self.busy, self.cancel, self.quiet_until, self.text = queue.Queue(), False, False, 0, ""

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
            text = self.text = self.q.get()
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
        self.agent, self.voice = core.Agent(self.cfg["model"], self.show_step), Voice()
        self.clips, self.turn = queue.Queue(), threading.Lock()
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

    def hear(self, audio, good, once=False):
        # Silence at both ends, and no silence filter: that filter cut off a name said right at the start.
        pad = np.zeros(RATE // 2, "float32")
        audio = np.concatenate([pad, audio, pad])
        if not get_speech_timestamps(audio, VadOptions(threshold=0.4, min_speech_duration_ms=120)):
            return ""                   # no human voice in it
        hint = "{0}, hello. {0}, listen. {0}, okay.".format(self.cfg["name"])
        segs, _ = (self.good if good else self.fast).transcribe(
            audio, language=self.cfg["language"], beam_size=5 if good else 1, condition_on_previous_text=False,
            # On mixed voices Whisper can repeat itself without end, then retry five times: nobody says over 10 word parts a second.
            max_new_tokens=int(20 + 10 * len(audio) / RATE), temperature=0 if once else [0, 0.4, 0.8],
            # Teaches it the name. Never put a command here: from noise, Whisper can repeat its hint word for word.
            initial_prompt=hint)
        text = " ".join(s.text.strip() for s in segs if s.no_speech_prob < 0.5).strip()
        said, hinted = " ".join(words(text)), " ".join(words(hint))
        return "" if len(said.split()) > 2 and said in hinted else text

    def microphone(self):
        """Cut the microphone into clips of speech and queue them. It keeps listening while the app works or talks.
        A clip is queued at the first short pause, so it is already understood when the pause is long enough."""
        while True:
            try:
                blocks = queue.Queue()
                with sd.InputStream(samplerate=RATE, blocksize=BLOCK, channels=1, dtype="float32",
                                    callback=lambda d, *_: blocks.put(d[:, 0].copy())):
                    floor, before, clip, loud, quiet, over, sent = 0.004, [], [], 0, 0, "", None
                    while True:
                        b = blocks.get(timeout=5)
                        talking = self.voice.talking()
                        # Asleep or asking for permission, it must never react to its own voice saying the name or "yes".
                        if self.muted or (talking and (self.state == ASLEEP or self.pending)):
                            if sent:
                                sent.dead = True
                            before, clip, loud, sent = [], [], 0, None
                            continue
                        if sent and sent.taken:
                            before, clip, loud, sent = [], [], 0, None
                        level = float(np.sqrt(np.mean(b * b)))
                        speech = level > max(0.006, floor * 3)
                        if not clip:
                            floor = 0.97 * floor + 0.03 * min(level, 0.03)
                            before = (before + [b])[-12:]
                            loud = loud + 1 if speech else 0
                            if loud >= 3:
                                clip, quiet, loud, over = list(before), 0, 0, ""
                        else:
                            clip.append(b)
                            quiet = 0 if speech else quiet + 1
                            if talking:
                                over = self.voice.text      # its own voice may be mixed in
                                if len(clip) % 25 == 0:    # every 0.8 s: is someone saying "stop" or its name over it?
                                    self.clips.put(Speech(np.concatenate(clip[-80:]), 0, over, True, peek=True))
                            seconds, pause = len(clip) * BLOCK / RATE, quiet * BLOCK / RATE
                            full = seconds > (8 if self.state == ASLEEP else 25)
                            if sent and speech:             # went on talking: the longer clip replaces this one
                                with self.turn:
                                    sent.dead = not sent.taken
                                    if sent.taken:
                                        before, clip, over = [], [b], ""
                                sent = None
                            elif not sent and (pause > 0.35 or full):
                                if seconds - pause > 0.3:
                                    sent = Speech(np.concatenate(clip), time.time() - pause, over, full)
                                    self.clips.put(sent)
                                    if full:
                                        before, clip, sent = [], [], None
                                elif pause > 0.9:
                                    before, clip = [], []
            except Exception as e:              # microphone unplugged, laptop resumed from sleep...
                log("ERROR", f"microphone: {e}")
                time.sleep(3)

    # ---- deciding ----
    def brain(self):
        began = time.time()
        os.makedirs(os.path.join(HERE, "logs"), exist_ok=True)
        stuck = open(os.path.join(HERE, "logs", "stuck.log"), "w")     # shows where, if starting ever hangs
        faulthandler.dump_traceback_later(90, file=stuck)
        try:
            hands.loading.start()       # the list of installed apps
            self.load()
            self.ensure_controller()
        except (Exception, SystemExit) as e:
            log("ERROR", f"start: {e}")
            self.line = "Could not start. See the log."
            self.voice.say("I could not start. Please check the log.")
            return
        faulthandler.cancel_dump_traceback_later()
        log("APP", f"ready in {time.time() - began:.0f}s, speech on the {self.device}")
        self.line = f'Say "{self.cfg["name"]}, {WAKE}" to wake me'
        self.voice.say(f"{self.cfg['name']} is ready. Say my name and {WAKE}.")
        threading.Thread(target=self.microphone, daemon=True).start()
        while True:
            try:
                speech = self.clips.get(timeout=1)
            except queue.Empty:
                if self.state == AWAKE and not self.voice.talking() and time.time() - self.last > self.cfg["auto_sleep_seconds"]:
                    self.sleep(quiet=True)
                continue
            try:
                if not speech.dead:
                    self.handle(speech.audio, speech)
            except Exception as e:
                log("ERROR", f"handling speech: {e}")

    def finished(self, speech, text):
        """Wait until the pause is long enough for these words. False if the person went on talking."""
        while not speech.final and time.time() - speech.paused_at < pause_needed(text):
            if speech.dead:
                return False
            time.sleep(0.02)
        with self.turn:
            speech.taken = not speech.dead
        return speech.taken

    def handle(self, audio, speech=None):
        name = self.cfg["name"]
        if speech and speech.peek:
            if self.voice.talking():
                left = without_echo(self.hear(audio, good=False, once=True), speech.over, name.lower())
                if split_name(left, name)[0] or re.search(r"\b(stop|cancel|ruko)\b", left.lower()):
                    self.voice.hush()       # the rest is understood at the pause
            return
        text = self.hear(audio, good=self.state != ASLEEP and not self.pending)
        if speech:
            if not self.finished(speech, text):
                return
            if speech.over:
                text = without_echo(text, speech.over, name.lower())
        if not text:
            return
        if speech and speech.over and self.state == AWAKE and STOP.match(split_name(text, name)[1]):
            self.voice.hush()           # "stop" said over its answer only means: stop talking
            return
        action, detail = decide(self.state, text, name, bool(self.pending))
        if action == "maybe wake":
            before, self.line = self.line, "One moment..."
            action = "wake" if core.asks_to_wake(detail, name) else "ignore"
            if self.state != ASLEEP:    # woken from the tray icon meanwhile
                return
            self.line = before
        if action == "ignore":          # never logged: it was not meant for the agent
            return
        self.last = time.time()
        self.voice.hush()               # you spoke, so it stops talking
        while action == "add" and not self.agent.add(detail):
            if self.state != WORKING:
                action = "run"          # the task ended a moment ago
            time.sleep(0.02)
        if action in ("yes", "no"):
            self.answer(action == "yes")
        elif action == "add":
            self.line = "You: " + detail
        elif action == "stop":
            self.stop()
        elif action == "wake":
            self.wake()
        elif action == "sleep":
            if self.state == WORKING:
                self.stop()
                while self.state == WORKING:
                    time.sleep(0.02)
            self.sleep()
        elif action == "rename":
            self.rename(detail)
        elif action == "run":
            self.state, self.line, self.halt = WORKING, "You: " + detail, False
            threading.Thread(target=self.work, args=(detail,), daemon=True).start()

    def stop(self):
        self.halt = True
        self.agent.stop()
        self.answer(False)              # frees the hands if they are waiting for a yes

    def show_step(self, name, given):
        """Show what it is doing in the box on screen, instead of talking about it."""
        if name == "do_steps":
            self.line = f"Doing {len(given.get('steps') or [])} steps..."
        elif name in ("open_app", "open_website"):
            self.line = f"Opening {given.get('name') or given.get('url')}..."
        elif name != "ask_permission":
            self.line = {"click": "Clicking...", "type_text": "Typing...", "press_keys": "Pressing keys...",
                         "scroll": "Scrolling...", "drag": "Dragging...", "look": "Looking..."}.get(name, "Working...")

    def wake(self):
        self.state, self.line, self.last = AWAKE, "Listening...", time.time()
        self.voice.say("Yes?")
        threading.Thread(target=self.agent.warm, daemon=True).start()

    def sleep(self, quiet=False):
        threading.Thread(target=self.agent.cool, daemon=True).start()
        self.state, self.line = ASLEEP, f'Say "{self.cfg["name"]}, {WAKE}" to wake me'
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
            reply = self.quick(command)
            if not reply:
                self.ensure_controller()
                reply = "Stopped." if self.halt else self.agent.run(command)
        except (Exception, SystemExit) as e:
            log("ERROR", str(e))
            reply = "Something went wrong. I saved the details in the log."
        self.answer(False)
        rest = re.search(r"\bSLEEP\W*$", reply)
        if rest:                        # Claude understood that it should go to sleep
            if reply[:rest.start()].strip():
                self.voice.say(reply[:rest.start()])
            self.sleep()
            return
        if self.state == WORKING:
            threading.Thread(target=self.agent.warm, daemon=True).start()
        if reply.strip(" .") == "IGNORE":       # it was not talking to us
            self.state, self.line = AWAKE, "Listening..."
            return
        self.state, self.line, self.last = AWAKE, reply, time.time() + min(len(reply), 500) / 14
        self.voice.say(reply)

    def quick(self, command):
        """Plain "open <app>" is done at once without the AI. Returns what to say, or None."""
        began, start = time.time(), split_name(command, self.cfg["name"])[1]
        try:
            said = hands.quick_open(start)
        except OSError as e:
            log("ERROR", f"quick open: {e}")
            said = None
        if said:
            log("YOU", command)
            log("AGENT", said + "  (without the AI)")
            log("TIME", f"{time.time() - began:.1f}s\n")
            self.agent.told.append(f"{command} -> {said}")
        return said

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
                self.stop()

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
                self.stop()
                self.agent.cool()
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
    keyboard.add_hotkey("f10", lambda: threading.Thread(target=app.stop).start())
    app.ui()


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        log("ERROR", f"app: {e!r}")
        raise
