<div align="center">

<img src="web/demo-assets/icon-512.png" width="96" height="96" alt="Drawing Studio Logo" />

# Drawing Studio

**ComfyUI Image & Video Studio · Private LLM Hosting (Qwen4 NInfer / Essay Humanizer v2.0) · Persistent Google Drive Storage · Dual-Port Independent GPU Scheduling**

[简体中文](./README.md) · **English**

[![CI](https://github.com/zzoling/drawing-studio-release/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/zzoling/drawing-studio-release/actions/workflows/ci.yml)
[![Releases](https://img.shields.io/github/v/release/TizenryA/drawing-studio-release?style=flat-square&color=6366f1&label=Upstream%20Release)](https://github.com/TizenryA/drawing-studio-release/releases)
[![License: AGPL v3](https://img.shields.io/badge/License-AGPL_v3-blue.svg?style=flat-square)](./LICENSE)
[![Live Preview](https://img.shields.io/badge/Demo-Interactive_Web_Preview-0ea5e9.svg?style=flat-square)](https://tizenrya.github.io/drawing-studio-release/)
[![Tier-1 Platforms](https://img.shields.io/badge/Tier--1-Docker%20Compose%20%7C%20Android%20APK-10b981.svg?style=flat-square)](#quick-start)

> This repository (`zzoling/drawing-studio-release`) is a curated fork of [TizenryA/drawing-studio-release](https://github.com/TizenryA/drawing-studio-release) with streamlined support boundaries and automated GitHub Actions CI gating.

[Architecture & Philosophy](#design-philosophy) · [6 Workbenches](#6-workbenches) · [UI Gallery](#ui-gallery) · [Quick Start](#quick-start) · [Risks & Caveats](#risks--caveats) · [GPU Benchmarks](#gpu-performance--cu-reference) · [API & CLI](#api--cli-examples)

<br />

<a href="https://tizenrya.github.io/drawing-studio-release/">
  <img src="docs/screenshots/hero-draw-dark.webp" alt="Drawing Studio Draw Workbench (Dark Desktop)" width="100%" />
</a>

> **[Try the Live Interactive Frontend Demo (GitHub Pages)](https://tizenrya.github.io/drawing-studio-release/)** — 100% browser-simulated, **zero compute cost**. Explore all **6 workbenches**, **39 bundled workflows**, the **MOSS Visual Layout Editor**, **Drive Model Downloader**, and **LLM Studio**.

</div>

---

## Design Philosophy

**Keep a lightweight control plane always online on your own machine, store every asset and checkpoint in your own Google Drive, and rent a Google Colab GPU strictly on demand.**

| Principle | How It Works |
| :--- | :--- |
| **Decoupled Compute, Storage & Control** | Lightweight FastAPI + SQLite WAL + React/Vite control plane stays usable even when GPUs are off — manage galleries, craft prompts, or stage downloads at **0 CU** cost. Colab and Drive support **two completely separate Google accounts**. |
| **Full Native ComfyUI + Dual Inference Engines** | Structured forms abstract common controls (supporting both ComfyUI API Format and LiteGraph JSON), with protected `/comfy/` access anytime. Integrated **LLM Studio** runs `NInfer` and `llama.cpp` on isolated Colab instances. |
| **End-to-End Creative Pipeline** | Multi-prompt Markdown parsing → MOSS JSON spatial layout → Inpaint Brush / SeedVR2 enhancement → MiniMax H3 keyframe & continuation video + RIFE interpolation → Google Drive project archival. |
| **Minimal Single-Tenant Deployment** | Zero PostgreSQL/Redis dependencies — one `studio.sqlite3` file drives queues, gallery indexes, and dual-port workers. Web UI and OpenAI-compatible `/v1/*` APIs share one unified ledger and queue. |

---

## 6 Workbenches

| Workbench | Highlights |
| :--- | :--- |
| **🎨 Draw** | SDXL / MOSS Base & SFT / Krea2 / Anima / Illustrious, MiniMax H3 dual-route video (`keyframes` & `continue`), SeedVR2 image/video refinement, interactive MOSS visual coordinate composer, Markdown batch prompt parser, mask painting, and independent multi-LoRA slots. |
| **⏳ Tasks** | Immutable graph snapshots at submission, server-paginated history, `.part` resumable sync progress on failed/canceled transfers, per-stage timing breakdown, and live SSE updates. |
| **📦 Models** | Scans 14 Drive model categories and includes **One-Click Model Downloader to Google Drive** (HuggingFace / `hf-mirror` / Civitai / direct URLs) via bounded `8 MiB` server streaming (`0 CU`) or high-speed Colab relay. |
| **🖼️ Gallery** | 3-tier progressive media pipeline (`512×768` thumbnails → `1600px` WebP previews in 512 MB LRU → lossless originals in 256 MB LRU + HTTP `206` video streaming), Drive project folders, parameter reuse, and batch ZIP export. |
| **🖥️ Machine & Quota** | Hot-swappable multi-account Colab OAuth slots, anti-downgrade GPU queue hunting, `High-RAM` toggle, dual ComfyUI ports (`8188/8189`), and live CU consumption tracking. |
| **🧠 LLM Studio** | Dual-engine runner for `NInfer` (`Qwen4-35B-A3B` L4 256K / G4 512K) & `llama.cpp` (`Essay Humanizer v2.0` 4B/9B / `Qwen3.8` GGUF), exposing OpenAI Chat / Completions / Embeddings / Responses APIs with Keep-Alive WS pooling, SSE heartbeats, and optional `frpc`. |

---

## UI Gallery

### Dark & Light Theme Comparison

<table>
  <tr>
    <td width="50%" align="center">
      <img src="docs/screenshots/hero-draw-dark.webp" alt="Drawing Studio Dark Mode" />
      <br /><sub><b>Dark Mode (1440×900)</b></sub>
    </td>
    <td width="50%" align="center">
      <img src="docs/screenshots/hero-draw-light.webp" alt="Drawing Studio Light Mode" />
      <br /><sub><b>Light Mode (1440×900)</b></sub>
    </td>
  </tr>
</table>

### Desktop Workbenches

<table>
  <tr>
    <td width="50%" align="center">
      <img src="docs/screenshots/moss-layout-dark.webp" alt="MOSS Visual Coordinate Layout Editor" />
      <br /><sub><b>MOSS Visual Coordinate Composer (6 Built-in Presets)</b></sub>
    </td>
    <td width="50%" align="center">
      <img src="docs/screenshots/llm-studio-dark.webp" alt="LLM Studio Workbench" />
      <br /><sub><b>LLM Studio · Qwen4 NInfer + Essay Humanizer v2.0 + OpenAI API</b></sub>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center">
      <img src="docs/screenshots/models-downloader-dark.webp" alt="Drive Model Downloader" />
      <br /><sub><b>Direct-to-Drive Model Downloader (Image / Video / LLM Packs)</b></sub>
    </td>
    <td width="50%" align="center">
      <img src="docs/screenshots/gallery-dark.webp" alt="3-Tier Progressive Gallery" />
      <br /><sub><b>3-Tier Progressive Gallery & Drive Project Folders</b></sub>
    </td>
  </tr>
</table>

<details>
<summary>🖥️ View GPU Machine & Multi-Account Scheduler Screenshot</summary>
<br />
<p align="center">
  <img src="docs/screenshots/machine-dark.webp" alt="Machine & Quota Workbench" width="100%" />
</p>
</details>

### Mobile Responsive Views (390×844)

<table>
  <tr>
    <td width="33%" align="center">
      <img src="docs/screenshots/mobile-draw-dark.webp" alt="Mobile Draw Workbench" />
      <br /><sub><b>Mobile · Draw & Workflows</b></sub>
    </td>
    <td width="33%" align="center">
      <img src="docs/screenshots/mobile-gallery-dark.webp" alt="Mobile Gallery" />
      <br /><sub><b>Mobile · Gallery</b></sub>
    </td>
    <td width="33%" align="center">
      <img src="docs/screenshots/mobile-llm-dark.webp" alt="Mobile LLM Studio" />
      <br /><sub><b>Mobile · LLM Studio</b></sub>
    </td>
  </tr>
</table>

---

## Quick Start

To keep releases reliable and maintainable, deployment targets are grouped into two explicit support tiers (all existing `ops/` scripts remain intact so current users are not disrupted):

### Tier-1 Supported (Primary Targets)

Officially recommended deployment paths:

| Platform | Recommended Method | Notes |
| :--- | :--- | :--- |
| **Linux / VPS / macOS / Windows (Docker Compose)** | `docker compose up -d --build` | Runs on `127.0.0.1:8790` with `data/` and `config/private/` mounts; CI validates Docker builds on `linux/amd64`; `linux/arm64` relies on official multi-arch base images and is not currently tested in CI |
| **Android APK (All-in-One)** | Install upstream Release `drawing-studio-*-android.apk` | Self-contained Python 3.12 + FastAPI + React + 39 workflows, zero Termux setup needed; prebuilt Android APKs are provided by upstream Releases and are not built or verified in this fork's CI |

### Community-Maintained (Best-Effort, Non-Blocking)

Preserved and usable for local/non-Docker setups, but **not release blockers** and maintained on a best-effort / community PR basis:

| Platform | Launch Script | Notes |
| :--- | :--- | :--- |
| **Windows 10/11** | Double-click [ops/start-windows.bat](./ops/start-windows.bat) / [ops/start-windows.ps1](./ops/start-windows.ps1) | Auto-creates `.venv`, installs deps, merges `NO_PROXY`, manages foreground `uvicorn` & opens browser |
| **macOS** | Double-click [ops/start-macos.command](./ops/start-macos.command) | Auto-detects Python 3.10+, sets up `.venv`, launches local UI |
| **Android Termux** | One-liner [ops/termux-oneclick.sh](./ops/termux-oneclick.sh) | Supports `--lan` sharing & Termux:Widget shortcuts; see [ops/README-TERMUX.md](./ops/README-TERMUX.md) |

> **Built-in Workflows Auto-Synced**: Starting from `v1.0.49+`, all **31 bundled public workflows + 8 code-native workflows (39 total)** are automatically synced into `data/workflows/` on server startup — no manual import script required.

### Docker VPS Quick Launch

```bash
mkdir -p data config/private
chmod 700 config/private
docker compose up -d --build
```

An initial random admin password is written to `data/admin-password` (`0600`) unless `DRAWING_PASSWORD` is provided. When placing behind a reverse proxy (Caddy/Nginx), ensure WebSockets pass through and SSE response buffering is disabled:

```caddyfile
drawing.example.com {
    reverse_proxy 127.0.0.1:8790 {
        flush_interval -1
    }
}
```

### Windows & Termux Commands

```powershell
# Windows with custom port and proxy (automatically preserves existing NO_PROXY entries)
powershell -ExecutionPolicy Bypass -File ops\start-windows.ps1 -Port 7860 -Proxy http://127.0.0.1:7890
```

```bash
# Android Termux one-click installer (points to this fork; upstream repo is TizenryA/drawing-studio-release)
curl -fsSL https://raw.githubusercontent.com/zzoling/drawing-studio-release/main/ops/termux-oneclick.sh | bash
```

### Linking Google Colab & Google Drive OAuth

After logging in, open **Settings → Account Authorization (Google Colab / Google Drive)** (`设置 → 账号授权（Google Colab / Google Drive）`) in the web UI to bind separate Google accounts via manual PKCE code copy/paste, same-origin popup callback, or JSON import. Full setup walkthrough and troubleshooting (including Google Testing-mode 7-day refresh & test users): **[docs/OAUTH_SETUP.md](./docs/OAUTH_SETUP.md)**.

---

## Risks & Caveats

Please review these operational constraints before relying on Drawing Studio for daily workflows:

1. **Unofficial Google Colab Control Channel, Multi-Account Switching & ToS / Suspension Risk**
   - Drawing Studio orchestrates ComfyUI and LLM inference over Colab runtime tunnels and Jupyter Kernel WebSockets — an **unofficial control path**. Google may change Colab endpoints, authentication flows, or rate limits at any time without notice, which can break runtime orchestration until adapted.
   - Multi-account slot hot-switching, automated GPU capacity retrying, long-running remote WebUI/API proxies, or aggressive reconnection loops may trigger Google Colab Terms of Service (ToS) enforcement, including **GPU downgrades, temporary throttling, compute unit forfeiture, or account suspension**.
   - **Recommendations**: Use for personal, non-abusive workloads only; **always isolate your Colab compute account from the Google Drive account holding your models and outputs** (never run Colab compute on a primary Google account containing critical personal/business data); and keep sensible idle auto-shutdown thresholds enabled.
2. **GCP OAuth "Testing" Mode 7-Day Refresh Token Expiry**
   - When using a self-hosted free GCP project, an **External** OAuth consent screen defaults to **Testing** publishing status. Under Testing mode, Google automatically expires every issued `refresh_token` after **7 days**, after which Colab or Drive calls fail with `401` / `invalid_grant`.
   - **How to handle it**: Re-authorize the expired account in **Settings → Account Authorization (Google Colab / Google Drive)** (`设置 → 账号授权（Google Colab / Google Drive）`) via **Re-authorize / Switch Account** (`重新授权 / 换号`) using the same PKCE flow (~10 seconds; all Drive models and gallery assets remain untouched), or review the options for moving to a persistent setup. See 👉 **[docs/OAUTH_SETUP.md — Testing Mode 7-Day Refresh Token Expiry & Recovery](./docs/OAUTH_SETUP.md#testing-模式-7-天-refresh-token-过期机制与处理)**.

---

## GPU Performance & CU Reference

> Figures below come from built-in presets (`backend/llm_runtime.py` & `backend/cu_accounting.py`) and observed Colab runs. Actual throughput and CU burn vary with Colab allocation and are continuously measured per session by `CuLedger`.

| Preset / Workload | Target GPU | Engine & Quantization | Speed / Context Window | Est. CU Burn |
| :--- | :--- | :--- | :--- | :--- |
| **Qwen4-35B-A3B Uncensored (Value)** | `L4 24GB` | NInfer `sm_89` · `Heretic V2 IQ4_XS` + RAM Engram + DFlash2 | **~147 tok/s** · `2 × 256K` (`int8` KV) | `2.73 ~ 4.82 CU/h` |
| **Qwen4-35B-A3B Uncensored (Full)** | `G4 96GB` | NInfer `sm_120a` · `AllowA4 NVFP4` + Resident PLE + DFlash2 (`K=7`) | **~432 tok/s** · `12 × 512K` (`nvfp4` KV) | `~12.0 CU/h` (prior) |
| **Essay Humanizer v2.0 (4B / 9B)** | `T4 16GB` / `L4` | `llama.cpp` · 4B GRPO `Q8_0` (`4.61 GB`) / 9B `Q4_K_M` (`5.83 GB`) | `4 × 16K` · `52/52` human eval | `~1.96 CU/h` (T4) |
| **Qwen3.8-27B Abliterated (GGUF)** | `L4 24GB` / `A100` | `llama.cpp` · Unsloth `UD-Q4_K_XL` / `Q5_K_M` / `Q8_0` | `2 × 32K ~ 64K` (+ optional vision `mmproj`) | `4.82 ~ 11.77 CU/h` |
| **ComfyUI Image & Video** | `T4 / L4 / A100 / H100 / G4` | MOSS Base & SFT / Krea2 / SDXL / MiniMax H3 / SeedVR2 | Dual ports `8188 / 8189` concurrent / exclusive heavy | Live tracked per GPU |

---

## System Architecture

```mermaid
flowchart LR
    Client["Browser PWA / Mobile<br/>External Coding Agents · OpenAI SDK"]
    CP["Drawing Studio Control Plane (FastAPI + SQLite WAL)<br/>• Auth (Async scrypt + Persistent Sessions + ds- Keys)<br/>• Task Queue & Dual-Port / Dual-Engine Scheduler<br/>• 3-Tier Gallery (512M/256M LRU)<br/>• Bounded 8 MiB Streaming Downloader"]
    ColabImg["Google Colab · Image GPU<br/>ComfyUI Workers (:8188 / :8189)<br/>MOSS / SDXL / MiniMax H3 / SeedVR2 / RIFE"]
    ColabLlm["Google Colab · LLM GPU<br/>NInfer / llama-server (:18080)<br/>Keep-Alive WS Pool / SSE Heartbeat / Optional FRP"]
    Drive["Google Drive (Dedicated Storage Account)<br/>DrawingStudio/<br/>├── models/ (14 Folders incl. llm/)<br/>├── workflows/<br/>└── outputs/projects/<Project>/"]

    Client <-->|"HTTPS / SSE / /v1/* / /comfy/*"| CP
    CP <-->|"Colab Tunnel + Authenticated Jupyter WS"| ColabImg
    CP <-->|"Colab Tunnel + Keep-Alive WS / Chunked Payloads"| ColabLlm
    ColabImg <-->|"Concurrent HTTP Range Sync / Archival"| Drive
    ColabLlm <-->|"Cached Weights / High-Speed Drive Upload"| Drive
    CP -->|"0 CU Streaming Resumable Upload"| Drive
```

---

## API & CLI Examples

### 1. OpenAI SDK — LLM Studio (`/v1/chat/completions` & `/v1/responses`)

```python
from openai import OpenAI

client = OpenAI(
    api_key="ds-your-api-key",
    base_url="https://your-domain.example/api/llm/v1",  # /v1 also works
)

resp = client.chat.completions.create(
    model="qwen4-35b-a3b-uncensored",
    messages=[{"role": "user", "content": "Summarize why KV-cache quantization helps 256K context."}],
    stream=True,
)
for chunk in resp:
    print(chunk.choices[0].delta.content or "", end="", flush=True)
```

> Also supports `POST /v1/responses`, `POST /v1/responses/input_tokens`, `GET /v1/models/{model_id}` (returning `capabilities`, `supported_parameters`, `supported_reasoning_efforts`), single-model alias fallback rewriting, and safe `reasoning` sanitization across `llama.cpp` and `ninfer`.

### 2. OpenAI SDK — Synchronous Image Generation (`/v1/images/generations`)

```python
from openai import OpenAI

client = OpenAI(
    api_key="ds-your-api-key",
    base_url="https://your-domain.example/v1",
)

result = client.images.generate(
    model="moss_image_sft_int8_convrot.safetensors",
    prompt="1girl, ink wash anime editorial illustration, lantern courtyard",
    size="832x1248",
    extra_body={
        "project": "Character Design",
        "comfy": {
            "workflow_id": "moss-sft",
            "steps": 28,
            "cfg": 3.5,
            "shift": 3.5,
            "sampler": "er_sde",
            "scheduler": "simple",
        },
    },
)
```

### 3. Zero-Dependency CLI Tools & Async Task Queue

```bash
export DRAWING_URL="http://127.0.0.1:8790"
export DRAWING_API_KEY="ds-your-api-key"

# 1. Stream public models or preset packs directly into Google Drive
python3 ops/download_models.py --workflow moss-sft --mode auto --wait
python3 ops/download_models.py --pack qwen4-l4-ninfer --hf-mirror --wait

# 2. Deploy Qwen4 NInfer or Essay Humanizer v2.0 + run smoke test
python3 ops/deploy_llm.py --preset qwen4-35b-a3b-g4-ninfer --gpu G4 --smoke-test

# 3. Enqueue an asynchronous task via REST
curl -sS -X POST "$DRAWING_URL/api/tasks" \
  -H "Authorization: Bearer $DRAWING_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "workflow_id": "moss-base",
    "project": "Poster Collection",
    "prompt": "1girl, dramatic chiaroscuro rim light, painterly illustration",
    "width": 896, "height": 1344, "steps": 36, "cfg": 3.2, "shift": 5.0
  }'
```

---

## Advanced Reference

<details>
<summary>📦 39 Built-in Workflows (8 Code-Native + 31 Public Bundled Graphs)</summary>

| Category | Count | Workflow IDs | Purpose |
| :--- | :---: | :--- | :--- |
| **Core Built-ins** | 8 | `sdxl-txt2img`, `sdxl-img2img`, `sdxl-inpaint`, `sdxl-hires`, `esrgan`, `seedvr2`, `video-seedvr2`, `supir` | Auto-detects SDXL Checkpoints & MOSS UNETs; includes ESRGAN & SeedVR2 image/video refiner graphs |
| **MOSS Image & Dual-Sample** | 3 | `moss-base`, `moss-sft`, `krea2-moss-dual` | MOSS Base (BF16), MOSS SFT (INT8), Krea2 Turbo + MOSS dual sampling |
| **MOSS Civitai Styles** | 6 | `moss-civitai-3415950`, `3426609`, `3430983`, `3433283`, `3436193`, `3441491` | Oblivion CGI, 3D Character Render, 2.5D/3D, Blender 3D V2 |
| **Anima / Illustrious** | 6 | `anima-base`, `pack-anima-seedvr2`, `pack-illustrious-seedvr2`, `hsr-style-1852115`, `3066017`, `3069004` | Clean `anima-base` preset + SeedVR2 refinement chains |
| **MiniMax H3 Video Suite** | 16 | `h3-fl2va-keyframes-*` (4), `h3-fl2va-continue-*` (4), `h3-studio-*-mystic-v5*` (6), `h3-full-mystic-v5-*` (2) | Route A multi-keyframe & Route B tail continuation across BF16/INT8 & 8-step Turbo/20-step HQ |

</details>

<details>
<summary>🗂️ Google Drive 14-Folder Layout (DrawingStudio/models/)</summary>

`backend/drive.py` indexes 14 standardized folders (`checkpoints/`, `loras/`, `vae/`, `embeddings/`, `controlnet/`, `upscale_models/`, `diffusion_models/`, `text_encoders/`, `clip/`, `clip_vision/`, `seedvr2/`, `latent_upscale_models/`, `vfi_models/`, `llm/`):

| Subdirectory | Example Weights | Public Sources |
| :--- | :--- | :--- |
| `diffusion_models/` | `moss_image_base_bf16.safetensors`, `moss_image_sft_int8_convrot.safetensors`, `krea2_turbo_fp8.safetensors`, `anima-base-v1.0.safetensors` | OpenMOSS / Comfy-Org / HF |
| `diffusion_models/` | `minimax_h3_fl2va_*`, `minimax_h3_ref2va_*` (BF16 / INT8) | `Comfy-Org/MiniMax-H3` |
| `checkpoints/` | `wai_illustrious_sdxl_v17.safetensors`, `sd_xl_base_1.0.safetensors` | Civitai / HuggingFace |
| `text_encoders/` | `qwen3.5_9b_int8_convrot.safetensors`, `qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors`, `qwen3vl_4b_fp8_scaled.safetensors` | HuggingFace |
| `vae/` | `flux2-vae.safetensors`, `qwen_image_vae.safetensors`, `minimax_h3_*_vae_*` | HuggingFace |
| `loras/` | `minimax_h3_*_turbo_8step_*`, Civitai MOSS / Anima / Illustrious LoRAs | `lightx2v` / Civitai |
| `seedvr2/` | `seedvr2_ema_7b_sharp_*`, `seedvr2_ema_3b_*`, `ema_vae_fp16.safetensors` | `numz` / `AInVFX` |
| `latent_upscale_models/` | `minimax_h3_latent_upscaler_3d_conv_v1_fp16.safetensors` | HuggingFace |
| `vfi_models/` | `rife49.pth` | `Fannovel16/ComfyUI-Frame-Interpolation` |
| `llm/` | `Qwen4-35B-A3B-*.ninfer`, `Qwen4-Engram-IQ4_NL.ninfer`, `Qwen3.5-*.gguf`, `Qwen3.8-*.gguf` | `SPK1337` / `Gabt123` / `HiggsQi` / `huihui-ai` |

</details>

<details>
<summary>⚙️ Streaming Buffers, Security & Development Tests</summary>

- **Bounded Streaming Downloads (`8 MiB`)**: Server-side transfers stream via a bounded chunk queue (`DEFAULT_UPLOAD_CHUNK_BYTES = 8 * 1024 * 1024`, configurable via `DRAWING_DOWNLOAD_CHUNK_MB`), preventing heap fragmentation and memory growth on constrained hosts. URL validation supports TUN/Fake-IP proxies (`198.18.0.0/15`) while blocking SSRF to private loopback/RFC1918 targets.
- **Persistent Sessions & Async Auth**: All `/api/*`, `/v1/*`, and `/comfy/*` endpoints (except `/api/health`, `/api/auth/status`, `/api/auth/login`, and OAuth callbacks) require SQLite-persisted session cookies (`scrypt` hashed off the event loop) or revocable `ds-...` keys, with `429 Retry-After` throttling on login brute-force attempts.
- **Transport Resilience**: LLM proxy payloads compress automatically via `zlib` (`>= 4 KiB`) and stage via chunked temp files above `1.5 MB` to stay well inside Jupyter/Tornado WS limits; SSE keep-alive heartbeats (`: keep-alive`) run every `15s` during long prefill pauses.
- **Full Handover Reference**: See [HANDOVER.md](./HANDOVER.md) for route tables, SQLite schemas, and backup workflows.

```bash
# Frontend tests & production build
node --test web/src/*.test.js
cd web && npm ci && npm run build

# Backend unit & regression suite
python3 -m unittest discover -s backend -t . -p "test_*.py" -v
```

</details>

---

## Community & License

- **[LINUX DO](https://linux.do/)** — Sincere, friendly, united, and professional tech community
- **[ComfyUI](https://github.com/comfyanonymous/ComfyUI)** — Modular diffusion inference node engine
- **[OpenMOSS](https://github.com/OpenMOSS)** — Open MOSS Image generation ecosystem

Released under the **[GNU Affero General Public License v3.0 (AGPL-3.0)](./LICENSE)**. Modified versions distributed or exposed as a network service (Web / SaaS / API) must release corresponding complete source code under AGPL-3.0. See [LICENSE](./LICENSE) for details.
