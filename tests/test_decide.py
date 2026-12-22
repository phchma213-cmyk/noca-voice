"""Rules for what counts as a wake word, a command, a yes, or nothing. Run: .venv\\Scripts\\python tests\\test_decide.py"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import ASLEEP, AWAKE, WORKING, decide

CASES = [
    (ASLEEP, "Jarvis", "wake"), (ASLEEP, "Hey Jarvis, wake up.", "wake"), (ASLEEP, "open YouTube", "ignore"),
    (ASLEEP, "Hey Jarvis, open YouTube", "run"), (ASLEEP, "I was watching a movie where Jarvis talks", "ignore"),
    (ASLEEP, "Jarvis go to sleep", "ignore"), (AWAKE, "Jarvis.", "sleep"), (AWAKE, "Okay, go sleep.", "sleep"),
    (AWAKE, "Okay, go and sleep.", "sleep"), (AWAKE, "You sleep, you sleep. I will tell you when to wake up.", "sleep"),
    (AWAKE, "so jao", "sleep"), (AWAKE, "Put the laptop to sleep", "run"), (AWAKE, "how do I sleep better", "run"),
    (AWAKE, "go back", "run"), (AWAKE, "Open Notepad", "run"), (AWAKE, "Thank you so much. Thank you.", "ignore"),
    (AWAKE, "Change your name to Nova", "rename"), (WORKING, "stop", "stop"), (WORKING, "Jarvis stop", "stop"),
    (WORKING, "open Chrome", "ignore"),
]
ASKING = [("yes", "ignore"), ("Jarvis, yes.", "yes"), ("Jarvis no", "no"), ("Jarvis, know", "no"),
          ("Jarvis yesterday was fun", "no"), ("Jarvis yes no don't", "no"), ("Jarvis", "ignore")]

wrong = [(s, t, want, decide(s, t, "Jarvis")[0]) for s, t, want in CASES if decide(s, t, "Jarvis")[0] != want]
wrong += [("asking", t, want, decide(WORKING, t, "Jarvis", True)[0]) for t, want in ASKING if decide(WORKING, t, "Jarvis", True)[0] != want]
print("\n".join(map(str, wrong)) or f"all {len(CASES) + len(ASKING)} rules pass")
sys.exit(bool(wrong))
