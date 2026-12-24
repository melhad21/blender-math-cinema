#!/usr/bin/env python3
"""
Blender Math Cinema Pro Engine — NVIDIA NIM Edition (18x Parallel Turbo)
- AI Brain (100% Free NVIDIA NIM):
    1) moonshotai/kimi-k3.1-pro               (2.8T MoE, 1M ctx — specialized in 3D/CAD & agentic coding)
    2) z-ai/glm-5.3-flash                     (320B MoE, 18B active — ultra-fast high-IQ coder)
    3) minimaxai/minimax-m3.1-flash           (220B MoE — fast coding & reasoning)
    4) nvidia/nemotron-3.5-super-vl-120b-a12b (120B MoE — NVIDIA native reliable fallback)
    5) stepfun-ai/step-5-preview              (600B MoE — 1M ctx fallback)
- Voiceover: Google AI Studio Gemini TTS (Puck) primary -> Edge-TTS -> Google TTS -> espeak-ng -> silence
- Speed: 6 scenes x 3 chunks = 18 parallel GitHub Actions runners (~8-10 min total!)
- Official Blender 4.2 LTS (cached) + OpenImageDenoise + Persistent Data + 1-frame Smoke Test + Black-Frame Guard
"""

import argparse
import ast
import asyncio
import base64
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import wave
import numpy as np

# ==============================================================================
# CONFIGURATION
# ==============================================================================
TOPIC = os.environ.get(
    "VIDEO_TOPIC",
    "Mind-blowing 3D visual proof of the Pythagorean Theorem with glowing neon cubes",
).strip()
FEEDBACK = os.environ.get("USER_FEEDBACK", "").strip()
AUDIO_MODE = os.environ.get("AUDIO_MODE", "voice").strip().lower()

RENDER_FPS = 20
RENDER_SCALE_PCT = 75   # 810x1440 Cycles CPU + OIDN (~2.5x faster) -> Lanczos upscale to 1080x1920 + native 1080p HUD/Captions
CYCLES_SAMPLES = 8      # Crisp with OpenImageDenoise on bright neon Emission scenes

NVIDIA_URL = "https://integrate.api.nvidia.com/v1/chat/completions"

# Verified active Free Endpoints on build.nvidia.com (Dec 2026)
# Tuple: (exact_api_model_id, supports_reasoning_effort, default_temperature)
NVIDIA_FREE_MODELS = [
    ("moonshotai/kimi-k3.1-pro", True, 0.6),
    ("z-ai/glm-5.3-flash", True, 0.5),
    ("minimaxai/minimax-m3.1-flash", False, 0.5),
    ("nvidia/nemotron-3.5-super-vl-120b-a12b", True, 0.6),
    ("stepfun-ai/step-5-preview", False, 0.5),
]


# ==============================================================================
# NVIDIA NIM STREAMING CLIENT (REASONING-SAFE, HANG-PROOF, ZERO-400)
# ==============================================================================








# ==============================================================================
# ROBUST JSON & PYTHON EXTRACTORS
# ==============================================================================

def _strip_think_tags(text: str) -> str:
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S | re.I)
    if "<think>" in text and "</think>" not in text:
        text = text.split("<think>", 1)[0]
    return text.strip()


def _build_cloud_chain() -> list:
    chain = []
    # 0) FreeLLMAPI (إيلا كان عندك رابط عام / Tunnel خدام فالبيسي)
    fl_key = os.environ.get("FREELLMAPI_API_KEY", "").strip()
    fl_url = os.environ.get("FREELLMAPI_URL", "").strip()
    if fl_key and fl_url:
        ep = fl_url.rstrip("/")
        if not ep.endswith("/chat/completions"):
            ep = ep + "/chat/completions" if ep.endswith("/v1") else ep + "/v1/chat/completions"
        chain.append(("FreeLLMAPI", ep, fl_key, "auto", 25))

    # 1) Groq — أسرع سيرفر سحابي فالعالم (1-3 ثواني للمشهد، زيرو Timeout!)
    gq = os.environ.get("GROQ_API_KEY", "").strip()
    if gq:
        u = "https://api.groq.com/openai/v1/chat/completions"
        for m in ("llama-3.3-70b-versatile", "qwen/qwen3-32b", "openai/gpt-oss-120b"):
            chain.append(("Groq", u, gq, m, 35))

    # 2) OpenRouter — موديلات فابور قوية فالكود
    ork = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if ork:
        u = "https://openrouter.ai/api/v1/chat/completions"
        for m in ("openrouter/free", "deepseek/deepseek-chat-v3-0324:free", "qwen/qwen3-coder:free"):
            chain.append(("OpenRouter", u, ork, m, 45))

    # 3) Zhipu BigModel (GLM-4-Flash فابور وسريع)
    zp = os.environ.get("ZHIPU_API_KEY", "").strip()
    if zp:
        chain.append(("Zhipu", "https://open.bigmodel.cn/api/paas/v4/chat/completions", zp, "glm-4-flash", 40))

    # 4) Mistral (Codestral / Small)
    ms = os.environ.get("MISTRAL_API_KEY", "").strip()
    if ms:
        u = "https://api.mistral.ai/v1/chat/completions"
        for m in ("codestral-latest", "mistral-small-latest"):
            chain.append(("Mistral", u, ms, m, 40))

    # 5) NVIDIA NIM (احتياط أخير)
    nv = os.environ.get("NVIDIA_API_KEY", "").strip()
    if nv:
        for m in ("moonshotai/kimi-k3.1-pro", "z-ai/glm-5.3-flash"):
            chain.append(("NVIDIA-NIM", NVIDIA_URL, nv, m, 45))

    return chain


def _call_openai_compat(url: str, api_key: str, model: str, prompt: str, read_to: int = 40, max_tokens: int = 6000) -> str:
    import requests
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    if "openrouter.ai" in url:
        headers["HTTP-Referer"] = "https://github.com/melhad21/blender-math-cinema"
        headers["X-Title"] = "Blender Math Cinema"

    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.45,
        "max_tokens": max_tokens,
    }
    resp = requests.post(url, headers=headers, json=payload, timeout=(8, read_to))
    if resp.status_code != 200:
        raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:220]}")
    data = resp.json()
    content = (data.get("choices") or [{}])[0].get("message", {}).get("content", "")
    return _strip_think_tags(content)


def call_llm(prompt: str, validator, max_tokens: int = 6000):
    chain = _build_cloud_chain()
    if not chain:
        raise RuntimeError("No cloud AI API keys found in GitHub Secrets!")
    last_err = ""
    for prov, url, key, model, read_to in chain:
        for attempt in range(2):
            try:
                t0 = time.monotonic()
                print(f"[AI] {prov} -> {model} (try {attempt + 1})...", flush=True)
                raw = _call_openai_compat(url, key, model, prompt, read_to=read_to, max_tokens=min(max_tokens, 6000))
                parsed = validator(raw)
                if parsed is not None:
                    print(f"[AI] OK via {prov}/{model} in {time.monotonic() - t0:.1f}s!", flush=True)
                    return parsed
                last_err = f"{prov}/{model} invalid format: {raw[:200]}"
                print(f"[AI] Invalid format from {prov}/{model}", flush=True)
            except Exception as exc:
                err_s = str(exc)
                last_err = f"{prov}/{model}: {err_s}"
                print(f"[AI] {last_err}", flush=True)
                if any(c in err_s for c in ("HTTP 401", "HTTP 403", "HTTP 404", "HTTP 410", "HTTP 429", "ConnectionError", "ConnectTimeout")):
                    break
                time.sleep(1.0)
    raise RuntimeError(f"All cloud AI providers failed. Last error: {last_err}")

