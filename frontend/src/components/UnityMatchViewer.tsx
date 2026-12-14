import { useEffect, useRef, useState } from 'react';
import Box from '@cloudscape-design/components/box';
import Spinner from '@cloudscape-design/components/spinner';
import Alert from '@cloudscape-design/components/alert';
import Button from '@cloudscape-design/components/button';

/**
 * Task 8.1 / 8.3 — boots the hosted Unity WebGL build in the SPA as the
 * high-fidelity match viewer (Track B).
 *
 * The build (AWS's client, fetched into the bucket at deploy time) is served from `/wasm/`. The Unity client reads `matchId`/`server` from the page
 * URL query string, so we load the loader script and call `createUnityInstance`
 * with those args (and mirror them onto the URL when hosting the full page).
 *
 * `server` is the Game Hub wss URL for a LIVE match, or a replay hub URL for a
 * completed match (Task 8.3 decides which and passes it in).
 */

export type MatchSide = 'home' | 'away';

export interface UnityMatchViewerProps {
  matchId: string;
  server: string;             // wss:// Game Hub (live) or replay hub
  /**
   * Which side to view the match as ('home' | 'away'). The Unity build reads
   * this as the `teamCode` URL param and sends it in its MagicOnion JOIN
   * message (`[matchId, side]`); without it the client never issues the join
   * and sits on "Waiting for server". Defaults to 'home'.
   */
  side?: MatchSide;
  wasmBase?: string;          // default '/wasm'
  onStatus?: (msg: string) => void;
}

/** Minimal shape of the Unity WebGL instance we use. */
interface UnityInstance {
  Quit?: () => Promise<void>;
}

/**
 * Capture every AudioContext the page creates, so we can mute/unmute the Unity
 * audio. Unity's `WEBAudio` is a module-LOCAL var (not exposed on the instance),
 * so we can't reach its context through the instance — instead we patch the
 * AudioContext constructor ONCE (before Unity boots) and keep references to all
 * contexts created. Mute suspends them; unmute resumes. Idempotent.
 */
const _audioContexts: AudioContext[] = [];
let _audioPatched = false;
function installAudioContextCapture(): void {
  if (_audioPatched || typeof window === 'undefined') return;
  _audioPatched = true;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const w = window as any;
  const Native = w.AudioContext || w.webkitAudioContext;
  if (!Native) return;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const Patched: any = function (this: unknown, ...args: unknown[]) {
    const ctx = new Native(...args);
    _audioContexts.push(ctx);
    return ctx;
  };
  Patched.prototype = Native.prototype;
  w.AudioContext = Patched;
  if (w.webkitAudioContext) w.webkitAudioContext = Patched;
}

function applyMuteToCapturedContexts(muted: boolean): void {
  for (const ctx of _audioContexts) {
    try {
      if (muted) {
        if (ctx.state === 'running') void ctx.suspend();
      } else if (ctx.state === 'suspended') {
        void ctx.resume();
      }
    } catch { /* best-effort */ }
  }
}

declare global {
  // eslint-disable-next-line no-var
  var createUnityInstance: (
    canvas: HTMLCanvasElement,
    config: Record<string, unknown>,
    onProgress?: (p: number) => void,
  ) => Promise<UnityInstance>;
}

export const UNITY_MISSING_MESSAGE =
  'The Unity match viewer is not installed on this deployment. It is AWS\'s client and is ' +
  'fetched into your AWS account when the stack is deployed. Redeploy (check the deploy log ' +
  'for the Unity fetch), or see docs/DEPLOY.md ("Unity viewer build").';

/** True when `url` serves the Unity loader script (not a missing file or the SPA's HTML fallback). */
export async function loaderAvailable(url: string): Promise<boolean> {
  if (typeof fetch !== 'function') return true; // cannot check; let the script tag decide
  try {
    const res = await fetch(url, { method: 'HEAD' });
    const type = res.headers.get('content-type') ?? '';
    return res.ok && !type.includes('text/html');
  } catch {
    return false;
  }
}

