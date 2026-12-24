#!/usr/bin/env python3
"""
Blender Math Cinema Pro Engine (Bulletproof Rebuild)
- Storyboard & Blender 3D Code: OpenCode (opencode/deepseek-v4.1-flash-free) over WARP+Privoxy
- Voiceover: Gemini TTS (Puck) primary -> Edge-TTS (via WARP) -> Google TTS fallback
- Blender 4.x & 5.x Safe Harness: 1-frame smoke test + black-frame detector + procedural fallback
- Final Master: 1080x1920 @ 30fps, Glass HUD, Neon Progress Bar, Whisper Captions, Sidechain Ducking
"""

import argparse
import ast
import asyncio
import base64
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import wave
import numpy as np

# ==============================================================================
# CONFIGURATION
# ==============================================================================
PRIMARY_MODEL = "opencode/deepseek-v4.1-flash-free"
OPENROUTER_BACKUP_MODEL = "openrouter/deepseek/deepseek-chat-v3-0324:free"

TOPIC = os.environ.get(
    "VIDEO_TOPIC",
    "Mind-blowing 3D visual proof of the Pythagorean Theorem with glowing neon cubes",
).strip()
FEEDBACK = os.environ.get("USER_FEEDBACK", "").strip()
AUDIO_MODE = os.environ.get("AUDIO_MODE", "voice").strip().lower()

RENDER_FPS = 20
RENDER_SCALE_PCT = 75   # 810x1440 Cycles CPU (~2.5x faster) -> Lanczos upscale to 1080x1920 + native 1080p HUD/Captions
CYCLES_SAMPLES = 10

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07")


def strip_ansi(text: str) -> str:
    return ANSI_RE.sub("", text or "")


# ==============================================================================
# PROXY, WARP ROTATION & STREAMING OPENCODE (HANG-PROOF)
# ==============================================================================
def _find_opencode() -> str:
    for cand in (
        shutil.which("opencode"),
        os.path.expanduser("~/.opencode/bin/opencode"),
        os.path.expanduser("~/.local/bin/opencode"),
    ):
        if cand and os.path.isfile(cand):
            return cand
    return "opencode"


def _proxy_url():
    try:
        with socket.create_connection(("127.0.0.1", 8118), timeout=0.5):
            return "http://127.0.0.1:8118"
    except OSError:
        return None


def _oc_env() -> dict:
    env = os.environ.copy()
    for k in ("ALL_PROXY", "all_proxy"):
        env.pop(k, None)
    px = _proxy_url()
    if px:
        for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
            env[k] = px
        env["NO_PROXY"] = "127.0.0.1,localhost"
        env["no_proxy"] = "127.0.0.1,localhost"
    return env


def _rotate_warp() -> bool:
    if not shutil.which("warp-cli"):
        return False
    print("[WARP] Rotating Cloudflare WARP identity for fresh IP...", flush=True)
    cmds = [
        ["warp-cli", "--accept-tos", "disconnect"],
        ["warp-cli", "--accept-tos", "registration", "delete"],
        ["warp-cli", "--accept-tos", "registration", "new"],
        ["warp-cli", "--accept-tos", "mode", "proxy"],
        ["warp-cli", "--accept-tos", "proxy", "port", "40000"],
        ["warp-cli", "--accept-tos", "connect"],
    ]
    for cmd in cmds:
        subprocess.run(cmd, capture_output=True, text=True)
    time.sleep(3.5)
    ip_res = subprocess.run(
        ["curl", "-s", "--max-time", "8", "-x", "http://127.0.0.1:8118", "https://ifconfig.me"],
        capture_output=True, text=True,
    )
    print(f"[WARP] Active IP: {(ip_res.stdout or 'unknown').strip()}", flush=True)
    return True


def _kill_proc_group(proc: subprocess.Popen):
    if proc.poll() is not None:
        return
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
    except Exception:
        try:
            proc.terminate()
        except Exception:
            pass
    try:
        proc.wait(timeout=2.0)
    except Exception:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass


def _is_limit_error(text: str) -> bool:
    low = text.lower()
    return any(
        needle in low
        for needle in (
            "free usage limit reached",
            "freeusagelimiterror",
            "rate limit",
            "quota exceeded",
            "status 429",
            "too many requests",
        )
    )