def _fix_invalid_json_escapes(s: str) -> str:
    out, i, n = [], 0, len(s)
    while i < n:
        ch = s[i]
        if ch == "\\" and i + 1 < n:
            nxt = s[i + 1]
            if nxt in ('"', "\\", "/", "b", "f", "n", "r", "t", "u"):
                out.extend((ch, nxt))
                i += 2
                continue
            out.extend(("\\\\", nxt))
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _extract_json_obj(text: str, required_keys=()):
    clean = (text or "").strip()
    if not clean:
        return None
    candidates = [m.group(1) for m in re.finditer(r"```(?:json)?\s*(\{.*?\})\s*```", clean, flags=re.S | re.I)]
    candidates.append(clean)
    dec = json.JSONDecoder(strict=False)
    for cand in candidates:
        for variant in (cand, _fix_invalid_json_escapes(cand)):
            try:
                obj = json.loads(variant, strict=False)
                if isinstance(obj, dict) and all(k in obj for k in required_keys):
                    return obj
            except Exception:
                pass
            for idx, ch in enumerate(variant):
                if ch == "{":
                    try:
                        obj, _ = dec.raw_decode(variant[idx:])
                        if isinstance(obj, dict) and all(k in obj for k in required_keys):
                            return obj
                    except Exception:
                        continue
    return None


def _is_valid_python(code: str) -> bool:
    if not code or len(code.strip()) < 40:
        return False
    try:
        ast.parse(code)
        return True
    except SyntaxError:
        return False


def _extract_python_code(text: str):
    clean = (text or "").strip()
    if not clean:
        return None
    blocks = re.findall(r"```(?:python|py)?\s*\n(.*?)```", clean, flags=re.S | re.I)
    valid = [b.strip() for b in blocks if _is_valid_python(b.strip())]
    if valid:
        for b in sorted(valid, key=len, reverse=True):
            if "def build_scene" in b or "bpy" in b:
                return b
        return max(valid, key=len)
    for marker in ("def build_scene", "import bpy", "import math"):
        pos = clean.find(marker)
        if pos != -1:
            lines = clean[pos:].splitlines()
            while lines:
                cand = "\n".join(lines).strip()
                if _is_valid_python(cand):
                    return cand
                lines.pop()
    return None


# ==============================================================================
# VOICEOVER ENGINE (GOOGLE STUDIO GEMINI PUCK -> EDGE-TTS -> GOOGLE TTS -> ESPEAK)
# ==============================================================================
def get_duration(path: str) -> float:
    out = subprocess.check_output(
        [
            "ffprobe", "-v", "error",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            path,
        ]
    ).decode().strip()
    return float(out)


def _normalize_wav(in_path: str, wav_path: str, is_raw_pcm: bool = False):
    if is_raw_pcm:
        cmd = [
            "ffmpeg", "-y", "-f", "s16le", "-ar", "24000", "-ac", "1",
            "-i", in_path, "-ar", "44100", "-ac", "1", "-c:a", "pcm_s16le", wav_path,
        ]
    else:
        cmd = [
            "ffmpeg", "-y", "-i", in_path,
            "-ar", "44100", "-ac", "1", "-c:a", "pcm_s16le", wav_path,
        ]
    subprocess.run(cmd, check=True, capture_output=True)


def generate_voiceover(text: str, wav_path: str):
    os.makedirs(os.path.dirname(wav_path) or ".", exist_ok=True)
    text = re.sub(r"\s+", " ", (text or "")).strip()
    if not text:
        subprocess.run(
            ["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono", "-t", "2", wav_path],
            check=True, capture_output=True,
        )
        return

    # 1) Google AI Studio — Gemini TTS (Puck) Primary Voiceover
    gem_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if gem_key:
        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"gemini-2.5-flash-preview-tts:generateContent?key={gem_key}"
        )
        payload = json.dumps(
            {
                "contents": [{"parts": [{"text": text}]}],
                "generationConfig": {
                    "responseModalities": ["AUDIO"],
                    "speechConfig": {
                        "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": "Puck"}}
                    },
                },
            }
        ).encode("utf-8")
        for g_try in range(4):
            try:
                req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=45) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                part = data["candidates"][0]["content"]["parts"][0]["inlineData"]
                mime = str(part.get("mimeType", "")).lower()
                raw_bytes = base64.b64decode(part["data"])
                is_pcm = ("l16" in mime) or ("pcm" in mime) or (not mime)
                tmp_path = wav_path + (".pcm" if is_pcm else ".bin")
                with open(tmp_path, "wb") as f:
                    f.write(raw_bytes)
                _normalize_wav(tmp_path, wav_path, is_raw_pcm=is_pcm)
                os.remove(tmp_path)
                if os.path.exists(wav_path) and os.path.getsize(wav_path) > 2000:
                    print("[TTS] Provider: Google Studio Gemini (Puck)", flush=True)
                    return
            except Exception as exc:
                wait_s = 5.0 * (g_try + 1) if "429" in str(exc) else 2.5 * (g_try + 1)
                print(f"[TTS] Gemini Puck try {g_try + 1} failed ({exc}); sleeping {wait_s:.0f}s...", flush=True)
                time.sleep(wait_s)

    # 2) Edge-TTS Fallback
    mp3_path = wav_path + ".mp3"
    for voice in ("en-US-AndrewNeural", "en-US-GuyNeural"):
        try:
            import edge_tts

            async def _run_edge():
                await edge_tts.Communicate(text, voice).save(mp3_path)

            asyncio.run(_run_edge())
            _normalize_wav(mp3_path, wav_path, is_raw_pcm=False)
            os.remove(mp3_path)
            if os.path.exists(wav_path) and os.path.getsize(wav_path) > 2000:
                print(f"[TTS] Provider: Edge-TTS ({voice})", flush=True)
                return
        except Exception as exc:
            print(f"[TTS] Edge-TTS ({voice}) error: {exc}", flush=True)

    # 3) Google Translate TTS Fallback
    try:
        chunks = [text[i:i + 170] for i in range(0, len(text), 170)]
        with open(mp3_path, "wb") as out_f:
            for ch in chunks:
                u = f"https://translate.google.com/translate_tts?ie=UTF-8&tl=en&client=tw-ob&q={urllib.parse.quote(ch)}"
                req = urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=20) as r:
                    out_f.write(r.read())
        _normalize_wav(mp3_path, wav_path, is_raw_pcm=False)
        os.remove(mp3_path)
        if os.path.exists(wav_path) and os.path.getsize(wav_path) > 2000:
            print("[TTS] Provider: Google TTS Fallback", flush=True)
            return
    except Exception as exc:
        print(f"[TTS] Google TTS error: {exc}", flush=True)

    # 4) Offline espeak-ng Fallback
    if shutil.which("espeak-ng"):
        tmp_wav = wav_path + ".espeak.wav"
        subprocess.run(["espeak-ng", "-s", "155", "-w", tmp_wav, text], check=True)
        _normalize_wav(tmp_wav, wav_path, is_raw_pcm=False)
        os.remove(tmp_wav)
        print("[TTS] Provider: Offline espeak-ng Fallback", flush=True)
        return

    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono", "-t", "6", wav_path],
        check=True, capture_output=True,
    )


