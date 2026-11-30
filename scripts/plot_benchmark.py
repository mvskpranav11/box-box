"""Charts + Markdown tables from bench/results/*.json -> docs/benchmark/.

    .venv/bin/python scripts/plot_benchmark.py      (needs requirements-dev.txt: matplotlib)

Style: reference dataviz palette (slot 1 blue = the shipped choice, slot 2 orange = the
alternative, fixed order), one axis per panel (small multiples, never dual axes), thin bars on the
baseline with a 2 px surface gap, direct value labels, recessive grid.
"""

from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scripts.bench_metrics import rate, summarize  # noqa: E402

RESULTS = ROOT / "bench" / "results"
OUT = ROOT / "docs" / "benchmark"
SURFACE, INK, INK2, GRID = "#fcfcfb", "#0b0b0b", "#52514e", "#e4e3df"
SERIES = ["#2a78d6", "#eb6834"]  # slot 1 = shipped, slot 2 = alternative


def load(suite: str, variant: str) -> dict[str, Any] | None:
    path = RESULTS / f"{suite}__{variant.replace(':', '_')}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def rows(d: dict[str, Any] | None) -> list[dict[str, Any]]:
    return [r for r in (d or {}).get("rows", []) if r.get("case") != "_load"]


# ---------- metrics per suite (pure; unit-tested) ----------

def ocr_metrics(d: dict[str, Any]) -> dict[str, float]:
    r = rows(d)
    return {"CER %": 100 * statistics.fmean(x["cer"] for x in r), "Median s / image": summarize([x["seconds"] for x in r])["median"],
            "Peak RAM MB": d["peak_rss_mb"]}


def translate_metrics(d: dict[str, Any]) -> dict[str, float]:
    r = rows(d)
    return {"chrF": statistics.fmean(x["chrf"] for x in r),
            "Language detected %": rate([x["detected"] == x["lang"] for x in r]),
            "Median s": summarize([x["seconds"] for x in r])["median"]}


def agent_metrics(d: dict[str, Any]) -> dict[str, float]:
    r = [x for x in rows(d) if not x.get("quality_only")]
    secs = [x["seconds"] for x in rows(d)]
    gb = max((max(x["ollama"].values(), default=0) for x in rows(d) if x.get("ollama")), default=0)
    return {"Tool choice %": rate([x["tools_ok"] for x in r]), "Answer correct %": rate([x["answer_ok"] for x in r]),
            "Median s": summarize(secs)["median"], "p90 s": summarize(secs)["p90"], "Model GB": gb}


def vision_metrics(d: dict[str, Any]) -> dict[str, float]:
    """First question on a new image vs follow-ups on the same image (Ollama caches the image)."""
    r = rows(d)
    first: dict[str, dict[str, Any]] = {}
    for x in r:
        first.setdefault(x["case"], x)
    follow = [x["seconds"] for x in r if x is not first[x["case"]]]
    return {"Correct %": rate([x["ok"] for x in r]), "Needed fallback %": rate([x["fallback"] for x in r]),
            "New image s (median)": summarize([x["seconds"] for x in first.values()])["median"],
            "Follow-up s (median)": summarize(follow)["median"]}


def schema_metrics(d: dict[str, Any]) -> dict[str, float]:
    r = rows(d)
    return {"Median s": summarize([x["seconds"] for x in r])["median"], "Max s": summarize([x["seconds"] for x in r])["max"],
            "Correct copy %": rate([x["ok"] for x in r])}


def guards_metrics(d: dict[str, Any]) -> dict[str, float]:
    r = rows(d)
    no_copy = [x for x in r if x["type"] == "no_copy_requested"]
    tc = [x for x in r if x["type"] == "translate_copy"]
    return {"Unrequested copies %": rate([x["unrequested_copy"] for x in no_copy]),
            "Right payload copied %": rate([x["right_payload"] for x in tc])}


def readtext_metrics(d: dict[str, Any]) -> dict[str, float]:
    r = rows(d)
    return {"Answered with no tool %": rate([x["no_tools"] for x in r]),
            "Median s": summarize([x["seconds"] for x in r])["median"]}


COMPARISONS = [  # (file stem, title, suite, [variants], metrics fn, labels, lower-is-better metrics)
    ("ocr", "OCR: library defaults vs BOX BOX tuning", "ocr", ["tuned", "default"], ocr_metrics,
     ["tuned (shipped)", "defaults"], {"CER %", "Median s / image", "Peak RAM MB"}),
    ("agent_models", "Agent model: qwen2.5:3b vs qwen2.5:7b (8 GB Mac)", "agent", ["qwen2.5:3b", "qwen2.5:7b"],
     agent_metrics, ["qwen2.5:3b (shipped)", "qwen2.5:7b"], {"Median s", "p90 s", "Model GB"}),
    ("vision_models", "Image model: qwen2.5vl:3b vs moondream", "vision", ["qwen2.5vl:3b", "moondream"],
     vision_metrics, ["qwen2.5vl:3b (shipped)", "moondream"], {"Needed fallback %", "New image s (median)", "Follow-up s (median)"}),
    ("ablation_schema", "Ablation: short-choice tool schemas vs model-written text", "schema", ["short", "long"],
     schema_metrics, ["short choices (shipped)", "long text args"], {"Median s", "Max s"}),
    ("ablation_guards", "Ablation: code guards on vs off", "guards", ["on", "off"], guards_metrics,
     ["guards on (shipped)", "guards off"], {"Unrequested copies %"}),
    ("ablation_readtext", "Ablation: read_text withheld vs offered when OCR is in the prompt", "readtext",
     ["withheld", "offered"], readtext_metrics, ["withheld (shipped)", "offered"], {"Median s"}),
]


