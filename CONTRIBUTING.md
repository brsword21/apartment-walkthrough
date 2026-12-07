# Contributing

Thanks for helping. Bug reports, fixes, new floor plan parsers and landmark catalogues for other cities are all welcome.

## Before you start

- For anything bigger than a small fix, open an issue first and describe what you want to change, so we can agree on the approach.
- Read [README.md](README.md) for the architecture and [SETUP.md](SETUP.md) to get a working environment. Most pipeline changes can be tested without a GPU machine with `python3 pipeline/run_workflow.py --apt <id> --input <plan> --dry-run`.

## Pull requests

- One change per pull request, with a short description of what changed and how you checked it (command, screenshot or before/after render).
- Keep the existing style: Python 3.10+, ES modules in Node, TypeScript and React in `web/`.
- Code, comments, docs and UI text are in English.
- Do not commit secrets, `.env` files, generated GLB models or Unreal build output (see `.gitignore`).

## Assets and data

- Only add assets you have the right to publish under a licence compatible with this repository (CC0, CC BY with full attribution, or your own work). Add every new asset to [THIRD_PARTY.md](THIRD_PARTY.md).
- Do not commit floor plan sheets, brochures or listing photos from developers, agents or architects. Commit only derived geometry (`plan.json`, `furniture.json`) with no names or branding.
- Do not commit personal data: names, e-mail addresses, phone numbers, private IP addresses or local paths.

## Licence

By contributing you agree that your contribution is released under the [Apache License 2.0](LICENSE) (inbound = outbound, see section 5 of the licence).