def _run_opencode_stream(model: str, prompt: str, validator=None, timeout: int = 110):
    """
    Runs `opencode run` with live streaming + hang detection (fixes OpenCode #17516).
    - Kills immediately if rate-limit error appears.
    - Kills cleanly 4.5s after valid complete output is received (prevents post-response hang).
    - Kills cleanly if silent for 35s after output started or after hard `timeout`.
    """
    oc = _find_opencode()
    print(f"[OpenCode] Model={model} (timeout={timeout}s)", flush=True)
    proc = subprocess.Popen(
        [oc, "run", "-m", model, prompt],
        env=_oc_env(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
        start_new_session=True,
    )

    chunks = []
    lock = threading.Lock()
    state = {"last_ts": time.monotonic(), "has_data": False}

    def _reader():
        try:
            for line in iter(proc.stdout.readline, ""):
                with lock:
                    chunks.append(line)
                    state["last_ts"] = time.monotonic()
                    state["has_data"] = True
        except Exception:
            pass
        finally:
            try:
                proc.stdout.close()
            except Exception:
                pass

    t = threading.Thread(target=_reader, daemon=True)
    t.start()

    start_ts = time.monotonic()
    limit_hit = False
    early_done = False

    while True:
        time.sleep(0.4)
        with lock:
            buf = "".join(chunks)
            idle = time.monotonic() - state["last_ts"]
            has_data = state["has_data"]

        if _is_limit_error(buf):
            limit_hit = True
            _kill_proc_group(proc)
            break

        if proc.poll() is not None:
            break

        if validator is not None and has_data and idle >= 4.5:
            try:
                if validator(buf) is not None:
                    early_done = True
                    _kill_proc_group(proc)
                    break
            except Exception:
                pass

        if has_data and idle >= 35.0:
            print(f"[OpenCode] Idle {idle:.0f}s after output; closing cleanly.", flush=True)
            _kill_proc_group(proc)
            break

        if (time.monotonic() - start_ts) >= timeout:
            print(f"[OpenCode] Hard timeout ({timeout}s); closing cleanly.", flush=True)
            _kill_proc_group(proc)
            break

    t.join(timeout=2.0)
    with lock:
        final_out = "".join(chunks)
    rc = proc.returncode if proc.returncode is not None else -1
    return (early_done or rc == 0), limit_hit, final_out


def _call_deepseek(prompt: str, validator, max_rotations: int = 4, timeout: int = 110):
    """
    Strictly locked to `opencode/deepseek-v4.1-flash-free`.
    Rotates Cloudflare WARP IP up to `max_rotations` times if a burned IP hits limit.
    Only touches OpenRouter if user explicitly configured OPENROUTER_API_KEY and all WARP IPs failed.
    """
    last_out = ""
    for attempt in range(max_rotations + 1):
        ok, limit_hit, out = _run_opencode_stream(PRIMARY_MODEL, prompt, validator=validator, timeout=timeout)
        last_out = out
        if not limit_hit:
            parsed = validator(out)
            if parsed is not None:
                print(f"[OpenCode] Success via {PRIMARY_MODEL}", flush=True)
                return parsed
            print(f"[OpenCode] Output incomplete/invalid (attempt {attempt + 1}), retrying...", flush=True)
            time.sleep(2.0)
            continue
        print(f"[OpenCode] Limit hit on attempt {attempt + 1}.", flush=True)
        if attempt < max_rotations:
            if not _rotate_warp():
                time.sleep(3.0)

    if os.environ.get("OPENROUTER_API_KEY", "").strip():
        print(f"[OpenCode] Using configured OpenRouter backup ({OPENROUTER_BACKUP_MODEL})...", flush=True)
        _, _, out = _run_opencode_stream(OPENROUTER_BACKUP_MODEL, prompt, validator=validator, timeout=timeout)
        parsed = validator(out)
        if parsed is not None:
            return parsed
        last_out = out

    raise RuntimeError(f"DeepSeek via OpenCode failed. Last output tail:\n{strip_ansi(last_out)[-600:]}")


# ==============================================================================
# ROBUST JSON & PYTHON EXTRACTORS
# ==============================================================================
def _fix_invalid_json_escapes(s: str) -> str:
    out = []
    i, n = 0, len(s)
    while i < n:
        ch = s[i]
        if ch == "\\" and i + 1 < n:
            nxt = s[i + 1]
            if nxt in ('"', "\\", "/", "b", "f", "n", "r", "t", "u"):
                out.append(ch)
                out.append(nxt)
                i += 2
                continue
            out.append("\\\\")
            out.append(nxt)
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _extract_json_obj(text: str, required_keys=()):
    clean = strip_ansi(text).strip()
    if not clean:
        return None

    candidates = []
    for m in re.finditer(r"```(?:json)?\s*(\{.*?\})\s*```", clean, flags=re.S | re.I):
        candidates.append(m.group(1))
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
    clean = strip_ansi(text)
    if not clean.strip():
        return None

    # 1) Prefer fenced Python blocks
    blocks = re.findall(r"```(?:python|py)?\s*\n(.*?)```", clean, flags=re.S | re.I)
    valid_blocks = [b.strip() for b in blocks if _is_valid_python(b.strip())]
    if valid_blocks:
        # Prefer block defining build_scene or importing bpy
        for b in sorted(valid_blocks, key=len, reverse=True):
            if "def build_scene" in b or "bpy" in b:
                return b
        return max(valid_blocks, key=len)

    # 2) Fallback: unfenced code starting from `def build_scene` or `import bpy`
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
# AUDIO & VOICEOVER (GEMINI PUCK PRIMARY -> EDGE-TTS VIA WARP -> GOOGLE TTS)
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

    # 1) Gemini TTS (Puck) — Primary Voice Engine with retry on 429/503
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
        for g_try in range(3):
            try:
                req = urllib.request.Request(
                    url, data=payload, headers={"Content-Type": "application/json"}
                )
                with urllib.request.urlopen(req, timeout=45) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                part = data["candidates"][0]["content"]["parts"][0]["inlineData"]
                raw_audio = base64.b64decode(part["data"])
                pcm_path = wav_path + ".pcm"
                with open(pcm_path, "wb") as f:
                    f.write(raw_audio)
                _normalize_wav(pcm_path, wav_path, is_raw_pcm=True)
                os.remove(pcm_path)
                if os.path.exists(wav_path) and os.path.getsize(wav_path) > 2000:
                    print("[TTS] Provider: Gemini (Puck)", flush=True)
                    return
            except Exception as exc:
                print(f"[TTS] Gemini Puck attempt {g_try + 1} failed: {exc}", flush=True)
                time.sleep(2.5 * (g_try + 1))

    # 2) Edge-TTS over WARP HTTP Proxy (avoids Microsoft GitHub IP block)
    px = _proxy_url()
    mp3_path = wav_path + ".mp3"
    for voice in ("en-US-AndrewNeural", "en-US-GuyNeural"):
        try:
            import edge_tts

            async def _run_edge():
                comm = edge_tts.Communicate(text, voice, proxy=px) if px else edge_tts.Communicate(text, voice)
                await comm.save(mp3_path)

            asyncio.run(_run_edge())
            _normalize_wav(mp3_path, wav_path, is_raw_pcm=False)
            if os.path.exists(mp3_path):
                os.remove(mp3_path)
            if os.path.exists(wav_path) and os.path.getsize(wav_path) > 2000:
                print(f"[TTS] Provider: Edge-TTS ({voice}, proxy={bool(px)})", flush=True)
                return
        except Exception as exc:
            print(f"[TTS] Edge-TTS ({voice}) error: {exc}", flush=True)

    # 3) Google Translate TTS Fallback
    try:
        chunks = [text[i:i + 170] for i in range(0, len(text), 170)]
        opener = (
            urllib.request.build_opener(urllib.request.ProxyHandler({"http": px, "https": px}))
            if px else urllib.request.build_opener()
        )
        with open(mp3_path, "wb") as out_f:
            for ch in chunks:
                q = urllib.parse.quote(ch)
                u = f"https://translate.google.com/translate_tts?ie=UTF-8&tl=en&client=tw-ob&q={q}"
                req = urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"})
                with opener.open(req, timeout=20) as r:
                    out_f.write(r.read())
        _normalize_wav(mp3_path, wav_path, is_raw_pcm=False)
        if os.path.exists(mp3_path):
            os.remove(mp3_path)
        if os.path.exists(wav_path) and os.path.getsize(wav_path) > 2000:
            print("[TTS] Provider: Google TTS Fallback", flush=True)
            return
    except Exception as exc:
        print(f"[TTS] Google TTS error: {exc}", flush=True)

    # 4) Emergency Silence (guarantees plan never crashes)
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono", "-t", "6", wav_path],
        check=True, capture_output=True,
    )
    print("[TTS] Provider: Emergency Silence Fallback", flush=True)


