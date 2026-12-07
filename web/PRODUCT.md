# Product: apartment walkthroughs for property developers

The engine turns an apartment floor plan (PDF or DWG) into a furnished, photorealistic interior in Unreal Engine 5.8, streamed to the browser. Written down on 06.12.2026 from a conversation with the owner; no separate interview.

## Two sides of the product

1. **Viewer on the apartment page (buyer).** Embedded on the developer's site next to the unit listing. Three views: a walk at eye height, a 3D plan (top-down model), and a sketch (2D plan with rooms and areas). Buyers are often older people who do not know game controls (W A S D, dragging). Controls must be shown plainly and large at first, then move aside. Entering and leaving mouse-look must not depend on a double click.
2. **Developer panel (Operate).** One repeatable workflow for each new apartment: upload the plan, staging, a window view from the real address, the 3D scene, an automatic check (overlapping furniture, flicker), publishing the walkthrough. Shows each apartment's status, Higgsfield credit use and costs, QA results and model licences.

## Tone

Calm, premium, no technical jargon on the buyer side (no "UE 5.8", no "Lumen"). On the developer side, concrete: numbers, statuses, what to fix.

## Language

English on both sides. Numbers and dates use en-GB formatting (decimal point, "6 Dec"). Room names from Polish plans are mapped to English in `src/components/PlanSketch.tsx`.

## Constraints

- The picture is streamed from a GPU (about 0.2 s of latency over the internet), so controls must give instant feedback in the interface.
- Works with mouse, keyboard and touch (a tablet in an older person's hands).
- Viewer look: dark, warm graphite with a brass accent (existing tokens in `src/index.css`), Inter.
