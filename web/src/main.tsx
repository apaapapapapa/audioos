import { createSignal, For } from "solid-js";
import { render } from "@solidjs/web";
import { search, time } from "./catalog";
import { createControl } from "./control";
import styles from "./app.module.css";

const sources = [
  ["streaming", "逐次再生"],
  ["track", "1曲をRAMに"],
  ["album", "アルバムをRAMに"],
] as const;

const paths = {
  previous: "M5 5h2v14H5zM19 5 8 12l11 7z",
  next: "M17 5h2v14h-2zM5 5l11 7-11 7z",
  play: "M6 3.8v16.4L20 12z",
  pause: "M5 4h5v16H5zm9 0h5v16h-5z",
  stop: "M5 5h14v14H5z",
};

function Icon(props: { name: keyof typeof paths }) {
  return (
    <svg width="24" height="24" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
      <path d={paths[props.name]} />
    </svg>
  );
}

function App() {
  const player = createControl();
  const [query, setQuery] = createSignal("");
  const tracks = () => player.catalog().tracks;
  const results = () => search(query(), tracks());
  const mode = () => player.catalog().mode;
  const demo = () => mode() === "demo";
  const index = () => tracks().findIndex((t) => t.id === player.status()?.trackId);
  const current = () => tracks()[index()] ?? tracks()[0]!;
  const busy = () => !player.connected() || player.pending();
  const playing = () => player.status()?.playing;
  const loading = () => player.status()?.loading;
  const selecting = () => playing() || loading() || player.status()?.paused;
  const pure = () => player.status()?.purePlayback;
  const lockedSource = () => pure() || player.status()?.prefetch || player.status()?.lockPcm;
  const showPure = () =>
    mode() === "standalone" && player.status()?.sourceMode === "album" && pure() !== undefined;
  const mib = (bytes = 0) => Math.round((bytes / 1048576) * 10) / 10;

  return (
    <main class={styles.shell}>
      <header>
        <div class={styles.wordmark}>
          <img width="36" height="36" src="/icon.svg" alt="" />
          AudioOS
        </div>
        <div class={styles.sync}>
          <span role="status" class={styles.connection} data-online={String(player.connected())}>
            {player.quiet() ? "同期休止中" : player.connected() ? "接続中" : "未接続"}
          </span>
          <button onClick={player.toggleSync} disabled={player.pending()}>
            {player.connected() ? "同期を休止" : "再接続"}
          </button>
        </div>
      </header>
      <section class={styles.player} aria-label="再生コントロール">
        <div class={styles.cover} aria-hidden="true">
          <div class={styles.sun}></div>
          <div class={styles.water}></div>
          <span>{demo() ? "MERIDIAN" : "AUDIOOS"}</span>
          <small>{demo() ? "STUDIES IN LIGHT · 01" : "STEREO PCM · WAV"}</small>
        </div>
        <div class={styles.console}>
          <span class={styles.label}>
            {!player.connected()
              ? "OFFLINE"
              : loading()
                ? "LOADING"
                : playing()
                  ? "NOW PLAYING"
                  : player.elapsed() >= current().durationMs
                    ? "FINISHED"
                    : player.status()?.paused || player.elapsed()
                      ? "PAUSED"
                      : "READY"}
          </span>
          <h1>{current().title}</h1>
          <p>
            {demo()
              ? "Meridian · Studies in Light"
              : mode() === "standalone"
                ? "Host · ALSA"
                : "Host → Target · ALSA"}
          </p>
          <progress value={player.elapsed()} max={current().durationMs} aria-label="再生位置" />
          <div class={styles.time}>
            <span>{time(player.elapsed())}</span>
            <span>{time(current().durationMs)}</span>
          </div>
          <div class={styles.buttons}>
            <button
              aria-label="前の曲"
              disabled={busy() || index() <= 0}
              onClick={() => player.send(tracks()[index() - 1]!.id)}
            >
              <Icon name="previous" />
            </button>
            <button
              class={styles.primary}
              aria-label={playing() ? "一時停止" : "再生"}
              disabled={busy() || loading()}
              onClick={() =>
                player.send(playing() ? "pause" : index() < 0 ? tracks()[0]!.id : "play")
              }
            >
              <Icon name={playing() ? "pause" : "play"} />
            </button>
            <button
              aria-label="次の曲"
              disabled={busy() || Math.max(0, index()) >= tracks().length - 1}
              onClick={() => player.send(tracks()[Math.max(0, index()) + 1]!.id)}
            >
              <Icon name="next" />
            </button>
            <button
              aria-label="停止"
              disabled={busy() || index() < 0}
              onClick={() => player.send("stop")}
            >
              <Icon name="stop" />
            </button>
          </div>
        </div>
      </section>
      {!demo() && player.status()?.sourceMode && (
        <section class={styles.source} aria-label="再生方式">
          <div class={styles.sourceOptions}>
            <strong>再生方式</strong>
            <div role="group" aria-label="先読み範囲">
              <For each={sources}>
                {([mode, label]) => (
                  <button
                    aria-pressed={player.status()?.sourceMode === mode ? "true" : "false"}
                    disabled={busy() || selecting() || lockedSource()}
                    onClick={() => player.send(mode)}
                  >
                    {label}
                  </button>
                )}
              </For>
            </div>
          </div>
          {showPure() && (
            <div class={styles.sourceOptions}>
              <span>Pure Playback Mode</span>
              <button
                aria-label="Pure Playback Mode"
                aria-pressed={pure() ? "true" : "false"}
                disabled={busy() || selecting() || player.status()?.prefetch}
                onClick={() => player.send(!pure())}
              >
                {pure() ? "有効" : "無効"}
              </button>
            </div>
          )}
          <div class={styles.detail}>
            <span>
              {player.status()?.sourceMode === "album"
                ? "再生リスト全体を先読み"
                : player.status()?.sourceMode === "track"
                  ? "曲ごとに再生前に先読み"
                  : "再生しながら音源を読み込み"}
              {pure() && " · 再生記録はメモリに保持"}
              {player.status()?.prefetch && " · CPU プリフェッチ試験中"}
              {player.status()?.lockPcm && " · PCM ページ固定を指定"}
              {selecting() && " · 停止後に変更できます"}
            </span>
            {player.status()?.sourceMode !== "streaming" && (
              <span>
                {loading() ? "先読み中" : `PCM ${mib(player.status()?.memoryBytes)} MiB`} · 上限{" "}
                {mib(player.status()?.memoryLimitBytes)} MiB
              </span>
            )}
          </div>
        </section>
      )}
      <div class={styles.note}>
        <span>{demo() ? "DEMO" : mode() === "standalone" ? "STANDALONE" : "HOST ONLY"}</span>{" "}
        {player.error() ||
          (player.status()?.failed &&
            "音声出力が停止しました。音源、空きメモリ、出力先を確認してください。") ||
          (player.quiet()
            ? "曲の進行は続きます。再接続すると最新の状態を表示します。"
            : player.connected()
              ? demo()
                ? "シミュレーターのため、音声は出ません。"
                : mode() === "standalone"
                  ? "Hostに接続した機器で再生します。"
                  : "指定したTargetで再生します。"
              : "再生機との接続を待っています。曲の検索はオフラインでも利用できます。")}
      </div>
      <section aria-label="収録曲">
        <div class={styles.heading}>
          <h2>収録曲</h2>
          <input
            type="search"
            placeholder="曲名で絞り込み"
            aria-label="曲名の前方一致検索"
            onInput={(e) => setQuery(e.currentTarget.value)}
          />
        </div>
        <For each={results()} fallback={<p>一致する曲がありません。</p>}>
          {(track) => (
            <button
              class={styles.row}
              aria-current={track.id === player.status()?.trackId ? "true" : undefined}
              disabled={busy()}
              onClick={() => player.send(track.id)}
            >
              <span>{String(track.id).padStart(2, "0")}</span>
              <strong>{track.title}</strong>
              <span>{time(track.durationMs)}</span>
            </button>
          )}
        </For>
      </section>
    </main>
  );
}

render(() => <App />, document.getElementById("app")!);

if (import.meta.env.PROD && "serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js").catch(() => {
    console.warn("オフライン用のキャッシュを登録できませんでした。");
  });
}