# ==============================================================================
# STEP 1: PLAN (STORYBOARD VIA DEEPSEEK + VOICEOVER VIA GEMINI PUCK)
# ==============================================================================
def _normalize_storyboard(raw_plan: dict) -> dict:
    title = str(raw_plan.get("title", "3D Math Cinema")).strip() or "3D Math Cinema"
    raw_scenes = raw_plan.get("scenes")
    if not isinstance(raw_scenes, list) or not raw_scenes:
        raise ValueError("Storyboard missing valid 'scenes' list")

    normalized = []
    for i in range(6):
        src = raw_scenes[i] if i < len(raw_scenes) and isinstance(raw_scenes[i], dict) else raw_scenes[-1]
        num = i + 1
        dur = float(src.get("target_duration", 15.0))
        dur = max(8.0, min(22.0, dur))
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
        "DO NOT use any tools, DO NOT read or write files, DO NOT run shell commands.\n"
        "Output ONLY a single raw JSON object inside ```json ... ``` and nothing else.\n\n"
        "You are an elite 3D Blender & Motion Graphics Director (Unreal Engine neon sci-fi aesthetic + 3Blue1Brown visual storytelling).\n"
        "Design a mind-blowing 9:16 vertical 3D math video lasting 90 to 115 seconds with EXACTLY 6 scenes.\n"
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
        '      "narration": "28 to 38 words of punchy, crystal-clear English voiceover with zero stage directions",\n'
        '      "target_duration": 15.0,\n'
        '      "visual_3d_plan": "Concrete 3D Blender choreography: glowing cyan/magenta/gold neon geometry, animated motion, reflective dark floor, orbital camera."\n'
        "    }\n"
        "  ]\n"
        "}\n"
        "Provide ALL 6 scenes (scene_num 1 through 6). Use plain Unicode math symbols (∞, π, Σ, ∫, ², ³, √, →) instead of LaTeX backslashes."
    )

    def _validate(out_text: str):
        obj = _extract_json_obj(out_text, required_keys=("title", "scenes"))
        if obj and isinstance(obj.get("scenes"), list) and len(obj["scenes"]) >= 4:
            return obj
        return None

    raw = _call_deepseek(prompt, validator=_validate, max_rotations=4, timeout=110)
    return _normalize_storyboard(raw)


