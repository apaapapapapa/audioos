import { createSignal, onSettled } from "solid-js";
import { cachedCatalog, queueFrom, remember, tracks, type Catalog, type Track } from "./catalog";

export type SourceMode = "streaming" | "track" | "album";

interface Status {
  sourceMode?: SourceMode;
  purePlayback?: boolean;
  prefetch?: boolean;
  lockPcm?: boolean;
  loading?: boolean;
  paused?: boolean;
  memoryBytes?: number;
  memoryLimitBytes?: number;
  mode: Catalog["mode"];
  failed: boolean;
  tracks?: Track[];
  trackId: number | null;
  elapsedMs: number;
  durationMs: number;
  playing: boolean;
}

export function createControl() {
  const [catalog, setCatalog] = createSignal<Catalog>({ mode: "demo", tracks });
  const [status, setStatus] = createSignal<Status>();
  const [connected, setConnected] = createSignal(false);
  const [quiet, setQuiet] = createSignal(false);
  const [pending, setPending] = createSignal(false);
  const [error, setError] = createSignal("");
  const [elapsed, setElapsed] = createSignal(0);
  let source: EventSource | undefined;
  let timer: number | undefined;

  function sync(snapshot: Status) {
    const start = performance.now();
    if (snapshot.tracks?.length || (snapshot.mode === "demo" && catalog().mode !== "demo")) {
      const incoming = { mode: snapshot.mode, tracks: snapshot.tracks ?? tracks };
      setCatalog(incoming);
      void remember(incoming).catch(() => {}); // Private browsing can disable persistence.
    }
    setStatus(snapshot);
    setElapsed(snapshot.elapsedMs);
    window.clearInterval(timer);
    if (snapshot.playing && !document.hidden) {
      // The display clock is local. Only the transport advances the queue.
      timer = window.setInterval(() => {
        const ms = snapshot.elapsedMs + performance.now() - start;
        setElapsed(Math.min(ms, snapshot.durationMs));
      }, 500);
    }
  }

  function disconnect() {
    source?.close();
    source = undefined;
    window.clearInterval(timer);
    setConnected(false);
  }

  function follow() {
    disconnect();
    if (document.hidden || quiet() || !navigator.onLine) return;
    const stream = new EventSource("/api/events");
    source = stream;
    stream.onmessage = (event) => {
      if (source !== stream) return;
      sync(JSON.parse(event.data) as Status);
      setConnected(true);
      setError("");
    };
    stream.onerror = () => {
      if (source === stream) {
        setConnected(false);
        window.clearInterval(timer);
      }
    };
  }

  onSettled(() => {
    void cachedCatalog()
      .then((saved) => {
        if (saved?.tracks.length && !status()) setCatalog(saved);
      })
      .catch(() => {});
    follow();
    document.addEventListener("visibilitychange", follow);
    window.addEventListener("online", follow);
    window.addEventListener("offline", disconnect);
    return () => {
      document.removeEventListener("visibilitychange", follow);
      window.removeEventListener("online", follow);
      window.removeEventListener("offline", disconnect);
      disconnect();
    };
  });

  async function send(action: number | boolean | "play" | "pause" | "stop" | SourceMode) {
    if (pending() || !connected()) return;
    setPending(true);
    setError("");
    try {
      const load = typeof action === "number";
      const pure = typeof action === "boolean";
      const source = action === "streaming" || action === "track" || action === "album";
      const route = load ? "queue" : source ? "source" : pure ? "pure" : "command";
      const response = await fetch(`/api/${route}`, {
        method: route === "command" ? "POST" : "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(load ? queueFrom(action, catalog().tracks) : action),
        signal: AbortSignal.timeout(5000),
      });
      if (response.status === 413) {
        setError(
          "先読み容量の上限を超えています。曲数を減らすか、停止して再生方式を変更してください。",
        );
        return;
      }
      if (response.status === 409) {
        setError("先読みまたは再生を停止してから操作してください。");
        return;
      }
      if (response.status === 502) {
        setError("音声出力に失敗しました。出力先と対応フォーマットを確認してください。");
        return;
      }
      if (!response.ok) throw new Error(response.statusText);
      // SSE is the single source of truth, including other controllers' actions.
    } catch {
      setError("操作を確認できません。接続を確認してください。");
    } finally {
      setPending(false);
    }
  }

  function toggleSync() {
    if (connected()) {
      setQuiet(true);
      disconnect();
    } else {
      setQuiet(false);
      queueMicrotask(follow);
    }
  }

  return { catalog, status, connected, elapsed, error, send, pending, quiet, toggleSync };
}
