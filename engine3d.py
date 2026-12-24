import os, re, json, shutil, socket, subprocess, time, uuid
import os
import sys
import re
import time
import json
import wave
import base64
import shutil
import asyncio
import argparse
import threading
import subprocess
import requests
import numpy as np
from concurrent.futures import ThreadPoolExecutor, as_completed

API_LOCK = threading.Lock()
GEMINI_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
TOPIC = os.environ.get("VIDEO_TOPIC", "Mind-blowing 3D visual proof of the Pythagorean Theorem with glowing neon cubes")
FEEDBACK = os.environ.get("USER_FEEDBACK", "")
AUDIO_MODE = os.environ.get("AUDIO_MODE", "voice").strip().lower()


def parse_safe_json(raw_text: str) -> dict:
    raw = raw_text.strip()
    s, e = raw.find("{"), raw.rfind("}")
    if s == -1 or e == -1 or e <= s:
        raise ValueError("No JSON object found")
    raw = raw[s:e + 1]
    try:
        return json.loads(raw, strict=False)
    except json.JSONDecodeError:
        pass
    clean = []
    i, n = 0, len(raw)
    while i < n:
        ch = raw[i]
        if ch == "\\" and i + 1 < n:
            nxt = raw[i + 1]
            if nxt in ['"', "\\", "/", "b", "f", "n", "r", "t"]:
                clean.extend([ch, nxt])
                i += 2
                continue
            clean.extend(["\\\\", nxt])
            i += 2
            continue
        clean.append(ch)
        i += 1
    return json.loads("".join(clean), strict=False)




def generate_voiceover(text: str, wav_path: str):
    import asyncio, base64, urllib.parse, urllib.request
    os.makedirs(os.path.dirname(wav_path) or ".", exist_ok=True)
    text = (text or "").strip()
    if not text:
        subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono", "-t", "2", wav_path], check=True)
        return

    # 1) Gemini TTS (Puck) - الأولوية الأولى
    gem_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if gem_key:
        try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash-preview-tts:generateContent?key={gem_key}"
            payload = json.dumps({
                "contents": [{"parts": [{"text": text}]}],
                "generationConfig": {
                    "responseModalities": ["AUDIO"],
                    "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": "Puck"}}}
                }
            }).encode("utf-8")
            req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=45) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            part = data["candidates"][0]["content"]["parts"][0]["inlineData"]
            raw_audio = base64.b64decode(part["data"])
            pcm_path = wav_path + ".pcm"
            with open(pcm_path, "wb") as f:
                f.write(raw_audio)
            subprocess.run(["ffmpeg", "-y", "-f", "s16le", "-ar", "24000", "-ac", "1", "-i", pcm_path, wav_path], check=True, capture_output=True)
            os.remove(pcm_path)
            if os.path.exists(wav_path) and os.path.getsize(wav_path) > 1000:
                print("[TTS] Provider: Gemini (Puck)", flush=True)
                return
        except Exception as e:
            print(f"[TTS] Gemini Puck fallback ({e}), trying Edge-TTS via WARP...", flush=True)

    # 2) Edge-TTS عبر بروكسي WARP/Privoxy باش ما يتبلوكاش الـ IP
    proxy_url = None
    try:
        with socket.create_connection(("127.0.0.1", 8118), timeout=0.5):
            proxy_url = "http://127.0.0.1:8118"
    except OSError:
        pass

    mp3_path = wav_path + ".mp3"
    for voice in ("en-US-AndrewNeural", "en-US-GuyNeural"):
        try:
            import edge_tts
            async def _run_edge():
                comm = edge_tts.Communicate(text, voice, proxy=proxy_url) if proxy_url else edge_tts.Communicate(text, voice)
                await comm.save(mp3_path)
            asyncio.run(_run_edge())
            subprocess.run(["ffmpeg", "-y", "-i", mp3_path, "-ar", "24000", "-ac", "1", wav_path], check=True, capture_output=True)
            if os.path.exists(mp3_path):
                os.remove(mp3_path)
            if os.path.exists(wav_path) and os.path.getsize(wav_path) > 1000:
                print(f"[TTS] Provider: Edge-TTS ({voice}, proxy={bool(proxy_url)})", flush=True)
                return
        except Exception as e:
            print(f"[TTS] Edge-TTS ({voice}) error: {e}", flush=True)

    # 3) احتياط أخير: Google Translate TTS (بلا مكتبات إضافية)
    try:
        chunks = [text[i:i+180] for i in range(0, len(text), 180)]
        with open(mp3_path, "wb") as out_f:
            for ch in chunks:
                q = urllib.parse.quote(ch)
                u = f"https://translate.google.com/translate_tts?ie=UTF-8&tl=en&client=tw-ob&q={q}"
                req = urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=20) as r:
                    out_f.write(r.read())
        subprocess.run(["ffmpeg", "-y", "-i", mp3_path, "-ar", "24000", "-ac", "1", wav_path], check=True, capture_output=True)
        if os.path.exists(mp3_path):
            os.remove(mp3_path)
        print("[TTS] Provider: Google TTS Fallback", flush=True)
        return
    except Exception as e:
        print(f"[TTS] Fallback silence ({e})", flush=True)
        subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono", "-t", "5", wav_path], check=True)