def step_plan():
    os.makedirs("build", exist_ok=True)
    plan = build_storyboard()
    scenes_data = []

    # Sequential TTS avoids Gemini free-tier 429 bursts
    for sc in plan["scenes"]:
        idx = int(sc["scene_num"])
        nar = sc["narration"]
        wav_path = f"build/voice_{idx}.wav"
        if AUDIO_MODE == "voice" and nar:
            print(f"[Plan] Generating Voiceover for Scene {idx}/6...", flush=True)
            generate_voiceover(nar, wav_path)
            target_dur = round(max(6.0, get_duration(wav_path) + 0.45), 3)
            time.sleep(1.2)
        else:
            target_dur = float(sc["target_duration"])

        scenes_data.append(
            {
                "scene_num": idx,
                "chapter_title": sc["chapter_title"],
                "hud_equation": sc["hud_equation"],
                "narration": nar,
                "target_duration": target_dur,
                "visual_3d_plan": sc["visual_3d_plan"],
            }
        )

    bundle = {"title": plan["title"], "scenes": scenes_data}
    with open("build/scenes_bundle.json", "w", encoding="utf-8") as f:
        json.dump(bundle, f, indent=2, ensure_ascii=False)
    print("Plan complete: 6 scenes + voiceovers ready!", flush=True)


# ==============================================================================
# STEP 2: BULLETPROOF BLENDER 4.x / 5.x HARNESS & SCENE RENDER
# ==============================================================================
def _sanitize_blender_code(code: str) -> str:
    """Strips dangerous/deprecated calls that crash headless Blender 4.x/5.x."""
    out_lines = []
    for line in code.splitlines():
        low = line.lower()
        if "bpy.ops.render.render" in low:
            indent = line[: len(line) - len(line.lstrip())]
            out_lines.append(f"{indent}pass  # render executed by harness")
            continue
        if any(
            bad in low
            for bad in (
                "scene.node_tree",
                ".use_nodes =",
                ".use_auto_smooth",
                ".ffmpeg.",
                "compositornode",
            )
        ):
            indent = line[: len(line) - len(line.lstrip())]
            out_lines.append(f"{indent}pass  # stripped unsafe Blender API")
            continue
        line = re.sub(r"['\"]BLENDER_EEVEE_NEXT['\"]", "'BLENDER_EEVEE'", line)
        line = re.sub(r"file_format\s*=\s*['\"]FFMPEG['\"]", "file_format = 'PNG'", line)
        out_lines.append(line)
    return "\n".join(out_lines) + "\n"


