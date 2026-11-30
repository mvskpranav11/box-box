# Benchmark results (generated)

Machine: Apple M3, 8 GB RAM, Darwin 27.0.0; Python 3.13.0; Ollama 0.40.17; run 2026-11-30T14:03.

### OCR: library defaults vs BOX BOX tuning

![OCR: library defaults vs BOX BOX tuning](ocr.png)

| | CER % | Median s / image | Peak RAM MB |
|---|---|---|---|
| tuned (shipped) | 0.04 | 0.19 | 776 |
| defaults | 3.03 | 0.37 | 1160 |

### Agent model: qwen2.5:3b vs qwen2.5:7b (8 GB Mac)

![Agent model: qwen2.5:3b vs qwen2.5:7b (8 GB Mac)](agent_models.png)

| | Tool choice % | Answer correct % | Median s | p90 s | Model GB |
|---|---|---|---|---|---|
| qwen2.5:3b (shipped) | 90.0 | 93.3 | 2.50 | 22.0 | 2.01 |
| qwen2.5:7b | 86.7 | 80.0 | 6.65 | 29.1 | 4.56 |

### Image model: qwen2.5vl:3b vs moondream

![Image model: qwen2.5vl:3b vs moondream](vision_models.png)

| | Correct % | Needed fallback % | New image s (median) | Follow-up s (median) |
|---|---|---|---|---|
| qwen2.5vl:3b (shipped) | 100 | 0.00 | 15.6 | 0.46 |
| moondream | 86.5 | 59.5 | 2.96 | 2.00 |

### Ablation: short-choice tool schemas vs model-written text

![Ablation: short-choice tool schemas vs model-written text](ablation_schema.png)

| | Median s | Max s | Correct copy % |
|---|---|---|---|
| short choices (shipped) | 5.51 | 8.56 | 100 |
| long text args | 15.7 | 34.1 | 16.7 |

### Ablation: code guards on vs off

![Ablation: code guards on vs off](ablation_guards.png)

| | Unrequested copies % | Right payload copied % |
|---|---|---|
| guards on (shipped) | 0.00 | 100 |
| guards off | 0.00 | 0.00 |

### Ablation: read_text withheld vs offered when OCR is in the prompt

![Ablation: read_text withheld vs offered when OCR is in the prompt](ablation_readtext.png)

| | Answered with no tool % | Median s |
|---|---|---|
| withheld (shipped) | 100 | 2.18 |
| offered | 80.0 | 2.88 |

### Translation (Argos, offline)

| | chrF | Language detected % | Median s |
|---|---|---|---|
| Argos es/fr/de → en | 79.6 | 100 | 0.18 |
