"""LLM model presets, hardware compatibility rules, and config normalization."""
from __future__ import annotations

import logging
import math
import re
from pathlib import PurePosixPath

from .runtime import AdapterError, normalize_colab_account_id, normalize_start_policy

log = logging.getLogger(__name__)

NINFER_PROFILE_REQUIRED_GPU = {
    'l4_sm89': 'L4',
    'g4_sm120a': 'G4',
}


def validate_ninfer_gpu_compatibility(cfg: dict, target_gpus: list[str], *, gpu_strategy: str = 'single') -> list[str]:
    """Verify selected GPU(s) match NInfer compiled architecture (sm_89=L4, sm_120a=G4)."""
    engine = str((cfg or {}).get('engine') or 'llama_cpp').strip().lower()
    if engine != 'ninfer':
        return list(target_gpus)
    profile = str((cfg or {}).get('ninfer_profile') or 'l4_sm89').strip().lower()
    required = NINFER_PROFILE_REQUIRED_GPU.get(profile)
    if not required:
        raise AdapterError(f'未知的 NInfer 架构配置：{profile}')
    normalized = [str(g or '').strip().upper() for g in (target_gpus or []) if g]
    matched = [g for g in normalized if g == required]
    if not matched:
        chosen = ', '.join(normalized) or str((cfg or {}).get('gpu') or '')
        raise AdapterError(
            f'NInfer ({profile}) 仅兼容 {required} 架构，当前目标 GPU（{chosen}）不匹配；'
            f'请改用 {required} 或切换为 llama.cpp 预设'
        )
    if gpu_strategy == 'single' and normalized[0] != required:
        raise AdapterError(
            f'NInfer ({profile}) 仅兼容 {required} 架构，无法在 {normalized[0]} 上运行；'
            f'请改用 {required} 或切换为 llama.cpp 预设'
        )
    return matched


