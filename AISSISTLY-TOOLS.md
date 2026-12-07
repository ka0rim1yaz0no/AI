# AI/SSISTLY design tools

Checked on December 7, 2026. The design tools run on this PC. None of the installations below requires a payment card, hosted storage or a metered service.

| Tool | Status on this PC | Use for a photography portfolio |
| --- | --- | --- |
| UI/UX Pro Max | npm's global package list and `uipro --version` reported version 2.15.0. The installed Codex skill returned a Photography Studio result from its local search. | Use the local design database to explore type, layout and accessibility choices. [Official npm installation](https://github.com/nextlevelbuilder/ui-ux-pro-max-skill#using-cli-recommended) |
| Anthropic frontend-design | The Codex catalog exposes the skill. The installed `anthropic-frontend-design/SKILL.md` matched the official upstream file after normalizing line endings. | Use it to design the gallery around the subject and sequence of photographs. [Anthropic skill](https://github.com/anthropics/skills/tree/main/skills/frontend-design) |
| GSAP | Core, React, Timeline, ScrollTrigger and Performance skills are installed. The standard no-charge license covers animation on commercial portfolio and trade websites. | Coordinate a hero entrance, image reveals and gallery transitions. [Official skills](https://github.com/greensock/gsap-skills) · [License](https://gsap.com/community/standard-license/) |
| Lenis | The publisher’s Lenis skill and a local integration guide are installed. | Synchronize gallery scrolling with GSAP for visitors who allow motion. [Official skill](https://github.com/darkroomengineering/lenis/tree/main/skills/lenis) |
| React Bits | The installed `react-bits-integration` skill is locally authored. The publisher provides the components. | Select individual gallery interactions and check their keyboard and touch behavior. The license permits commercial websites and restricts resale of components. [Components](https://github.com/DavidHDev/react-bits) · [License](https://github.com/DavidHDev/react-bits/blob/main/LICENSE.md) |
| Vanta | Skipped. Its animated-background renderer would add GPU work alongside the requested Three.js scene. | For an image-led portfolio, reserve rendering time and visual emphasis for the photographs. [Vanta](https://github.com/tengbao/vanta) |

To reproduce the UI/UX Pro Max installation on another PC with Node.js and npm, open PowerShell in the target project and run the following commands.

```powershell
npm install --global ui-ux-pro-max-cli
uipro init --ai codex
uipro --version
```

## Blender Lab MCP

Blender 5.2.3 LTS, Blender Lab’s MCP add-on 1.0.3, and the Codex client entry were already installed. A read-only scene inspection through Codex returned the default Camera, Cube and Light after the local bridge started. The bridge binds to loopback and is separate from the web app. [Blender Lab installation](https://www.blender.org/lab/mcp-server/) · [Windows client setup](https://projects.blender.org/lab/blender_mcp/wiki/Setup)

After a reboot, start a headless authoring session by running the following in PowerShell. Leave that terminal open while working. Press **Ctrl+C** in that terminal to stop it.

```powershell
& 'C:\Program Files\Blender Foundation\Blender 5.2\blender.exe' --background --online-mode --command blender_mcp --host 127.0.0.1 --port 9876
```

To use the scene in the Blender desktop window, stop the headless bridge first. Open the desired file, enable **Allow Online Access** in Blender's System preferences and start the MCP server in the add-on preferences on port 9876. In Codex, ask “List the objects in my current Blender scene” to verify which scene is connected.

The setup check started a hidden bridge with the default scene. To stop that specific bridge, run the following command in PowerShell. It matches the background command and its loopback port.

```powershell
Get-CimInstance Win32_Process -Filter "Name='blender.exe'" |
  Where-Object { $_.CommandLine -match '--background\s+--online-mode\s+--command\s+blender_mcp\s+--host\s+127\.0\.0\.1\s+--port\s+9876(?:\s|$)' } |
  ForEach-Object { Stop-Process -Id $_.ProcessId }
```
