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




def generate_voiceover(text: str, out_wav: str) -> str:
    if GEMINI_KEY:
        for m in ["gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts", "gemini-2.5-flash-preview-tts"]:
            try:
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent?key={GEMINI_KEY}"
                with API_LOCK:
                    time.sleep(1.5)
                    r = requests.post(
                        url,
                        json={
                            "contents": [{"parts": [{"text": text}]}],
                            "generationConfig": {
                                "responseModalities": ["AUDIO"],
                                "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": "Puck"}}},
                            },
                        },
                        timeout=120,
                    )
                if r.status_code == 200:
                    pcm = base64.b64decode(r.json()["candidates"][0]["content"]["parts"][0]["inlineData"]["data"])
                    if pcm:
                        with wave.open(out_wav, "wb") as wf:
                            wf.setnchannels(1)
                            wf.setsampwidth(2)
                            wf.setframerate(24000)
                            wf.writeframes(pcm)
                        print(f"Voiceover generated via {m} (Puck)", flush=True)
                        return out_wav
            except Exception as e:
                print(f"TTS {m} skipped: {e}", flush=True)

    import edge_tts
    tmp_mp3 = out_wav + ".mp3"
    asyncio.run(edge_tts.Communicate(text, "en-US-AndrewNeural", rate="+4%").save(tmp_mp3))
    subprocess.run(["ffmpeg", "-y", "-i", tmp_mp3, "-ar", "24000", "-ac", "1", out_wav], check=True)
    return out_wav


def get_duration(path: str) -> float:
    out = subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", path,
    ]).decode().strip()
    return float(out)



def _extract_json_obj(text: str, required_keys):
    text = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", text).strip()
    dec = json.JSONDecoder()
    try:
        obj = json.loads(text)
        if isinstance(obj, dict) and all(k in obj for k in required_keys):
            return obj
    except Exception:
        pass
    for i, ch in enumerate(text):
        if ch == "{":
            try:
                obj, _ = dec.raw_decode(text[i:])
                if isinstance(obj, dict) and all(k in obj for k in required_keys):
                    return obj
            except Exception:
                continue
    return None