def _fallback_scene_code(scene_idx: int) -> str:
    """Guaranteed-beautiful procedural 3D neon math fallback if all AI attempts fail."""
    palette_shift = (scene_idx - 1) * 0.55
    return f'''
import bpy, math

def build_scene(scene, n_frames, fps):
    setup_dark_world((0.005, 0.008, 0.022, 1.0))
    setup_reflective_floor(z=-2.6, size=60.0)
    add_glowing_grid(z=-2.58, size=24, step=2.0, color=(0.0, 0.5, 0.8, 1.0), strength=2.2)

    m_cyan = make_neon_mat("FallbackCyan", (0.0, 0.96, 0.85, 1.0), strength=10.0)
    m_mag = make_neon_mat("FallbackMag", (0.98, 0.25, 0.72, 1.0), strength=9.0)
    m_gold = make_neon_mat("FallbackGold", (1.0, 0.86, 0.22, 1.0), strength=10.0)

    # Central glowing mathematical torus knot approximation / nested rings
    for r_i, (rad, mat) in enumerate([(2.1, m_cyan), (1.45, m_mag), (0.85, m_gold)]):
        bpy.ops.mesh.primitive_torus_add(
            major_radius=rad, minor_radius=0.075, major_segments=48, minor_segments=16, location=(0, 0, 0.2)
        )
        ring = bpy.context.active_object
        ring.data.materials.append(mat)
        shade_smooth_safe(ring)
        for f in (1, n_frames // 2, n_frames):
            t = (f - 1) / max(1, n_frames - 1)
            ring.rotation_euler = (
                t * math.pi * (2 + r_i) + {palette_shift:.2f},
                t * math.pi * (1.5 + 0.5 * r_i),
                r_i * 0.7,
            )
            ring.keyframe_insert(data_path="rotation_euler", frame=f)

    # Orbiting neon cubes representing discrete mathematical states
    count = 14
    for k in range(count):
        ang0 = (2 * math.pi * k) / count
        bpy.ops.mesh.primitive_cube_add(size=0.38, location=(3.1 * math.cos(ang0), 3.1 * math.sin(ang0), 0.2))
        cube = bpy.context.active_object
        cube.data.materials.append([m_cyan, m_mag, m_gold][k % 3])
        for step in range(5):
            f = 1 + int(step * (n_frames - 1) / 4)
            t = step / 4.0
            a = ang0 + t * math.pi * 1.5
            z = 0.2 + 0.9 * math.sin(a * 2.0 + k)
            cube.location = (3.1 * math.cos(a), 3.1 * math.sin(a), z)
            cube.rotation_euler = (a, a * 0.7, a * 0.4)
            cube.keyframe_insert(data_path="location", frame=f)
            cube.keyframe_insert(data_path="rotation_euler", frame=f)

    setup_orbit_camera(radius=9.5, height=3.0, target=(0, 0, 0.2), n_frames=n_frames, turns=0.45)
'''


def _write_blender_runner(runner_path: str, ai_py_path: str, frames_dir: str, n_frames: int):
    """Generates a rock-solid Blender 4.x & 5.x wrapper around the AI scene script."""
    abs_ai = os.path.abspath(ai_py_path)
    abs_frames = os.path.abspath(frames_dir)
    runner_src = f'''import bpy, math, os, random
from mathutils import Vector, Euler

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

# Default baseline world & floor (AI script can override or clear)
setup_dark_world()
setup_reflective_floor()

ai_src = open({abs_ai!r}, encoding="utf-8").read()
ns = {{
    "__name__": "__main__",
    "bpy": bpy,
    "math": math,
    "os": os,
    "random": random,
    "Vector": Vector,
    "Euler": Euler,
    "shade_smooth_safe": shade_smooth_safe,
    "make_neon_mat": make_neon_mat,
    "make_metallic_mat": make_metallic_mat,
    "make_glass_mat": make_glass_mat,
    "setup_dark_world": setup_dark_world,
    "setup_reflective_floor": setup_reflective_floor,
    "add_glowing_grid": add_glowing_grid,
    "add_3d_text": add_3d_text,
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

# Guarantee at least one subtle rim light so metallic surfaces gleam
if not any(o.type == 'LIGHT' for o in bpy.data.objects):
    bpy.ops.object.light_add(type='AREA', location=(5.0, -5.0, 7.0))
    lt = bpy.context.active_object
    lt.data.energy = 180.0
    lt.data.size = 6.0

# Enforce fast, bulletproof Cycles CPU + PNG settings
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
try:
    scene.cycles.use_denoising = True
except Exception:
    pass

scene.render.resolution_x = 1080
scene.render.resolution_y = 1920
scene.render.resolution_percentage = {RENDER_SCALE_PCT}
scene.render.fps = {RENDER_FPS}
scene.frame_start = 1
is_test = os.environ.get("TEST_FRAME") == "1"
scene.frame_end = 1 if is_test else {n_frames}
scene.render.image_settings.file_format = 'PNG'
scene.render.image_settings.color_mode = 'RGB'
scene.render.image_settings.compression = 15
scene.render.use_file_extension = True
scene.render.filepath = os.path.join({abs_frames!r}, "frame_")

bpy.ops.render.render(animation=True)
'''
    with open(runner_path, "w", encoding="utf-8") as f:
        f.write(runner_src)


