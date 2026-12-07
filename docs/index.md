---
title: "A live 3D walk for every apartment listing"
description: "Turn a floor plan and a few photos into a photoreal walkthrough buyers open from the listing page or a link, in any browser. Open source, Apache 2.0."
---

![Walking through a sample apartment](screenshots/walk.png)

**Apartment Walkthrough** turns a floor plan and a few photos into a live, photoreal walk through the apartment. Buyers open it from the listing page or a link, in any browser, with nothing to install: mouse to look around, W A S D or on-screen keys to move.

## Two ways to publish

- **Embed it** on the apartment page with one `<iframe>`.
- **Share a link** that opens the walk full screen. Paste it into a listing on a property portal, a social media post or a message to a buyer.

It is made for developers who sell off plan and for people selling or renting their own flat.

## How it works

![From a new apartment to a live walk on your listing](screenshots/how-it-works.png)

## What it does

- **Reads the floor plan.** Walls, rooms with areas, doors and windows from a PDF sales sheet or a DXF drawing.
- **Uses your photos.** Furniture in photos or renders becomes 3D models through Tripo; props come from Sketchfab and Poly Haven.
- **Furnishes it.** A zone solver places kitchen, living, dining, bedroom and bathroom furniture for the chosen style.
- **Generates the real view from the windows.** From the geocoded address, floor height and window direction it works out which landmarks are visible and renders day and night panoramas.
- **Builds the scene headlessly** in Blender and Unreal Engine 5.8 with Lumen hardware ray tracing.
- **Checks itself.** An automatic review finds overlapping furniture, objects in walls, z-fighting and floating props.
- **Publishes a live walk** you embed with one iframe or share as a link, with collision against walls and furniture.
- **Talks to Claude.** An MCP server lets Claude Desktop or Claude Code add apartments and publish walks in plain language.

| Developer panel | Scene review | Window view |
|---|---|---|
| ![Developer panel](screenshots/panel.png) | ![Automatic scene review](screenshots/qa.png) | ![Window view for the address](screenshots/window-view.png) |

## Start here

- [Masterclass: from a floor plan to a published walkthrough](MASTERCLASS.md)
- [Setup guide, click by click](https://github.com/brsword21/apartment-walkthrough/blob/main/SETUP.md)
- [Source code on GitHub](https://github.com/brsword21/apartment-walkthrough)

Built by [@brsword21](https://github.com/brsword21), with the window-view generator by [Zuzanna (@zmichalczyk207)](https://github.com/zmichalczyk207). Licensed under Apache 2.0.