LLM_PRESETS = [
    {
        'id': 'qwen4-35b-a3b-l4-ninfer',
        'group': 'qwen4-ninfer',
        'engine': 'ninfer',
        'ninfer_profile': 'l4_sm89',
        'label': 'Qwen4-35B-A3B 无审核 · L4 256K 性价比版（NInfer Heretic V2 IQ4_XS · ~147 tok/s）',
        'repo_id': 'SPK1337/Qwen4-35B-A3B-Uncensored-Unsloth-NInfer-v3',
        'filename': 'Qwen4-35B-A3B-Heretic-V2-UD-IQ4_XS-MTP1207-Q5_K-DFlash2-Q8_0-Vision.ninfer',
        'aux_filename': 'Qwen4-Engram-IQ4_NL.ninfer',
        'mmproj_filename': None,
        'model_alias': 'qwen4-35b-a3b-uncensored',
        'size_gb': 21.96,
        'aux_gb': 11.52,
        'mmproj_gb': 0.0,
        'vram_estimate_gb': 19.3,
        'ram_estimate_gb': 40.0,
        'recommended_gpu': 'L4',
        'default_ctx_size': 262144,
        'default_kv_cache_type': 'int8',
        'default_parallel': 2,
        'default_enable_thinking': True,
        'default_enable_vision': True,
        'expected_sha256': '93d0d106209dfe75c1b66d57847b02f89b969dfadfc3c12b2d531ff5a60b9f76',
        'aux_sha256': 'a1cdbf066b838fa3c9a83f2687ecac22bb14d3c242590c29616a804a15ee8aaf',
        'uncensored': True,
        'notes': 'dsh 线上 L4 验证方案（2.73 CU/h）：预编译 NInfer sm_89 + 宿主锁页专家 + RAM Engram + DFlash2 + Vision Overlay，实测 ~147 tok/s，2×256K',
    },
    {
        'id': 'qwen4-35b-a3b-l4-ninfer-iq3s',
        'group': 'qwen4-ninfer',
        'engine': 'ninfer',
        'ninfer_profile': 'l4_sm89',
        'label': 'Qwen4-35B-A3B 无审核 · L4 256K 省内存版（NInfer Heretic V2 IQ3_S）',
        'repo_id': 'SPK1337/Qwen4-35B-A3B-Uncensored-Unsloth-NInfer-v3',
        'filename': 'Qwen4-Heretic-V2-IQ3_S-Vision-MTP-DFlash2-Q8_0.ninfer',
        'aux_filename': 'Qwen4-Engram-IQ4_NL.ninfer',
        'mmproj_filename': None,
        'model_alias': 'qwen4-35b-a3b-uncensored',
        'size_gb': 19.73,
        'aux_gb': 11.52,
        'mmproj_gb': 0.0,
        'vram_estimate_gb': 17.5,
        'ram_estimate_gb': 38.0,
        'recommended_gpu': 'L4',
        'default_ctx_size': 262144,
        'default_kv_cache_type': 'int8',
        'default_parallel': 2,
        'default_enable_thinking': True,
        'default_enable_vision': True,
        'expected_sha256': '05409521acb48237adb7788d15f10ea6cbb562fc26fcf7cb36b13cd2ff5db4a7',
        'aux_sha256': 'a1cdbf066b838fa3c9a83f2687ecac22bb14d3c242590c29616a804a15ee8aaf',
        'uncensored': True,
        'notes': 'L4 内存极端紧张时兜底版（IQ3_S 19.73 GB）',
    },
    {
        'id': 'qwen4-35b-a3b-g4-ninfer',
        'group': 'qwen4-ninfer',
        'engine': 'ninfer',
        'ninfer_profile': 'g4_sm120a',
        'label': 'Qwen4-35B-A3B 无审核 · G4 96GB 满血 512K 版（NInfer AllowA4 NVFP4 · ~432 tok/s）',
        'repo_id': 'Gabt123/Qwen4-35B-A3B-Heretic-NVFP4-NInfer-V3',
        'revision': 'AllowA4',
        'filename': 'qwen4_35b_a3b_heretic_allowA4.ninfer',
        'aux_filename': '',
        'mmproj_filename': None,
        'model_alias': 'qwen4-35b-a3b-uncensored',
        'size_gb': 33.7,
        'mmproj_gb': 0.0,
        'vram_estimate_gb': 45.0,
        'ram_estimate_gb': 20.0,
        'recommended_gpu': 'G4',
        'default_ctx_size': 524288,
        'default_kv_cache_type': 'nvfp4',
        'default_parallel': 12,
        'default_enable_thinking': True,
        'default_enable_vision': True,
        'uncensored': True,
        'notes': 'dsh 96GB Blackwell G4 满血方案：源码原生 sm_120a + AllowA4 NVFP4 + PLE 全驻显存 + DFlash2(K=7) + KV nvfp4/fp8/fp32，单路 ~432 tok/s，12×512K',
    },
    {
        'id': 'essay-humanizer-v2-4b-grpo-q8',
        'group': 'essay-humanizer',
        'engine': 'llama_cpp',
        'label': 'Essay Humanizer v2.0 · 4B GRPO Q8_0（论文/工科摘要去 AI 味 · 52/52 人工 · 8G/T4 可跑）',
        'repo_id': 'HiggsQi/essay-humanizer',
        'filename': 'v2.0/qwen3.5-4b-base-gguf/Qwen3.5-4B-Base.Q8_0.gguf',
        'mmproj_filename': None,
        'model_alias': 'essay-humanizer-v2-4b',
        'size_gb': 4.61,
        'mmproj_gb': 0.0,
        'recommended_gpu': 'T4',
        'default_ctx_size': 16384,
        'default_kv_cache_type': 'q8_0',
        'default_parallel': 4,
        'default_enable_thinking': False,
        'default_enable_vision': False,
        'uncensored': False,
        'notes': 'HiggsQi 开源 v2.0 满贯版（52/52 人工判定，0/52 硬指标触发），仅 4.61 GB，免费 T4 16GB / L4 秒起，内置议论文与 GB/T 6447 工科摘要一键去 AI 味模式',
    },
    {
        'id': 'essay-humanizer-v2-9b-grpo-q4',
        'group': 'essay-humanizer',
        'engine': 'llama_cpp',
        'label': 'Essay Humanizer v2.0 · 9B GRPO Q4_K_M（深度论文去 AI 味 · T4/L4 可跑）',
        'repo_id': 'HiggsQi/essay-humanizer',
        'filename': 'v2.0/qwen3.5-9b-base-gguf/Qwen3.5-9B-Base.Q4_K_M.gguf',
        'mmproj_filename': None,
        'model_alias': 'essay-humanizer-v2-9b',
        'size_gb': 5.83,
        'mmproj_gb': 0.0,
        'recommended_gpu': 'T4',
        'default_ctx_size': 16384,
        'default_kv_cache_type': 'q8_0',
        'default_parallel': 4,
        'default_enable_thinking': False,
        'default_enable_vision': False,
        'uncensored': False,
        'notes': 'HiggsQi 开源 v2.0 9B GRPO 版本，5.83 GB，更强学术词汇多样性，T4 16GB / L4 均轻松运行',
    },
    {
        'id': 'huihui-qwen3.8-27b-ud-q4-k-xl',
        'group': 'qwen3.8-gguf',
        'engine': 'llama_cpp',
        'label': 'Qwen3.8-27B 无审核 · Huihui UD-Q4_K_XL（推荐 L4）',
        'repo_id': 'huihui-ai/Huihui-Qwen3.8-27B-abliterated-GGUF',
        'filename': 'Huihui-Qwen3.8-27B-abliterated-UD-Q4_K_XL.gguf',
        'mmproj_filename': 'mmproj-model-bf16.gguf',
        'model_alias': 'qwen3.8-27b-uncensored',
        'size_gb': 16.2,
        'mmproj_gb': 0.87,
        'recommended_gpu': 'L4',
        'default_ctx_size': 32768,
        'uncensored': True,
        'notes': '高口碑通用去审核版，16.2 GB 适配 24 GB L4 留足 KV 缓存余量',
    },
    {
        'id': 'huihui-qwen3.8-27b-ud-dw-q4-k-m',
        'group': 'qwen3.8-gguf',
        'engine': 'llama_cpp',
        'label': 'Qwen3.8-27B 无审核 · Huihui UD-DW-Q4_K_M（省显存长上下文）',
        'repo_id': 'huihui-ai/Huihui-Qwen3.8-27B-abliterated-GGUF',
        'filename': 'Huihui-Qwen3.8-27B-abliterated-UD-DW-Q4_K_M.gguf',
        'mmproj_filename': 'mmproj-model-bf16.gguf',
        'model_alias': 'qwen3.8-27b-uncensored',
        'size_gb': 15.4,
        'mmproj_gb': 0.87,
        'recommended_gpu': 'L4',
        'default_ctx_size': 49152,
        'uncensored': True,
        'notes': '15.4 GB 动态加权 4-bit，L4 上可开更大上下文窗口',
    },
    {
        'id': 'heretic-qwen3.8-27b-q4-k-m',
        'group': 'qwen3.8-gguf',
        'engine': 'llama_cpp',
        'label': 'Qwen3.8-27B 无审核 · Heretic Q4_K_M（低损伤正交去拒绝）',
        'repo_id': '0bserverx/Qwen3.8-27B-Heretic-Abliterated-Uncensored-GGUF',
        'filename': 'Qwen3.8-27B-Heretic-Q4_K_M.gguf',
        'mmproj_filename': None,
        'model_alias': 'qwen3.8-27b-heretic',
        'size_gb': 15.4,
        'mmproj_gb': 0.0,
        'recommended_gpu': 'L4',
        'default_ctx_size': 32768,
        'uncensored': True,
        'notes': 'Heretic SVD 引导正交去拒绝，保留原生推理与编程能力',
    },
    {
        'id': 'hauhaucs-qwen3.8-27b-aggressive-q4-k-p',
        'group': 'qwen3.8-gguf',
        'engine': 'llama_cpp',
        'label': 'Qwen3.8-27B 无审核 · HauhauCS Aggressive Q4_K_P',
        'repo_id': 'HauhauCS/Qwen3.8-27B-Uncensored-HauhauCS-Aggressive-MTP-GGUF',
        'filename': 'Qwen3.8-27B-Uncensored-HauhauCS-Aggressive-Q4_K_P.gguf',
        'mmproj_filename': 'mmproj-Qwen3.8-27B-Uncensored-HauhauCS-Aggressive-BF16.gguf',
        'model_alias': 'qwen3.8-27b-aggressive',
        'size_gb': 16.7,
        'mmproj_gb': 0.87,
        'recommended_gpu': 'L4',
        'default_ctx_size': 32768,
        'uncensored': True,
        'notes': '激进去拒绝版本，几乎零拒答，支持视觉多模态',
    },
    {
        'id': 'huihui-qwen3.8-27b-ud-q5-k-xl',
        'group': 'qwen3.8-gguf',
        'engine': 'llama_cpp',
        'label': 'Qwen3.8-27B 无审核 · Huihui UD-Q5_K_XL（需 A100 / G4 / H100）',
        'repo_id': 'huihui-ai/Huihui-Qwen3.8-27B-abliterated-GGUF',
        'filename': 'Huihui-Qwen3.8-27B-abliterated-UD-Q5_K_XL.gguf',
        'mmproj_filename': 'mmproj-model-bf16.gguf',
        'model_alias': 'qwen3.8-27b-uncensored-q5',
        'size_gb': 19.3,
        'mmproj_gb': 0.87,
        'recommended_gpu': 'A100',
        'default_ctx_size': 65536,
        'uncensored': True,
        'notes': '5-bit 高精度无审核版，24 GB L4 显存较紧，建议 40 GB+ 显卡',
    },
    {
        'id': 'huihui-qwen3.8-27b-q8-0',
        'group': 'qwen3.8-gguf',
        'engine': 'llama_cpp',
        'label': 'Qwen3.8-27B 无审核 · Huihui Q8_0（需 A100 / G4 / H100）',
        'repo_id': 'huihui-ai/Huihui-Qwen3.8-27B-abliterated-GGUF',
        'filename': 'Huihui-Qwen3.8-27B-abliterated-Q8_0.gguf',
        'mmproj_filename': 'mmproj-model-bf16.gguf',
        'model_alias': 'qwen3.8-27b-uncensored-q8',
        'size_gb': 27.1,
        'mmproj_gb': 0.87,
        'recommended_gpu': 'A100',
        'default_ctx_size': 65536,
        'uncensored': True,
        'notes': '8-bit 近无损质量，权重即超 27 GB，需 40 GB+ 显卡',
    },
    {
        'id': 'unsloth-qwen3.8-27b-ud-q4-k-xl',
        'group': 'qwen3.8-gguf',
        'engine': 'llama_cpp',
        'label': 'Qwen3.8-27B 官方原版 · Unsloth UD-Q4_K_XL（对照用）',
        'repo_id': 'unsloth/Qwen3.8-27B-GGUF',
        'filename': 'Qwen3.8-27B-UD-Q4_K_XL.gguf',
        'mmproj_filename': 'mmproj-BF16.gguf',
        'model_alias': 'qwen3.8-27b',
        'size_gb': 16.5,
        'mmproj_gb': 0.87,
        'recommended_gpu': 'L4',
        'default_ctx_size': 32768,
        'uncensored': False,
        'notes': 'Unsloth Dynamic 2.0 原版量化对照',
    },
]

