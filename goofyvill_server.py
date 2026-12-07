"""Goofyvill Studio: a FastMCP connector for making "Silly Facts" kids' videos.

Run:  uv run --with fastmcp python goofyvill_server.py
Add to Claude Code:
  claude mcp add -s user goofyvill -- uv run --quiet --with fastmcp python /path/to/goofyvill_server.py
Set SILLY_FACTS_DIR if the Silly Facts Remotion project is not at /home/user/lean-mcp/silly-facts.
"""
from __future__ import annotations

import colorsys
import json
import os
import re
import subprocess
from pathlib import Path
from typing import Annotated, Optional

from fastmcp import FastMCP
from fastmcp.utilities.types import Image
from pydantic import BaseModel, Field

ROOT = Path(os.environ.get("SILLY_FACTS_DIR", "/home/user/lean-mcp/silly-facts"))
STUDIO = Path(os.environ.get("GOOFYVILL_STUDIO_DIR", "/home/user/lean-mcp/video-app"))
YT_SKILL = Path(os.environ.get("YT_SKILL_DIR", "/home/user/repos/youtube-agent-skill"))
PREVIEWS = Path(os.environ.get("GOOFYVILL_PREVIEW_DIR", ROOT / "out" / "previews"))
EPISODES = ROOT / "episodes"
OUT = ROOT / "out"

# Timing must match src/Composition.tsx
FPS, INTRO, FACT, OUTRO = 30, 78, 129, 57
LINE1_SOFT, LINE2_SOFT, LINE_HARD = 26, 22, 34
DEFAULT_TEXT = {"introTop": "Did you", "introBig": "KNOW?!", "outroTop": "Which fact was", "outroBig": "the SILLIEST?"}

# Cool backgrounds only, so the pink #ff3d7f highlight always stands out. Each was tested in a render.
PALETTE = [
    ("#e8f7e4", "#c4ebb8", "#ff5d8f"),  # mint
    ("#e6ecff", "#c3d1ff", "#ff8a3d"),  # periwinkle
    ("#dff3ff", "#b3e0fa", "#7b61ff"),  # sky
    ("#ece6ff", "#cfc2ff", "#00a896"),  # lavender
    ("#e4f7f1", "#bfeadb", "#ff4f4f"),  # seafoam
    ("#e0f4ff", "#b8e3fa", "#2b7de9"),  # ice blue
    ("#e6f2e1", "#c7e4bb", "#1f9d55"),  # sage
    ("#dff6f6", "#b5e8e8", "#5b5bd6"),  # aqua
]

mcp = FastMCP(
    "Goofyvill Studio",
    instructions=(
        "Makes 'Silly Facts' kids' YouTube Shorts (ages 4-8) from a Remotion template. "
        "Workflow: list_episodes (see used facts, pick the next number) -> create_episode "
        "(5 true, sourced, kid-friendly facts; one ALL-CAPS word on line2 turns pink) -> "
        "preview_episode (look at the cards) -> render_episode -> score_title -> add_to_studio. "
        "Publishing the studio page and uploading to YouTube are done with other tools."
    ),
)


class FactIn(BaseModel):
    emoji: str = Field(description="One emoji that clearly shows the subject, e.g. 🦘. Never a generic stand-in.")
    line1: str = Field(description=f"First line, about {LINE1_SOFT} characters max, e.g. \"Kangaroos can't walk\"")
    line2: str = Field(description=f"Second line, about {LINE2_SOFT} characters max, with ONE word in ALL CAPS, e.g. \"BACKWARDS!\"")
    bg1: Optional[str] = Field(None, description="Optional light background hex. Leave empty to auto-pick a tested cool color.")
    bg2: Optional[str] = Field(None, description="Optional deeper background hex (pairs with bg1).")
    blob: Optional[str] = Field(None, description="Optional blob character hex color.")


def _is_big(word: str) -> bool:
    # Same rule as isBig() in src/Composition.tsx: these words render pink.
    return len(word) > 2 and word == word.upper() and bool(re.search(r"[A-Z]", word))