export function UnityMatchViewer({ matchId, server, side = 'home', wasmBase = '/wasm', onStatus }: UnityMatchViewerProps) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const bootedRef = useRef(false);
  const instanceRef = useRef<UnityInstance | null>(null);
  const [progress, setProgress] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [ready, setReady] = useState(false);
  const [muted, setMuted] = useState(false);

  useEffect(() => {
    if (bootedRef.current || !canvasRef.current) return;
    bootedRef.current = true;

    // Patch AudioContext BEFORE Unity boots so we capture the context it creates
    // (its WEBAudio is module-local and unreachable via the instance).
    installAudioContextCapture();

    const say = (m: string) => onStatus?.(m);
    const loaderUrl = `${wasmBase}/Build/asw-agentic-soccer-web.loader.js`;

    // Mirror matchId/server/teamCode onto the URL — the Unity build reads them
    // there (the client parses all three from the query string and
    // only then issues its JOIN). `teamCode` is the viewing side (home|away).
    try {
      const qs = new URLSearchParams(window.location.search);
      qs.set('matchId', matchId);
      qs.set('server', server);
      qs.set('teamCode', side);
      const next = `${window.location.pathname}?${qs.toString()}`;
      window.history.replaceState(null, '', next);
    } catch { /* non-browser env */ }

    const script = document.createElement('script');
    script.src = loaderUrl;
    let cancelled = false;
    script.onload = async () => {
      const cfg = {
        arguments: ['--matchId', matchId, '--server', server, '--teamCode', side],
        dataUrl: `${wasmBase}/Build/asw-agentic-soccer-web.data`,
        frameworkUrl: `${wasmBase}/Build/asw-agentic-soccer-web.framework.js`,
        codeUrl: `${wasmBase}/Build/asw-agentic-soccer-web.wasm`,
        streamingAssetsUrl: `${wasmBase}/StreamingAssets`,
        companyName: 'AgenticFootballCE',
        productName: 'asw-agentic-soccer-unity',
        productVersion: '0.1.0',
      };
      say(`loading Unity for match ${matchId}`);
      try {
        const inst = await window.createUnityInstance(canvasRef.current!, cfg, (p) => setProgress(Math.round(p * 100)));
        instanceRef.current = inst;
        setReady(true);
        say('Unity instance created — connecting to the hub');
      } catch (e) {
        setError(`Failed to start the Unity viewer: ${String(e)}`);
      }
    };
    script.onerror = () => setError(UNITY_MISSING_MESSAGE);
    // The Unity build is fetched into the bucket at deploy time. If it is not
    // there, CloudFront answers /wasm/* with the SPA's index.html (HTTP 200), so
    // check the loader really is JavaScript before booting; otherwise explain.
    void loaderAvailable(loaderUrl).then((ok) => {
      if (cancelled) return;
      if (!ok) { setError(UNITY_MISSING_MESSAGE); return; }
      document.body.appendChild(script);
    });
    return () => { cancelled = true; script.remove(); };
  }, [matchId, server, side, wasmBase, onStatus]);

  // Apply mute to the captured AudioContext(s) whenever it changes. The context
  // may not exist until the first sound plays, so re-apply on a short poll while
  // muted so a late-created context is caught and suspended.
  useEffect(() => {
    applyMuteToCapturedContexts(muted);
    if (!muted) return;
    const id = setInterval(() => applyMuteToCapturedContexts(true), 500);
    const stop = setTimeout(() => clearInterval(id), 5000);
    return () => { clearInterval(id); clearTimeout(stop); };
  }, [muted]);

  return (
    <Box>
      {error && <Alert type="error">{error}</Alert>}
      {!ready && !error && (
        <Box textAlign="center" padding={{ vertical: 's' }}>
          <Spinner /> <span>Loading match viewer… {progress}%</span>
        </Box>
      )}
      {/*
        The match viewer renders at a locked 16:9 aspect. The Unity camera frames
        the scene for 16:9, so any other aspect re-frames it (the earlier
        "players too high/low" was the camera cropping/shifting on a wrong-aspect
        canvas, NOT a coordinate issue; hence the y-offsets are now 0).
        So we lock the canvas to 16:9 and pin the drawing buffer to 960x540, so
        Screen.width/height, and thus the camera framing, stay constant.

        STABILITY: the canvas size is driven ONLY by the wrapper's WIDTH (via
        aspect-ratio) — deliberately NOT by viewport height. Coupling height to
        `vh` (the previous `maxHeight: 85vh`) meant that when sibling content
        above the canvas changed height at kickoff (the status line switching
        "Setting up…" → "Match in progress", the score appearing) the page height
        crossed the viewport, a scrollbar toggled, the content width changed, and
        the canvas resized — Unity re-read Screen size and RE-FRAMED the camera,
        which is the "players jump up at kickoff" the owner saw. A width-only,
        fixed-max-width box stays constant across that reflow, so the camera
        framing never changes mid-match.
      */}
      <div style={{ background: '#111' }}>
        <div style={{ width: '100%', maxWidth: 1280, margin: '0 auto' }}>
          <canvas
            ref={canvasRef}
            id="unity-canvas"
            width={960}
            height={540}
            tabIndex={-1}
            style={{
              width: '100%',
              aspectRatio: '16 / 9',
              background: '#111',
              display: 'block',
            }}
            aria-label={`Match viewer for match ${matchId}`}
          />
          {/* Mute toggle: suspends/resumes the Unity WebGL AudioContext. Placed
              under the canvas so toggling it never reflows the view. */}
          <Box padding={{ vertical: 'xs', horizontal: 's' }}>
            <Button
              variant="icon"
              iconName={muted ? 'audio-off' : 'audio-full'}
              ariaLabel={muted ? 'Unmute match audio' : 'Mute match audio'}
              onClick={() => setMuted((m) => !m)}
            />
          </Box>
        </div>
      </div>
    </Box>
  );
}