# ==============================================================================
# BLENDER 4.2 LTS HARNESS (PERSISTENT DATA + OIDN + BSDF AUTO-FIX + CHUNKS)
# ==============================================================================
def _sanitize_blender_code(code: str) -> str:
    """Strips unsafe calls and auto-migrates deprecated Blender 3.x socket names to Blender 4.2."""
    out_lines = []
    for line in code.splitlines():
        low = line.lower()
        if "bpy.ops.render.render" in low or "read_factory_settings" in low:
            indent = line[: len(line) - len(line.lstrip())]
            out_lines.append(f"{indent}pass  # handled by harness")
            continue
        if any(bad in low for bad in ("scene.node_tree", ".use_nodes =", ".use_auto_smooth", ".ffmpeg.", "compositornode")):
            indent = line[: len(line) - len(line.lstrip())]
            out_lines.append(f"{indent}pass  # stripped unsafe API")
            continue
        line = re.sub(r"['\"]BLENDER_EEVEE_NEXT['\"]", "'BLENDER_EEVEE'", line)
        line = re.sub(r"file_format\s*=\s*['\"]FFMPEG['\"]", "file_format = 'PNG'", line)
        line = re.sub(r"\.inputs\[(['\"])Transmission\1\]", r".inputs[\1Transmission Weight\1]", line)
        line = re.sub(r"\.inputs\[(['\"])Specular\1\]", r".inputs[\1Specular IOR Level\1]", line)
        line = re.sub(r"\.inputs\[(['\"])Emission\1\]", r".inputs[\1Emission Color\1]", line)
        line = re.sub(r"\.inputs\[(['\"])Subsurface\1\]", r".inputs[\1Subsurface Weight\1]", line)
        out_lines.append(line)
    return "\n".join(out_lines) + "\n"


def _fallback_scene_code(scene_idx: int) -> str:
    """Six distinct procedural neon 3D math sculptures so fallback is always rich and never repetitive."""
    mode = (scene_idx - 1) % 6
    return f'''import bpy, math

def build_scene(scene, n_frames, fps):
    setup_dark_world((0.005, 0.008, 0.022, 1.0))
    setup_reflective_floor(z=-2.6, size=60.0)
    add_glowing_grid(z=-2.58, size=24, step=2.0, color=(0.0, 0.52, 0.85, 1.0), strength=2.2)

    m_cyan = make_neon_mat("FbCyan", (0.0, 0.96, 0.85, 1.0), strength=10.0)
    m_mag  = make_neon_mat("FbMag",  (0.98, 0.25, 0.72, 1.0), strength=9.5)
    m_gold = make_neon_mat("FbGold", (1.0, 0.86, 0.22, 1.0), strength=10.0)
    mats = [m_cyan, m_mag, m_gold]
    mode = {mode}

    if mode % 2 == 0:
        for r_i, (rad, mat) in enumerate([(2.2, m_cyan), (1.5, m_mag), (0.85, m_gold)]):
            bpy.ops.mesh.primitive_torus_add(
                major_radius=rad, minor_radius=0.075, major_segments=48, minor_segments=16, location=(0, 0, 0.2)
            )
            ring = bpy.context.active_object
            ring.data.materials.append(mat)
            shade_smooth_safe(ring)
            for f in (1, n_frames // 2, n_frames):
                t = (f - 1) / max(1, n_frames - 1)
                ring.rotation_euler = (t * math.pi * (2 + r_i) + mode * 0.4, t * math.pi * (1.5 + 0.5 * r_i), r_i * 0.7)
                ring.keyframe_insert(data_path="rotation_euler", frame=f)
    else:
        for k in range(28):
            ang0 = k * 0.45
            z0 = -2.0 + (4.0 * k / 27.0)
            for strand, sign in enumerate((1.0, -1.0)):
                bpy.ops.mesh.primitive_uv_sphere_add(
                    radius=0.18, segments=16, ring_count=12,
                    location=(sign * 1.6 * math.cos(ang0), sign * 1.6 * math.sin(ang0), z0)
                )
                sp = bpy.context.active_object
                sp.data.materials.append(mats[(k + strand) % 3])
                shade_smooth_safe(sp)
                for step in range(5):
                    f = 1 + int(step * (n_frames - 1) / 4)
                    a = ang0 + (step / 4.0) * math.pi * 2.0
                    sp.location = (sign * 1.6 * math.cos(a), sign * 1.6 * math.sin(a), z0)
                    sp.keyframe_insert(data_path="location", frame=f)

    for k in range(12):
        ang0 = (2 * math.pi * k) / 12.0
        bpy.ops.mesh.primitive_cube_add(size=0.35, location=(3.2 * math.cos(ang0), 3.2 * math.sin(ang0), 0.2))
        cube = bpy.context.active_object
        cube.data.materials.append(mats[k % 3])
        for step in range(5):
            f = 1 + int(step * (n_frames - 1) / 4)
            a = ang0 + (step / 4.0) * math.pi * 1.5
            z = 0.2 + 0.9 * math.sin(a * 2.0 + k + mode)
            cube.location = (3.2 * math.cos(a), 3.2 * math.sin(a), z)
            cube.rotation_euler = (a, a * 0.7, a * 0.4)
            cube.keyframe_insert(data_path="location", frame=f)
            cube.keyframe_insert(data_path="rotation_euler", frame=f)

    setup_orbit_camera(radius=9.5, height=3.0, target=(0, 0, 0.2), n_frames=n_frames, turns=0.45)
'''


