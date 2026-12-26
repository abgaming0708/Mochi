"""
voice_intents.py - turns a spoken sentence into a command, without any AI.

    parse("Set a 25 minute timer for tea")  ->  ("timer", {"seconds": 1500, "label": "tea"})
    parse("Why is the sky blue?")           ->  None   (voice.py asks the local AI instead)

Everyday commands have to feel instant, and the AI needs seconds. So the common ones are
matched here with patterns. Each pattern must match the WHOLE sentence: "play" is a command,
"how do I play chess" is not. Pure functions, no imports from the rest of Mochi.
"""

from __future__ import annotations

import re

ONES = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
    "seventeen eighteen nineteen".split())}
TENS = {w: i * 10 for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
UNITS = {"second": 1, "sec": 1, "minute": 60, "min": 60, "hour": 3600}
MAX_TIMER = 24 * 3600

# Polite words around a command that don't change it.
_BEFORE = re.compile(r"^(?:(?:hey|hi|hello|ok|okay|so|um|uh|please|now|just|mochi|moochi|mochie|mocha|can you|could you|"
                     r"will you|would you|i want you to|i want to|i'd like to|let's)\b[ ,]*)+")
_AFTER = re.compile(r"(?:[ ,]+(?:please|for me|now|right now|mochi|thanks|thank you))+$")


def normalise(text: str) -> str:
    """Lower case, no punctuation at the ends, numbers as digits, polite words removed."""
    text = text.lower().replace("’", "'").strip()
    text = re.sub(r"(?<=\d)%", " percent", text)
    text = re.sub(r"\bsp[ao]t+[iy] ?f[iy]e?\b", "spotify", text)          # names Whisper likes to misspell
    text = re.sub(r"[.!?;:\"]+(?=\s|$)", " ", text)
    text = words_to_numbers(re.sub(r"\s+", " ", text).strip(" ,"))
    text = _AFTER.sub("", _BEFORE.sub("", text)).strip(" ,")
    return text


def words_to_numbers(text: str) -> str:
    """"twenty five minutes" -> "25 minutes", "half an hour" -> "30 minutes"."""
    text = re.sub(r"\b(\d+|an|a|one) (?:and a half hours?|hours? and a half)\b",
                  lambda m: f"{(1 if not m[1].isdigit() else int(m[1])) * 60 + 30} minutes", text)
    text = re.sub(r"\bhalf an hour\b|\bhalf hour\b", "30 minutes", text)
    text = re.sub(r"\bquarter of an hour\b", "15 minutes", text)
    out: list[str] = []
    for word in text.split(" "):
        tens, _, ones = word.partition("-")
        if tens in TENS and (not ones or ones in ONES):
            out.append(str(TENS[tens] + ONES.get(ones, 0)))
            out.append("\0")                          # a following "five" may still join
        elif word in ONES:
            if len(out) > 1 and out[-1] == "\0" and 0 < ONES[word] < 10 and int(out[-2]) % 10 == 0:
                out[-2] = str(int(out[-2]) + ONES[word])
                out.pop()
            elif word != "one" or not out or out[-1] not in ("this", "that", "next", "another"):
                out.append(str(ONES[word]))
            else:
                out.append(word)
        else:
            out.append(word)
    return " ".join(w for w in out if w != "\0")


def duration(text: str) -> int | None:
    """"1 hour and 20 minutes" -> 4800. None if there's anything else in there."""
    text = re.sub(r"\b(?:an|a)\b(?= (?:hour|minute|second))", "1", text.replace("-", " "))
    part = r"(\d+(?:\.\d+)?) ?(second|sec|minute|min|hour)s?"
    if not re.fullmatch(rf"{part}(?:(?: and|,)? {part})*", text):
        return None
    return round(sum(float(n) * UNITS[u] for n, u in re.findall(part, text)))


# (pattern for the whole sentence, command, fixed arguments)
_SIMPLE = [
    (r"(?:play|resume|start|continue)(?: (?:some|the|my|a))?(?: (?:music|song|songs|track))?", "play", {}),
    (r"(?:play|open|start)(?: (?:some )?(?:music|songs?) (?:on|from|in))? spotify", "play", {"source": "spotify"}),
    (r"(?:play|open|start)(?: (?:some )?(?:music|songs?) (?:on|from|in))? you ?tube(?: music)?", "play", {"source": "youtube"}),
    (r"(?:pause|stop)(?: (?:the|my))?(?: (?:music|song|playing|playback))?|be quiet", "pause", {}),
    (r"(?:skip|next)(?: (?:the|this|to the next))?(?: (?:song|track|one))?|(?:play|go to) the next (?:song|track|one)", "next", {}),
    (r"(?:previous|last|go back)(?: (?:song|track|a song|one))?|play the (?:previous|last) (?:song|track|one)", "previous", {}),
    (r"(?:turn (?:it|the volume|the music) up|(?:turn )?volume up|louder|make it louder|increase the volume)", "volume", {"change": 15}),
    (r"(?:turn (?:it|the volume|the music) down|(?:turn )?volume down|quieter|softer|make it quieter|decrease the volume|lower the volume)",
     "volume", {"change": -15}),
    (r"mute(?: (?:it|the music|the song))?", "volume", {"level": 0}),
    (r"(?:what(?:'s| is) (?:playing|this song|the song|this)|what song is (?:this|playing|that)|who sings this(?: song)?|which song is this)(?: right now)?",
     "song", {}),
    (r"(?:start|begin)?(?: a| the| my)? ?pomodoro(?: timer| session)?", "pomodoro", {"on": True}),
    (r"(?:stop|cancel|end)(?: the| my)? pomodoro(?: timer| session)?", "pomodoro", {"on": False}),
    (r"(?:stop|cancel|delete|remove)(?: the| my| all| all the| all my)? timers?", "cancel_timers", {}),
    (r"how (?:much time|long)(?: is)?(?: left| remaining)?(?: on (?:the|my) timer)?(?: left| remaining)?|(?:how's|check) (?:the|my) timer", "timer_left", {}),
    (r"(?:what(?:'s| is)|when(?:'s| is))(?: my| the) next (?:class|lecture)|do i have (?:a|any) class(?:es)?(?: today)?|next (?:class|lecture)|(?:what|which) class is next",
     "next_class", {}),
    (r"(?:what(?:'s| is| are)|list|show|tell me|do i have)(?: my| any| the)?(?: next| upcoming)?(?: assignments?| deadlines?)(?: do i have)?|what(?:'s| is) due(?: next| soon)?|when(?:'s| is) my next (?:assignment|deadline)(?: due)?",
     "deadlines", {}),
    (r"(?:what(?:'s| is| are)|list|show|read)(?: on)?(?: my)?(?: to-?do(?: list|s)?| to do(?: list)?| tasks?)", "todos", {}),
    (r"what(?:'s| is)? ?(?:the )?time(?: is it)?|what time is it|tell me the time", "time", {}),
    (r"(?:what(?:'s| is) (?:the |today's )?date(?: today)?|what day is (?:it|today))", "date", {}),
    (r"(?:open|show)(?: me)?(?: yourself| the app| mochi| the window)", "open", {"page": "home"}),
    (r"never ?mind|cancel|nothing|forget it", "nothing", {}),
]
_SIMPLE = [(re.compile(p), name, args) for p, name, args in _SIMPLE]
_PAGES = {"home": "home", "music": "music", "focus": "focus", "timers": "focus", "tools": "tools", "cyber": "cyber",
          "ai": "ai", "settings": "settings"}


def parse(text: str) -> tuple[str, dict] | None:
    """The command in this sentence, or None if it isn't one of the everyday ones."""
    t = normalise(text)
    if not t:
        return None

    m = re.fullmatch(r"(?:(?:set|turn|put|change|make)(?: the)?(?: music| song)?(?: volume)?(?: (?:up|down))?|volume)(?: to| at)? (\d{1,3})(?: percent)?", t)
    if m and "volume" in t or m and "percent" in t:
        return "volume", {"level": min(100, int(m[1]))}

    # "set a 25 minute timer for tea" / "set a timer for 25 minutes for tea" / "remind me in 10 minutes to ..."
    span = r"((?:\d+(?:\.\d+)?|an?)[ -]?(?:second|sec|minute|min|hour)s?(?:(?: and|,)? \d+ ?(?:second|sec|minute|min|hour)s?)*)"
    lead = r"(?:(?:set|start|make|create|give me|begin)(?: me)? ?)?(?:an? |the )?"
    for pattern in (rf"{lead}(?:new )?{span} timer(?: (?:for|called|named) (.+))?",
                    rf"{lead}(?:new )?timer (?:for|of) {span}(?: (?:for|called|named) (.+))?",
                    rf"remind me in {span}(?: (?:to|about|that) (.+))?",
                    rf"wake me(?: up)? in {span}()"):
        m = re.fullmatch(pattern, t)
        if m:
            seconds = duration(m[1])
            if seconds and seconds <= MAX_TIMER:
                return "timer", {"seconds": seconds, "label": _label(m[2])}

    m = re.fullmatch(rf"(?:(?:set|start) ?)?(?:an? |the )?sleep timer(?: (?:for|of|in))? {span}|"
                     rf"(?:set |start )?(?:an? )?{span} sleep timer|(?:stop|pause) (?:the )?music in {span}", t)
    if m:
        return "sleep", {"minutes": (duration(m[1] or m[2] or m[3]) or 0) / 60}
    if re.fullmatch(r"(?:stop|pause)(?: the music)? (?:after|at the end of) this song", t):
        return "sleep", {"end_of_song": True}

    m = re.fullmatch(r"(?:add|put) (.+?) (?:to|on|in)(?: my| the)? (?:to-?do|to do|task)s?(?: list)?|"
                     r"(?:add|make|create|new)(?: an?)? (?:to-?do|to do|task)(?: to)? (.+)|remind me to (.+)", t)
    if m:
        # A reminder with a time in it ("... tomorrow at 5") needs the AI to work out the date.
        task = m[1] or m[2] or m[3]
        if not re.search(r"\b(?:today|tonight|tomorrow|at \d|on (?:mon|tues|wednes|thurs|fri|satur|sun)day|next \w+|in \d+)\b", task):
            return "todo", {"text": _label(task)}

    # Only when it's clearly about a song; "play something relaxing" is for the AI.
    m = re.fullmatch(r"(?:search|look|find)(?: on)? you ?tube(?: music)? for (?:the song )?(.+?) and play (?:it|that|this)(?: song)?|"
                     r"(?:search|look|find)(?: for)? (?:the song )?(.+?) on you ?tube(?: music)? and play (?:it|that|this)(?: song)?|"
                     r"play (?:the song )?(.+) (?:on|from) you ?tube(?: music)?|play the song (.+)", t)
    if m:
        query = next(g for g in m.groups() if g)
        if query not in ("music", "some music", "songs", "some songs", "my music", "a song"):
            return "song_request", {"query": query}

    m = re.fullmatch(r"(?:take|make|write|add|save)(?: an?| the)? note(?: that| saying| to|,)? (.+)|note(?: that|,) (.+)", t)
    if m:
        return "note", {"text": _label(m[1] or m[2])}

    m = re.fullmatch(r"(?:open|show|go to)(?: me)?(?: the| my)? (\w+)(?: page| tab)?", t)
    if m and m[1] in _PAGES:
        return "open", {"page": _PAGES[m[1]]}

    for pattern, name, args in _SIMPLE:
        if pattern.fullmatch(t):
            return name, dict(args)
    return None


def _label(text: str | None) -> str:
    text = (text or "").strip(" ,")
    return text[:1].upper() + text[1:200]