EMOJI_RANGES = ((0x1F000, 0x1FAFF), (0x2600, 0x27BF), (0x2B00, 0x2BFF), (0x2300, 0x23FF), (0x1FC00, 0x1FFFF))
EMOJI_PARTS = {0x200D, 0xFE0F, 0x20E3} | set(range(0x1F3FB, 0x1F400)) | set(range(0xE0020, 0xE0080))


def _is_emoji(s: str) -> bool:
    # Every code point must be an emoji or an emoji joiner/modifier; at least one must be a real emoji.
    s = s.strip()
    if not s or len(s) > 32:
        return False
    in_range = lambda c: any(a <= ord(c) <= b for a, b in EMOJI_RANGES)
    return all(in_range(c) or ord(c) in EMOJI_PARTS for c in s) and any(in_range(c) for c in s)


def _hex_ok(h: str) -> bool:
    return bool(re.fullmatch(r"#[0-9a-fA-F]{6}", h or ""))


def _too_warm(h: str) -> bool:
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (1, 3, 5))
    hue, _light, sat = colorsys.rgb_to_hls(r, g, b)
    return sat > 0.2 and (hue * 360 < 70 or hue * 360 > 290)


MISSING = (f"The Silly Facts project is not at {ROOT}. Clone the private repo TristianWilliams/goofyvill-silly-facts "
           f"there (Composio GitHub tools), run ./setup.sh, then try again.")


def _load(n: int) -> dict:
    return json.loads((EPISODES / f"ep{n}.json").read_text())


def _try_load(n: int) -> tuple[Optional[dict], Optional[str]]:
    """Load an episode, or return why it can't be read (so one broken file never breaks every tool)."""
    try:
        d = _load(n)
        if not isinstance(d.get("facts"), list):
            return None, f"ep{n}.json has no facts list"
        return d, None
    except (OSError, ValueError) as e:
        return None, f"ep{n}.json can't be read: {e}"


def _episode_numbers() -> list[int]:
    return sorted(int(m.group(1)) for p in EPISODES.glob("ep*.json") if (m := re.fullmatch(r"ep(\d+)\.json", p.name)))


def _studio_files() -> set[str]:
    page = STUDIO / "index.html"
    if not page.exists():
        return set()
    line = next((ln for ln in page.read_text().splitlines() if ln.lstrip().startswith("const FREE=[")), "")
    return set(re.findall(r'file:"([^"]+)"', line))


def _probe(path: Path) -> dict:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type,width,height",
                        "-of", "json", str(path)], capture_output=True, text=True, timeout=60)
    d = json.loads(r.stdout or "{}")
    streams = d.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), {})
    return {"seconds": round(float(d.get("format", {}).get("duration", 0)), 2),
            "width": video.get("width"), "height": video.get("height"),
            "has_audio": any(s.get("codec_type") == "audio" for s in streams)}


def _video_for(n: int) -> Optional[Path]:
    for p in (OUT / f"silly-facts-ep{n}.mp4", STUDIO / f"silly-facts-ep{n}.mp4"):
        if p.exists():
            return p
    return None


def _fact_frame(i: int) -> int:
    return INTRO + FACT * i + 100  # well into fact i (0-based), after the words pop in


@mcp.tool(annotations={"readOnlyHint": True})
def list_episodes() -> dict:
    """List every Silly Facts episode: its facts, whether its video is rendered, and whether it's in the Video Studio.
    Use it first to avoid repeating facts and to pick the next episode number."""
    if not ROOT.exists():
        return {"ok": False, "error": MISSING}
    studio = _studio_files()
    eps, used = [], {}
    for n in _episode_numbers():
        d, err = _try_load(n)
        if err:
            eps.append({"number": n, "error": err})
            continue
        facts = [f"{f.get('emoji', '')} {f.get('line1', '')} {f.get('line2', '')}" for f in d["facts"]]
        for f in d["facts"]:
            used.setdefault(f.get("emoji", ""), []).append(n)
        vid = _video_for(n)
        eps.append({"number": n, "facts": facts, "video": str(vid) if vid else None,
                    "in_studio": f"silly-facts-ep{n}.mp4" in studio})
    nums = _episode_numbers()
    return {"episodes": eps, "next_number": (max(nums) + 1) if nums else 1,
            "emoji_already_used": {e: ns for e, ns in used.items()}}