def get_duration(path: str) -> float:
    out = subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", path,
    ]).decode().strip()
    return float(out)







_CACHED_OC_MODELS = None


def _find_opencode() -> str:
    for cand in (
        shutil.which("opencode"),
        os.path.expanduser("~/.opencode/bin/opencode"),
        os.path.expanduser("~/.local/bin/opencode"),
    ):
        if cand and os.path.isfile(cand):
            return cand
    return "opencode"


def _oc_env():
    env = os.environ.copy()
    for k in ("ALL_PROXY", "all_proxy"):
        env.pop(k, None)
    # Route OpenCode (Bun/Node) through Privoxy HTTP bridge -> Cloudflare WARP
    try:
        with socket.create_connection(("127.0.0.1", 8118), timeout=0.5):
            for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
                env[k] = "http://127.0.0.1:8118"
            env["NO_PROXY"] = "127.0.0.1,localhost"
            env["no_proxy"] = "127.0.0.1,localhost"
    except OSError:
        pass
    return env


def _rotate_warp():
    if not shutil.which("warp-cli"):
        return False
    print("[WARP] Rotating Cloudflare IP...", flush=True)
    cmds = [
        ["warp-cli", "--accept-tos", "disconnect"],
        ["warp-cli", "--accept-tos", "registration", "delete"],
        ["warp-cli", "--accept-tos", "registration", "new"],
        ["warp-cli", "--accept-tos", "mode", "proxy"],
        ["warp-cli", "--accept-tos", "proxy", "port", "40000"],
        ["warp-cli", "--accept-tos", "connect"],
    ]
    for c in cmds:
        subprocess.run(c, capture_output=True, text=True)
    time.sleep(3)
    ip_res = subprocess.run(
        ["curl", "-s", "--max-time", "8", "-x", "http://127.0.0.1:8118", "https://ifconfig.me"],
        capture_output=True, text=True
    )
    print(f"[WARP] New IP: {(ip_res.stdout or 'unknown').strip()}", flush=True)
    return True


def _get_free_opencode_models():
    global _CACHED_OC_MODELS
    if _CACHED_OC_MODELS is not None:
        return list(_CACHED_OC_MODELS)
    oc = _find_opencode()
    models = ["opencode/deepseek-v4.1-flash-free"]
    try:
        res = subprocess.run([oc, "models"], capture_output=True, text=True, timeout=20)
        for ln in (res.stdout or "").splitlines():
            m = ln.strip()
            if m.startswith("opencode/") and "free" in m.lower() and m not in models:
                models.append(m)
    except Exception:
        pass
    if os.environ.get("OPENROUTER_API_KEY", "").strip():
        for m in ("openrouter/deepseek/deepseek-chat-v3-0324:free", "openrouter/deepseek/deepseek-chat"):
            if m not in models:
                models.append(m)
    _CACHED_OC_MODELS = models
    return list(models)


