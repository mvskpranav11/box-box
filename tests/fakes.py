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
    def __init__(self, tokens=("A red ", "circle."), error=None):
        self.tokens, self.error, self.prompts = tokens, error, []

    def describe(self, png, prompt, on_token, should_stop):
        self.prompts.append(prompt)
        if self.error:
            raise self.error
        for t in self.tokens:
            on_token(t)
        return "".join(self.tokens)
