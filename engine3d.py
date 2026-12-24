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
FREEAI_KEY = os.environ.get("FREEAI_API_KEY", "").strip()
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


def call_ai_json(prompt: str, required_keys=("blender_code",)) -> dict:
    if FREEAI_KEY:
        url = "https://www.freeai.com/api/v1/chat/completions"
        headers = {"Authorization": f"Bearer {FREEAI_KEY}", "Content-Type": "application/json"}
        payload = {
            "model": "auto/coding:free",
            "messages": [
                {"role": "system", "content": "Return ONLY valid raw JSON. No markdown fences, no extra text."},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.55,
        }
        for attempt in range(3):
            try:
                with API_LOCK:
                    time.sleep(2)
                    r = requests.post(url, headers=headers, json=payload, timeout=240)
                if r.status_code == 200:
                    parsed = parse_safe_json(r.json()["choices"][0]["message"]["content"])
                    if all(k in parsed and str(parsed[k]).strip() for k in required_keys):
                        print("Provider: FreeAI (auto/coding:free)", flush=True)
                        return parsed
                else:
                    print(f"FreeAI skipped ({r.status_code}): {r.text[:150]}", flush=True)
                    time.sleep(5)
            except Exception as e:
                print(f"FreeAI error: {e}", flush=True)
                time.sleep(4)

    if not GEMINI_KEY:
        raise RuntimeError("FreeAI failed and GEMINI_API_KEY is missing.")

    models = ["gemini-helium", "gemini-3.8-flash", "gemini-3.5-flash-lite"]
    last_err = ""
    for rnd in range(3):
        for m in models:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent?key={GEMINI_KEY}"
            payload = {
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"responseMimeType": "application/json", "temperature": 0.6},
            }
            try:
                with API_LOCK:
                    time.sleep(4)
                    r = requests.post(url, json=payload, timeout=240)
                if r.status_code == 200:
                    parts = r.json()["candidates"][0]["content"]["parts"]
                    txt = "\n".join(p.get("text", "") for p in parts if not p.get("thought") and "text" in p)
                    parsed = parse_safe_json(txt)
                    if all(k in parsed for k in required_keys):
                        print(f"Provider: Gemini ({m})", flush=True)
                        return parsed
                last_err = f"{m} -> {r.status_code}"
                time.sleep(10 + rnd * 8)
            except Exception as e:
                last_err = str(e)
    raise RuntimeError(f"All AI providers failed: {last_err}")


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


def build_storyboard() -> dict:
    prompt = (
        "You are an elite 3D Blender & Motion Graphics Director (Unreal Engine neon sci-fi aesthetic + 3Blue1Brown clarity).\n"
        "Design a jaw-dropping 9:16 vertical 3D math video lasting 95 to 120 seconds (6 scenes).\n"
        f"TOPIC: {TOPIC}\n"
        f"USER FEEDBACK: {FEEDBACK if FEEDBACK else 'None'}\n\n"
        "Return STRICT JSON ONLY with keys:\n"
        "- 'title': short catchy title (max 5 words)\n"
        "- 'scenes': list of 6 objects, each with:\n"
        "   - 'scene_num': integer 1..6\n"
        "   - 'chapter_title': short 2-4 word HUD header\n"
        "   - 'hud_equation': clean short equation/text for the Remotion HUD overlay (e.g. 'a^2 + b^2 = c^2')\n"
        "   - 'narration': 30 to 42 words punchy English voiceover (no stage directions)\n"
        "   - 'target_duration': float 14.0 to 18.0\n"
        "   - 'visual_3d_plan': exact 3D Blender objects (glowing spheres, toruses, cubes, curves, glowing grid floor, camera orbit).\n"
    )
    return call_ai_json(prompt, required_keys=("title", "scenes"))