def call_ai_json(prompt: str, required_keys=(), *args, **kwargs):
    import uuid
    os.makedirs("build", exist_ok=True)
    last_err = ""
    for attempt in range(3):
        out_file = f"build/_oc_{uuid.uuid4().hex[:8]}.json"
        req_str = ", ".join(required_keys) if required_keys else "valid JSON"
        full_prompt = (
            f"Write ONLY a valid JSON object containing keys ({req_str}) into the file '{out_file}' "
            f"AND print the raw JSON. Do not add explanations.\n\nTASK:\n{prompt}"
        )
        print(f"[OpenCode DeepSeek Free] JSON attempt {attempt + 1}...", flush=True)
        res = subprocess.run(
            ["opencode", "run", "-m", "opencode/deepseek-v4.1-flash-free", full_prompt],
            capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=180
        )
        raw = ""
        if os.path.exists(out_file):
            raw = open(out_file, encoding="utf-8", errors="ignore").read().strip()
            try:
                os.remove(out_file)
            except OSError:
                pass
        obj = _extract_json_obj(raw, required_keys) if raw else None
        if obj is None:
            combined = (res.stdout or "") + "\n" + (res.stderr or "")
            obj = _extract_json_obj(combined, required_keys)
        if obj is not None:
            print("Provider: OpenCode (opencode/deepseek-v4.1-flash-free)", flush=True)
            return obj
        last_err = ((res.stdout or "") + (res.stderr or ""))[-400:]
        print(f"[OpenCode JSON retry {attempt + 1}] failed, retrying...", flush=True)
    raise RuntimeError(f"OpenCode DeepSeek Free JSON failed: {last_err}")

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
    code = sc["blender_code"]
    with open(py_path, "w", encoding="utf-8") as f:
        f.write(code)

    raw_mp4 = f"build/raw_{scene_idx}.mp4"
    frames_dir = f"build/frames_{scene_idx}"
    if not code.strip():
        os.makedirs(frames_dir, exist_ok=True)
        n_frames = max(24, int(round(target_dur * 24)))
        spec_json = json.dumps(sc.get("scene_spec", sc), ensure_ascii=False)
        gen_prompt = (
            f"Create a complete Blender 5.0 Python script at {py_path} for Scene {scene_idx}. "
            f"Scene spec: {spec_json}. Duration: {target_dur:.2f}s at 24 fps ({n_frames} frames). "
            f"Rules: 1) 1080x1920 vertical 9:16, dark cosmic neon Unreal-like style, bright Emission shaders, smooth 3D camera motion. "
            f"2) Output PNG frames ONLY: scene.render.image_settings.file_format = 'PNG' and scene.render.filepath = '{frames_dir}/frame_' (NEVER FFMPEG). "
            f"3) Blender 5.0: NEVER use scene.node_tree, scene.use_nodes, or Compositor. "
            f"4) Support env TEST_FRAME=1: if os.environ.get('TEST_FRAME') == '1', set frame_end = frame_start so only 1 frame renders during test. "
            f"5) Fast CPU render settings (16-24 samples). "
            f"6) Write {py_path} and verify it by running: TEST_FRAME=1 blender -b --python-exit-code 1 -P {py_path}"
        )
        print(f"[OpenCode Scene {scene_idx}] Writing & testing Blender 5.0 scene with DeepSeek Free...", flush=True)
        oc_gen = subprocess.run(
            ["opencode", "run", "-m", "opencode/deepseek-v4.1-flash-free", gen_prompt],
            capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=240
        )
        print((oc_gen.stdout or oc_gen.stderr)[-600:], flush=True)
        if os.path.exists(py_path):
            code = open(py_path, encoding="utf-8").read()
    for attempt in range(3):
        if os.path.exists(raw_mp4):
            os.remove(raw_mp4)
        os.makedirs(frames_dir, exist_ok=True)
        for old_f in os.listdir(frames_dir):
            os.remove(os.path.join(frames_dir, old_f))
        # Sanitize Blender code: force PNG frames instead of unsupported FFMPEG
        clean_code = re.sub(r"file_format\s*=\s*['\"]FFMPEG['\"]", "file_format = 'PNG'", code)
        clean_code = re.sub(r"^.*\.ffmpeg\..*$", "", clean_code, flags=re.M)
        clean_code = re.sub(r"(\.render\.filepath\s*=\s*).*", f"\\1'{frames_dir}/frame_'", clean_code)
        with open(py_path, "w", encoding="utf-8") as f:
            f.write(clean_code)
        res = subprocess.run(["blender", "-b", "--python-exit-code", "1", "-P", py_path], capture_output=True, text=True)
        pngs = sorted([f for f in os.listdir(frames_dir) if f.endswith(".png")])
        if res.returncode == 0 and pngs:
            subprocess.run([
                "ffmpeg", "-y", "-framerate", "24", "-pattern_type", "glob",
                "-i", f"{frames_dir}/*.png", "-c:v", "libx264", "-pix_fmt", "yuv420p", raw_mp4
            ], check=True)
        if res.returncode == 0 and os.path.exists(raw_mp4) and os.path.getsize(raw_mp4) > 5000:
            break
        print(f"[Blender Scene {scene_idx}] Error (attempt {attempt + 1}), auto-fixing...", flush=True)
        print((res.stderr or res.stdout)[-800:], flush=True)
        err_tail = (res.stderr or res.stdout)[-1500:]
        oc_prompt = (
            f"Fix the Blender 5.0 Python script at {py_path} so that running "
            f"'blender -b --python-exit-code 1 -P {py_path}' succeeds and renders PNG frames into '{frames_dir}/frame_'. "
            f"Rules: 1) NEVER use FFMPEG in image_settings.file_format (use 'PNG'). "
            f"2) NEVER use scene.node_tree, scene.use_nodes, or Compositor (removed in Blender 5.0). "
            f"3) Keep bright neon Emission shaders and 1080x1920 vertical framing. "
            f"4) Edit {py_path} directly and test it with blender until PNGs exist in {frames_dir}/.\n"
            f"Last Error:\n{err_tail}"
        )
        print(f"[OpenCode Agent Scene {scene_idx}] Fixing with opencode/deepseek-v4.1-flash-free...", flush=True)
        oc_res = subprocess.run(
            ["opencode", "run", "-m", "opencode/deepseek-v4.1-flash-free", oc_prompt],
            capture_output=True, text=True, timeout=180
        )
        print((oc_res.stdout or oc_res.stderr)[-600:], flush=True)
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