def _run_blender(runner_path: str, test_frame: bool = False):
    env = os.environ.copy()
    env["TEST_FRAME"] = "1" if test_frame else "0"
    cmd = ["blender", "-b", "--python-exit-code", "1", "-P", runner_path]
    if shutil.which("xvfb-run"):
        cmd = ["xvfb-run", "-a"] + cmd
    return subprocess.run(cmd, env=env, capture_output=True, text=True)


def _check_frame_not_black(png_path: str):
    from PIL import Image
    arr = np.asarray(Image.open(png_path).convert("RGB"), dtype=np.float32)
    mean_val = float(arr.mean())
    max_val = float(arr.max())
    return (max_val >= 20.0 and mean_val >= 1.2), mean_val, max_val


def _generate_scene_script(sc: dict, n_frames: int, prev_code: str = "", prev_error: str = "") -> str:
    idx = int(sc["scene_num"])
    if prev_error:
        task_header = (
            f"FIX the Blender Python function `build_scene(scene, n_frames, fps)` for Scene {idx}/6.\n"
            f"PREVIOUS ERROR:\n{prev_error[-1200:]}\n\n"
            f"PREVIOUS CODE:\n```python\n{prev_code[-4500:]}\n```\n"
        )
    else:
        task_header = (
            f"Write a dazzling, cinematic 3D math visualization function `def build_scene(scene, n_frames, fps):` for Scene {idx}/6.\n"
            f"CHAPTER: {sc['chapter_title']}\n"
            f"EQUATION: {sc['hud_equation']}\n"
            f"3D VISUAL PLAN: {sc['visual_3d_plan']}\n"
            f"DURATION: {sc['target_duration']:.2f}s ({n_frames} frames at {RENDER_FPS} fps, 9:16 vertical framing).\n"
        )

    prompt = (
        "DO NOT use any tools, DO NOT read/write files, DO NOT run shell commands.\n"
        "Output ONLY valid Python code inside ```python ... ``` and nothing else.\n\n"
        f"{task_header}\n"
        "PRE-INJECTED HELPER FUNCTIONS ALREADY AVAILABLE IN YOUR NAMESPACE (USE THEM!):\n"
        "- `make_neon_mat(name, rgba=(r,g,b,1), strength=9.0)` -> glowing neon Emission material\n"
        "- `make_metallic_mat(name, rgba=(r,g,b,1), metallic=0.88, roughness=0.18)` -> dark glossy metal\n"
        "- `make_glass_mat(name, rgba=(r,g,b,1), roughness=0.08)` -> glowing translucent glass\n"
        "- `setup_dark_world(rgba=(0.006, 0.010, 0.024, 1.0))` -> deep cosmic background\n"
        "- `setup_reflective_floor(z=-2.5, size=60.0)` -> dark reflective metallic floor\n"
        "- `add_glowing_grid(z=-2.48, size=24, step=2.0, color=(0,0.55,0.85,1), strength=2.2)` -> cyber grid\n"
        "- `add_3d_text(name, text, location=(x,y,z), size=0.8, extrude=0.06, color=(r,g,b,1), strength=8.0)`\n"
        "- `setup_orbit_camera(radius=9.5, height=3.0, target=(0,0,0), n_frames=n_frames, turns=0.4)`\n"
        "- `shade_smooth_safe(obj)`\n\n"
        "STRICT RULES (ZERO CRASHES ON BLENDER 4.x & 5.x):\n"
        "1) Define `def build_scene(scene, n_frames, fps):` and build ALL 3D objects & keyframe animations inside it.\n"
        "2) Keep 3D objects centered around (0, 0, 0) within radius ~4.5 so they look bold and never collide with top HUD or bottom captions.\n"
        "3) Use bright neon colors: Cyan (0,0.96,0.85,1), Magenta (0.98,0.28,0.72,1), Gold (1,0.88,0.22,1), Electric Blue (0.2,0.55,1,1).\n"
        "4) Animate objects smoothly across frames `1` to `n_frames` using `obj.keyframe_insert(data_path='location'/'rotation_euler'/'scale', frame=f)`.\n"
        "5) NEVER call `bpy.ops.render.render`, NEVER call `bpy.ops.wm.read_factory_settings`, NEVER touch `scene.node_tree`, `scene.use_nodes`, `action.fcurves`, `use_auto_smooth`, or Edit Mode (`mode_set`).\n"
        "6) Call `setup_orbit_camera(...)` at the end so the camera smoothly frames the 3D action.\n"
    )
    return _call_deepseek(prompt, validator=_extract_python_code, max_rotations=4, timeout=110)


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

    # Outer subtle cyan neon glow + dark translucent glassmorphic card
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


