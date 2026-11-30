"""
Optional AI helper for Gesture Tweaks. Off by default.

When the normal command parser does not understand something you said, ONE request goes to the service you chose
(Gemini online, or a model running on this computer through Ollama). It answers in one of four ways:
  command  - "make it a bit quieter, I'm on a call"          -> volume down
  question - "what is the difference between a thread and a process?" -> a short spoken answer
  routine  - "set up study mode: mute and open my notes"      -> a saved list of commands
  teach    - "make the peace sign open YouTube"               -> a gesture now runs a command

Safety: the AI never runs anything itself. Everything it proposes is turned back into a plain command and checked by the
same local parser as your voice. Anything that parser does not know is thrown away. Only the words you said are sent.
"""
import json, os, re, socket, threading, time, urllib.error, urllib.parse, urllib.request
import voice_control as vc

AI_SAFE = {"favourite", "paint_mode", "control_mode", "youtube_search", "search", "next", "previous", "play_pause", "unmute", "mute",
           "volume_set", "volume_up", "volume_down", "brightness_set", "brightness_up", "brightness_down", "open", "time", "date", "save"}
AI_CONFIRM = {"clear": "That will clear the canvas.", "lock": "That will lock the screen."}   # allowed only as a single command, after a spoken yes
TEACHABLE = {"ILY": "ILY sign", "PEACE": "Peace sign"}                                         # the two hold-once gestures
DEFAULT_GEMINI_MODEL = "gemini-3.7-flash"
MAX_STEPS = 5
YES = r"\b(yes|yeah|yep|yup|sure|confirm|do it|go ahead|save it|save routine|save|okay|ok)\b"
NO = r"\b(no|nope|cancel|never mind|discard|don't|do not|stop)\b"

FRIENDLY = {"offline": "I can't reach the AI service right now", "timeout": "The AI service took too long",
            "key": "The AI key was not accepted. Check the AI page", "quota": "The AI service is busy. Try again in a minute",
            "model": "That AI model was not found. Check the AI page", "blocked": "The AI service declined that request",
            "limit": "That is too many AI requests for now", "bad": "The AI service gave an answer I could not use",
            "server": "The AI service had a problem"}


class AIError(Exception):
    def __init__(self, kind, detail=""):
        super().__init__(kind + (": " + detail if detail else "")); self.kind, self.detail = kind, detail


# ============================================================ settings (the key stays in this file, on this computer)
class AISettings:
    def __init__(self, path=None):
        self.path = path or os.path.join(vc.config_dir(), "ai.json")
        self.enabled = False; self.provider = "gemini"
        self.gemini_key = ""; self.gemini_model = DEFAULT_GEMINI_MODEL
        self.ollama_url = "http://localhost:11434"; self.ollama_model = "llama3.2"
        self.routines = {}                       # {"study mode": ["mute", "open notes"]}
        self.taught = {}                         # {"PEACE": "open youtube"}
        self.load()

    def load(self):
        try:
            with open(self.path, encoding="utf-8") as f: d = json.load(f)
        except (OSError, ValueError): return
        if not isinstance(d, dict): return
        self.enabled = bool(d.get("enabled", False)); self.provider = d.get("provider") if d.get("provider") in ("gemini", "local") else "gemini"
        for attr in ("gemini_key", "gemini_model", "ollama_url", "ollama_model"):
            if isinstance(d.get(attr), str) and d[attr].strip(): setattr(self, attr, d[attr].strip())
        r = d.get("routines")
        if isinstance(r, dict): self.routines = {str(k): [str(x) for x in v][:MAX_STEPS] for k, v in r.items() if isinstance(v, list) and v}
        t = d.get("taught")
        if isinstance(t, dict): self.taught = {k: str(v) for k, v in t.items() if k in TEACHABLE and isinstance(v, str) and v.strip()}

    def save(self):
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"enabled": self.enabled, "provider": self.provider, "gemini_key": self.gemini_key, "gemini_model": self.gemini_model,
                           "ollama_url": self.ollama_url, "ollama_model": self.ollama_model, "routines": self.routines, "taught": self.taught},
                          f, indent=2, ensure_ascii=False)
            try: os.chmod(tmp, 0o600)                                    # only you can read the key (no effect on Windows)
            except OSError: pass
            os.replace(tmp, self.path)
        except OSError as e: print("[!] could not save AI settings:", e)


