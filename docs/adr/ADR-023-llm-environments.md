# ADR-023: LLM environments: local development, cloud-served live answers

**Status:** Accepted (2026-12-14)
**Date:** December 2026
**Stage:** 2 (Synology Implementation)
**Relates to:** ADR-022 (cricstat flagship), `cricstat/docs/llm-strategy-research-2026-10-05.md`, `cricstat/docs/F5-api-contract.md`.
**Evidence:** PHL-12 (#18) benchmark, PHL-13 (#19) LAN server, PHL-14 (#20) NAS container connection test.

## Context

- Ask the Analyst (cricstat) and future `/agentic/` projects need an LLM in development and in production.
- The NAS has **no AVX** and little spare RAM next to its containers, so it cannot run an LLM.
  The strategy doc already says "no local LLM on the NAS".
- The owner's laptop (a recent 14-core Intel CPU, 32 GB RAM, an Intel Arc GPU with 4 GB) can run 8–20B models at
  usable speed. But it sleeps, travels, is on Wi-Fi and is not reachable from the internet.
- Site traffic is small, so live model cost at this scale is small.

## Decision

1. **Development and evals use local models on the laptop**, run by **LM Studio** (OpenAI-compatible server on
   port 1234, reachable on the home network only). Model files are plain `.gguf` in the NAS share
   `/volume1/llm/models`, loaded into laptop RAM with mmap off, on the Vulkan llama.cpp runtime with the Arc GPU.
2. **Local models:** **gpt-oss-20b** (Apache 2.0) is the default local model; **IBM Granite 4.2 8B** (Apache 2.0, built
   for tool calling) is the second. Measured on the same prompt (PHL-12):

   | Model | Speed | Use |
   |---|---|---|
   | gpt-oss-20b (MXFP4, LM Studio's default GPU split) | 11.4 tok/s | Default for development and evals |
   | Granite 4.2 8B (Q4_K_M), thinking off / on | 7.4 / 6.9 tok/s | Second local option |
   | Gemma 4 E4B (Q4_K_M), CPU only | 6.7 tok/s | Parked: garbled output on the Arc GPU path |
   | Qwen3 14B (Q4_K_M) | 3.0 tok/s | Too slow for interactive use |
   | Qwen3 1.7B (Q4_K_M) | 38.8 tok/s | GPU health check only |

   Models with non-commercial licenses are not used (for example TwIL-8B).
3. **The NAS orchestrates in every environment:** code, agent and API containers, the stats DB, Phoenix and scheduled jobs.
   PHL-14 confirmed a NAS container reaches LM Studio on the laptop: model list in 0.01 s, a short Granite answer in 7.2 s.
4. **The laptop is never in the live path.** Live answers use the **Claude API** by default (separate production
   workspace, prepaid, no auto-reload, in-app daily cap). **Hugging Face Inference Providers** is an optional
   open-model backend. Self-hosted serving (a mini PC) is deferred until evals show an open model close to Claude.
5. **One code path:** the provider is chosen by settings only (`LLM_PROVIDER`, `LLM_BASE_URL`, `LLM_MODEL`, keys).
   Development keys and production keys are separate. **Per-model request options live in settings too:** over the
   API, Granite thinks by default (about 21 s and a truncated answer in PHL-14); `"reasoning_effort": "none"` turns
   it off (about 7 s).
6. **No fine-tuning for facts.** Facts come from typed tools over `cricstat-api`. The predictor is the trained
   component. A LoRA tool-choice experiment is allowed later as a portfolio extra.
7. **The eval harness picks the model:** the same golden set runs against local models, Claude Haiku/Sonnet and HF models,
   and the comparison is published on the Methodology page.

## Security of the development server

- LM Studio serves on the home network only. Windows Firewall has one inbound rule: **TCP 1234, Private profile,
  local subnet only**; it stays closed on public networks.
- LM Studio's per-request MCPs are off and CORS is off. API-key authentication is off for now and is decided in
  PHL-4, when the agent first calls the server.

## Consequences

- Development model cost is about $0; local and cloud models are compared like for like.
- Live availability does not depend on the laptop.
- Visitor questions go to a third party (Anthropic or an HF provider); the privacy page must say so.
- Small local models are weaker at multi-step tool use; expect lower eval scores and publish them.
- Local work has operating rules (PHL-12 and PHL-13):
  - Download models on the NAS from Hugging Face and check each checksum; it is far faster than downloading through LM Studio.
  - The laptop uses the main home network with the VPN off. On a slower path, large models exceed LM Studio's
    roughly 10-minute load limit.
  - mmap is off per model.
  - Answer the Windows firewall prompt with Allow (Private). Cancel creates Block rules that override any later Allow.
- Docker on the NAS needs `sudo`; container steps are run by the owner.

## Alternatives considered

- **Ollama** instead of LM Studio: rejected for now (patchier Intel Arc support, opaque blob storage, fussy on
  network shares). Switching later only changes the URL and model name.
- **Laptop as the live server:** rejected (availability, security, one request at a time).
- **NAS inference:** rejected (no AVX).
- **Dedicated HF Inference Endpoints:** rejected for now (hourly cost regardless of traffic).
- **Qwen3 14B or Phi-4 as the local default:** rejected (about 3 tok/s on this laptop).

## Follow-ups

- Add `team_rating`, `predictor_info` and `fixtures` tools to F5 §6.
- Decide query-time embeddings for any RAG (bge-small on the Celeron vs Voyage).
- Verify current model prices before launch.
- Decide LM Studio API-key authentication in PHL-4.
- Retry Gemma 4 on the GPU after LM Studio runtime updates.
- PHL-3: tool-calling eval of gpt-oss-20b, Granite 4.2 8B and Claude on the same cricket questions.
