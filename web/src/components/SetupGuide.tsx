import { useEffect, useState } from "react";
import { Check, Copy, ExternalLink } from "lucide-react";

// Developer setup guide (/panel/setup): click-by-click steps. Full text version: SETUP.md in the repo.

type Part =
  | { t: "p"; text: string }
  | { t: "path"; label?: string; steps: (string | { link: string; href: string })[] }
  | { t: "code"; label?: string; code: string }
  | { t: "note"; text: string };

interface Step { id: string; title: string; time: string; who: string; parts: Part[] }

// Fill in: the public URL of your fork or of the upstream repository.
const REPO_URL = "https://github.com/brsword21/apartment-walkthrough";
const REPO_LABEL = REPO_URL.replace(/^https?:\/\//, "");

const STEPS: Step[] = [
  {
    id: "accounts",
    title: "Accounts and keys",
    time: "about 15 min",
    who: "someone with the company card",
    parts: [
      { t: "p", text: "You need three accounts. Save the keys in a password manager; you will paste them into one file later." },
      { t: "path", label: "fal.ai (window panoramas in production, about $0.30 per apartment; locally mflux makes them for free)", steps: [{ link: "fal.ai", href: "https://fal.ai" }, "Sign in", { link: "fal.ai/dashboard/keys", href: "https://fal.ai/dashboard/keys" }, "Add key", "name it “archviz”", "copy the key (shown only once)"] },
      { t: "path", label: "fal.ai credit", steps: [{ link: "fal.ai/dashboard/billing", href: "https://fal.ai/dashboard/billing" }, "Add credits", "$10 covers a few dozen apartments"] },
      { t: "path", label: "Sketchfab (props: books, tableware, plants)", steps: [{ link: "sketchfab.com", href: "https://sketchfab.com" }, "Sign up / Log in", { link: "Settings › Password & API", href: "https://sketchfab.com/settings/password" }, "copy the API token"] },
      { t: "path", label: "AWS (a cloud machine with a GPU)", steps: [{ link: "aws.amazon.com", href: "https://aws.amazon.com" }, "Create an AWS Account", "company details and card", "Basic support plan"] },
      { t: "path", label: "AWS GPU quota (new accounts start at 0)", steps: [{ link: "Service Quotas › Amazon EC2", href: "https://eu-central-1.console.aws.amazon.com/servicequotas/home/services/ec2/quotas" }, "search: Running On-Demand G and VT instances", "Request increase at account level", "enter 8", "Request"] },
      { t: "note", text: "AWS approves the quota by email, usually within a few hours to two days. Do the next steps once it arrives." },
      { t: "path", label: "code (public repository)", steps: [{ link: REPO_LABEL, href: REPO_URL }] },
    ],
  },
  {
    id: "cloud",
    title: "Cloud GPU machine",
    time: "about 20 min",
    who: "technical person",
    parts: [
      { t: "p", text: "In production the walkthroughs are rendered by a GPU machine on AWS. Pick the region closest to your buyers; the steps below use Frankfurt. One machine serves one walkthrough at a time." },
      { t: "path", label: "region", steps: [{ link: "console.aws.amazon.com", href: "https://console.aws.amazon.com" }, "top right: region name", "Europe (Frankfurt) eu-central-1"] },
      { t: "path", label: "new machine", steps: ["search bar at the top: EC2", "EC2", "orange “Launch instance”", "Name: archviz-gpu"] },
      { t: "path", label: "OS with NVIDIA drivers", steps: ["Application and OS Images: Browse more AMIs", "AWS Marketplace AMIs tab", "search: NVIDIA RTX Virtual Workstation WinServer 2022", "Select", "Subscribe on instance launch"] },
      { t: "path", label: "size", steps: ["Instance type: g5.2xlarge", "NVIDIA A10G 24 GB, 8 vCPU, 32 GB RAM", "hourly price shown next to the type"] },
      { t: "path", label: "login key", steps: ["Key pair: Create new key pair", "name: archviz", "format .pem", "Create key pair (the file downloads, keep it)"] },
      { t: "path", label: "disk", steps: ["Configure storage", "200 GiB", "gp3"] },
      { t: "path", label: "ports", steps: ["Network settings: Edit", "Add security group rule for each row in the table below"] },
      { t: "code", label: "firewall rules (Type · Port · Source)", code: "RDP          3389          My IP              (remote desktop for you)\nCustom TCP   8765          panel server IP    (jobs)\nCustom TCP   30010-30020   panel server IP    (camera control)\nCustom TCP   80, 8080, 8888  Anywhere         (stream signalling)\nCustom UDP   49152-65535   Anywhere           (walkthrough video, WebRTC)" },
      { t: "path", label: "start", steps: ["Launch instance", "View all instances", "wait for Running and 2/2 checks passed"] },
      { t: "path", label: "static address", steps: ["left menu: Elastic IPs", "Allocate Elastic IP address", "Allocate", "Actions: Associate Elastic IP address", "choose archviz-gpu", "Associate", "note this address: it is PC_HOST"] },
      { t: "path", label: "remote desktop", steps: ["select archviz-gpu", "Connect", "RDP client tab", "Get password", "Upload private key file (.pem)", "Decrypt password", "Download remote desktop file", "open the file (on a Mac: Windows App from the App Store)"] },
      { t: "note", text: "When nobody is watching walkthroughs (at night, say), stop the machine: Instance state › Stop. You then pay only for the disk." },
    ],
  },
  {
    id: "software",
    title: "Install software",
    time: "about 1.5 h, mostly downloads",
    who: "on the remote desktop",
    parts: [
      { t: "path", label: "Unreal Engine 5.8 (about 60 GB)", steps: [{ link: "store.epicgames.com/download", href: "https://store.epicgames.com/download" }, "install the Epic Games Launcher", "sign in", "Unreal Engine", "Library", "+ next to Engine Versions", "5.8", "Install"] },
      { t: "path", label: "Blender 5.3", steps: [{ link: "blender.org/download", href: "https://www.blender.org/download/" }, "Windows Installer", "Next until done"] },
      { t: "path", label: "Python 3.11", steps: [{ link: "python.org/downloads", href: "https://www.python.org/downloads/windows/" }, "Python 3.11 Windows installer (64-bit)", "tick Add python.exe to PATH", "Install Now"] },
      { t: "path", label: "Node.js and Git", steps: [{ link: "nodejs.org", href: "https://nodejs.org" }, "LTS", "Next until done", { link: "git-scm.com/download/win", href: "https://git-scm.com/download/win" }, "Next until done"] },
      { t: "p", text: "Open PowerShell (Start, type PowerShell, Enter) and paste these one by one:" },
      { t: "code", label: "code and Unreal project", code: `git clone ${REPO_URL} C:\\work\\archviz-ue5\nmkdir C:\\work\\ue5 -Force\nCopy-Item C:\\work\\archviz-ue5\\ue5 C:\\work\\ue5\\ArchVizUE5 -Recurse\nCopy-Item C:\\work\\archviz-ue5\\ue5\\Scripts C:\\work\\ue5\\Scripts -Recurse\npip install pymupdf numpy pillow scipy ezdxf` },
      { t: "code", label: "stream server (Pixel Streaming 2)", code: "git clone --branch UE5.8 https://github.com/EpicGamesExt/PixelStreamingInfrastructure C:\\work\\ue5\\ps_infra\ncd C:\\work\\ue5\\ps_infra\\SignallingWebServer\nnpm install\nnpm run build" },
      { t: "code", label: "job worker (leave the window open)", code: "python C:\\work\\archviz-ue5\\pc-bridge\\pc_worker.py --host 0.0.0.0 --port 8765 --token YOUR-LONG-TOKEN" },
      { t: "path", label: "start the worker after a restart", steps: ["Start", "Task Scheduler", "Create Basic Task", "When I log on", "Start a program", "Program/script: python", "Add arguments: C:\\work\\archviz-ue5\\pc-bridge\\pc_worker.py --host 0.0.0.0 --port 8765 --token YOUR-LONG-TOKEN", "Finish"] },
      { t: "path", label: "Sketchfab props in Blender", steps: [{ link: "github.com/ahujasid/blender-mcp", href: "https://github.com/ahujasid/blender-mcp" }, "download addon.py", "Blender: Edit › Preferences › Add-ons", "arrow at the top right: Install from Disk", "addon.py", "enable Blender MCP", "in the 3D view press N", "BlenderMCP tab", "tick Use Sketchfab", "paste the API token", "Connect to MCP server"] },
    ],
  },
  {
    id: "panel",
    title: "Panel and keys",
    time: "about 10 min",
    who: "on the same machine or a company server",
    parts: [
      { t: "code", label: "install", code: "npm install -g pnpm\ncd C:\\work\\archviz-ue5\\web\npnpm install" },
      { t: "p", text: "Create the file web\\.env.local (Notepad, Save As, Save as type: All files) with the content below and your own keys. This file never goes into the repository." },
      { t: "code", label: "web\\.env.local", code: "PC_HOST=127.0.0.1\nPC_WORKER_TOKEN=YOUR-LONG-TOKEN\nFAL_KEY=PASTE-FAL-KEY\nAPT_ID=loft" },
      { t: "code", label: "start", code: "pnpm dev" },
      { t: "path", label: "check", steps: [{ link: "localhost:5173/panel", href: "http://localhost:5173/panel" }, "apartments show in the list", "Open walkthrough", "the picture starts after a few seconds"] },
      { t: "note", text: "The panel runs on port 5173. For your apartment pages it needs a domain with HTTPS (e.g. tour.yourcompany.com). This is a one-time setup." },
    ],
  },
  {
    id: "claude",
    title: "Claude (MCP)",
    time: "about 5 min, optional",
    who: "anyone who adds apartments",
    parts: [
      { t: "p", text: "You can also add apartments by asking Claude, without the panel. Claude uploads the plan, waits for production and shows the fixes." },
      { t: "code", label: "once, in the repository folder", code: "cd C:\\work\\archviz-ue5\\mcp\nnpm install" },
      { t: "path", label: "Claude Desktop", steps: [{ link: "claude.ai/download", href: "https://claude.ai/download" }, "install and sign in", "Settings", "Developer", "Edit Config", "paste the config below", "save", "quit and reopen Claude"] },
      { t: "code", label: "claude_desktop_config.json", code: '{\n  "mcpServers": {\n    "archviz": {\n      "command": "node",\n      "args": ["C:\\\\work\\\\archviz-ue5\\\\mcp\\\\server.mjs"],\n      "env": { "ARCHVIZ_API": "http://localhost:4000", "ARCHVIZ_PUBLIC_URL": "http://localhost:5173/" }\n    }\n  }\n}' },
      { t: "p", text: "Example: “Add an apartment: Plac Defilad 1, Warsaw, 3rd floor, windows facing east, plan C:\\plans\\unit-12.pdf, warm minimalist style. Tell me when it is ready.”" },
    ],
  },
  {
    id: "first",
    title: "First apartment",
    time: "about 15 min, 12 of them waiting",
    who: "sales or marketing",
    parts: [
      { t: "path", label: "add", steps: [{ link: "Developer panel", href: "/panel" }, "New apartment", "address, floor, window direction on the compass", "Next", "drag in the unit plan (PDF)", "Next", "photos and style (optional)", "Next", "Start production"] },
      { t: "path", label: "wait", steps: ["the production line moves stage by stage", "time left shows below it"] },
      { t: "path", label: "fixes", steps: ["Fixes section", "fix red and yellow ones by moving the furniture", "grey ones can stay"] },
      { t: "path", label: "publish", steps: ["Publish and open", "check the walk, 3D plan and sketch", "back to the panel", "Copy embed code", "paste it into the CMS on the apartment page"] },
      { t: "path", label: "model licences", steps: ["Models and licences", "Credits", "copy the list", "paste it below the viewer on the apartment page"] },
    ],
  },
];

function CopyBtn({ text }: { text: string }) {
  const [ok, setOk] = useState(false);
  return (
    <button
      type="button"
      className="sg-copy"
      onClick={() => navigator.clipboard?.writeText(text).then(() => { setOk(true); window.setTimeout(() => setOk(false), 1400); })}
      aria-label="Copy"
    >
      {ok ? <Check className="w-3.5 h-3.5" /> : <Copy className="w-3.5 h-3.5" />}
      {ok ? "Copied" : "Copy"}
    </button>
  );
}

const DONE_KEY = "setup_done_v1";

export function SetupGuide() {
  const [done, setDone] = useState<Record<string, boolean>>(() => {
    try { return JSON.parse(localStorage.getItem(DONE_KEY) || "{}"); } catch { return {}; }
  });
  const [active, setActive] = useState(STEPS[0].id);
  useEffect(() => localStorage.setItem(DONE_KEY, JSON.stringify(done)), [done]);
  useEffect(() => {
    document.title = "Setup guide · Developer panel";
    const root = document.querySelector(".dash");
    const onScroll = () => {
      const tops = STEPS.map((s) => [s.id, document.getElementById(`sg-${s.id}`)?.getBoundingClientRect().top ?? 9999] as const);
      const cur = tops.filter(([, t]) => t < 220).pop();
      if (cur) setActive(cur[0]);
    };
    root?.addEventListener("scroll", onScroll, { passive: true });
    return () => root?.removeEventListener("scroll", onScroll);
  }, []);
  const n = STEPS.filter((s) => done[s.id]).length;

  return (
    <main id="main" className="sg">
      <header className="sg-head">
        <h1>Setup guide</h1>
        <p className="sg-lead">Once: create the accounts, set up a cloud GPU machine and start the panel. After that each apartment takes a few minutes to add, and the system does the rest.</p>
      </header>

      <section className="sheet sg-how" aria-labelledby="sg-how-h">
        <h2 id="sg-how-h">How it works</h2>
        <p>
          You enter the address, floor and window direction, upload the unit plan and describe the style. The system reads walls and rooms from the plan, places furniture in that style,
          works out the view from the windows from the address and generates that panorama. A GPU machine builds a 3D apartment with daylight, and an automatic check catches furniture
          that overlaps or flickers. Once published, buyers walk through the apartment in a viewer on your site, see a top-down model and the unit plan with a dot where they stand.
        </p>
      </section>

      <div className="sg-cols">
        <nav className="sg-nav" aria-label="Setup steps">
          <p className="sg-progress mono">{n} of {STEPS.length} done</p>
          <ol>
            {STEPS.map((s) => (
              <li key={s.id} className={`${done[s.id] ? "is-done" : ""} ${active === s.id ? "is-active" : ""}`}>
                <a href={`#sg-${s.id}`}>
                  <span className="pl-mark" aria-hidden="true" />
                  <span>{s.title}</span>
                </a>
              </li>
            ))}
          </ol>
          <a className="link" href={`${REPO_URL}/blob/main/SETUP.md`} target="_blank" rel="noreferrer">Text version in the repo <ExternalLink className="inline w-3 h-3" /></a>
        </nav>

        <div className="sg-steps">
          {STEPS.map((s, i) => (
            <section key={s.id} id={`sg-${s.id}`} className={`sheet sg-step ${done[s.id] ? "is-done" : ""}`} aria-labelledby={`sg-h-${s.id}`}>
              <header className="sg-step-head">
                <span className="mono sg-num">{String(i + 1)}</span>
                <div>
                  <h2 id={`sg-h-${s.id}`}>{s.title}</h2>
                  <p className="sg-meta">{s.time} · {s.who}</p>
                </div>
                <label className="sg-done">
                  <input type="checkbox" checked={Boolean(done[s.id])} onChange={(e) => setDone((d) => ({ ...d, [s.id]: e.target.checked }))} />
                  <span>Done</span>
                </label>
              </header>
              {s.parts.map((p, j) => {
                if (p.t === "p") return <p key={j} className="sg-p">{p.text}</p>;
                if (p.t === "note") return <p key={j} className="sg-note">{p.text}</p>;
                if (p.t === "code")
                  return (
                    <figure key={j} className="sg-code">
                      <figcaption>{p.label}<CopyBtn text={p.code} /></figcaption>
                      <pre className="mono">{p.code}</pre>
                    </figure>
                  );
                return (
                  <div key={j} className="sg-path">
                    {p.label && <p className="sg-path-label">{p.label}</p>}
                    <ol>
                      {p.steps.flatMap((st, k) => [
                        ...(k ? [<li key={`s${k}`} className="sg-sep" aria-hidden="true" />] : []),
                        typeof st === "string" ? (
                          <li key={k} className="sg-chip">{st}</li>
                        ) : (
                          <li key={k} className="sg-chip is-link">
                            <a href={st.href} target={st.href.startsWith("/") ? undefined : "_blank"} rel="noreferrer">{st.link}{!st.href.startsWith("/") && <ExternalLink className="inline w-3 h-3 ml-1" />}</a>
                          </li>
                        ),
                      ])}
                    </ol>
                  </div>
                );
              })}
            </section>
          ))}
        </div>
      </div>
    </main>
  );
}