def _run_opencode(prompt: str, timeout: int = 90):
    oc = _find_opencode()
    models = _get_free_opencode_models()[:2]
    rotated = False
    last_out = ""
    i = 0
    while i < len(models):
        model = models[i]
        print(f"[OpenCode] Running model: {model} (timeout={timeout}s)", flush=True)
        try:
            res = subprocess.run(
                [oc, "run", "-m", model, prompt],
                env=_oc_env(), capture_output=True, text=True,
                stdin=subprocess.DEVNULL, timeout=timeout,
            )
            combined = (res.stdout or "") + "\n" + (res.stderr or "")
        except subprocess.TimeoutExpired as ex:
            combined = f"Timeout after {timeout}s"
            if ex.stdout:
                combined += "\n" + str(ex.stdout)
            if ex.stderr:
                combined += "\n" + str(ex.stderr)
            res = None
        last_out = combined
        low = combined.lower()
        limit_hit = (
            "free usage limit reached" in low
            or "rate limit" in low
            or "quota exceeded" in low
            or "status 429" in low
        )
        if limit_hit:
            print(f"[OpenCode] Limit hit on {model}.", flush=True)
            if not rotated and _rotate_warp():
                rotated = True
                continue
            i += 1
            continue
        if res is not None and res.returncode == 0:
            print(f"Provider: OpenCode ({model})", flush=True)
            return True, combined, model
        print(f"[OpenCode] {model} failed/timed out: {combined.strip()[-250:]}", flush=True)
        i += 1
    return False, last_out, models[-1]



def _extract_json_obj(text: str, required_keys):
    text = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", text).strip()
    dec = json.JSONDecoder()
    try:
        obj = json.loads(text)
        if isinstance(obj, dict) and all(k in obj for k in required_keys):
            return obj
    except Exception:
        pass
    for idx, ch in enumerate(text):
        if ch == "{":
            try:
                obj, _ = dec.raw_decode(text[idx:])
                if isinstance(obj, dict) and all(k in obj for k in required_keys):
                    return obj
            except Exception:
                continue
    return None


def call_ai_json(prompt: str, required_keys=(), *args, **kwargs):
    os.makedirs("build", exist_ok=True)
    last_err = ""
    for attempt in range(3):
        out_file = f"build/_oc_{uuid.uuid4().hex[:8]}.json"
        req_str = ", ".join(required_keys) if required_keys else "valid JSON"
        full_prompt = (
            f"Write ONLY a valid JSON object containing keys ({req_str}) into the file '{out_file}' "
            f"AND print the raw JSON. No markdown explanations.\n\nTASK:\n{prompt}"
        )
        ok, combined, _ = _run_opencode(full_prompt, timeout=180)
        raw = ""
        if os.path.exists(out_file):
            raw = open(out_file, encoding="utf-8", errors="ignore").read().strip()
            try:
                os.remove(out_file)
            except OSError:
                pass
        obj = _extract_json_obj(raw, required_keys) if raw else None
        if obj is None:
            obj = _extract_json_obj(combined, required_keys)
        if obj is not None:
            return obj
        last_err = combined[-500:]
        print(f"[OpenCode JSON retry {attempt + 1}] failed, retrying...", flush=True)
    raise RuntimeError(f"OpenCode JSON failed after 3 attempts: {last_err}")


def _sanitize_blender_code(code: str, frames_dir: str) -> str:
    clean = re.sub(r"file_format\s*=\s*['\"]FFMPEG['\"]", "file_format = 'PNG'", code)
    clean = re.sub(r"['\"]BLENDER_EEVEE_NEXT['\"]", "'BLENDER_EEVEE'", clean)
    clean = re.sub(r"^.*\.ffmpeg\..*$", "", clean, flags=re.M)
    clean = re.sub(
        r"(\.render\.filepath\s*=\s*).*",
        lambda m: m.group(1) + repr(f"{frames_dir}/frame_"),
        clean,
    )
    return clean