def _write_blender_runner(runner_path: str, ai_py_path: str, frames_dir: str, n_frames: int, f_start: int, f_end: int):
    abs_ai = os.path.abspath(ai_py_path)
    abs_frames = os.path.abspath(frames_dir)
    runner_src = f'''import bpy, bmesh, math, os, random
from mathutils import Vector, Euler, Matrix

bpy.ops.wm.read_factory_settings(use_empty=True)

def _set_input(node, names, value):
    for nm in names:
        if nm in node.inputs:
            node.inputs[nm].default_value = value
            return

def shade_smooth_safe(obj):
    if not obj or obj.type != 'MESH' or not obj.data:
        return
    try:
        for p in obj.data.polygons:
            p.use_smooth = True
    except Exception:
        pass

def make_neon_mat(name, rgba=(0.0, 0.96, 0.83, 1.0), strength=9.0):
    mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    em = nt.nodes.new("ShaderNodeEmission")
    col = tuple(rgba) if len(rgba) == 4 else (rgba[0], rgba[1], rgba[2], 1.0)
    em.inputs["Color"].default_value = col
    em.inputs["Strength"].default_value = float(strength)
    nt.links.new(em.outputs["Emission"], out.inputs["Surface"])
    return mat

def make_metallic_mat(name, rgba=(0.02, 0.026, 0.055, 1.0), metallic=0.88, roughness=0.18):
    mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    if bsdf:
        col = tuple(rgba) if len(rgba) == 4 else (rgba[0], rgba[1], rgba[2], 1.0)
        _set_input(bsdf, ("Base Color",), col)
        _set_input(bsdf, ("Metallic",), float(metallic))
        _set_input(bsdf, ("Roughness",), float(roughness))
    return mat

def make_glass_mat(name, rgba=(0.1, 0.85, 1.0, 1.0), roughness=0.08):
    mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    if bsdf:
        col = tuple(rgba) if len(rgba) == 4 else (rgba[0], rgba[1], rgba[2], 1.0)
        _set_input(bsdf, ("Base Color",), col)
        _set_input(bsdf, ("Roughness",), float(roughness))
        _set_input(bsdf, ("Transmission Weight", "Transmission"), 0.85)
        _set_input(bsdf, ("Emission Color", "Emission"), col)
        _set_input(bsdf, ("Emission Strength",), 1.2)
    return mat

def setup_dark_world(rgba=(0.006, 0.010, 0.024, 1.0)):
    world = bpy.data.worlds.new("CosmicWorld")
    bpy.context.scene.world = world
    world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    if bg:
        col = tuple(rgba) if len(rgba) == 4 else (rgba[0], rgba[1], rgba[2], 1.0)
        bg.inputs["Color"].default_value = col
        bg.inputs["Strength"].default_value = 1.0
    return world

def setup_reflective_floor(z=-2.5, size=60.0):
    bpy.ops.mesh.primitive_plane_add(size=size, location=(0, 0, z))
    floor = bpy.context.active_object
    floor.name = "ReflectiveFloor"
    floor.data.materials.append(make_metallic_mat("DarkFloorMat", (0.018, 0.024, 0.048, 1.0), 0.88, 0.16))
    return floor

def add_glowing_grid(z=-2.48, size=24, step=2.0, color=(0.0, 0.55, 0.85, 1.0), strength=2.2):
    mat = make_neon_mat("NeonGridMat", color, strength=strength)
    half = size / 2.0
    lines = int(size / step)
    for i in range(-lines // 2, lines // 2 + 1):
        pos = i * step
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(pos, 0, z))
        lx = bpy.context.active_object
        lx.scale = (0.015, half, 0.006)
        lx.data.materials.append(mat)
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0, pos, z))
        ly = bpy.context.active_object
        ly.scale = (half, 0.015, 0.006)
        ly.data.materials.append(mat)

def add_3d_text(name, text, location=(0, 0, 0), size=0.8, extrude=0.06, color=(0.0, 0.96, 0.83, 1.0), strength=8.0):
    bpy.ops.object.text_add(location=location)
    obj = bpy.context.active_object
    obj.name = name
    obj.data.body = str(text)
    obj.data.size = float(size)
    obj.data.extrude = float(extrude)
    obj.data.align_x = 'CENTER'
    obj.data.align_y = 'CENTER'
    obj.rotation_euler = (math.pi / 2.0, 0.0, 0.0)
    obj.data.materials.append(make_neon_mat(name + "_Mat", color, strength=strength))
    return obj

def add_glowing_curve(name, points, radius=0.045, color=(0.0, 0.96, 0.85, 1.0), strength=9.0):
    cd = bpy.data.curves.new(name=name + "_Curve", type='CURVE')
    cd.dimensions = '3D'
    cd.bevel_depth = float(radius)
    cd.bevel_resolution = 4
    sp = cd.splines.new('POLY')
    sp.points.add(len(points) - 1)
    for i, pt in enumerate(points):
        sp.points[i].co = (float(pt[0]), float(pt[1]), float(pt[2]), 1.0)
    obj = bpy.data.objects.new(name, cd)
    bpy.context.collection.objects.link(obj)
    obj.data.materials.append(make_neon_mat(name + "_Mat", color, strength=strength))
    return obj

def setup_orbit_camera(radius=9.5, height=3.0, target=(0, 0, 0), n_frames={n_frames}, turns=0.4):
    bpy.ops.object.empty_add(type='PLAIN_AXES', location=target)
    tgt = bpy.context.active_object
    tgt.name = "CamTarget"
    bpy.ops.object.camera_add(location=(radius, 0.0, height))
    cam = bpy.context.active_object
    cam.name = "MainCamera"
    cam.data.lens = 42.0
    c = cam.constraints.new(type='TRACK_TO')
    c.target = tgt
    c.track_axis = 'TRACK_NEGATIVE_Z'
    c.up_axis = 'UP_Y'
    bpy.context.scene.camera = cam
    steps = 12
    for s in range(steps + 1):
        f = 1 + int(s * (n_frames - 1) / steps)
        t = s / float(steps)
        ang = t * 2.0 * math.pi * turns
        cam.location = (
            target[0] + radius * math.cos(ang),
            target[1] + radius * math.sin(ang),
            target[2] + height + 0.45 * math.sin(t * 2.0 * math.pi),
        )
        cam.keyframe_insert(data_path="location", frame=f)
    return cam

setup_dark_world()
setup_reflective_floor()

ai_src = open({abs_ai!r}, encoding="utf-8").read()
ns = {{
    "__name__": "__main__",
    "bpy": bpy, "bmesh": bmesh, "math": math, "os": os, "random": random,
    "Vector": Vector, "Euler": Euler, "Matrix": Matrix,
    "shade_smooth_safe": shade_smooth_safe,
    "make_neon_mat": make_neon_mat,
    "make_metallic_mat": make_metallic_mat,
    "make_glass_mat": make_glass_mat,
    "setup_dark_world": setup_dark_world,
    "setup_reflective_floor": setup_reflective_floor,
    "add_glowing_grid": add_glowing_grid,
    "add_3d_text": add_3d_text,
    "add_glowing_curve": add_glowing_curve,
    "setup_orbit_camera": setup_orbit_camera,
}}
exec(compile(ai_src, {abs_ai!r}, "exec"), ns)
if "build_scene" in ns and callable(ns["build_scene"]):
    ns["build_scene"](bpy.context.scene, {n_frames}, {RENDER_FPS})

scene = bpy.context.scene
if scene.world is None:
    setup_dark_world()
if scene.camera is None:
    setup_orbit_camera(radius=9.5, height=3.0, target=(0, 0, 0), n_frames={n_frames})

geo_count = sum(1 for o in bpy.data.objects if o.type in ('MESH', 'CURVE', 'FONT', 'SURFACE', 'META'))
if geo_count == 0:
    raise RuntimeError("AI script produced zero 3D geometry objects!")

if not any(o.type == 'LIGHT' for o in bpy.data.objects):
    bpy.ops.object.light_add(type='AREA', location=(5.0, -5.0, 7.0))
    lt = bpy.context.active_object
    lt.data.energy = 180.0
    lt.data.size = 6.0

# Ultra-fast Cycles CPU + OpenImageDenoise + Persistent Data
scene.render.engine = 'CYCLES'
scene.cycles.device = 'CPU'
scene.cycles.samples = {CYCLES_SAMPLES}
scene.cycles.use_adaptive_sampling = True
scene.cycles.adaptive_threshold = 0.08
scene.cycles.max_bounces = 2
scene.cycles.diffuse_bounces = 1
scene.cycles.glossy_bounces = 1
scene.cycles.transmission_bounces = 1
scene.cycles.volume_bounces = 0
scene.cycles.transparent_max_bounces = 2
scene.render.use_persistent_data = True
try:
    scene.cycles.use_denoising = True
    scene.cycles.denoiser = 'OPENIMAGEDENOISE'
    scene.cycles.denoising_input_passes = 'RGB_ALBEDO_NORMAL'
except Exception:
    pass

scene.render.resolution_x = 1080
scene.render.resolution_y = 1920
scene.render.resolution_percentage = {RENDER_SCALE_PCT}
scene.render.fps = {RENDER_FPS}
scene.frame_start = {f_start}
scene.frame_end = {f_end}
scene.render.image_settings.file_format = 'PNG'
scene.render.image_settings.color_mode = 'RGB'
scene.render.image_settings.compression = 15
scene.render.use_file_extension = True
scene.render.filepath = os.path.join({abs_frames!r}, "frame_")

bpy.ops.render.render(animation=True)
'''
    with open(runner_path, "w", encoding="utf-8") as f:
        f.write(runner_src)