_PRESET_MAP = {p['id']: p for p in LLM_PRESETS}

DEFAULT_LLM_CONFIG = {
    'preset_id': 'huihui-qwen3.8-27b-ud-q4-k-xl',
    'engine': 'llama_cpp',
    'ninfer_profile': 'l4_sm89',
    'repo_id': 'huihui-ai/Huihui-Qwen3.8-27B-abliterated-GGUF',
    'revision': '',
    'filename': 'Huihui-Qwen3.8-27B-abliterated-UD-Q4_K_XL.gguf',
    'aux_filename': '',
    'mmproj_filename': 'mmproj-model-bf16.gguf',
    'model_alias': 'qwen3.8-27b-uncensored',
    'gpu': 'L4',
    'mode': 'temporary',
    'idle_minutes': 60,
    'ctx_size': 32768,
    'kv_cache_type': 'q8_0',
    'parallel': 2,
    'gpu_layers': 999,
    'enable_thinking': True,
    'enable_vision': False,
    'high_ram': False,
    'use_drive_cache': True,
    'hf_endpoint': '',
    'expert_cache_mib': 11500,
    'host_cache_mib': 4096,
    'kv_resident': 32768,
    'draft_tokens': 6,
    'frp_enabled': False,
    'frp_server_addr': '',
    'frp_server_port': 7000,
    'frp_remote_port': 7029,
    'frp_token': '',
    'hf_token': '',
    'account_id': '',
    'gpu_strategy': 'single',
    'fallback_gpus': ['L4', 'A100', 'H100', 'G4'],
    'min_vram_gb': 24,
    'auto_retry': False,
    'max_retries': 20,
    'retry_interval': 30,
}

