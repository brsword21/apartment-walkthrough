---
title: "Floor plan to Unreal Engine 5 walkthrough"
description: "Turn an apartment floor plan (PDF or DXF) into a furnished, photoreal Unreal Engine 5.8 interior that buyers walk through in the browser. Open source, Apache 2.0."
---

![Walking through a sample apartment](screenshots/walk.png)

**ArchViz UE5** is an open-source architectural visualization pipeline for real estate developers. You give it a floor plan, an address, a floor and an interior style. About 12 minutes later on one RTX GPU you have a furnished apartment in Unreal Engine 5.8 that buyers can walk through in any browser through Pixel Streaming.

## What it does

- **Reads the floor plan.** Walls, rooms with areas, doors and windows from a PDF sales sheet or a DXF drawing.
- **Furnishes it.** A zone solver places kitchen, living, dining, bedroom and bathroom furniture for the chosen style.
- **Generates the real view from the windows.** From the geocoded address, floor height and window direction it works out which landmarks are visible and renders day and night panoramas.
- **Builds the scene headlessly** in Blender and Unreal Engine 5.8 with Lumen hardware ray tracing.
- **Checks itself.** An automatic review finds overlapping furniture, objects in walls, z-fighting and floating props.
- **Publishes a walk** you embed with one iframe. Mouse to look, W A S D or on-screen keys to move, collision with walls and furniture.
- **Talks to Claude.** An MCP server lets Claude Desktop or Claude Code add apartments and publish walks in plain language.

| Developer panel | Scene review | Window view |
|---|---|---|
| ![Developer panel](screenshots/panel.png) | ![Automatic scene review](screenshots/qa.png) | ![Window view for the address](screenshots/window-view.png) |

## Start here

- [Masterclass: from a floor plan to a published walkthrough](MASTERCLASS.md)
- [Setup guide, click by click](https://github.com/brsword21/floorplan-to-unreal/blob/main/SETUP.md)
- [Source code on GitHub](https://github.com/brsword21/floorplan-to-unreal)

Built by [@brsword21](https://github.com/brsword21), with the window-view generator by [Zuzanna (@zmichalczyk207)](https://github.com/zmichalczyk207). Licensed under Apache 2.0.
