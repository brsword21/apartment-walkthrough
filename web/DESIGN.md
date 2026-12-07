# DESIGN: developer panel (/panel)

A work surface (a developer at a desk), not a marketing page. Theatre scaled to the task: no loader, no WebGL, no smooth scrolling. Craft goes into type, line and a single motion. The buyer viewer (`/`) lives in its own dark world; this document covers the panel.

## Brief

- Who: a property developer (sales or marketing) adds new apartments and checks whether each walkthrough is ready.
- The page's job: add an apartment (address, floor, windows, plans, photos, style), see which production stage it is at, and what to fix before publishing.
- Language: English. Real data from the pipeline files (`/api/dashboard`), no made-up numbers.

## Three concepts

1. **Dimension line.** An apartment's production is drawn like a dimension line on a floor plan: from the unit plan to the walkthrough, with stage ticks and durations written like dimensions. Anchor: the developer uploads a unit plan full of dimension lines; it is their language. Originality 4, fit 5, feasibility 5, portability 2.
2. **Construction schedule.** Stages as Gantt bars. Originality 2, fit 3, feasibility 5, portability 5 (any SaaS).
3. **Postcard from the window.** A panel built around the window panorama, which sharpens as stages complete. Originality 4, fit 3, feasibility 3, portability 3. The window view is only one stage.

Choice: 1. It comes from material the developer brings themselves, and it reads at once as a sequence (one thing after another), which the owner asked for.

## Concept card

```
Idea:        an apartment's production is drawn like a dimension line from the unit plan to the walkthrough
Metaphor:    architectural drawing: tracing paper, ink, dimension lines, redline fixes
Signature:   production line: ink reaches the next tick when a stage finishes; the current stage has a
             pulsing pencil tip; stage durations written like dimensions (Geist Mono)
Emotion:     calm and control: I know where things stand in 3 seconds
Motion verb: draft (lines extend like ink along a ruler, nothing bounces)
Screenshot:  apartment header with the production line: unit plan on the left, walkthrough on the right
```

## System

- Palette: tracing paper `#F1EFE9` (background), paper `#FBFAF7` (sheets), ink `#16171A` (text, line), pencil `#6C6F75` (descriptions), grid `#D9D5CB` (guide lines), redline `#C8381C` (QA issues, red issues only), approved `#2E7A4E` (done). No gradients.
- Type: Geist (UI and headings, negative tracking from 24 px up), Geist Mono (measurements: durations, areas, coordinates, apartment codes). Mono only for measured data.
- Grid: 12 columns in the main area, 24 px gutter; left register column 280 px. Align to the left text edge; numbers to the right.
- Shape: sheets 6 px radius (paper, not cards), 999 px buttons only for the primary action, everything else 6 px.
- Motion: one curve `cubic-bezier(0.22, 1, 0.36, 1)`; line 700 ms, elements 180–240 ms, 40 ms stagger between ticks. Reduced motion: the line jumps to its final state, no pulse.
- Rest: while the pipeline runs, the pencil tip pulses on the current stage and the timer counts. When nothing runs, the panel is still (decision: it is a tool, motion means work).

## Composition

```
[ Developer panel ]                          [ Higgsfield 58.25 ] [ + New apartment ]
+--------------------+---------------------------------------------------------------+
| Apartments         | LOFT   Sample loft                               [walkthrough] |
| LOFT Sample   ●    | Plac Defilad 1 · floor 3 · 73.41 m²                           |
| A27 Sample A       | [plan]   |---o---o---o---o---o---●- - - o - - o|  [render]  |
| A210 Sample B      |       details plan staging view 3D unreal QA publish          |
|                    | > stage: description, duration, what comes next               |
|                    +------------------------------+--------------------------------+
|                    | Fixes (red/yellow)           | Window view | Models/licences |
+--------------------+------------------------------+--------------------------------+
Wizard: a full-width sheet, the same dimension line as steps: Address · Plans · Photos and style · Review
```

Genericity test: a default model would produce a grid of cards with checkboxes or a percentage progress bar. Changed to a dimension line with ticks and time dimensions, because that is the language of the developer's floor plans.