REPO_ID_RE = re.compile(r'^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$')


def validate_hf_repo_id(repo_id: str) -> str:
    value = str(repo_id or '').strip()
    if not value or '..' in value or not REPO_ID_RE.fullmatch(value):
        raise ValueError(f'无效的 Hugging Face 仓库名：{repo_id}')
    return value


def validate_safe_relpath(filename: str) -> str:
    raw = str(filename or '').strip()
    if not raw or raw.startswith(('/', '\\')) or '\\' in raw:
        raise ValueError(f'无效的模型文件名：{filename}')
    if any(ord(ch) < 32 for ch in raw):
        raise ValueError(f'模型文件名包含非法字符：{filename}')
    parts = [p for p in raw.split('/') if p != '']
    if not parts or any(p in {'.', '..'} for p in parts):
        raise ValueError(f'模型文件名不能包含路径穿越：{filename}')
    return '/'.join(parts)


def normalize_llm_config(patch: dict | None = None, base: dict | None = None) -> dict:
    merged = dict(DEFAULT_LLM_CONFIG)
    if isinstance(base, dict):
        for k in DEFAULT_LLM_CONFIG:
            if k in base and base[k] is not None:
                merged[k] = base[k]

    p = patch if isinstance(patch, dict) else {}
    preset_id = str(p.get('preset_id', merged['preset_id']) or 'custom').strip()
    if preset_id != 'custom':
        preset = _PRESET_MAP.get(preset_id)
        if not preset:
            raise ValueError(f'未知的模型预设：{preset_id}')
        merged['preset_id'] = preset_id
        preset_changed = (p.get('preset_id') is not None and p.get('preset_id') != (base or {}).get('preset_id'))
        if preset_changed or not merged.get('repo_id'):
            merged['repo_id'] = preset['repo_id']
        if preset_changed or not merged.get('filename'):
            merged['filename'] = preset['filename']
        if preset_changed or 'mmproj_filename' not in (base or {}):
            merged['mmproj_filename'] = preset.get('mmproj_filename') or ''
        if preset_changed or 'aux_filename' not in (base or {}):
            merged['aux_filename'] = preset.get('aux_filename') or ''
        if preset_changed or 'revision' not in (base or {}):
            merged['revision'] = preset.get('revision') or ''
        if preset_changed or not merged.get('model_alias'):
            merged['model_alias'] = preset['model_alias']
        if preset_changed and 'engine' not in p:
            merged['engine'] = preset.get('engine', 'llama_cpp')
        if preset_changed and 'ninfer_profile' not in p and preset.get('ninfer_profile'):
            merged['ninfer_profile'] = preset['ninfer_profile']
        if preset_changed and 'ctx_size' not in p:
            merged['ctx_size'] = preset.get('default_ctx_size', 32768)
        if preset_changed and 'kv_cache_type' not in p:
            if preset.get('default_kv_cache_type'):
                merged['kv_cache_type'] = preset['default_kv_cache_type']
            elif merged.get('engine') == 'llama_cpp' and merged.get('kv_cache_type') not in {'f16', 'q8_0', 'q4_0'}:
                merged['kv_cache_type'] = 'q8_0'
        if preset_changed and 'parallel' not in p and preset.get('default_parallel'):
            merged['parallel'] = preset['default_parallel']
        if preset_changed and 'enable_thinking' not in p and 'default_enable_thinking' in preset:
            merged['enable_thinking'] = bool(preset['default_enable_thinking'])
        if preset_changed and 'enable_vision' not in p and 'default_enable_vision' in preset:
            merged['enable_vision'] = bool(preset['default_enable_vision'])
        if preset_changed and 'gpu' not in p and preset.get('recommended_gpu'):
            merged['gpu'] = preset['recommended_gpu']
    else:
        merged['preset_id'] = 'custom'

    for str_key in (
        'engine', 'ninfer_profile', 'repo_id', 'revision', 'filename', 'aux_filename',
        'mmproj_filename', 'model_alias', 'gpu', 'mode', 'kv_cache_type', 'account_id',
        'hf_endpoint', 'frp_server_addr',
    ):
        if str_key in p and p[str_key] is not None:
            merged[str_key] = str(p[str_key]).strip()

    for secret_key in ('hf_token', 'frp_token'):
        if secret_key in p and p[secret_key] is not None:
            tok = str(p[secret_key]).strip()
            if tok != '__KEEP__':
                merged[secret_key] = tok

    engine = str(merged.get('engine') or 'llama_cpp').strip().lower()
    if engine not in {'llama_cpp', 'ninfer'}:
        raise ValueError('engine 仅支持 llama_cpp 或 ninfer')
    merged['engine'] = engine

    ninfer_profile = str(merged.get('ninfer_profile') or 'l4_sm89').strip().lower()
    if ninfer_profile not in {'l4_sm89', 'g4_sm120a'}:
        raise ValueError('ninfer_profile 仅支持 l4_sm89 或 g4_sm120a')
    merged['ninfer_profile'] = ninfer_profile

    merged['repo_id'] = validate_hf_repo_id(merged['repo_id'])
    merged['filename'] = validate_safe_relpath(merged['filename'])
    if (
        merged['repo_id'] == 'SPK1337/Qwen4-35B-A3B-Uncensored-Unsloth-NInfer-v3'
        and merged['filename'] == 'Qwen4-Heretic-V2-IQ4_XS-Vision-MTP-DFlash2-Q8_0.ninfer'
    ):
        merged['filename'] = 'Qwen4-35B-A3B-Heretic-V2-UD-IQ4_XS-MTP1207-Q5_K-DFlash2-Q8_0-Vision.ninfer'
    for opt_rel in ('mmproj_filename', 'aux_filename'):
        if merged.get(opt_rel):
            merged[opt_rel] = validate_safe_relpath(merged[opt_rel])
        else:
            merged[opt_rel] = ''

    rev = str(merged.get('revision') or '').strip()
    if rev and ('..' in rev or '/' in rev or '\\' in rev or any(ord(c) < 32 for c in rev)):
        raise ValueError('revision 包含非法字符')
    merged['revision'] = rev

    hf_ep = str(merged.get('hf_endpoint') or '').strip().rstrip('/')
    if hf_ep and hf_ep not in {'https://huggingface.co', 'https://hf-mirror.com'}:
        raise ValueError('hf_endpoint 仅支持 https://huggingface.co 或 https://hf-mirror.com')
    merged['hf_endpoint'] = hf_ep

    merged['model_alias'] = str(merged.get('model_alias') or 'qwen3.8-27b-uncensored').strip() or 'qwen3.8-27b-uncensored'
    merged['gpu'] = str(merged.get('gpu') or 'L4').strip().upper() or 'L4'
    mode = str(merged.get('mode') or 'temporary').strip().lower()
    if mode not in {'temporary', 'persistent'}:
        raise ValueError('mode 仅支持 temporary 或 persistent')
    merged['mode'] = mode

    try:
        idle_min = float(p.get('idle_minutes', merged['idle_minutes']))
    except (TypeError, ValueError) as exc:
        raise ValueError('idle_minutes 须为正数') from exc
    if not math.isfinite(idle_min) or idle_min < 1 or idle_min > 1440:
        raise ValueError('idle_minutes 须在 1 到 1440 分钟之间')
    merged['idle_minutes'] = int(idle_min) if idle_min.is_integer() else round(idle_min, 1)

    try:
        ctx_size = int(p.get('ctx_size', merged['ctx_size']))
    except (TypeError, ValueError) as exc:
        raise ValueError('ctx_size 须为整数') from exc
    if ctx_size < 1024 or ctx_size > 524288:
        raise ValueError('ctx_size 须在 1024 到 524288 之间')
    merged['ctx_size'] = ctx_size

    kv_type = str(merged.get('kv_cache_type') or 'q8_0').strip().lower()
    if kv_type not in {'f16', 'q8_0', 'q4_0', 'int8', 'fp8', 'nvfp4'}:
        raise ValueError('kv_cache_type 仅支持 f16、q8_0、q4_0、int8、fp8 或 nvfp4')
    merged['kv_cache_type'] = kv_type

    try:
        parallel = int(p.get('parallel', merged['parallel']))
    except (TypeError, ValueError) as exc:
        raise ValueError('parallel 须为整数') from exc
    if parallel < 1 or parallel > 16:
        raise ValueError('parallel 须在 1 到 16 之间')
    merged['parallel'] = parallel

    try:
        gpu_layers = int(p.get('gpu_layers', merged['gpu_layers']))
    except (TypeError, ValueError) as exc:
        raise ValueError('gpu_layers 须为整数') from exc
    if gpu_layers < 0 or gpu_layers > 999:
        raise ValueError('gpu_layers 须在 0 到 999 之间')
    merged['gpu_layers'] = gpu_layers

    for int_key, lo, hi, default_val in (
        ('expert_cache_mib', 0, 96000, 11500),
        ('host_cache_mib', 512, 65536, 4096),
        ('kv_resident', 0, 524288, 32768),
        ('draft_tokens', 1, 16, 6),
        ('frp_server_port', 1, 65535, 7000),
        ('frp_remote_port', 1, 65535, 7029),
    ):
        try:
            v = int(p.get(int_key, merged.get(int_key, default_val)))
        except (TypeError, ValueError) as exc:
            raise ValueError(f'{int_key} 须为整数') from exc
        if v < lo or v > hi:
            raise ValueError(f'{int_key} 须在 {lo} 到 {hi} 之间')
        merged[int_key] = v

    for bool_key in ('enable_thinking', 'enable_vision', 'high_ram', 'use_drive_cache', 'frp_enabled'):
        if bool_key in p:
            merged[bool_key] = bool(p[bool_key])
        else:
            merged[bool_key] = bool(merged.get(bool_key, False))

    if merged.get('account_id'):
        merged['account_id'] = normalize_colab_account_id(merged['account_id'])

    policy = normalize_start_policy(
        merged['gpu'],
        gpu_strategy=p.get('gpu_strategy', merged.get('gpu_strategy', 'single')),
        fallback_gpus=p.get('fallback_gpus', merged.get('fallback_gpus')),
        min_vram_gb=p.get('min_vram_gb', merged.get('min_vram_gb', 24)),
        auto_retry=p.get('auto_retry', merged.get('auto_retry')),
        max_retries=p.get('max_retries', merged.get('max_retries')),
        retry_interval=p.get('retry_interval', merged.get('retry_interval')),
        min_retry_interval=0.0,
    )
    merged['gpu_strategy'] = policy['gpu_strategy']
    merged['fallback_gpus'] = policy['candidate_gpus']
    merged['min_vram_gb'] = policy['min_vram_gb']
    merged['auto_retry'] = bool(p.get('auto_retry', merged.get('auto_retry', False)))
    merged['max_retries'] = int(p.get('max_retries', merged.get('max_retries', 20)) or 20)
    merged['retry_interval'] = float(p.get('retry_interval', merged.get('retry_interval', 30)) or 30)
    return merged