def _run_blender(py_path: str, test_frame: bool = False):
    env = os.environ.copy()
    env["TEST_FRAME"] = "1" if test_frame else "0"
    cmd = ["blender", "-b", "--python-exit-code", "1", "-P", py_path]
    if shutil.which("xvfb-run"):
        cmd = ["xvfb-run", "-a"] + cmd
    return subprocess.run(cmd, env=env, capture_output=True, text=True)

def build_storyboard() -> dict:
    prompt = (
        "You are an elite 3D Blender & Motion Graphics Director (Unreal Engine neon sci-fi aesthetic + 3Blue1Brown visual storytelling).\n"
        "Design a jaw-dropping 9:16 vertical 3D math video lasting 95 to 125 seconds (EXACTLY 6 scenes).\n"
        f"TOPIC: {TOPIC}\n"
        f"USER FEEDBACK: {FEEDBACK if FEEDBACK else 'None'}\n\n"
        "Return STRICT JSON ONLY with keys:\n"
        "- 'title': short catchy title (max 5 words)\n"
        "- 'scenes': list of 6 objects, each with:\n"
        "   - 'scene_num': integer 1..6\n"
        "   - 'chapter_title': short 2-4 word HUD header (e.g. '01 // THE PARADOX')\n"
        "   - 'hud_equation': clean short equation/formula for the top glass HUD card (e.g. 'a^2 + b^2 = c^2')\n"
        "   - 'narration': 32 to 44 words punchy, high-retention English voiceover (no stage directions)\n"
        "   - 'target_duration': float 15.0 to 19.0\n"
        "   - 'visual_3d_plan': rich 3D Blender choreography (glowing neon meshes, reflective dark metallic floor, floating geometric arrays, smooth orbital camera).\n"
    )
    return call_ai_json(prompt, required_keys=("title", "scenes"))


def generate_blender_code(scene: dict, target_dur: float, fps: int = 24) -> str:
    frames = max(48, int(round(target_dur * fps)))
    prompt = (
        "You are a Master Blender 4.0 Python (`bpy`) 3D Cinema Animator.\n"
        f"Write a COMPLETE, BUG-FREE headless Blender Python script for Scene {scene['scene_num']}/6.\n"
        f"CHAPTER: {scene['chapter_title']}\n"
        f"3D VISUAL PLAN: {scene['visual_3d_plan']}\n"
        f"EXACT FRAME COUNT: {frames} frames at {fps} fps (1080x1920 vertical).\n\n"
        "### STRICT BLENDER 4.0 HEADLESS CINEMA RULES (ZERO ERRORS):\n"
        "1. Start with `import bpy, math` and reset cleanly: `bpy.ops.wm.read_factory_settings(use_empty=True)`.\n"
        "2. Set render engine to `CYCLES` on `CPU` with fast high-quality denoising:\n"
        "   `scene = bpy.context.scene`\n"
        "   `scene.render.engine = 'CYCLES'`\n"
        "   `scene.cycles.device = 'CPU'`\n"
        "   `scene.cycles.samples = 16`\n"
        "   `scene.cycles.use_adaptive_sampling = True`\n"
        "   `scene.cycles.adaptive_threshold = 0.05`\n"
        "   `scene.cycles.use_denoising = True`\n"
        "   `scene.cycles.max_bounces = 3`\n"
        "   `scene.render.resolution_x = 1080; scene.render.resolution_y = 1920; scene.render.resolution_percentage = 100`\n"
        f"   `scene.render.fps = {fps}; scene.frame_start = 1; scene.frame_end = {frames}`\n"
        "   `scene.render.image_settings.file_format = 'FFMPEG'; scene.render.ffmpeg.format = 'MPEG4'; scene.render.ffmpeg.codec = 'H264'`\n"
        f"   `scene.render.filepath = 'build/raw_{scene['scene_num']}.mp4'`\n"
        "3. NATIVE UNREAL-STYLE FOG GLOW COMPOSITOR:\n"
        "   Enable `scene.Emission neon lighting (NO scene.node_tree, NO use_nodes, NO Compositor) = True`, clear nodes, add `CompositorNodeRLayers`, `CompositorNodeGlare` (set `glare_type = 'FOG_GLOW'`, `quality = 'MEDIUM'`, `threshold = 0.8`, `mix = 0.0`, `size = 7`), and `CompositorNodeComposite`, and link them.\n"
        "4. WORLD, FLOOR & NEON MATERIALS:\n"
        "   - Create a World with dark midnight-blue background `(0.008, 0.012, 0.028, 1.0)`.\n"
        "   - Add a large dark reflective metallic floor plane at `z = -2.2` (`Base Color = (0.02, 0.025, 0.05, 1)`, `Metallic = 0.85`, `Roughness = 0.18`) so neon 3D objects reflect on the ground!\n"
        "   - Use glowing `ShaderNodeEmission` materials (`Strength = 8.0`) in Cyan `(0, 0.96, 0.83, 1)`, Magenta `(0.95, 0.35, 0.71, 1)`, and Gold `(1.0, 0.89, 0.25, 1)`.\n"
        "5. CAMERA & FRAMING: Add a Camera at a great angle pointing at `(0, 0, 0)` via Track-To constraint to an Empty at `(0, 0, 0)`, and animate smooth orbital camera movement + 3D object animations using `keyframe_insert`. Keep main 3D action centered vertically so it does not collide with top HUD or bottom captions.\n"
        "6. End with `bpy.ops.render.render(animation=True)`.\n"
        "7. NEVER use deprecated Blender 2.8/3.x properties.\n\n"
        "Return STRICT JSON ONLY with key 'blender_code'."
    )
    res = call_ai_json(prompt, required_keys=("blender_code",))
    return res["blender_code"]