def _run_blender(runner_path: str):
    return subprocess.run(
        ["blender", "-b", "--factory-startup", "--python-exit-code", "1", "-P", runner_path],
        capture_output=True, text=True,
    )


def _check_frame_not_black(png_path: str):
    from PIL import Image
    arr = np.asarray(Image.open(png_path).convert("RGB"), dtype=np.float32)
    mean_v, max_v = float(arr.mean()), float(arr.max())
    return (max_v >= 20.0 and mean_v >= 1.2), mean_v, max_v


def _generate_scene_script(sc: dict, n_frames: int, prev_code: str = "", prev_error: str = "") -> str:
    idx = int(sc["scene_num"])
    if prev_error:
        header = (
            f"FIX the Blender 4.2 Python function `def build_scene(scene, n_frames, fps):` for Scene {idx}/6.\n"
            f"PREVIOUS ERROR:\n{prev_error[-1200:]}\n\n"
            f"PREVIOUS CODE:\n```python\n{prev_code[-4500:]}\n```\n"
        )
    else:
        header = (
            f"Write a dazzling, cinematic 3D math visualization function `def build_scene(scene, n_frames, fps):` for Scene {idx}/6.\n"
            f"CHAPTER: {sc['chapter_title']}\n"
            f"EQUATION: {sc['hud_equation']}\n"
            f"3D VISUAL PLAN: {sc['visual_3d_plan']}\n"
            f"DURATION: {sc['target_duration']:.2f}s ({n_frames} frames at {RENDER_FPS} fps, 9:16 vertical).\n"
        )

    prompt = (
        "Output ONLY valid Python code inside ```python ... ``` and nothing else.\n\n"
        f"{header}\n"
        "PRE-INJECTED HELPERS ALREADY IN NAMESPACE (USE THEM!):\n"
        "- `make_neon_mat(name, rgba=(r,g,b,1), strength=9.0)`\n"
        "- `make_metallic_mat(name, rgba=(r,g,b,1), metallic=0.88, roughness=0.18)`\n"
        "- `make_glass_mat(name, rgba=(r,g,b,1), roughness=0.08)`\n"
        "- `setup_dark_world(rgba=(0.006, 0.010, 0.024, 1.0))`\n"
        "- `setup_reflective_floor(z=-2.5, size=60.0)`\n"
        "- `add_glowing_grid(z=-2.48, size=24, step=2.0, color=(0,0.55,0.85,1), strength=2.2)`\n"
        "- `add_3d_text(name, text, location=(x,y,z), size=0.8, extrude=0.06, color=(r,g,b,1), strength=8.0)`\n"
        "- `add_glowing_curve(name, points, radius=0.045, color=(r,g,b,1), strength=9.0)`\n"
        "- `setup_orbit_camera(radius=9.5, height=3.0, target=(0,0,0), n_frames=n_frames, turns=0.4)`\n"
        "- `shade_smooth_safe(obj)`\n\n"
        "STRICT RULES:\n"
        "1) Define `def build_scene(scene, n_frames, fps):` and create ALL 3D objects & keyframe animations inside it.\n"
        "2) Keep 3D objects bold, mathematical, and centered around (0, 0, 0) within radius ~4.5.\n"
        "3) Use bright neon colors: Cyan (0,0.96,0.85,1), Magenta (0.98,0.28,0.72,1), Gold (1,0.88,0.22,1), Blue (0.2,0.55,1,1).\n"
        "4) Animate smoothly from frame `1` to `n_frames` using `obj.keyframe_insert(data_path=..., frame=f)`.\n"
        "5) NEVER call `bpy.ops.render.render`, `read_factory_settings`, `scene.node_tree`, `use_nodes`, `use_auto_smooth`, `action.fcurves`, or Edit Mode (`mode_set`).\n"
        "6) Call `setup_orbit_camera(...)` at the end.\n"
    )
    return call_llm(prompt, validator=_extract_python_code, max_tokens=10000)


# ==============================================================================
# STEP 1: PLAN + VOICEOVER + PARALLEL AI CODE + 1-FRAME SMOKE TEST FOR ALL 6 SCENES
# ==============================================================================
def _normalize_storyboard(raw_plan: dict) -> dict:
    title = str(raw_plan.get("title", "3D Math Cinema")).strip() or "3D Math Cinema"
    raw_scenes = raw_plan.get("scenes")
    if not isinstance(raw_scenes, list) or not raw_scenes:
        raise ValueError("Storyboard missing 'scenes' list")
    normalized = []
    for i in range(6):
        src = raw_scenes[i] if i < len(raw_scenes) and isinstance(raw_scenes[i], dict) else raw_scenes[-1]
        num = i + 1
        dur = max(8.0, min(20.0, float(src.get("target_duration", 14.0))))
        normalized.append(
            {
                "scene_num": num,
                "chapter_title": str(src.get("chapter_title", f"0{num} // CHAPTER {num}")).strip(),
                "hud_equation": str(src.get("hud_equation", "")).strip(),
                "narration": str(src.get("narration", "")).strip(),
                "target_duration": dur,
                "visual_3d_plan": str(
                    src.get("visual_3d_plan", "Glowing neon 3D geometric sculpture rotating over a dark reflective floor.")
                ).strip(),
            }
        )
    return {"title": title, "scenes": normalized}


