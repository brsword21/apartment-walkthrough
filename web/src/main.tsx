import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import "./index.css";

// Smallest playout buffer for the UE video stream: by default the browser keeps about 80 ms of frames in reserve,
// which feels like movement lag in the walk. jitterBufferTarget = 0 asks for immediate playout (Chrome, Edge, Safari 18+).
if (typeof window !== "undefined" && window.RTCPeerConnection) {
  const Native = window.RTCPeerConnection;
  class LowLatencyPC extends Native {
    constructor(config?: RTCConfiguration) {
      super(config);
      this.addEventListener("track", (e: RTCTrackEvent) => {
        const r = e.receiver as RTCRtpReceiver & { jitterBufferTarget?: number | null; playoutDelayHint?: number };
        try {
          if ("jitterBufferTarget" in r) r.jitterBufferTarget = 0;
          if ("playoutDelayHint" in r) r.playoutDelayHint = 0;
        } catch {
          // older browser: the default buffer stays
        }
      });
    }
  }
  window.RTCPeerConnection = LowLatencyPC;
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>
);