# ============================================================ talking to the services (plain HTTP, no extra packages)
def http_json(url, body=None, headers=None, timeout=10):
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers or {}, method="POST" if data is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r: raw = r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        detail = ""
        try: detail = str(json.loads(e.read().decode("utf-8", "replace")).get("error", {}).get("message", ""))[:160]
        except Exception: pass
        low = detail.lower()
        if e.code in (401, 403) or (e.code == 400 and "api key" in low): raise AIError("key", detail)
        if e.code == 404: raise AIError("model", detail)
        if e.code == 429: raise AIError("quota", detail)
        if e.code == 400: raise AIError("bad", detail)
        raise AIError("server", f"HTTP {e.code} {detail}".strip())
    except (socket.timeout, TimeoutError): raise AIError("timeout")
    except urllib.error.URLError as e:
        raise AIError("timeout" if isinstance(getattr(e, "reason", None), (socket.timeout, TimeoutError)) else "offline", str(getattr(e, "reason", ""))[:100])
    except OSError as e: raise AIError("offline", str(e)[:100])
    try: return json.loads(raw)
    except ValueError: raise AIError("bad", "the reply was not JSON")

def gemini_url(model, suffix=":generateContent"):
    return "https://generativelanguage.googleapis.com/v1beta/models/" + urllib.parse.quote(model, safe=".-_") + suffix