def generate_blender_code(scene: dict, target_dur: float, fps: int = 24) -> str:
    frames = max(48, int(round(target_dur * fps)))
    prompt = (
        "You are a Master Blender 4.0 Python (`bpy`) 3D Animator.\n"
        f"Write a COMPLETE, BUG-FREE headless Blender Python script for Scene {scene['scene_num']}/6.\n"
        f"CHAPTER: {scene['chapter_title']}\n"
        f"3D VISUAL PLAN: {scene['visual_3d_plan']}\n"
        f"EXACT FRAME COUNT: {frames} frames at {fps} fps (1080x1920 vertical).\n\n"
        "### STRICT BLENDER 4.0 HEADLESS RULES (ZERO ERRORS):\n"
        "1. Start with `import bpy, math` and clear the scene: `bpy.ops.wm.read_factory_settings(use_empty=True)`.\n"
        "2. Set render engine to `CYCLES` on `CPU` with fast cinema settings:\n"
        "   `scene = bpy.context.scene`\n"
        "   `scene.render.engine = 'CYCLES'`\n"
        "   `scene.cycles.device = 'CPU'`\n"
        "   `scene.cycles.samples = 12`\n"
        "   `scene.cycles.use_denoising = True`\n"
        "   `scene.cycles.max_bounces = 2`\n"
        "   `scene.render.resolution_x = 1080`\n"
        "   `scene.render.resolution_y = 1920`\n"
        "   `scene.render.resolution_percentage = 100`\n"
        f"   `scene.render.fps = {fps}`\n"
        f"   `scene.frame_start = 1; scene.frame_end = {frames}`\n"
        "   `scene.render.image_settings.file_format = 'FFMPEG'`\n"
        "   `scene.render.ffmpeg.format = 'MPEG4'`\n"
        "   `scene.render.ffmpeg.codec = 'H264'`\n"
        f"   `scene.render.filepath = 'build/raw_{scene['scene_num']}.mp4'`\n"
        "3. WORLD & NEON MATERIALS: Set dark deep-space world background `(0.01, 0.015, 0.035, 1.0)`. "
        "Create glowing `Emission` materials (cyan `(0, 0.96, 0.83, 1)`, magenta `(0.95, 0.35, 0.71, 1)`, gold `(1.0, 0.89, 0.25, 1)`) "
        "with `Strength = 6.0` so objects glow like Unreal Engine neon.\n"
        "4. CAMERA & ANIMATION: Add a Camera pointing at `(0, 0, 0)` using a Track-To constraint or clean rotation, "
        "and animate smooth 3D orbital camera motion + object transforms using `obj.keyframe_insert(data_path=..., frame=...)`.\n"
        "5. End the script with `bpy.ops.render.render(animation=True)`.\n"
        "6. NEVER use deprecated Blender 2.8/3.x properties (e.g. no `use_bloom`, no `Principled BSDF` specular/subsurface legacy names). Stick to `ShaderNodeEmission` and `ShaderNodeBsdfPrincipled` with `Base Color`, `Metallic`, `Roughness`.\n\n"
        "Return STRICT JSON ONLY with key 'blender_code'."
    )
    res = call_ai_json(prompt, required_keys=("blender_code",))
    return res["blender_code"]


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
            target_dur = float(sc.get("target_duration", 15.0))
        code = generate_blender_code(sc, target_dur, fps=24)
        with open(f"build/scene_{idx}.py", "w", encoding="utf-8") as sf:
            sf.write(code)
        return {
            "scene_num": idx,
            "chapter_title": sc.get("chapter_title", f"Scene {idx}"),
            "hud_equation": sc.get("hud_equation", ""),
            "narration": nar,
            "target_duration": target_dur,
            "blender_code": code,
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
    for attempt in range(3):
        if os.path.exists(raw_mp4):
            os.remove(raw_mp4)
        res = subprocess.run(["blender", "-b", "--python-exit-code", "1", "-P", py_path], capture_output=True, text=True)
        if res.returncode == 0 and os.path.exists(raw_mp4) and os.path.getsize(raw_mp4) > 5000:
            break
        print(f"[Blender Scene {scene_idx}] Error (attempt {attempt + 1}), auto-fixing...", flush=True)
        print((res.stderr or res.stdout)[-800:], flush=True)
        fixed = call_ai_json(
            f"Fix this Blender 4.0 Python error. Ensure it renders to 'build/raw_{scene_idx}.mp4'. Return ONLY JSON with key 'blender_code':\n{(res.stderr or res.stdout)[-1500:]}\nCODE:\n{code}",
            required_keys=("blender_code",),
        )
        code = fixed["blender_code"]
        with open(py_path, "w", encoding="utf-8") as f:
            f.write(code)
    else:
        raise RuntimeError(f"Blender Scene {scene_idx} failed after 3 attempts.")

    raw_dur = max(0.5, get_duration(raw_mp4))
    ratio = max(0.7, min(1.6, target_dur / raw_dur))
    synced_mp4 = f"build/synced_{scene_idx}.mp4"
    subprocess.run([
        "ffmpeg", "-y", "-i", raw_mp4,
        "-vf", f"setpts={ratio:.4f}*PTS,tpad=stop_mode=clone:stop_duration=10,fps=30",
        "-t", f"{target_dur:.3f}",
        "-an", "-c:v", "libx264", "-preset", "fast", "-crf", "17", "-pix_fmt", "yuv420p",
        synced_mp4,
    ], check=True)
    print(f"[Blender Scene {scene_idx}] 1080p 3D Render Done!", flush=True)


def generate_bgm_sfx(total_dur: float, boundaries: list, out_wav: str = "build/bgm_sfx.wav") -> str:
    sr = 44100
    n = int(sr * max(2.0, total_dur))
    t = np.linspace(0, total_dur, n, endpoint=False)
    pulse = 0.7 + 0.3 * np.sin(2 * np.pi * (110.0 / 60.0) * t) ** 4
    bgm = (0.20 * np.sin(2 * np.pi * 110 * t) + 0.12 * np.sin(2 * np.pi * 164.81 * t) + 0.08 * np.sin(2 * np.pi * 220 * t)) * pulse
    sfx = np.zeros_like(t)
    for b in [0.0] + boundaries:
        idx = int(b * sr)
        w = int(0.45 * sr)
        if idx + w < n:
            wt = np.linspace(0, 0.45, w)
            sfx[idx:idx + w] += np.random.normal(0, 1, w) * (np.sin(np.pi * wt / 0.45) ** 2) * 0.28
    mix = np.clip(bgm * (0.65 if AUDIO_MODE == "music" else 0.34) + sfx * 0.65, -0.95, 0.95)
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
    bgm_sfx = generate_bgm_sfx(total_dur + 0.5, boundaries[:-1])
    out = "build/final_1080p.mp4"

    # Neon Bloom Glow + Hyperframes-style Top Progress Bar
    glow_hud = (
        "[0:v]split=2[orig][blur];"
        "[blur]gblur=sigma=14:steps=2[glow];"
        "[orig][glow]blend=all_mode=screen:all_opacity=0.42,"
        "vignette=PI/6,eq=contrast=1.08:saturation=1.25"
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
            f"{glow_hud},ass={ass}[v];"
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
            "-filter_complex", f"{glow_hud}[v]",
            "-map", "[v]", "-map", "1:a", "-t", f"{total_dur:.2f}",
            "-c:v", "libx264", "-preset", "fast", "-crf", "17", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", out,
        ], check=True)
    print(f"MASTERED 1080p 3D BLENDER VIDEO ({total_dur:.1f}s): {out}", flush=True)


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