@mcp.tool
def create_episode(
    number: Annotated[int, Field(ge=1, le=999, description="Episode number; the file becomes episodes/epN.json")],
    facts: Annotated[list[FactIn], Field(min_length=1, max_length=10, description="The facts in order; 5 is the usual length")],
    overwrite: Annotated[bool, Field(description="Replace an existing episode file")] = False,
) -> dict:
    """Check and save a new Silly Facts episode. Rejects bad emoji, overlong lines, missing pink words and
    warm backgrounds; picks tested colors when none are given; warns about emoji used in earlier episodes
    (the facts themselves must still be new, true, sourced and kid-friendly)."""
    if not ROOT.exists():
        return {"ok": False, "errors": [MISSING]}
    path = EPISODES / f"ep{number}.json"
    if path.exists() and not overwrite:
        return {"ok": False, "errors": [f"{path.name} already exists. Pick another number or set overwrite=true."]}
    errors, warnings = [], []
    used = {}
    for n in _episode_numbers():
        d, err = _try_load(n) if n != number else (None, None)
        if err:
            warnings.append(f"Skipped {err}.")
        for f in (d or {}).get("facts", []):
            used.setdefault(f.get("emoji", ""), []).append(n)
    start = (number * 3) % len(PALETTE)
    out_facts = []
    for i, f in enumerate(facts, 1):
        tag = f"Fact {i} ({f.emoji})"
        if not _is_emoji(f.emoji):
            errors.append(f"{tag}: emoji must be a real emoji with no letters or numbers.")
        for name, text, soft in (("line1", f.line1, LINE1_SOFT), ("line2", f.line2, LINE2_SOFT)):
            if not text.strip():
                errors.append(f"{tag}: {name} is empty.")
            elif len(text) > LINE_HARD:
                errors.append(f"{tag}: {name} is {len(text)} characters; keep it under {LINE_HARD} (aim for {soft}).")
            elif len(text) > soft:
                warnings.append(f"{tag}: {name} is {len(text)} characters, so its text will shrink. Aim for {soft}.")
        big2 = [w for w in f.line2.split() if _is_big(w)]
        big1 = [w for w in f.line1.split() if _is_big(w)]
        if not big2 and not big1:
            errors.append(f"{tag}: put ONE key word in ALL CAPS on line2 so it turns pink.")
        elif len(big2) != 1:
            warnings.append(f"{tag}: line2 has {len(big2)} pink words {big2}; one is best.")
        if big1:
            warnings.append(f"{tag}: line1 has pink words {big1}; usually only line2 has one.")
        if f.emoji in used:
            warnings.append(f"{tag}: {f.emoji} was already in episode(s) {used[f.emoji]}. Make sure the fact is new.")
        bg1, bg2, blob = PALETTE[(start + i - 1) % len(PALETTE)]
        bg1, bg2, blob = f.bg1 or bg1, f.bg2 or bg2, f.blob or blob
        for name, h in (("bg1", bg1), ("bg2", bg2), ("blob", blob)):
            if not _hex_ok(h):
                errors.append(f"{tag}: {name} must be a hex color like #e0f4ff.")
        if _hex_ok(bg1) and _hex_ok(bg2) and (_too_warm(bg1) or _too_warm(bg2)):
            errors.append(f"{tag}: pink, red, orange or yellow backgrounds hide the pink word. Use a cool color or leave it empty.")
        out_facts.append({"emoji": f.emoji.strip(), "line1": f.line1.strip(), "line2": f.line2.strip(),
                          "bg1": bg1, "bg2": bg2, "blob": blob})
    for a, b in zip(out_facts, out_facts[1:]):
        if a["blob"].lower() == b["blob"].lower():
            warnings.append(f"Facts {a['emoji']} and {b['emoji']} are next to each other with the same blob color.")
    if errors:
        return {"ok": False, "errors": errors, "warnings": warnings}
    episode = {**DEFAULT_TEXT, "facts": out_facts}
    EPISODES.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(episode, ensure_ascii=False, indent=2) + "\n")
    seconds = (INTRO + FACT * len(out_facts) + OUTRO) / FPS
    return {"ok": True, "file": str(path), "seconds": round(seconds, 1), "warnings": warnings,
            "next": "Call preview_episode to look at the cards before rendering."}


