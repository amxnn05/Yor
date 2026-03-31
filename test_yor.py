#!/usr/bin/env python3
"""
test_yor.py — Self-contained tests for YOR assistant.

Tests core routing, context follow-ups, learning, safety, and state persistence.
No external deps needed (no LLM, no mic, no nmcli).

Run: cd /home/amxnn05/Yor && python3 test_yor.py
"""

import sys
import os
import json
import tempfile
import shutil

# Ensure project root is in path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

PASS = 0
FAIL = 0


def test(name, condition):
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  \033[32m✓\033[0m {name}")
    else:
        FAIL += 1
        print(f"  \033[31m✗\033[0m {name}")


def main():
    global PASS, FAIL
    print("\n\033[1;36m═══ YOR Test Suite ═══\033[0m\n")

    # ── Test 1: State Management ─────────────────────────────────────────
    print("\033[1m[1] Session State\033[0m")
    from core.state import SessionState

    state = SessionState()
    state.clear()
    test("Initial state is empty", state.last_module is None)

    state.update(module="volume", action="volume_up", params={"step": 5}, user_input="volume up")
    test("State update works", state.last_module == "volume")
    test("Action recorded", state.last_action == "volume_up")
    test("Follow-up is possible", state.is_followup_possible())
    test("Context has last_module", state.get_context()["last_module"] == "volume")

    state_dict = state.to_dict()
    test("to_dict has interaction_count", state_dict["interaction_count"] == 1)

    # ── Test 2: Memory / Learning ────────────────────────────────────────
    print("\n\033[1m[2] Memory & Learning\033[0m")

    # Use temp directory for learning files
    from core import memory as mem_mod
    original_history = mem_mod.HISTORY_FILE
    original_patterns = mem_mod.PATTERNS_FILE
    original_prefs = mem_mod.PREFERENCES_FILE

    tmpdir = tempfile.mkdtemp(prefix="yor_test_")
    mem_mod.HISTORY_FILE = type(original_history)(os.path.join(tmpdir, "history.json"))
    mem_mod.PATTERNS_FILE = type(original_patterns)(os.path.join(tmpdir, "patterns.json"))
    mem_mod.PREFERENCES_FILE = type(original_prefs)(os.path.join(tmpdir, "preferences.json"))

    try:
        from core.memory import Memory

        memory = Memory(max_short_term=5, auto_learn_interval=999)

        # Record some interactions
        for _ in range(5):
            memory.record("turn off wifi", "wifi_off", "wifi", success=True)
        for _ in range(3):
            memory.record("disable internet", "wifi_off", "wifi", success=True)
        memory.record("turn off wifi", "wifi_on", "wifi", success=True)  # noise

        test("Short-term memory has entries", len(memory.short_term) == 5)
        test("History file exists", mem_mod.HISTORY_FILE.exists())

        history = json.loads(mem_mod.HISTORY_FILE.read_text())
        test("History has 9 entries", len(history) == 9)

        # Learn patterns
        memory.learn()
        test("Patterns generated", len(memory.patterns) > 0)
        test("'turn off wifi' mapped to wifi_off",
             memory.patterns.get("turn off wifi", {}).get("action") == "wifi_off")

        # Pattern matching
        match = memory.match_pattern("turn off wifi")
        test("Pattern match works", match is not None and match[0] == "wifi_off")

        match2 = memory.match_pattern("disable internet")
        test("Substring pattern match", match2 is not None and match2[0] == "wifi_off")

        no_match = memory.match_pattern("completely random gibberish xyz")
        test("No match for unknown input", no_match is None)

        # Preferences
        memory.record("open firefox", "app_open", "apps", params={"app": "firefox"}, success=True)
        test("App usage tracked", "firefox" in memory.preferences.get("app_usage", {}))

        # Export training data
        dataset = memory.export_training_data()
        test("Training data export works", len(dataset) > 0)
        test("Training data has input/output", "input" in dataset[0] and "output" in dataset[0])

    finally:
        mem_mod.HISTORY_FILE = original_history
        mem_mod.PATTERNS_FILE = original_patterns
        mem_mod.PREFERENCES_FILE = original_prefs
        shutil.rmtree(tmpdir, ignore_errors=True)

    # ── Test 3: Command Router (Keyword Matching) ────────────────────────
    print("\n\033[1m[3] Command Router — Keywords\033[0m")
    from core.router import CommandRouter

    # Create a minimal memory and state for testing
    memory2 = Memory.__new__(Memory)
    memory2.patterns = {}
    memory2.short_term = []
    memory2.max_short_term = 10
    memory2.auto_learn_interval = 999
    memory2._interaction_count = 0
    memory2.preferences = {}

    state2 = SessionState()
    state2.clear()

    router = CommandRouter(memory2, None, state2, {})

    # Test keyword matches
    r = router.route("turn off wifi")
    test("'turn off wifi' → wifi_off", r and r["action"] == "wifi_off")
    test("Source is 'keyword'", r and r["source"] == "keyword")

    r = router.route("volume up")
    test("'volume up' → volume_up", r and r["action"] == "volume_up")

    r = router.route("set volume to 75")
    test("'set volume to 75' extracts level", r and r["params"].get("level") == 75)

    r = router.route("open firefox")
    test("'open firefox' extracts app", r and r["params"].get("app") == "firefox")

    r = router.route("workspace 3")
    test("'workspace 3' extracts number", r and r["params"].get("number") == 3)

    r = router.route("brightness down")
    test("'brightness down' → brightness_down", r and r["action"] == "brightness_down")

    r = router.route("battery")
    test("'battery' → sys_battery", r and r["action"] == "sys_battery")

    r = router.route("completely unknown command xyz")
    test("Unknown input returns None", r is None)

    # ── Test 4: Context Follow-up ────────────────────────────────────────
    print("\n\033[1m[4] Context Follow-up\033[0m")

    state3 = SessionState()
    state3.clear()
    router3 = CommandRouter(memory2, None, state3, {})

    # First: user says "volume up"
    state3.update(module="volume", action="volume_up", params={"step": 5}, user_input="volume up")

    # Then: user says "lower it" → should resolve to volume_down
    r = router3.route("lower it")
    test("'lower it' resolves to volume_down", r and r["action"] == "volume_down")
    test("Follow-up source is 'context'", r and r["source"] == "context")

    # "do it again" → should repeat volume_up
    r = router3.route("do it again")
    test("'do it again' repeats last action", r and r["action"] == "volume_up")

    # After brightness
    state3.update(module="brightness", action="brightness_up", user_input="brighter")
    r = router3.route("increase it")
    test("'increase it' after brightness → brightness_up", r and r["action"] == "brightness_up")

    # ── Test 5: Safety / Whitelist ────────────────────────────────────────
    print("\n\033[1m[5] Safety Layer\033[0m")
    from core.llm import OllamaLLM

    llm = OllamaLLM.__new__(OllamaLLM)
    llm._valid_actions = {"wifi_on", "wifi_off", "volume_up"}

    # Test response parsing
    good_response = '{"action": "wifi_off", "params": {}}'
    parsed = OllamaLLM._parse_json(good_response)
    test("Valid JSON parses correctly", parsed and parsed["action"] == "wifi_off")

    # JSON embedded in text
    messy = 'Here is the result: {"action": "wifi_on", "params": {}} Done!'
    parsed2 = OllamaLLM._parse_json(messy)
    test("Extracts JSON from text", parsed2 and parsed2["action"] == "wifi_on")

    # Completely invalid
    parsed3 = OllamaLLM._parse_json("Just some random text without json")
    test("Invalid response returns None", parsed3 is None)

    # ── Test 6: LLM Cache ────────────────────────────────────────────────
    print("\n\033[1m[6] LLM Cache\033[0m")
    from core.llm import LLMResponseCache

    cache = LLMResponseCache(max_size=3, ttl=60)
    cache.put("test_key", {"action": "wifi_off"})
    test("Cache put/get works", cache.get("test_key") == {"action": "wifi_off"})
    test("Cache miss returns None", cache.get("nonexistent") is None)

    # Max size eviction
    cache.put("k1", {"a": 1})
    cache.put("k2", {"a": 2})
    cache.put("k3", {"a": 3})  # Should evict oldest
    test("Cache eviction works", cache.get("test_key") is None)
    test("Newest entry survives", cache.get("k3") == {"a": 3})

    # ── Test 7: System Emotion Mapper ────────────────────────────────────
    print("\n\033[1m[7] System Emotion Mapper\033[0m")
    from core.eye_emotions import SystemEmotionMapper, get_action_emotion

    mapper = SystemEmotionMapper({})  # default thresholds

    # Battery emotions
    r = mapper.get_battery_emotion(level=5, charging=False)
    test("Battery 5% → Despair", r and r[0] == "Despair")

    r = mapper.get_battery_emotion(level=10, charging=False)
    test("Battery 10% → Scared", r and r[0] == "Scared")

    r = mapper.get_battery_emotion(level=15, charging=False)
    test("Battery 15% → Worried", r and r[0] == "Worried")

    r = mapper.get_battery_emotion(level=30, charging=False)
    test("Battery 30% → Tired", r and r[0] == "Tired")

    r = mapper.get_battery_emotion(level=80, charging=False)
    test("Battery 80% → no override", r is None)

    r = mapper.get_battery_emotion(level=50, charging=True)
    test("Battery 50% charging → Happiness", r and r[0] == "Happiness")

    r = mapper.get_battery_emotion(level=100, charging=True)
    test("Battery 100% full → Glee", r and r[0] == "Glee")

    # Time emotions
    r = mapper.get_time_emotion(hour=2)
    test("2 AM → Asleep", r and r[0] == "Asleep")

    r = mapper.get_time_emotion(hour=5)
    test("5 AM → Sleepy", r and r[0] == "Sleepy")

    r = mapper.get_time_emotion(hour=7)
    test("7 AM → Tired", r and r[0] == "Tired")

    r = mapper.get_time_emotion(hour=14)
    test("2 PM → no override", r is None)

    r = mapper.get_time_emotion(hour=23)
    test("11 PM → Sleepy", r and r[0] == "Sleepy")

    # CPU/RAM emotions
    r = mapper.get_load_emotion(cpu=95, ram=50)
    test("CPU 95% → Furious", r and r[0] == "Furious")

    r = mapper.get_load_emotion(cpu=80, ram=50)
    test("CPU 80% → Frustrated", r and r[0] == "Frustrated")

    r = mapper.get_load_emotion(cpu=30, ram=95)
    test("RAM 95% → Annoyed", r and r[0] == "Annoyed")

    # Priority resolution
    emotion = mapper.resolve(battery=5, charging=False, cpu=95, hour=2)
    test("Critical battery wins over CPU+night", emotion == "Despair")

    mapper2 = SystemEmotionMapper({})
    emotion = mapper2.resolve(battery=80, charging=False, cpu=30, ram=40, wifi_connected=True, idle_minutes=0, hour=14)
    test("Normal state → Normal", emotion == "Normal")

    # Action emotions
    test("wifi_off → Skeptical", get_action_emotion("wifi_off", "wifi", True) == "Skeptical")
    test("app_open → Surprised", get_action_emotion("app_open", "apps", True) == "Surprised")
    test("WiFi error → Disappointed", get_action_emotion("wifi_on", "wifi", False) == "Disappointed")
    test("Unknown action success → Happiness", get_action_emotion("xyz", "", True) == "Happiness")

    # ── Summary ──────────────────────────────────────────────────────────
    print(f"\n\033[1m{'═' * 40}\033[0m")
    total = PASS + FAIL
    if FAIL == 0:
        print(f"\033[1;32m  All {total} tests passed! ✓\033[0m")
    else:
        print(f"\033[1;31m  {FAIL}/{total} tests FAILED\033[0m")
    print()

    # Clean up test state
    state.clear()

    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
