"""Pure benchmark metrics (no models, unit-tested): CER, chrF, keyword checks, summaries."""

from __future__ import annotations

import statistics
from collections import Counter
from collections.abc import Iterable


def normalize(text: str) -> str:
    """Lower-case, collapse whitespace (OCR spacing/line breaks are not errors we care about)."""
    return " ".join(text.split()).lower()


def levenshtein(a: str, b: str) -> int:
    """Edit distance (insert/delete/substitute = 1)."""
    if len(a) < len(b):
        a, b = b, a
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i]
        for j, cb in enumerate(b, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (ca != cb)))
        previous = current
    return previous[-1]


def cer(hypothesis: str, reference: str) -> float:
    """Character error rate on normalized text (0 = perfect; can exceed 1 for junk)."""
    ref, hyp = normalize(reference), normalize(hypothesis)
    if not ref:
        return 0.0 if not hyp else 1.0
    return levenshtein(hyp, ref) / len(ref)


def _char_ngrams(text: str, n: int) -> Counter[str]:
    s = normalize(text).replace(" ", "")
    return Counter(s[i:i + n] for i in range(len(s) - n + 1))


def chrf(hypothesis: str, reference: str, max_n: int = 6, beta: float = 2.0) -> float:
    """chrF score in [0, 100] (character n-gram F-beta, averaged over n = 1..max_n)."""
    precisions, recalls = [], []
    for n in range(1, max_n + 1):
        hyp, ref = _char_ngrams(hypothesis, n), _char_ngrams(reference, n)
        if not hyp or not ref:
            continue
        overlap = sum((hyp & ref).values())
        precisions.append(overlap / sum(hyp.values()))
        recalls.append(overlap / sum(ref.values()))
    if not precisions:
        return 0.0
    p, r = statistics.fmean(precisions), statistics.fmean(recalls)
    if p == 0 and r == 0:
        return 0.0
    return 100 * (1 + beta ** 2) * p * r / (beta ** 2 * p + r)


def mentions_any(text: str, words: Iterable[str]) -> bool:
    low = text.lower()
    return any(w.lower() in low for w in words)


def summarize(values: list[float]) -> dict[str, float]:
    """median / mean / p90 / max (empty -> zeros)."""
    if not values:
        return {"median": 0.0, "mean": 0.0, "p90": 0.0, "max": 0.0, "n": 0}
    ordered = sorted(values)
    p90 = ordered[min(len(ordered) - 1, int(round(0.9 * (len(ordered) - 1))))]
    return {"median": statistics.median(ordered), "mean": statistics.fmean(ordered), "p90": p90,
            "max": ordered[-1], "n": len(ordered)}


def rate(flags: list[bool]) -> float:
    """Share of True values in percent."""
    return 100.0 * sum(flags) / len(flags) if flags else 0.0
