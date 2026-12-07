# Goofyvill Studio MCP

A [FastMCP](https://gofastmcp.com) connector that lets Claude make **Silly Facts** kids' YouTube Shorts
from a Remotion template.

| Tool | What it does |
|---|---|
| `list_episodes` | Every episode, its facts, rendered video and studio status, emoji already used, next number |
| `create_episode` | Checks and saves a new episode: real emoji, short lines, one pink ALL-CAPS word, cool background colors (auto-picked) |
| `preview_episode` | Renders one card per fact and returns them as one image to check before rendering |
| `render_episode` | Renders the video, then checks length, 1080x1920 and sound; copies it to the studio only if it passes |
| `score_title` | Scores a YouTube title and thumbnail words out of 100 (yt-package linter) |
| `add_to_studio` | Puts the video at the top of the Video Studio's FREE list |

## Use it

```bash
claude mcp add -s user goofyvill -- uv run --quiet --with fastmcp python /path/to/goofyvill_server.py
```

Paths (environment variables): `SILLY_FACTS_DIR` (the Remotion project, default `/home/user/lean-mcp/silly-facts`),
`GOOFYVILL_STUDIO_DIR` (the Video Studio page folder), `YT_SKILL_DIR` (a clone of `Jakeschincariol/youtube-agent-skill`).

Needs: Python 3.10+, `uv`, Node with the Remotion project installed, `ffmpeg`/`ffprobe`.