def gemini_complete(s, system, user, want_json=True, timeout=12):
    headers = {"x-goog-api-key": s.gemini_key, "Content-Type": "application/json"}
    body = {"systemInstruction": {"parts": [{"text": system}]}, "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {"temperature": 0.2, "maxOutputTokens": 800}}
    if want_json: body["generationConfig"]["responseMimeType"] = "application/json"
    try: data = http_json(gemini_url(s.gemini_model), body, headers, timeout)
    except AIError as e:
        if e.kind == "bad" and want_json:                                # the JSON option was refused: ask again, relying on the prompt alone
            del body["generationConfig"]["responseMimeType"]; data = http_json(gemini_url(s.gemini_model), body, headers, timeout)
        else: raise
    if (data.get("promptFeedback") or {}).get("blockReason"): raise AIError("blocked", str(data["promptFeedback"]["blockReason"]))
    cands = data.get("candidates") or []
    if not cands: raise AIError("bad", "no answer")
    parts = (cands[0].get("content") or {}).get("parts") or []
    text = "".join(p.get("text", "") for p in parts if isinstance(p, dict))
    if not text.strip(): raise AIError("bad", "empty answer" + (f" ({cands[0].get('finishReason')})" if cands[0].get("finishReason") else ""))
    return text

def ollama_complete(s, system, user, want_json=True, timeout=30):
    body = {"model": s.ollama_model, "stream": False, "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "options": {"temperature": 0.2, "num_predict": 400}}
    if want_json: body["format"] = "json"
    data = http_json(s.ollama_url.rstrip("/") + "/api/chat", body, {"Content-Type": "application/json"}, timeout)
    text = (data.get("message") or {}).get("content", "")
    if not str(text).strip(): raise AIError("bad", "empty answer")
    return str(text)

def test_connection(s):
    """(ok, message) for the AI page. Gemini: asks about the model (checks key and model, uses no generation quota)."""
    try:
        if s.provider == "gemini":
            if not s.gemini_key.strip(): return False, "Paste your API key first."
            http_json(gemini_url(s.gemini_model, ""), None, {"x-goog-api-key": s.gemini_key}, 10)
            return True, f"Connected. {s.gemini_model} is available."
        data = http_json(s.ollama_url.rstrip("/") + "/api/tags", None, {}, 5)
        have = [str(m.get("name", "")) for m in (data.get("models") or []) if isinstance(m, dict)]
        want = s.ollama_model.split(":")[0]
        if not any(n == s.ollama_model or n.split(":")[0] == want for n in have):
            return False, f"Ollama is running, but {s.ollama_model} is not installed. Run: ollama pull {s.ollama_model}"
        return True, f"Connected. {s.ollama_model} is installed."
    except AIError as e:
        return False, FRIENDLY.get(e.kind, "Could not connect") + (f" ({e.detail})" if e.detail else "")


class Limiter:
    """A small local cap so a mistake can never hammer the service or burn through a free tier."""
    def __init__(self, per_min=12): self.per_min, self.times, self.cool_until = per_min, [], 0.0
    def check(self, now=None):
        now = time.time() if now is None else now
        if now < self.cool_until: raise AIError("quota", "cooling down")
        self.times = [t for t in self.times if now - t < 60]
        if len(self.times) >= self.per_min: raise AIError("limit")
        self.times.append(now)
    def cooldown(self, secs, now=None): self.cool_until = (time.time() if now is None else now) + secs


# ============================================================ the request and the checks on the answer
SYSTEM = """You are the language layer of a desktop voice assistant. The user spoke a request after the wake word.
Reply with ONE JSON object and nothing else, in this shape (leave unused keys null):
{"intent": "command" | "question" | "routine" | "teach" | "none",
 "command": string or null,
 "answer": string or null,
 "routine": {"name": string, "steps": [string]} or null,
 "teach": {"gesture": "ILY" or "PEACE", "command": string} or null}

Commands you may write, exactly in this style (nothing else exists):
volume up | volume down | mute | unmute | set volume to 40 percent
brightness up | brightness down | set brightness to 60 percent
next track | previous track | pause music
open <app or website name>   (open youtube, open spotify, open files, open terminal, open notes)
search for <text> | play <text> on youtube
my favourite <name>          (saved favourites: {favs})
paint mode | control mode | save my drawing | clear the canvas | lock the screen
what is the time | what is the date

Rules:
- intent "command": one command from the list. Pick the closest one to what the user wants.
- intent "question": a general knowledge or explanation question. "answer" is at most two short plain sentences, no markdown.
- intent "routine": the user wants a named set of actions. 1 to 5 commands from the list as steps, and a short lowercase name.
- intent "teach": the user wants a gesture to do something. Only the ILY sign and the peace sign can be taught.
- intent "none": it is none of the above, or you are unsure. Never invent a command.

Examples:
"make it a bit quieter, I'm on a call" -> {"intent":"command","command":"volume down"}
"what is the capital of France" -> {"intent":"question","answer":"The capital of France is Paris."}
"set up study mode: mute it and open my notes" -> {"intent":"routine","routine":{"name":"study mode","steps":["mute","open notes"]}}
"make the peace sign open youtube" -> {"intent":"teach","teach":{"gesture":"PEACE","command":"open youtube"}}"""


def extract_json(raw):
    raw = (raw or "").strip()
    try: d = json.loads(raw)
    except ValueError:
        m = re.search(r"\{.*\}", raw, re.S)
        if not m: raise AIError("bad", "no JSON in the answer")
        try: d = json.loads(m.group(0))
        except ValueError: raise AIError("bad", "broken JSON")
    if not isinstance(d, dict): raise AIError("bad", "not an object")
    return d

def clean_answer(a):
    a = re.sub(r"[*_#`>]+", "", str(a or "")); a = re.sub(r"\s+", " ", a).strip()
    if len(a) > 280:
        cut = a[:280]; k = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
        a = cut[:k + 1] if k > 80 else cut.rstrip() + "..."
    return a

def clean_name(n): return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", "", str(n or "").lower())).strip()[:30]


class Outcome:
    """kind: run (do fn), say (just speak reply), pending (ask for a spoken yes first), error (speak reply), none."""
    def __init__(self, kind, reply="", fn=None, pending=None): self.kind, self.reply, self.fn, self.pending = kind, reply, fn, pending


class AIAssistant:
    def __init__(self, settings=None):
        self.s = settings or SETTINGS; self.limiter = Limiter()
        self.requests = 0; self.last_sent = ""; self.last_status = "No requests yet"

    def enabled(self): return self.s.enabled and (self.s.provider == "local" or bool(self.s.gemini_key.strip()))

    def complete(self, system, user):                                   # (tests replace this)
        self.limiter.check()
        try:
            text = gemini_complete(self.s, system, user) if self.s.provider == "gemini" else ollama_complete(self.s, system, user)
        except AIError as e:
            if e.kind == "quota": self.limiter.cooldown(30)
            raise
        self.requests += 1
        return text

    def system_prompt(self):
        names = ", ".join(f["name"] for f in vc.PERSONAL.favs[:12]) or "none saved"
        return SYSTEM.replace("{favs}", names)

    def check_command(self, cmd, eng, allow_confirm=False):
        cmd = re.sub(r"\s+", " ", str(cmd or "")).strip()[:100]
        if not cmd: return None
        name, fn = vc.parse(cmd, eng)
        if not fn: return None
        if name in AI_SAFE: return name, cmd, fn, False
        if allow_confirm and name in AI_CONFIRM: return name, cmd, fn, True
        return None

    def interpret(self, text, eng=None):
        if not self.enabled(): return Outcome("none")
        text = re.sub(r"\s+", " ", str(text or "")).strip()[:300]
        self.last_sent = text
        try:
            data = extract_json(self.complete(self.system_prompt(), f'The user said: "{text}"'))
            out = self.plan(data, eng); self.last_status = "Last request worked"; return out
        except AIError as e:
            self.last_status = f"Last request failed: {e.kind}" + (f" ({e.detail})" if e.detail else "")
            return Outcome("error", FRIENDLY.get(e.kind, "The AI service had a problem"))

    def plan(self, data, eng):
        intent = str(data.get("intent") or "none").lower()
        if intent == "command":
            ok = self.check_command(data.get("command"), eng, allow_confirm=True)
            if not ok: return Outcome("say", "Sorry, I did not catch that")
            name, cmd, fn, confirm = ok
            if confirm: return Outcome("pending", pending=dict(kind="confirm", fn=fn, say=f"{AI_CONFIRM[name]} Say yes to confirm."))
            return Outcome("run", fn=fn)
        if intent == "question":
            a = clean_answer(data.get("answer"))
            return Outcome("say", a) if a else Outcome("say", "Sorry, I did not catch that")
        if intent == "routine":
            r = data.get("routine") if isinstance(data.get("routine"), dict) else {}
            name = clean_name(r.get("name")); steps = []
            for st in (r.get("steps") if isinstance(r.get("steps"), list) else [])[:MAX_STEPS]:
                ok = self.check_command(st, eng)
                if ok: steps.append(ok[1])
            if not name or not steps: return Outcome("say", "I could not build that routine")
            if any(vc.parse(f, eng)[0] not in (None, "open") for f in (name, f"{name} mode", f"{name} routine", f"run {name}", f"start {name}")):
                return Outcome("say", f"{name.title()} is already a command. Try another name")
            return Outcome("pending", pending=dict(kind="routine", name=name, steps=steps,
                                                   say=f"I made a routine called {name} with {len(steps)} step{'s' if len(steps) != 1 else ''}. Say yes to save it."))
        if intent == "teach":
            t = data.get("teach") if isinstance(data.get("teach"), dict) else {}
            g = str(t.get("gesture") or "").upper().strip()
            if g not in TEACHABLE: g = "PEACE" if "PEACE" in g else ("ILY" if "ILY" in g or "LOVE" in g else "")
            ok = self.check_command(t.get("command"), eng)
            if not g or not ok: return Outcome("say", "I can only teach the ILY sign and the peace sign, and only with commands I know")
            return Outcome("pending", pending=dict(kind="teach", gesture=g, command=ok[1],
                                                   say=f"The {TEACHABLE[g]} will run {ok[1]}. Say yes to save it."))
        return Outcome("say", "Sorry, I did not catch that")

    def apply(self, p, eng=None):
        """Called after a spoken yes. Returns what Jarvis should say."""
        if p["kind"] == "confirm": return p["fn"]() or "Done"
        if p["kind"] == "routine":
            self.s.routines[p["name"]] = list(p["steps"]); self.s.save(); return f"Saved. Say run {p['name']} to start it."
        if p["kind"] == "teach":
            self.s.taught[p["gesture"]] = p["command"]; self.s.save(); install_taught(eng)
            return f"Done. The {TEACHABLE[p['gesture']]} now runs {p['command']}."
        return "Okay"


SETTINGS = AISettings()
ASSISTANT = AIAssistant(SETTINGS)


# ============================================================ routines and taught gestures (used by the parser and the engine)
def match_routine(t):
    """t is already normalised. 'run study mode', 'study mode routine' and 'study mode' all match a routine called study mode."""
    for name in SETTINGS.routines:
        n = re.escape(vc.normalize(name))
        if re.match(rf"^(?:please )?(?:(?:run|start|activate|begin|launch|do|turn on|enable) )?(?:my |the )?{n}(?: routine| mode)?$", t): return name
    return None

def run_routine(name, eng):
    done = 0
    for st in list(SETTINGS.routines.get(name, [])):
        n, fn = vc.parse(st, eng)                                       # checked again every time, so an old routine cannot do more than the parser allows
        if fn and n in AI_SAFE:
            try: fn(); done += 1
            except Exception as e: print("[!] routine step failed:", st, e)
            time.sleep(0.7)
    return f"{name.title()} is on" if done else "That routine has nothing I can run"

def _run_step(cmd, eng):
    n, fn = vc.parse(cmd, eng)
    return (fn() or "Done") if (fn and n in AI_SAFE) else "That gesture's action is not available"

def install_taught(eng):
    """Give the gesture engine the commands you taught it."""
    if eng is None: return
    eng.custom = {k: (lambda c=cmd: _run_step(c, eng)) for k, cmd in SETTINGS.taught.items() if k in TEACHABLE}
