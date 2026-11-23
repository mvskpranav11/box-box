"""Fake OCR / translator / vision engines for tests (no models, no Ollama)."""


class FakeOcr:
    """Returns fixed boxes (in the coordinates of the image it is given)."""

    def __init__(self, boxes=None, fn=None):
        self.boxes, self.fn, self.calls = boxes or [], fn, 0

    def recognize(self, image):
        self.calls += 1
        return self.fn(image) if self.fn else list(self.boxes)


class FakeTranslator:
    def __init__(self, pairs=(("es", "en"),), table=None):
        self.pairs, self.table, self.calls = set(pairs), table or {}, []

    def installed_pairs(self):
        return set(self.pairs)

    def translate(self, text, source, target):
        self.calls.append((source, target))
        return self.table.get((text, source, target), f"[{source}->{target}] {text}")


class FakeVision:
    """Streams `tokens`; `answers` maps a prompt to a different reply (e.g. '' = silent)."""

    def __init__(self, tokens=("A red ", "circle."), error=None, answers=None):
        self.tokens, self.error, self.prompts, self.answers = tokens, error, [], answers or {}

    def describe(self, png, prompt, on_token, should_stop):
        self.prompts.append(prompt)
        if self.error:
            raise self.error
        if prompt in self.answers:
            return self.answers[prompt]
        for t in self.tokens:
            on_token(t)
        return "".join(self.tokens)


class ScriptedProvider:
    """Mock ChatProvider: each chat_stream call plays the next scripted turn.

    A turn is a list of ChatChunk, or a str (streamed word by word), or a ToolCall (single chunk).
    Records the messages and tool names it was given.
    """

    def __init__(self, turns, delay=0.0):
        self.turns, self.delay, self.calls = list(turns), delay, []

    def chat_stream(self, messages, tools, should_stop, on_status=None):
        import time

        from llm import ChatChunk, ToolCall
        from tools.base import Cancelled

        self.calls.append({"messages": [dict(m) for m in messages],
                           "tools": [t["function"]["name"] for t in tools] if tools else None,
                           "schemas": {t["function"]["name"]: t["function"]["parameters"] for t in tools or []}})
        turn = self.turns.pop(0) if self.turns else "Done."
        if isinstance(turn, str):
            chunks = [ChatChunk(w + " ") for w in turn.split(" ")]
        elif isinstance(turn, ToolCall):
            chunks = [ChatChunk("", [turn])]
        else:
            chunks = turn
        for chunk in chunks:
            if self.delay:
                time.sleep(self.delay)
            if should_stop():
                raise Cancelled()
            yield chunk


class RecordingIO:
    """Stand-in for workers.TaskIO."""

    def __init__(self):
        self.steps, self.tokens, self.phases, self.clears = [], [], [], 0

    def step(self, t): self.steps.append(t)
    def token(self, t): self.tokens.append(t)
    def phase(self, p): self.phases.append(p)
    def clear(self): self.clears += 1
    def progress(self, p): pass
    should_stop = staticmethod(lambda: False)