def create_glass_hud_png(chapter_title: str, equation: str, out_png: str):
    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    font_path = "/usr/local/share/fonts/Montserrat-ExtraBold.ttf"
    if not os.path.exists(font_path):
        font_path = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"

    f_chap = ImageFont.truetype(font_path, 38)
    f_eq = ImageFont.truetype(font_path, 52)

    # Top Glassmorphic Card (Remotion / Hyperframes style)
    card_box = [70, 95, 1010, 295]
    draw.rounded_rectangle(card_box, radius=28, fill=(10, 14, 28, 195), outline=(0, 245, 212, 220), width=4)

    chap_txt = chapter_title.strip().upper()[:34]
    eq_txt = equation.strip()[:28]

    draw.text((540, 148), chap_txt, font=f_chap, fill=(0, 245, 212, 255), anchor="mm")
    if eq_txt:
        draw.text((540, 230), eq_txt, font=f_eq, fill=(255, 255, 255, 255), anchor="mm")

    img.save(out_png)


def step_plan():
    os.makedirs("build", exist_ok=True)
    plan = build_storyboard()
    scenes_data = []

    def _prep(sc):
        idx = int(sc["scene_num"])
        nar = str(sc.get("narration", "")).strip()
        wav_path = f"build/voice_{idx}.wav"
        if AUDIO_MODE == "voice" and nar:
            generate_voiceover(nar, wav_path)
            target_dur = get_duration(wav_path) + 0.4
        else:
            target_dur = float(sc.get("target_duration", 16.0))
        return {
            "scene_num": idx,
            "chapter_title": sc.get("chapter_title", f"SCENE {idx}"),
            "hud_equation": sc.get("hud_equation", ""),
            "narration": nar,
            "target_duration": target_dur,
            "scene_spec": sc,
            "blender_code": "",
        }

    with ThreadPoolExecutor(max_workers=3) as pool:
        futs = [pool.submit(_prep, sc) for sc in plan["scenes"]]
        for fut in as_completed(futs):
            scenes_data.append(fut.result())

    scenes_data.sort(key=lambda x: x["scene_num"])
    with open("build/scenes_bundle.json", "w", encoding="utf-8") as f:
        json.dump({"title": plan["title"], "scenes": scenes_data}, f, indent=2)
    print("Plan complete: 6 Blender 3D scenes ready!", flush=True)