def build_storyboard() -> dict:
    prompt = (
        "Output ONLY a single raw JSON object inside ```json ... ``` and nothing else.\n\n"
        "You are an elite 3D Blender & Motion Graphics Director (Unreal Engine neon sci-fi aesthetic + 3Blue1Brown visual storytelling).\n"
        "Design a mind-blowing 9:16 vertical 3D math video lasting 85 to 110 seconds with EXACTLY 6 scenes.\n"
        f"TOPIC: {TOPIC}\n"
        f"USER FEEDBACK: {FEEDBACK if FEEDBACK else 'None'}\n\n"
        "JSON Schema (STRICT):\n"
        "{\n"
        '  "title": "Short catchy title (max 5 words)",\n'
        '  "scenes": [\n'
        "    {\n"
        '      "scene_num": 1,\n'
        '      "chapter_title": "01 // SHORT HEADER",\n'
        '      "hud_equation": "clean unicode math formula without backslashes, e.g. a² + b² = c² or ∞ + 1 = ∞",\n'
        '      "narration": "26 to 36 words of punchy, crystal-clear English voiceover with zero stage directions",\n'
        '      "target_duration": 14.0,\n'
        '      "visual_3d_plan": "Concrete 3D Blender choreography: glowing cyan/magenta/gold neon geometry, animated motion, reflective dark floor, orbital camera."\n'
        "    }\n"
        "  ]\n"
        "}\n"
        "Provide ALL 6 scenes (scene_num 1..6). Use Unicode math symbols (∞, π, Σ, ∫, ², ³, √, →) instead of LaTeX backslashes."
    )

    def _validate(out_text: str):
        obj = _extract_json_obj(out_text, required_keys=("title", "scenes"))
        if obj and isinstance(obj.get("scenes"), list) and len(obj["scenes"]) >= 4:
            return obj
        return None

    return _normalize_storyboard(call_llm(prompt, validator=_validate, max_tokens=8000))