@mcp.tool(annotations={"readOnlyHint": True})
def preview_episode(number: Annotated[int, Field(ge=1, description="Episode number")]) -> list:
    """Render one still per fact and return them side by side as one image, so the cards can be checked
    (text inside the frame, emoji matches, pink word readable) before the full render. Takes about 10 s per fact."""
    if not (EPISODES / f"ep{number}.json").exists():
        return [MISSING if not ROOT.exists() else f"episodes/ep{number}.json does not exist. Call create_episode first."]
    d, err = _try_load(number)
    if err or not d["facts"]:
        return [err or f"ep{number}.json has no facts."]
    PREVIEWS.mkdir(parents=True, exist_ok=True)
    stills = []
    for i in range(len(d["facts"])):
        png = PREVIEWS / f"ep{number}-fact{i + 1}.png"
        r = subprocess.run(["npx", "remotion", "still", "SillyFacts", str(png), f"--props=episodes/ep{number}.json",
                            f"--frame={_fact_frame(i)}", "--log=error"], cwd=ROOT, capture_output=True, text=True, timeout=300)
        if r.returncode != 0 or not png.exists():
            return [f"Still for fact {i + 1} failed: {(r.stderr or r.stdout)[-800:]}"]
        stills.append(png)
    sheet = PREVIEWS / f"ep{number}-sheet.jpg"
    args = ["ffmpeg", "-v", "error", "-y"]
    for p in stills:
        args += ["-i", str(p)]
    chains = "".join(f"[{i}:v]scale=270:480[s{i}];" for i in range(len(stills)))
    if len(stills) > 1:
        graph = chains + "".join(f"[s{i}]" for i in range(len(stills))) + f"hstack=inputs={len(stills)}[out]"
    else:
        graph = chains + "[s0]null[out]"
    subprocess.run(args + ["-filter_complex", graph, "-map", "[out]", "-q:v", "3", str(sheet)],
                   check=True, capture_output=True, timeout=120)
    summary = {"sheet": str(sheet), "stills": [str(p) for p in stills],
               "check": "Text inside the frame and not squashed; emoji matches the animal; pink word readable."}
    return [Image(path=sheet), json.dumps(summary, ensure_ascii=False)]