def step_render(scene_idx: int):
    os.makedirs("build", exist_ok=True)
    with open("build/scenes_bundle.json", encoding="utf-8") as f:
        bundle = json.load(f)
    sc = next(s for s in bundle["scenes"] if int(s["scene_num"]) == scene_idx)
    target_dur = float(sc["target_duration"])
    py_path = f"build/scene_{scene_idx}.py"
    code = sc.get("blender_code", "")
    raw_mp4 = f"build/raw_{scene_idx}.mp4"
    frames_dir = f"build/frames_{scene_idx}"
    os.makedirs(frames_dir, exist_ok=True)

    if not code.strip():
        n_frames = max(24, int(round(target_dur * 24)))
        spec_json = json.dumps(sc.get("scene_spec", sc), ensure_ascii=False)
        gen_prompt = (
            f"Create a complete Blender 5.0 Python script at {py_path} for Scene {scene_idx}. "
            f"Spec: {spec_json}. Duration: {target_dur:.2f}s at 24 fps ({n_frames} frames). "
            f"STRICT BLENDER 5.0 RULES: "
            f"1) 1080x1920 vertical 9:16, dark cosmic neon Unreal-like style, bright Emission shaders, smooth 3D camera motion. "
            f"2) Use CYCLES on CPU so headless Linux NEVER crashes: scene.render.engine = 'CYCLES', scene.cycles.device = 'CPU', "
            f"scene.cycles.samples = 12, scene.cycles.use_denoising = True, scene.cycles.max_bounces = 2. "
            f"3) NEVER use FFMPEG in image_settings.file_format (use 'PNG') and set scene.render.filepath = '{frames_dir}/frame_'. "
            f"4) NEVER use scene.node_tree, scene.use_nodes, Compositor, or BLENDER_EEVEE_NEXT (removed in Blender 5.0). "
            f"5) Support TEST_FRAME=1: if os.environ.get('TEST_FRAME') == '1', set scene.frame_end = scene.frame_start. "
            f"6) ONLY write the Python file {py_path} and stop immediately. DO NOT run blender or any shell commands."
        )
        print(f"[OpenCode Scene {scene_idx}] Generating & testing Blender 5.0 script...", flush=True)
        _, out, _ = _run_opencode(gen_prompt, timeout=90)
        print(out[-500:], flush=True)
        if os.path.exists(py_path):
            code = open(py_path, encoding="utf-8").read()

    min_frames = 10 if target_dur >= 1.0 else 1
    for attempt in range(3):
        if os.path.exists(raw_mp4):
            os.remove(raw_mp4)
        for old_f in os.listdir(frames_dir):
            os.remove(os.path.join(frames_dir, old_f))
        clean_code = _sanitize_blender_code(code, frames_dir)
        with open(py_path, "w", encoding="utf-8") as f:
            f.write(clean_code)
        res = _run_blender(py_path, test_frame=False)
        pngs = sorted([f for f in os.listdir(frames_dir) if f.endswith(".png")])
        if res.returncode == 0 and len(pngs) >= min_frames:
            subprocess.run([
                "ffmpeg", "-y", "-framerate", "24", "-pattern_type", "glob",
                "-i", f"{frames_dir}/*.png", "-c:v", "libx264", "-pix_fmt", "yuv420p", raw_mp4
            ], check=True)
        if res.returncode == 0 and os.path.exists(raw_mp4) and os.path.getsize(raw_mp4) > 5000:
            break
        err_tail = ((res.stderr or "") + "\n" + (res.stdout or ""))[-1500:]
        print(f"[Blender Scene {scene_idx}] Error (attempt {attempt + 1}, pngs={len(pngs)}), auto-fixing...", flush=True)
        print(err_tail[-700:], flush=True)
        fix_prompt = (
            f"Fix the Blender 5.0 Python script at {py_path} so running 'blender -b --python-exit-code 1 -P {py_path}' "
            f"renders full animation PNG frames into '{frames_dir}/frame_'. "
            f"Rules: 1) CYCLES CPU (12 samples, use_denoising=True, max_bounces=2). "
            f"2) file_format = 'PNG' (NEVER FFMPEG). "
            f"3) NO scene.node_tree, NO scene.use_nodes, NO Compositor, NO BLENDER_EEVEE_NEXT. "
            f"4) ONLY update the Python file {py_path} and stop immediately. DO NOT run blender or any shell commands.\n"
            f"Error (pngs={len(pngs)}):\n{err_tail}"
        )
        _, oc_out, _ = _run_opencode(fix_prompt, timeout=90)
        print(oc_out[-500:], flush=True)
        if os.path.exists(py_path):
            code = open(py_path, encoding="utf-8").read()
    else:
        raise RuntimeError(f"Blender Scene {scene_idx} failed after 3 attempts.")

    # Generate Glass HUD overlay PNG for this scene
    hud_png = f"build/hud_{scene_idx}.png"
    create_glass_hud_png(sc.get("chapter_title", f"SCENE {scene_idx}"), sc.get("hud_equation", ""), hud_png)

    raw_dur = max(0.5, get_duration(raw_mp4))
    ratio = max(0.7, min(1.6, target_dur / raw_dur))
    synced_mp4 = f"build/synced_{scene_idx}.mp4"
    subprocess.run([
        "ffmpeg", "-y", "-i", raw_mp4, "-i", hud_png,
        "-filter_complex",
        f"[0:v]setpts={ratio:.4f}*PTS,tpad=stop_mode=clone:stop_duration=10,fps=30[bg];"
        f"[bg][1:v]overlay=0:0[v]",
        "-map", "[v]", "-t", f"{target_dur:.3f}",
        "-an", "-c:v", "libx264", "-preset", "fast", "-crf", "17", "-pix_fmt", "yuv420p",
        synced_mp4,
    ], check=True)
    print(f"[Blender Scene {scene_idx}] 1080p 3D + Glass HUD Done!", flush=True)