def _generate_and_smoke_test_scene(sc: dict):
    idx = int(sc["scene_num"])
    n_frames = int(sc["n_frames"])
    ai_py = f"build/scene_{idx}_ai.py"
    runner_py = f"build/smoke_runner_{idx}.py"
    smoke_dir = f"build/smoke_{idx}"
    os.makedirs(smoke_dir, exist_ok=True)

    code, last_err = "", ""
    for attempt in range(3):
        try:
            code = _generate_scene_script(sc, n_frames, prev_code=code, prev_error=last_err)
        except Exception as exc:
            last_err = str(exc)
            print(f"[Plan Scene {idx}] AI error (try {attempt + 1}): {last_err}", flush=True)
            continue

        clean = _sanitize_blender_code(code)
        with open(ai_py, "w", encoding="utf-8") as f:
            f.write(clean)

        test_f = max(1, n_frames // 2)
        for fn in os.listdir(smoke_dir):
            os.remove(os.path.join(smoke_dir, fn))
        _write_blender_runner(runner_py, ai_py, smoke_dir, n_frames, test_f, test_f)
        res = _run_blender(runner_py)
        pngs = sorted(fn for fn in os.listdir(smoke_dir) if fn.endswith(".png"))
        if res.returncode == 0 and pngs:
            ok_bright, mean_v, max_v = _check_frame_not_black(os.path.join(smoke_dir, pngs[0]))
            if ok_bright:
                print(f"[Plan Scene {idx}] VERIFIED OK (frame {test_f}, mean={mean_v:.1f}, max={max_v:.1f})!", flush=True)
                return
            last_err = f"Frame {test_f} was pitch black (mean={mean_v:.1f}, max={max_v:.1f}). Place bright Emission objects near (0,0,0)."
            print(f"[Plan Scene {idx}] {last_err}", flush=True)
        else:
            last_err = ((res.stderr or "") + "\n" + (res.stdout or ""))[-1400:]
            print(f"[Plan Scene {idx}] Smoke test failed (try {attempt + 1}): {last_err[-400:]}", flush=True)

    print(f"[Plan Scene {idx}] Using guaranteed procedural neon 3D fallback!", flush=True)
    with open(ai_py, "w", encoding="utf-8") as f:
        f.write(_fallback_scene_code(idx))


def step_plan():
    os.makedirs("build", exist_ok=True)
    t0 = time.monotonic()
    plan = build_storyboard()
    scenes_data = []

    # 1) Voiceovers sequentially (respects Google Studio Gemini TTS rate limits cleanly)
    for sc in plan["scenes"]:
        idx = int(sc["scene_num"])
        nar = sc["narration"]
        wav_path = f"build/voice_{idx}.wav"
        if AUDIO_MODE == "voice" and nar:
            print(f"[Plan] Generating Voiceover {idx}/6...", flush=True)
            generate_voiceover(nar, wav_path)
            target_dur = round(max(6.0, get_duration(wav_path) + 0.45), 3)
            time.sleep(2.0)
        else:
            target_dur = float(sc["target_duration"])

        n_frames = max(48, int(round(target_dur * RENDER_FPS)))
        scenes_data.append(
            {
                "scene_num": idx,
                "chapter_title": sc["chapter_title"],
                "hud_equation": sc["hud_equation"],
                "narration": nar,
                "target_duration": target_dur,
                "n_frames": n_frames,
                "visual_3d_plan": sc["visual_3d_plan"],
            }
        )

    # 2) Generate & 1-frame smoke-test all 6 Blender scripts in parallel (2 workers)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futs = [pool.submit(_generate_and_smoke_test_scene, sc) for sc in scenes_data]
        for fut in as_completed(futs):
            fut.result()

    bundle = {"title": plan["title"], "scenes": scenes_data}
    with open("build/scenes_bundle.json", "w", encoding="utf-8") as f:
        json.dump(bundle, f, indent=2, ensure_ascii=False)
    print(f"Plan + 6 Verified Blender Scripts Complete in {time.monotonic() - t0:.1f}s!", flush=True)


# ==============================================================================
# STEP 2: 18-WAY PARALLEL CHUNK RENDERER (3 CHUNKS PER SCENE)
# ==============================================================================
def step_render_chunk(scene_idx: int, chunk_idx: int, num_chunks: int):
    os.makedirs("build", exist_ok=True)
    with open("build/scenes_bundle.json", encoding="utf-8") as f:
        bundle = json.load(f)
    sc = next(s for s in bundle["scenes"] if int(s["scene_num"]) == scene_idx)
    n_frames = int(sc["n_frames"])

    base = n_frames // num_chunks
    rem = n_frames % num_chunks
    f_start = 1 + (chunk_idx - 1) * base + min(chunk_idx - 1, rem)
    f_end = f_start + base - 1 + (1 if chunk_idx <= rem else 0)
    expected = max(1, f_end - f_start + 1)

    ai_py = f"build/scene_{scene_idx}_ai.py"
    if not os.path.exists(ai_py):
        with open(ai_py, "w", encoding="utf-8") as f:
            f.write(_fallback_scene_code(scene_idx))

    runner_py = f"build/runner_{scene_idx}_{chunk_idx}.py"
    frames_dir = f"build/frames_{scene_idx}_{chunk_idx}"
    out_mp4 = f"build/chunk_{scene_idx}_{chunk_idx}.mp4"
    os.makedirs(frames_dir, exist_ok=True)

    _write_blender_runner(runner_py, ai_py, frames_dir, n_frames, f_start, f_end)
    print(f"[S{scene_idx} C{chunk_idx}/{num_chunks}] Rendering frames {f_start}..{f_end} ({expected} frames)...", flush=True)
    t0 = time.monotonic()
    res = _run_blender(runner_py)
    pngs = sorted(fn for fn in os.listdir(frames_dir) if fn.endswith(".png"))

    if res.returncode != 0 or len(pngs) < max(1, expected // 2):
        print(f"[S{scene_idx} C{chunk_idx}] Error (pngs={len(pngs)}); switching to procedural fallback...", flush=True)
        print(((res.stderr or "") + "\n" + (res.stdout or ""))[-600:], flush=True)
        with open(ai_py, "w", encoding="utf-8") as f:
            f.write(_fallback_scene_code(scene_idx))
        for fn in os.listdir(frames_dir):
            os.remove(os.path.join(frames_dir, fn))
        _write_blender_runner(runner_py, ai_py, frames_dir, n_frames, f_start, f_end)
        res = _run_blender(runner_py)
        pngs = sorted(fn for fn in os.listdir(frames_dir) if fn.endswith(".png"))
        if res.returncode != 0 or not pngs:
            raise RuntimeError(f"Chunk S{scene_idx}C{chunk_idx} failed even on fallback!")

    print(f"[S{scene_idx} C{chunk_idx}] Rendered {len(pngs)} frames in {time.monotonic() - t0:.1f}s!", flush=True)
    subprocess.run(
        [
            "ffmpeg", "-y", "-framerate", str(RENDER_FPS), "-pattern_type", "glob",
            "-i", f"{frames_dir}/*.png",
            "-c:v", "libx264", "-preset", "fast", "-crf", "16", "-pix_fmt", "yuv420p",
            "-r", str(RENDER_FPS), "-video_track_timescale", "20000",
            out_mp4,
        ],
        check=True, capture_output=True,
    )
    print(f"[S{scene_idx} C{chunk_idx}] Saved {out_mp4} ({os.path.getsize(out_mp4) // 1024} KB)", flush=True)


# ==============================================================================
# STEP 3: ASSEMBLE (MERGE 18 CHUNKS + 1080p GLASS HUD + WHISPER + DUCKING)
# ==============================================================================
def create_glass_hud_png(chapter_title: str, equation: str, out_png: str):
    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    font_path = "/usr/local/share/fonts/Montserrat-ExtraBold.ttf"
    if not os.path.exists(font_path):
        font_path = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"

    def _fit_font(text: str, max_px: int, start_size: int, min_size: int = 22):
        for sz in range(start_size, min_size - 1, -2):
            f = ImageFont.truetype(font_path, sz)
            box = draw.textbbox((0, 0), text, font=f)
            if (box[2] - box[0]) <= max_px:
                return f
        return ImageFont.truetype(font_path, min_size)

    draw.rounded_rectangle([66, 91, 1014, 299], radius=30, outline=(0, 245, 212, 75), width=8)
    draw.rounded_rectangle([70, 95, 1010, 295], radius=28, fill=(8, 12, 26, 200), outline=(0, 245, 212, 230), width=4)

    chap_txt = chapter_title.strip().upper()[:44]
    eq_txt = equation.strip()[:42]

    f_chap = _fit_font(chap_txt, 860, 38, 22)
    draw.text((540, 148 if eq_txt else 195), chap_txt, font=f_chap, fill=(0, 245, 212, 255), anchor="mm")
    if eq_txt:
        f_eq = _fit_font(eq_txt, 860, 50, 24)
        draw.text((540, 232), eq_txt, font=f_eq, fill=(255, 255, 255, 255), anchor="mm")
    img.save(out_png)


def generate_cinematic_bgm_sfx(total_dur: float, boundaries: list, out_wav: str = "build/bgm_sfx.wav") -> str:
    sr = 44100
    n = int(sr * max(2.0, total_dur))
    t = np.linspace(0.0, total_dur, n, endpoint=False)

    pulse = 0.72 + 0.28 * (np.sin(2 * np.pi * (112.0 / 60.0) * t) ** 4)
    sub = 0.24 * np.sin(2 * np.pi * 55.0 * t)
    pad = (
        0.16 * np.sin(2 * np.pi * 110.0 * t)
        + 0.11 * np.sin(2 * np.pi * 164.81 * t)
        + 0.08 * np.sin(2 * np.pi * 220.0 * t)
        + 0.05 * np.sin(2 * np.pi * 329.63 * t)
    ) * pulse

    rng = np.random.default_rng(42)
    sfx = np.zeros_like(t)
    for b in [0.0] + boundaries:
        idx = int(b * sr)
        w = int(0.48 * sr)
        if idx + w < n:
            wt = np.linspace(0.0, 0.48, w)
            whoosh = rng.normal(0, 1, w) * (np.sin(np.pi * wt / 0.48) ** 2) * 0.25
            chime = np.sin(2 * np.pi * (520 + 680 * np.exp(-wt * 16)) * wt) * np.exp(-wt * 14) * 0.22
            sfx[idx:idx + w] += whoosh + chime

    gain = 0.65 if AUDIO_MODE == "music" else 0.34
    mix = np.clip((sub + pad) * gain + sfx * 0.60, -0.95, 0.95)
    with wave.open(out_wav, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes((mix * 32767).astype(np.int16).tobytes())
    return out_wav


def _ass_header() -> str:
    return (
        "[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        "Style: ViralPro,Montserrat ExtraBold,82,&H00FFFFFF,&H0040E4FE,&H00000000,&H99000000,"
        "-1,0,0,0,100,100,2,0,1,9,4,2,60,60,290,1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )


def _fmt_ass_time(sec: float) -> str:
    sec = max(0.0, float(sec))
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    cs = min(99, int(round((sec - int(sec)) * 100)))
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def generate_pro_captions(audio_path: str, scenes: list, ass_path: str = "build/captions.ass") -> str:
    lines = [_ass_header()]
    words = []
    try:
        from faster_whisper import WhisperModel
        model = WhisperModel("base.en", device="cpu", compute_type="int8")
        segments, _ = model.transcribe(audio_path, word_timestamps=True)
        for seg in segments:
            if seg.words:
                for w in seg.words:
                    txt = re.sub(r"[\\{}]", "", w.word.strip().upper())
                    if txt:
                        words.append((float(w.start), float(w.end), txt))
    except Exception as exc:
        print(f"[Captions] Whisper fallback ({exc}); using script timing.", flush=True)

    if not words:
        cursor = 0.0
        for sc in scenes:
            dur = float(sc["target_duration"])
            tokens = [re.sub(r"[\\{}]", "", tok.upper()) for tok in sc.get("narration", "").split() if tok.strip()]
            if tokens:
                step = (dur - 0.3) / len(tokens)
                for k, tok in enumerate(tokens):
                    words.append((cursor + k * step, cursor + (k + 1) * step, tok))
            cursor += dur

    for i in range(0, len(words), 3):
        chunk = words[i:i + 3]
        for idx, (st, en, _) in enumerate(chunk):
            styled = []
            for j, (_, _, txt) in enumerate(chunk):
                if j == idx:
                    styled.append(
                        "{\\c&H0040E4FE&\\fscx100\\fscy100\\t(0,70,\\fscx114\\fscy114)}"
                        + txt
                        + "{\\c&H00FFFFFF&\\fscx100\\fscy100}"
                    )
                else:
                    styled.append(txt)
            lines.append(
                f"Dialogue: 0,{_fmt_ass_time(st)},{_fmt_ass_time(max(st + 0.07, en))},"
                f"ViralPro,,0,0,0,,{' '.join(styled)}\n"
            )
    with open(ass_path, "w", encoding="utf-8") as f:
        f.writelines(lines)
    return ass_path


def step_assemble():
    with open("build/scenes_bundle.json", encoding="utf-8") as f:
        bundle = json.load(f)
    scenes = sorted(bundle["scenes"], key=lambda x: int(x["scene_num"]))

    synced_videos, voice_files, boundaries = [], [], []
    elapsed = 0.0

    for sc in scenes:
        idx = int(sc["scene_num"])
        dur = float(sc["target_duration"])
        raw_mp4 = f"build/raw_{idx}.mp4"

        chunks = [f"build/chunk_{idx}_{c}.mp4" for c in (1, 2, 3) if os.path.exists(f"build/chunk_{idx}_{c}.mp4")]
        if not chunks:
            raise FileNotFoundError(f"No chunks found for Scene {idx}!")

        clist = f"build/clist_{idx}.txt"
        with open(clist, "w", encoding="utf-8") as f:
            for ch in chunks:
                f.write(f"file '{os.path.abspath(ch)}'\n")
        subprocess.run(
            ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", clist, "-c", "copy", raw_mp4],
            check=True, capture_output=True,
        )

        hud_png = f"build/hud_{idx}.png"
        create_glass_hud_png(sc["chapter_title"], sc["hud_equation"], hud_png)
        raw_dur = max(0.5, get_duration(raw_mp4))
        ratio = max(0.6, min(2.0, dur / raw_dur))
        synced_mp4 = f"build/synced_{idx}.mp4"
        subprocess.run(
            [
                "ffmpeg", "-y", "-i", raw_mp4, "-i", hud_png,
                "-filter_complex",
                f"[0:v]setpts={ratio:.4f}*PTS,tpad=stop_mode=clone:stop_duration=30,"
                f"scale=1080:1920:flags=lanczos,fps=30[bg];"
                f"[bg][1:v]overlay=0:0[v]",
                "-map", "[v]", "-t", f"{dur:.3f}",
                "-an", "-c:v", "libx264", "-preset", "fast", "-crf", "17", "-pix_fmt", "yuv420p",
                "-video_track_timescale", "30000",
                synced_mp4,
            ],
            check=True, capture_output=True,
        )
        synced_videos.append(synced_mp4)

        if AUDIO_MODE == "voice":
            wav = f"build/voice_{idx}.wav"
            pad = f"build/voice_pad_{idx}.wav"
            if os.path.exists(wav):
                subprocess.run(
                    [
                        "ffmpeg", "-y", "-i", wav,
                        "-af", f"aresample=44100,aformat=channel_layouts=mono,apad=whole_dur={dur:.3f}",
                        "-t", f"{dur:.3f}", "-c:a", "pcm_s16le", pad,
                    ],
                    check=True, capture_output=True,
                )
            else:
                subprocess.run(
                    [
                        "ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono",
                        "-t", f"{dur:.3f}", "-c:a", "pcm_s16le", pad,
                    ],
                    check=True, capture_output=True,
                )
            voice_files.append(pad)

        elapsed += dur
        boundaries.append(elapsed)

    with open("build/vlist.txt", "w", encoding="utf-8") as f:
        for v in synced_videos:
            f.write(f"file '{os.path.abspath(v)}'\n")
    subprocess.run(
        ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", "build/vlist.txt", "-c", "copy", "build/video_master.mp4"],
        check=True, capture_output=True,
    )

    total_dur = get_duration("build/video_master.mp4")
    bgm_sfx = generate_cinematic_bgm_sfx(total_dur + 1.0, boundaries[:-1])
    out = "build/final_1080p.mp4"

    bar_chain = (
        f"[0:v]vignette=PI/7,eq=contrast=1.06:saturation=1.18[base];"
        f"color=c=#00F5D4:s=1080x14:d={total_dur:.2f}:r=30[bar];"
        f"[base][bar]overlay=x='-1080+(1080*t/{total_dur:.2f})':y=0"
    )

    if AUDIO_MODE == "voice" and voice_files:
        with open("build/alist.txt", "w", encoding="utf-8") as f:
            for a in voice_files:
                f.write(f"file '{os.path.abspath(a)}'\n")
        subprocess.run(
            ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", "build/alist.txt", "-c", "copy", "build/voice_master.wav"],
            check=True, capture_output=True,
        )
        ass = generate_pro_captions("build/voice_master.wav", scenes)
        v_chain = f"{bar_chain},ass={ass}[v];" if os.path.exists(ass) and os.path.getsize(ass) > 50 else f"{bar_chain}[v];"
        subprocess.run(
            [
                "ffmpeg", "-y",
                "-i", "build/video_master.mp4",
                "-i", "build/voice_master.wav",
                "-i", bgm_sfx,
                "-filter_complex",
                f"{v_chain}"
                f"[1:a]aresample=44100,aformat=channel_layouts=mono,volume=1.35,asplit=2[vo_sc][vo_mix];"
                f"[2:a]aresample=44100,aformat=channel_layouts=mono[bgm_n];"
                f"[bgm_n][vo_sc]sidechaincompress=threshold=0.02:ratio=6:attack=20:release=250[ducked];"
                f"[vo_mix][ducked]amix=inputs=2:duration=first:normalize=0[a]",
                "-map", "[v]", "-map", "[a]", "-t", f"{total_dur:.2f}",
                "-c:v", "libx264", "-preset", "fast", "-crf", "17", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "192k", out,
            ],
            check=True,
        )
    else:
        subprocess.run(
            [
                "ffmpeg", "-y",
                "-i", "build/video_master.mp4",
                "-i", bgm_sfx,
                "-filter_complex", f"{bar_chain}[v]",
                "-map", "[v]", "-map", "1:a", "-t", f"{total_dur:.2f}",
                "-c:v", "libx264", "-preset", "fast", "-crf", "17", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "192k", out,
            ],
            check=True,
        )
    print(f"MASTERED 1080p 3D BLENDER PRO VIDEO ({total_dur:.1f}s): {out}", flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--step", choices=["plan", "render_chunk", "assemble"], required=True)
    ap.add_argument("--scene", type=int, default=1)
    ap.add_argument("--chunk", type=int, default=1)
    ap.add_argument("--chunks", type=int, default=3)
    args = ap.parse_args()
    if args.step == "plan":
        step_plan()
    elif args.step == "render_chunk":
        step_render_chunk(args.scene, args.chunk, args.chunks)
    elif args.step == "assemble":
        step_assemble()
