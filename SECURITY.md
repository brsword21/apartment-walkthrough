# Security

## Reporting a vulnerability

Please do not open a public issue for security problems. Instead, open the **Security** tab of this repository and click **Report a vulnerability** (GitHub private vulnerability reporting). Include steps to reproduce and the affected version or commit. We aim to reply within 7 days.

## Deployment notes

This project is a production tool, not a hardened public service. Before exposing it:

- **GPU worker** (`pc-bridge/pc_worker.py`, port 8765) runs scripts it receives. Always start it with `--token`, never expose port 8765 to the internet, and allow only the panel server's IP.
- **Unreal Remote Control** (ports 30010 and 30020) gives full control over the running engine. Allow only the panel server's IP.
- **Panel API** (`web/server/proxy.mjs`, port 4000) and the developer panel (`/panel`) have no built-in authentication. The API listens on `127.0.0.1` unless you set `API_HOST`. Keep them on a private network or behind a reverse proxy with authentication. Only the buyer view (`/?apt=<id>`) and the Pixel Streaming ports are meant to be public.
- **Keys** (`FAL_KEY`, `HIGGSFIELD_API_*`, the Sketchfab key) belong in `web/.env.local` or a file with mode 600, never in the repository. `FAL_KEY_FILE` lets you keep the fal key in a separate file.