def step_render(scene_idx: int):
    # Gentle stagger so 6 parallel Matrix servers don't hammer OpenCode at the exact same millisecond
    if scene_idx > 1:
        time.sleep((scene_idx - 1) * 3)

    os.makedirs("build", exist_ok=True)
    with open("build/scenes_bundle.json", encoding="utf-8") as f:
        bundle = json.load(f)
    sc = next(s for s in bundle["scenes"] if int(s["scene_num"]) == scene_idx)
    target_dur = float(sc["target_duration"])
    n_frames = max(40, int(round(target_dur * RENDER_FPS)))

    ai_py = f"build/scene_{scene_idx}_ai.py"
    runner_py = f"build/runner_{scene_idx}.py"
    frames_dir = f"build/frames_{scene_idx}"
    raw_mp4 = f"build/raw_{scene_idx}.mp4"
    os.makedirs(frames_dir, exist_ok=True)

    def _clear_frames():
        for fn in os.listdir(frames_dir):
            try:
                os.remove(os.path.join(frames_dir, fn))
            except OSError:
                pass

    code = ""
    last_err = ""
    smoke_ok = False

    # Stage A: Generate & 1-frame smoke test (takes ~3s per test, catches crashes & black frames!)
    for attempt in range(3):
        try:
            print(f"[Scene {scene_idx}] AI generation attempt {attempt + 1}/3...", flush=True)
            code = _generate_scene_script(sc, n_frames, prev_code=code, prev_error=last_err)
        except Exception as exc:
            last_err = str(exc)
            print(f"[Scene {scene_idx}] DeepSeek generation error: {last_err}", flush=True)
            continue

        clean_code = _sanitize_blender_code(code)
        with open(ai_py, "w", encoding="utf-8") as f:
            f.write(clean_code)
        _write_blender_runner(runner_py, ai_py, frames_dir, n_frames)

        _clear_frames()
        print(f"[Scene {scene_idx}] Running 1-frame smoke test...", flush=True)
        res = _run_blender(runner_py, test_frame=True)
        pngs = sorted(fn for fn in os.listdir(frames_dir) if fn.endswith(".png"))

        if res.returncode == 0 and pngs:
            ok_bright, mean_v, max_v = _check_frame_not_black(os.path.join(frames_dir, pngs[0]))
            if ok_bright:
                print(f"[Scene {scene_idx}] Smoke test PASSED (mean={mean_v:.1f}, max={max_v:.1f})!", flush=True)
                smoke_ok = True
                break
            last_err = (
                f"Rendered test frame was pitch black (mean={mean_v:.1f}, max={max_v:.1f}). "
                "Make sure glowing Emission objects are placed near (0,0,0) and visible to the camera!"
            )
            print(f"[Scene {scene_idx}] {last_err}", flush=True)
        else:
            last_err = ((res.stderr or "") + "\n" + (res.stdout or ""))[-1500:]
            print(f"[Scene {scene_idx}] Smoke test failed:\n{last_err[-600:]}", flush=True)

    # Emergency procedural fallback if all 3 AI attempts failed (0% build failure guarantee)
    if not smoke_ok:
        print(f"[Scene {scene_idx}] WARNING: Using guaranteed procedural neon 3D fallback!", flush=True)
        with open(ai_py, "w", encoding="utf-8") as f:
            f.write(_fallback_scene_code(scene_idx))
        _write_blender_runner(runner_py, ai_py, frames_dir, n_frames)

    # Stage B: Full Animation Render
    _clear_frames()
    print(f"[Scene {scene_idx}] Rendering full animation ({n_frames} frames @ {RENDER_FPS}fps)...", flush=True)
    t0 = time.monotonic()
    res_full = _run_blender(runner_py, test_frame=False)
    pngs = sorted(fn for fn in os.listdir(frames_dir) if fn.endswith(".png"))

    if res_full.returncode != 0 or len(pngs) < max(10, n_frames // 3):
        print(f"[Scene {scene_idx}] Full render failed (pngs={len(pngs)}); switching to procedural fallback...", flush=True)
        with open(ai_py, "w", encoding="utf-8") as f:
            f.write(_fallback_scene_code(scene_idx))
        _write_blender_runner(runner_py, ai_py, frames_dir, n_frames)
        _clear_frames()
        res_full = _run_blender(runner_py, test_frame=False)
        pngs = sorted(fn for fn in os.listdir(frames_dir) if fn.endswith(".png"))
        if res_full.returncode != 0 or not pngs:
            raise RuntimeError(f"Scene {scene_idx} failed even on fallback:\n{(res_full.stderr or res_full.stdout)[-1000:]}")

    print(f"[Scene {scene_idx}] Rendered {len(pngs)} PNG frames in {time.monotonic() - t0:.1f}s!", flush=True)

    # Assemble PNGs -> raw_mp4
    subprocess.run(
        [
            "ffmpeg", "-y", "-framerate", str(RENDER_FPS), "-pattern_type", "glob",
            "-i", f"{frames_dir}/*.png",
            "-c:v", "libx264", "-preset", "fast", "-crf", "16", "-pix_fmt", "yuv420p",
            raw_mp4,
        ],
        check=True, capture_output=True,
    )

    # Composite native 1080x1920 Glass HUD over Lanczos-upscaled 30fps 3D video
    hud_png = f"build/hud_{scene_idx}.png"
    create_glass_hud_png(sc["chapter_title"], sc["hud_equation"], hud_png)

    raw_dur = max(0.5, get_duration(raw_mp4))
    ratio = max(0.65, min(1.8, target_dur / raw_dur))
    synced_mp4 = f"build/synced_{scene_idx}.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y", "-i", raw_mp4, "-i", hud_png,
            "-filter_complex",
            f"[0:v]setpts={ratio:.4f}*PTS,tpad=stop_mode=clone:stop_duration=30,"
            f"scale=1080:1920:flags=lanczos,fps=30[bg];"
            f"[bg][1:v]overlay=0:0[v]",
            "-map", "[v]", "-t", f"{target_dur:.3f}",
            "-an", "-c:v", "libx264", "-preset", "fast", "-crf", "17", "-pix_fmt", "yuv420p",
            synced_mp4,
        ],
        check=True, capture_output=True,
    )
    print(f"[Scene {scene_idx}] 1080p 3D + Glass HUD Complete ({target_dur:.2f}s)!", flush=True)