def fmt(v: float) -> str:
    return f"{v:.0f}" if abs(v) >= 100 else f"{v:.1f}" if abs(v) >= 10 else f"{v:.2f}"


def chart(stem: str, title: str, labels: list[str], metrics: list[dict[str, float]], lower: set[str]) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    names = list(metrics[0])
    fig, axes = plt.subplots(1, len(names), figsize=(3.1 * len(names), 3.3), facecolor=SURFACE)
    axes = axes if len(names) > 1 else [axes]
    for ax, name in zip(axes, names, strict=True):
        values = [m[name] for m in metrics]
        ax.set_facecolor(SURFACE)
        top = max(max(values), 1e-9) * 1.25
        if "%" in name:  # percentages: axis ends at 100 (labels get a little headroom)
            top = 112
            ax.set_yticks([0, 25, 50, 75, 100])
        ax.set_ylim(0, top)
        ax.bar(range(len(values)), [max(v, 0) for v in values], width=0.5, color=SERIES[:len(values)],
               edgecolor=SURFACE, linewidth=2, zorder=2)
        for i, v in enumerate(values):
            ax.text(i, max(v, 0) + top * 0.03, fmt(v), ha="center", va="bottom", fontsize=10, color=INK)
        ax.set_xlim(-0.6, len(values) - 0.4)
        ax.set_xticks(range(len(values)), [lab.split(" (")[0] for lab in labels], fontsize=8.5, color=INK2)
        hint = "lower is better" if name in lower else "higher is better"
        ax.set_title(f"{name}\n", fontsize=10.5, color=INK, loc="left")
        ax.text(0, 1.02, hint, transform=ax.transAxes, fontsize=8, color=INK2)
        ax.tick_params(axis="y", labelsize=8, colors=INK2, length=0)
        ax.tick_params(axis="x", length=0)
        ax.grid(axis="y", color=GRID, linewidth=0.8)
        ax.set_axisbelow(True)
        for side in ("top", "right", "left"):
            ax.spines[side].set_visible(False)
        ax.spines["bottom"].set_color(GRID)
    handles = [plt.Rectangle((0, 0), 1, 1, color=c) for c in SERIES[:len(labels)]]
    fig.legend(handles, labels, loc="lower center", ncol=len(labels), frameon=False, fontsize=9,
               labelcolor=INK2, bbox_to_anchor=(0.5, -0.02))
    fig.suptitle(title, x=0.01, ha="left", fontsize=12.5, color=INK, fontweight="bold")
    fig.tight_layout(rect=(0, 0.06, 1, 0.95))
    OUT.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT / f"{stem}.png", dpi=160, facecolor=SURFACE)
    plt.close(fig)


def table(labels: list[str], metrics: list[dict[str, float]]) -> str:
    names = list(metrics[0])
    lines = ["| | " + " | ".join(names) + " |", "|---|" + "---|" * len(names)]
    for label, m in zip(labels, metrics, strict=True):
        lines.append(f"| {label} | " + " | ".join(fmt(m[n]) for n in names) + " |")
    return "\n".join(lines)


def main() -> int:
    sections = []
    env = None
    for stem, title, suite, variants, fn, labels, lower in COMPARISONS:
        data = [load(suite, v) for v in variants]
        if any(d is None for d in data):
            print(f"skip {stem}: results missing")
            continue
        env = env or data[0]["env"]
        metrics = [fn(d) for d in data]
        chart(stem, title, labels, metrics, lower)
        sections.append(f"### {title}\n\n![{title}]({stem}.png)\n\n{table(labels, metrics)}\n")
        print(f"wrote {stem}.png")
    tr = load("translate", "argos")
    if tr:
        m = translate_metrics(tr)
        sections.append("### Translation (Argos, offline)\n\n" + table(["Argos es/fr/de → en"], [m]) + "\n")
    header = "# Benchmark results (generated)\n\n"
    if env:
        header += (f"Machine: {env['machine']}, {env['ram_gb']} GB RAM, {env['os']}; Python {env['python']}; "
                   f"Ollama {env['ollama']}; run {env['date']}.\n\n")
    (OUT / "results.md").write_text(header + "\n".join(sections), encoding="utf-8")
    print(f"wrote {OUT / 'results.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