def generate_cinematic_bgm_sfx(total_dur: float, boundaries: list, out_wav: str = "build/bgm_sfx.wav") -> str:
    sr = 44100
    n = int(sr * max(2.0, total_dur))
    t = np.linspace(0, total_dur, n, endpoint=False)

    # Rich cinematic sub-bass + harmonic synth pad + subtle 112 BPM pulse
    pulse = 0.72 + 0.28 * np.sin(2 * np.pi * (112.0 / 60.0) * t) ** 4
    sub = 0.24 * np.sin(2 * np.pi * 55.0 * t)
    pad = (
        0.16 * np.sin(2 * np.pi * 110.0 * t)
        + 0.11 * np.sin(2 * np.pi * 164.81 * t)
        + 0.08 * np.sin(2 * np.pi * 220.0 * t)
        + 0.05 * np.sin(2 * np.pi * 329.63 * t)
    ) * pulse

    sfx = np.zeros_like(t)
    for b in [0.0] + boundaries:
        idx = int(b * sr)
        w = int(0.5 * sr)
        if idx + w < n:
            wt = np.linspace(0, 0.5, w)
            whoosh = np.random.normal(0, 1, w) * (np.sin(np.pi * wt / 0.5) ** 2) * 0.28
            chime = np.sin(2 * np.pi * (520 + 680 * np.exp(-wt * 16)) * wt) * np.exp(-wt * 14) * 0.24
            sfx[idx:idx + w] += whoosh + chime

    gain = 0.65 if AUDIO_MODE == "music" else 0.34
    mix = np.clip((sub + pad) * gain + sfx * 0.65, -0.95, 0.95)
    with wave.open(out_wav, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes((mix * 32767).astype(np.int16).tobytes())
    return out_wav


def generate_pro_captions(audio_path: str, ass_path: str = "build/captions.ass") -> str:
    from faster_whisper import WhisperModel
    segments, _ = WhisperModel("base.en", device="cpu", compute_type="int8").transcribe(audio_path, word_timestamps=True)
    header = (
        "[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\n\n"
        "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        "Style: ViralPro,Montserrat ExtraBold,84,&H00FFFFFF,&H0040E4FE,&H00000000,&H99000000,-1,0,0,0,100,100,2,0,1,9,4,2,60,60,300,1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    fmt = lambda s: f"{int(s//3600)}:{int((s%3600)//60):02d}:{int(s%60):02d}.{min(99,int(round((s-int(s))*100))):02d}"
    words = [w for seg in segments if seg.words for w in seg.words]
    lines = [header]
    for i in range(0, len(words), 3):
        chunk = words[i:i + 3]
        for idx, aw in enumerate(chunk):
            styled = []
            for j, w in enumerate(chunk):
                txt = re.sub(r"[\\{}]", "", w.word.strip().upper())
                if not txt:
                    continue
                styled.append(("{\\c&H0040E4FE&\\fscx100\\fscy100\\t(0,70,\\fscx115\\fscy115)}" + txt + "{\\c&H00FFFFFF&\\fscx100\\fscy100}") if j == idx else txt)
            if styled:
                lines.append(f"Dialogue: 0,{fmt(aw.start)},{fmt(max(aw.start+0.06, aw.end))},ViralPro,,0,0,0,,{' '.join(styled)}\n")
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
        synced_videos.append(f"build/synced_{idx}.mp4")
        if AUDIO_MODE == "voice":
            wav = f"build/voice_{idx}.wav"
            if os.path.exists(wav):
                pad = f"build/voice_pad_{idx}.wav"
                subprocess.run(["ffmpeg", "-y", "-i", wav, "-af", f"aresample=44100,apad=whole_dur={dur:.3f}", "-t", f"{dur:.3f}", pad], check=True)
                voice_files.append(pad)
        elapsed += dur
        boundaries.append(elapsed)

    with open("build/vlist.txt", "w", encoding="utf-8") as f:
        for v in synced_videos:
            f.write(f"file '{os.path.abspath(v)}'\n")
    subprocess.run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", "build/vlist.txt", "-c", "copy", "build/video_master.mp4"], check=True)

    total_dur = get_duration("build/video_master.mp4")
    bgm_sfx = generate_cinematic_bgm_sfx(total_dur + 0.5, boundaries[:-1])
    out = "build/final_1080p.mp4"

    # Real Animated Neon Progress Bar at top + Subtle Vignette & Color Polish
    bar_chain = (
        f"[0:v]vignette=PI/7,eq=contrast=1.06:saturation=1.18[base];"
        f"color=c=#00F5D4:s=1080x14:d={total_dur:.2f}[bar];"
        f"[base][bar]overlay=x='-1080+(1080*t/{total_dur:.2f})':y=0"
    )

    if AUDIO_MODE == "voice" and voice_files:
        with open("build/alist.txt", "w", encoding="utf-8") as f:
            for a in voice_files:
                f.write(f"file '{os.path.abspath(a)}'\n")
        subprocess.run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", "build/alist.txt", "-c", "copy", "build/voice_master.wav"], check=True)
        ass = generate_pro_captions("build/voice_master.wav")
        subprocess.run([
            "ffmpeg", "-y", "-i", "build/video_master.mp4", "-i", "build/voice_master.wav", "-i", bgm_sfx,
            "-filter_complex",
            f"{bar_chain},ass={ass}[v];"
            f"[1:a]aresample=44100,volume=1.32,asplit=2[vo_sc][vo_mix];"
            f"[2:a][vo_sc]sidechaincompress=threshold=0.02:ratio=6:attack=20:release=250[ducked];"
            f"[vo_mix][ducked]amix=inputs=2:duration=shortest:normalize=0[a]",
            "-map", "[v]", "-map", "[a]", "-t", f"{total_dur:.2f}",
            "-c:v", "libx264", "-preset", "fast", "-crf", "17", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", out,
        ], check=True)
    else:
        subprocess.run([
            "ffmpeg", "-y", "-i", "build/video_master.mp4", "-i", bgm_sfx,
            "-filter_complex", f"{bar_chain}[v]",
            "-map", "[v]", "-map", "1:a", "-t", f"{total_dur:.2f}",
            "-c:v", "libx264", "-preset", "fast", "-crf", "17", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", out,
        ], check=True)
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