# ==============================================================================
# STEP 3: ASSEMBLE (BGM + SFX + WHISPER CAPTIONS + PROGRESS BAR + DUCKING)
# ==============================================================================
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
        print(f"[Captions] Whisper fallback ({exc}); generating timed captions from script.", flush=True)

    # Fallback: build clean word-timed captions directly from storyboard narration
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
        vpath = f"build/synced_{idx}.mp4"
        if not os.path.exists(vpath):
            raise FileNotFoundError(f"Missing rendered scene artifact: {vpath}")
        synced_videos.append(vpath)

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
    bgm_sfx = generate_cinematic_bgm_sfx(total_dur + 0.5, boundaries[:-1])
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
        subprocess.run(
            [
                "ffmpeg", "-y",
                "-i", "build/video_master.mp4",
                "-i", "build/voice_master.wav",
                "-i", bgm_sfx,
                "-filter_complex",
                f"{bar_chain},ass={ass}[v];"
                f"[1:a]aresample=44100,aformat=channel_layouts=mono,volume=1.35,asplit=2[vo_sc][vo_mix];"
                f"[2:a]aresample=44100,aformat=channel_layouts=mono[bgm_n];"
                f"[bgm_n][vo_sc]sidechaincompress=threshold=0.02:ratio=6:attack=20:release=250[ducked];"
                f"[vo_mix][ducked]amix=inputs=2:duration=shortest:normalize=0[a]",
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
    ap.add_argument("--step", choices=["plan", "render", "assemble"], required=True)
    ap.add_argument("--scene", type=int, default=1)
    args = ap.parse_args()
    if args.step == "plan":
        step_plan()
    elif args.step == "render":
        step_render(args.scene)
    elif args.step == "assemble":
        step_assemble()