@mcp.tool
def render_episode(
    number: Annotated[int, Field(ge=1, description="Episode number")],
    copy_to_studio: Annotated[bool, Field(description="Also copy the mp4 into the Video Studio folder")] = True,
) -> dict:
    """Render the full episode video, then check it: length, 1080x1920, sound present and not silent.
    Rendering takes about 1-2 minutes; a 5-fact video is about 26 seconds long. Only copies to the studio if every check passes."""
    if not (EPISODES / f"ep{number}.json").exists():
        return {"ok": False, "error": MISSING if not ROOT.exists() else f"episodes/ep{number}.json does not exist. Call create_episode first."}
    OUT.mkdir(exist_ok=True)
    mp4 = OUT / f"silly-facts-ep{number}.mp4"
    r = subprocess.run(["npx", "remotion", "render", "SillyFacts", str(mp4), f"--props=episodes/ep{number}.json",
                        "--log=error"], cwd=ROOT, capture_output=True, text=True, timeout=1200)
    if r.returncode != 0 or not mp4.exists():
        return {"ok": False, "error": (r.stderr or r.stdout)[-1500:]}
    try:
        info = _probe(mp4)
        vol = subprocess.run(["ffmpeg", "-i", str(mp4), "-af", "volumedetect", "-vn", "-f", "null", "-"],
                             capture_output=True, text=True, timeout=120).stderr
    except (OSError, subprocess.SubprocessError, ValueError) as e:
        return {"ok": False, "file": str(mp4), "error": f"Rendered, but checking it failed (is ffmpeg installed?): {e}"}
    mean = re.search(r"mean_volume: (-?[\d.]+) dB", vol)
    info["mean_volume_db"] = float(mean.group(1)) if mean else None
    expected = round((INTRO + FACT * len(_load(number)["facts"]) + OUTRO) / FPS, 1)
    problems = []
    if abs(info["seconds"] - expected) > 0.5:
        problems.append(f"length {info['seconds']} s, expected about {expected} s")
    if (info["width"], info["height"]) != (1080, 1920):
        problems.append(f"size {info['width']}x{info['height']}, expected 1080x1920")
    if not info["has_audio"] or (info["mean_volume_db"] is not None and info["mean_volume_db"] < -50):
        problems.append("no sound or silent")
    result = {"ok": not problems, "file": str(mp4), **info, "problems": problems}
    if problems:
        result["note"] = "Not copied to the studio because the checks failed."
    elif copy_to_studio and STUDIO.exists():
        dest = STUDIO / mp4.name
        dest.write_bytes(mp4.read_bytes())
        result["studio_file"] = str(dest)
    return result


@mcp.tool(annotations={"readOnlyHint": True})
def score_title(
    title: Annotated[str, Field(description="YouTube title to check")],
    thumbnail_text: Annotated[str, Field(description="Words on the thumbnail, if any")] = "",
) -> dict:
    """Score a YouTube title (and thumbnail words) out of 100 with the yt-package linter: length cut-offs,
    phone truncation, numbers, and title/thumbnail repeats. Aim for 100 and under 60 characters."""
    script = YT_SKILL / "skills" / "yt-package" / "title.py"
    if not script.exists():
        return {"ok": False, "error": f"Title linter not found at {script}. Clone Jakeschincariol/youtube-agent-skill there."}
    args = ["python3", "-I", str(script), "--title", title, "--json"]
    if thumbnail_text:
        args += ["--thumb", thumbnail_text]
    r = subprocess.run(args, capture_output=True, text=True, timeout=60)
    try:
        data = json.loads(r.stdout)
        return {"ok": True, "result": data[0] if isinstance(data, list) and data else data}
    except json.JSONDecodeError:
        return {"ok": False, "error": (r.stderr or r.stdout)[-800:]}


@mcp.tool
def add_to_studio(
    number: Annotated[int, Field(ge=1, description="Episode number")],
    title: Annotated[str, Field(description="Title shown in the Video Studio list")],
) -> dict:
    """Put the episode's video at the top of the Video Studio's FREE list (edits the local index.html).
    Afterwards, publish index.html and the mp4 with the artifact publishing tool."""
    page = STUDIO / "index.html"
    name = f"silly-facts-ep{number}.mp4"
    if not (STUDIO / name).exists():
        return {"ok": False, "error": f"{name} is not in {STUDIO}. Call render_episode first."}
    html = page.read_text()
    if f'file:"{name}"' in html:
        return {"ok": True, "changed": False, "note": f"{name} is already in the studio list."}
    if html.count("const FREE=[") != 1:
        return {"ok": False, "error": "Could not find the FREE list in index.html."}
    safe_title = json.dumps(title, ensure_ascii=False).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    entry = "{file:" + json.dumps(name) + ",title:" + safe_title + "},"
    page.write_text(html.replace("const FREE=[", "const FREE=[" + entry, 1))
    return {"ok": True, "changed": True, "files_to_publish": [str(page), str(STUDIO / name)]}


if __name__ == "__main__":
    mcp.run()
