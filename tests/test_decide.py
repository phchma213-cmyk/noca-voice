"""Rules for what counts as a wake word, a command, a yes, or nothing. Run: .venv\\Scripts\\python tests\\test_decide.py"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import ASLEEP, AWAKE, WORKING, decide, pause_needed, without_echo

CASES = [
    (ASLEEP, "Jarvis, wake up.", "wake"), (ASLEEP, "Hey Jarvis, wake up.", "wake"), (ASLEEP, "Wake up, Jarvis", "wake"),
    (ASLEEP, "Jarvis, wakeup.", "wake"), (ASLEEP, "Jarvis, wake up. Jarvis, wake up.", "wake"),
    (ASLEEP, "Jarvis, Jarvis, wake up", "wake"), (ASLEEP, "Jarvis, make up", "wake"), (ASLEEP, "Jarvis, wake up now please", "wake"),
    (ASLEEP, "Jarvis, set a wake up call for six", "maybe wake"), (ASLEEP, "Jarvis, what is up", "maybe wake"),
    (ASLEEP, "Jarvis", "ignore"), (ASLEEP, "wake up", "ignore"), (ASLEEP, "Jarvis, are you there?", "maybe wake"),
    (ASLEEP, "Jarvis, wake up, it's waking time", "wake"), (ASLEEP, "Jarvis, don't wake up", "maybe wake"), (ASLEEP, "open YouTube", "ignore"),
    (ASLEEP, "Hey Jarvis, open YouTube", "maybe wake"), (AWAKE, "Hey Jarvis, open YouTube", "run"), (ASLEEP, "I was watching a movie where Jarvis talks", "ignore"),
    (ASLEEP, "Jarvis go to sleep", "ignore"), (AWAKE, "Jarvis.", "wake"), (AWAKE, "Jarvis, wake up", "wake"), (AWAKE, "Okay, go to sleep.", "sleep"),
    (AWAKE, "Go to sleep", "sleep"), (AWAKE, "Jarvis, go to sleep.", "sleep"), (AWAKE, "Okay, go sleep.", "sleep"),
    (AWAKE, "Okay, go and sleep.", "sleep"), (AWAKE, "You sleep, you sleep. I will tell you when to wake up.", "sleep"),
    (AWAKE, "so jao", "sleep"), (AWAKE, "Jarvis, go to sleep, it's sleeping time", "sleep"), (AWAKE, "don't go to sleep", "run"), (AWAKE, "Put the laptop to sleep", "run"), (AWAKE, "how do I sleep better", "run"),
    (AWAKE, "go back", "run"), (AWAKE, "Open Notepad", "run"), (AWAKE, "Thank you so much. Thank you.", "ignore"),
    (AWAKE, "Change your name to Nova", "rename"), (WORKING, "stop", "stop"), (WORKING, "Jarvis stop", "stop"),
    (WORKING, "make it red instead", "add"), (WORKING, "Jarvis, also add a door", "add"),
    (WORKING, "thank you", "ignore"), (WORKING, "okay go to sleep", "sleep"), (WORKING, "you can sleep now", "sleep"),
]
ASKING = [("yes", "ignore"), ("Jarvis, yes.", "yes"), ("Jarvis no", "no"), ("Jarvis, know", "no"),
          ("Jarvis yesterday was fun", "no"), ("Jarvis yes no don't", "no"), ("Jarvis", "ignore")]

wrong = [(s, t, want, decide(s, t, "Jarvis")[0]) for s, t, want in CASES if decide(s, t, "Jarvis")[0] != want]
wrong += [("asking", t, want, decide(WORKING, t, "Jarvis", True)[0]) for t, want in ASKING if decide(WORKING, t, "Jarvis", True)[0] != want]

# Its own voice, heard back through the microphone, must not become a command.
MOON = "The Moon is about 384,400 km from Earth. It drifts away about 3.8 cm each year."
ECHO = [("The moon is about 384,400 kilometers from Earth", MOON, ""), ("kilometers centimeters", MOON, ""),
        ("the moon is about stop", MOON, "stop"), ("the moon is about Jarvis open paint", MOON, "jarvis open paint"),
        ("Yes?", "Yes?", ""), ("Yes. Open calculator and work out", "Yes?", "open calculator and work out"),
        ("It drifts away now please draw a red car", MOON, "now please draw a red car"),
        ("Done the house is drawing", "Done, the house is drawn.", ""), ("open youtube", "Done, the house is drawn.", "open youtube")]
wrong += [("echo", h, w, without_echo(h, s, "jarvis")) for h, s, w in ECHO if without_echo(h, s, "jarvis").lower() != w]
PAUSES = [("Open Paint.", 0.6), ("Open YouTube and", 1.1), ("Search for the...", 1.1)]
wrong += [("pause", t, w, pause_needed(t)) for t, w in PAUSES if pause_needed(t) != w]
print("\n".join(map(str, wrong)) or f"all {len(CASES) + len(ASKING) + len(ECHO) + len(PAUSES)} rules pass")
sys.exit(bool(wrong))