def public_llm_config(cfg: dict) -> dict:
    out = {k: v for k, v in (cfg or {}).items() if k not in {'hf_token', 'frp_token'}}
    out['has_hf_token'] = bool(str((cfg or {}).get('hf_token') or '').strip())
    out['has_frp_token'] = bool(str((cfg or {}).get('frp_token') or '').strip())
    return out


async def build_llm_boot_config(cfg: dict, *, drive=None, models_provider=None) -> dict:
    engine = str(cfg.get('engine') or 'llama_cpp').strip().lower()
    preset = _PRESET_MAP.get(cfg.get('preset_id') or '') or {}
    boot_cfg = {
        'engine': engine,
        'ninfer_profile': cfg.get('ninfer_profile') or 'l4_sm89',
        'repo_id': cfg['repo_id'],
        'revision': cfg.get('revision') or None,
        'filename': cfg['filename'],
        'aux_filename': cfg.get('aux_filename') or None,
        'mmproj_filename': cfg.get('mmproj_filename') or None,
        'model_alias': cfg['model_alias'],
        'ctx_size': cfg['ctx_size'],
        'kv_cache_type': cfg['kv_cache_type'],
        'parallel': cfg['parallel'],
        'gpu_layers': cfg['gpu_layers'],
        'enable_thinking': cfg['enable_thinking'],
        'enable_vision': cfg['enable_vision'],
        'hf_token': cfg.get('hf_token') or None,
        'hf_endpoint': cfg.get('hf_endpoint') or None,
        'expert_cache_mib': cfg.get('expert_cache_mib', 11500),
        'host_cache_mib': cfg.get('host_cache_mib', 4096),
        'kv_resident': cfg.get('kv_resident', 32768),
        'draft_tokens': cfg.get('draft_tokens', 6),
        'expected_sha256': preset.get('expected_sha256') or None,
        'aux_sha256': preset.get('aux_sha256') or None,
        'frp_enabled': bool(cfg.get('frp_enabled')),
        'frp_server_addr': cfg.get('frp_server_addr') or None,
        'frp_server_port': cfg.get('frp_server_port', 7000),
        'frp_remote_port': cfg.get('frp_remote_port', 7029),
        'frp_token': cfg.get('frp_token') or None,
    }

    drive_obj = drive() if callable(drive) else drive
    if cfg.get('use_drive_cache', True) and drive_obj and drive_obj.is_configured() and callable(models_provider):
        try:
            rows = [r for r in (models_provider() or []) if isinstance(r, dict) and (r.get('drive_file_id') or r.get('file_id'))]
            by_name = {}
            for r in rows:
                fn = PurePosixPath(str(r.get('filename') or r.get('name') or '')).name
                if fn:
                    if fn not in by_name or r.get('kind') == 'llm':
                        by_name[fn] = r
            m_base = PurePosixPath(cfg['filename'].replace('\\', '/')).name
            mm_base = PurePosixPath(str(cfg.get('mmproj_filename') or '').replace('\\', '/')).name if cfg.get('mmproj_filename') else ''
            aux_base = PurePosixPath(str(cfg.get('aux_filename') or '').replace('\\', '/')).name if cfg.get('aux_filename') else ''

            m_row = by_name.get(m_base)
            mm_row = by_name.get(mm_base) if (mm_base and cfg.get('enable_vision')) else None
            aux_row = by_name.get(aux_base) if aux_base else None
            if m_row or mm_row or aux_row:
                boot_cfg['drive_token'] = await drive_obj.access_token()
                if m_row:
                    boot_cfg['drive_file_id'] = m_row.get('drive_file_id') or m_row.get('file_id')
                if mm_row:
                    boot_cfg['mmproj_drive_file_id'] = mm_row.get('drive_file_id') or mm_row.get('file_id')
                if aux_row:
                    boot_cfg['aux_drive_file_id'] = aux_row.get('drive_file_id') or aux_row.get('file_id')
        except Exception as exc:
            log.warning('Drive LLM cache lookup skipped: %s', exc)
    return boot_cfg
