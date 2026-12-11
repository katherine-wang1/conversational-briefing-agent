/**
 * The client side of a live session: brief playback, two-stage interruption, STT, the answer
 * audio queue and the WebSocket protocol (TDD §12.5, §13.2). UI-independent; React reads `state`.
 */
import type { AudioManifest, BriefScript } from "../contracts/brief";
import type { CitationSource, ServerMessage, SessionState } from "../contracts/session";
import { AnswerQueue } from "../audio/answerQueue";
import { BriefPlayer, type Position } from "../audio/briefPlayer";
import { BrowserStt, browserSttSupported } from "../audio/browserStt";
import { trailsOff } from "../audio/trailing";
import { Endpointer, type EndpointEvent } from "../audio/endpointer";
import {
  installMediaSession,
  setNowPlaying,
  setPlaybackState,
} from "../audio/mediaSession";
import {
  blobToB64,
  closeMic,
  MicError,
  openMic,
  protocolFormat,
  UtteranceRecorder,
} from "../audio/mic";
import { AudioOutput } from "../audio/output";
import { EnergyDetector, SileroDetector, type VoiceDetector } from "../audio/vad";
import { resolveAudioUrl } from "../lib/api";
import { debugLog, summarizeFrame } from "../lib/debugLog";
import type { ClientSettings } from "../lib/settings";
import { Store } from "../lib/store";
import { clearProgress, loadProgress, saveProgress } from "./progress";
import { SessionSocket } from "./socket";
import { isStopCommand } from "./stop";

export type Phase =
  | "idle" // nothing loaded / not started
  | "ready" // brief loaded, not started
  | "playing" // brief audio
  | "listening" // mic open, waiting for end of speech
  | "thinking" // utterance sent, waiting for the answer
  | "answering" // answer audio
  | "paused" // brief interrupted, waiting for the user (no auto-resume)
  | "open_floor" // brief finished
  | "ended";

export type InterruptSource = "tap" | "button" | "media" | "voice";

export interface TranscriptLine {
  id: string;
  role: "user" | "agent";
  text: string;
  citations: string[];
  /** Citations resolved by the server (source name, link). */
  sources: CitationSource[];
  pending?: boolean;
}

export interface ConvState {
  phase: Phase;
  serverState: SessionState | null;
  conn: "connecting" | "open" | "closed" | null;
  sessionId: string | null;
  segmentIndex: number;
  storyRef: string | null;
  transcript: TranscriptLine[];
  interim: string;
  speechDetected: boolean;
  interruptedAt: Position | null;
  pendingResume: string | null;
  openQuestions: number;
  notice: string | null;
  error: string | null;
  vadEngine: string | null;
  /** End of speech -> first answer audio, ms (TDD §12.3 latency target). */
  lastLatencyMs: number | null;
  /** Interrupt tap -> brief audio paused, ms. */
  lastInterruptMs: number | null;
  /** Paused by the app or the listener (the feedback sheet, the stop control, opening the menu,
   * headphones pause, saying "stop"), not by a question: never auto-resumes; the listener resumes.
   * Cleared as soon as the phase leaves "paused". */
  held: boolean;
  /** The agent's last answer ended with a question (server, VO-11): the brief stays paused until the
   * listener answers, says "go on", or resumes it. */
  awaitingReply: boolean;
}

const INITIAL: ConvState = {
  phase: "idle",
  serverState: null,
  conn: null,
  sessionId: null,
  segmentIndex: 0,
  storyRef: null,
  transcript: [],
  interim: "",
  speechDetected: false,
  interruptedAt: null,
  pendingResume: null,
  openQuestions: 0,
  notice: null,
  error: null,
  vadEngine: null,
  lastLatencyMs: null,
  lastInterruptMs: null,
  held: false,
  awaitingReply: false,
};

export interface ConversationDeps {
  createSession(briefId: string): Promise<{ session_id: string; ws_url: string }>;
  wsUrl(wsUrl: string): string;
  settings(): ClientSettings;
  output?: AudioOutput;
  /** The session is gone for good (its brief was rebuilt, or it ended): start over with today's brief. */
  onSessionGone?(code: number): void;
}

export class Conversation {
  readonly state = new Store<ConvState>({ ...INITIAL });
  readonly out: AudioOutput;
  private player: BriefPlayer | null = null;
  private answers: AnswerQueue;
  private socket: SessionSocket | null = null;
  private script: BriefScript | null = null;
  private ctx: AudioContext | null = null;
  private silero: SileroDetector | null = null;
  private energy: EnergyDetector | null = null;

  // mic / listening
  private stream: MediaStream | null = null;
  private detector: VoiceDetector | null = null;
  private frameHandler: ((isSpeech: boolean, frameMs: number) => void) | null = null;
  private stt: BrowserStt | null = null;
  private recorder: UtteranceRecorder | null = null;
  private listenGen = 0;

  private acceptingTts = false;
  private endOfSpeechAt: number | null = null;
  private thinkingTimer: ReturnType<typeof setTimeout> | null = null;
  private resumeTimer: ReturnType<typeof setTimeout> | null = null;
  private uninstallMedia: (() => void) | null = null;
  private localTurn = 0;
  private debugOn = false;
  private lastInterim = "";

  constructor(private deps: ConversationDeps) {
    this.out = deps.output ?? new AudioOutput();
    this.out.onEvent = (ev, text) => debugLog.add(ev === "error" ? "error" : "audio", text);
    this.answers = new AnswerQueue(this.out, {
      onStart: () => {
        this.clearThinkingTimer();
        if (this.endOfSpeechAt !== null) {
          const ms = Math.round(performance.now() - this.endOfSpeechAt);
          this.patch({ lastLatencyMs: ms });
          debugLog.add("latency", `end of speech → first answer audio: ${ms} ms`);
          this.endOfSpeechAt = null;
        }
        this.patch({ phase: "answering" });
        setPlaybackState("playing");
        this.maybeArmBargeIn();
      },
      onIdle: () => this.afterAnswer(),
    });
    this.applySettings();
  }

  /** Re-read the settings that apply live (speed, live log). Called when settings change. */
  applySettings(): void {
    const st = this.deps.settings();
    this.out.setRate(st.playback_rate ?? 1.2);
    this.setDebug(!!st.show_debug);
  }

  /** Turn the live log on/off; asks the server for its `debug` events on this session. */
  setDebug(on: boolean): void {
    debugLog.enabled = on;
    if (on === this.debugOn) return;
    this.debugOn = on;
    if (on) debugLog.add("info", `live log on · rate ${this.out.playbackRate}× · phase ${this.s.phase}`);
    this.socket?.send({ type: "debug_subscribe", enabled: on });
  }

  private get s(): ConvState {
    return this.state.get();
  }

  private patch(p: Partial<ConvState>) {
    if (p.phase !== undefined && p.phase !== "paused" && this.s.held) p = { ...p, held: false };
    this.state.patch(p);
  }

  // ---- lifecycle -------------------------------------------------------------------------------

  load(script: BriefScript | null, manifest: AudioManifest): void {
    this.player?.dispose();
    this.script = script;
    this.player = new BriefPlayer(
      this.out,
      manifest.segments,
      {
        onSegment: (i, seg) => {
          this.patch({ segmentIndex: i, storyRef: seg.story_ref ?? null });
          saveProgress(manifest.brief_id, i);
          const story = this.script?.stories.find((st) => st.story_ref === seg.story_ref);
          setNowPlaying(story?.headline ?? "Today's briefing");
        },
        onPosition: (pos) => this.socket?.send({ type: "playback", ...pos }),
        onEnded: () => {
          clearProgress();
          setPlaybackState("paused");
          if (this.s.phase === "playing") this.patch({ phase: "open_floor" });
          this.maybeArmBargeIn();
        },
      },
      resolveAudioUrl,
    );
    // Report sentences the audio couldn't carry (ARCH-1). Recordings covering several sentences are normal
    // (one per story paragraph), so only what was left out is reported.
    if (manifest.skipped?.length) debugLog.add("error", `brief audio: left out (TTS refused): ${manifest.skipped.join(", ")}`);
    // Resume where this device left off in this brief (reload, or iOS evicting the tab).
    const saved = loadProgress(manifest.brief_id);
    const at = saved !== null && saved < manifest.segments.length ? saved : 0;
    if (this.s.phase === "idle" && at > 0) this.patch({ segmentIndex: at, storyRef: manifest.segments[at].story_ref ?? null });
    void this.player.preload(at);
    if (this.s.phase === "idle") this.patch({ phase: "ready" });
  }

  /** "Start over" on the drive screen: play today's brief from its first sentence, forgetting where
   * this device left off. Must be called from a tap handler (unlocks iOS audio). */
  async startOver(briefId: string): Promise<void> {
    if (this.s.phase !== "ready") return;
    clearProgress();
    this.patch({ segmentIndex: 0, storyRef: null });
    await this.play(briefId);
  }

  /** Big play button. Must be called from a tap handler (unlocks iOS audio). */
  async play(briefId: string): Promise<void> {
    this.unlock();
    const st = this.s;
    if (st.phase === "paused" && st.interruptedAt) {
      this.resumeBrief(st.pendingResume ?? st.interruptedAt.segment_id, true);
      return;
    }
    if (st.phase === "playing" || st.phase === "answering") return;
    if (!this.socket) await this.connect(briefId);
    this.socket?.send({ type: "control", action: "play" });
    this.patch({ phase: "playing", interruptedAt: null, pendingResume: null, error: null });
    setPlaybackState("playing");
    const start = st.phase === "open_floor" || st.phase === "ended" ? 0 : this.s.segmentIndex;
    this.player?.playFrom(start, 0);
    this.maybeArmBargeIn();
  }

  private async connect(briefId: string) {
    const { session_id, ws_url } = await this.deps.createSession(briefId);
    this.patch({ sessionId: session_id });
    const st = this.deps.settings();
    this.socket = new SessionSocket(
      this.deps.wsUrl(ws_url),
      () => ({
        type: "hello",
        session_id,
        client: { stt: st.stt_mode, tts: "server", mode: "voice" },
      }),
      {
        onMessage: (m) => this.onServer(m),
        onGone: (code, reason) => {
          debugLog.add("ws", `session closed for good (${code} ${reason}): loading today's brief again`);
          this.stopEverything();
          this.socket = null;
          this.deps.onSessionGone?.(code);
        },
        onStatus: (conn, detail) => {
          this.patch({ conn });
          debugLog.add("ws", `websocket ${conn}${detail ? ` (${detail})` : ""}`);
          // The server starts a fresh session object per connection: re-subscribe after reconnects.
          if (conn === "open" && this.debugOn) this.socket?.send({ type: "debug_subscribe", enabled: true });
        },
        onFrame: (dir, m) => {
          if (!debugLog.enabled) return;
          if (m.type === "debug") debugLog.server(m.kind, m.text, m.ts);
          else debugLog.add(dir, summarizeFrame(m as unknown as Record<string, unknown>));
        },
      },
    );
    this.socket.connect();
    this.uninstallMedia = installMediaSession({
      onPause: () => this.mediaPause(),
      onPlay: () => this.mediaPlay(),
      onNext: () => this.skip(),
    });
  }

  end(): void {
    this.socket?.send({ type: "control", action: "end" });
    this.stopEverything();
    this.patch({ phase: "ended" });
    setPlaybackState("none");
    setTimeout(() => this.socket?.close(), 300);
  }

  dispose(): void {
    this.stopEverything();
    this.socket?.close();
    this.socket = null;
    this.player?.dispose();
    this.uninstallMedia?.();
    void this.silero?.stop();
    void this.ctx?.close().catch(() => {});
  }

  /** Expose the frame log for the debug panel / e2e test. */
  get frames() {
    return this.socket?.log ?? [];
  }

  // ---- audio unlock ----------------------------------------------------------------------------

  /** Call synchronously in every tap handler: iOS needs a user gesture to start audio/mic. */
  unlock(): void {
    this.out.unlock();
    const ctx = this.audioContext();
    if (ctx.state === "suspended") void ctx.resume().catch(() => {});
    if (this.deps.settings().vad_engine === "silero") void this.sileroDetector().warmUp();
  }

  private audioContext(): AudioContext {
    if (!this.ctx || this.ctx.state === "closed") {
      const AC =
        window.AudioContext ??
        (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
      this.ctx = new AC();
    }
    return this.ctx;
  }

  private sileroDetector(): SileroDetector {
    if (!this.silero) this.silero = new SileroDetector(() => this.audioContext());
    return this.silero;
  }

  // ---- interruption ----------------------------------------------------------------------------

  /** Tap on the talk area / button / AirPods / voice onset. */
  interrupt(source: InterruptSource): void {
    const t0 = performance.now();
    if (source !== "voice") this.unlock();
    const phase = this.s.phase;
    if (phase === "idle" || phase === "ended" || !this.socket) return;
    if (phase === "listening") {
      // Second tap while listening = "I'm done" (VAD is the normal path; this is a fallback).
      if (source !== "voice") this.finishListeningNow();
      return;
    }

    this.clearResumeTimer();
    this.clearThinkingTimer();
    this.acceptingTts = false;

    if (phase === "playing") {
      const pos = this.player?.pause() ?? null;
      const ms = Math.round(performance.now() - t0);
      this.patch({ interruptedAt: pos, pendingResume: null, lastInterruptMs: ms });
      debugLog.add("latency", `interrupt (${source}) → brief paused: ${ms} ms at ${pos?.segment_id ?? "-"} +${pos?.offset_ms ?? 0} ms`);
      this.socket?.send({ type: "interrupt", segment_id: pos?.segment_id ?? null, offset_ms: pos?.offset_ms ?? 0 });
    } else {
      if (phase === "answering") this.answers.clear();
      this.out.stop();
      const ms = Math.round(performance.now() - t0);
      this.patch({ lastInterruptMs: ms });
      debugLog.add("latency", `interrupt (${source}) → ${phase} stopped: ${ms} ms`);
      this.socket?.send({ type: "interrupt", segment_id: null, offset_ms: 0 });
    }
    setPlaybackState("paused");
    void this.startListening(source);
  }

  private async startListening(source: InterruptSource) {
    const gen = ++this.listenGen;
    const st = this.deps.settings();
    this.patch({ phase: "listening", interim: "", speechDetected: source === "voice", notice: null, error: null });

    // Browser STT must start inside the gesture on iOS: do it before any await.
    this.stt = null;
    if (st.stt_mode === "browser") {
      if (browserSttSupported()) {
        this.lastInterim = "";
        const stt = new BrowserStt((text) => {
          this.patch({ interim: text });
          if (text && text !== this.lastInterim) debugLog.add("stt", `partial: ${text}`);
          this.lastInterim = text;
        });
        try {
          stt.start();
          this.stt = stt;
          debugLog.add("stt", "browser speech recognition started");
        } catch (err) {
          this.patch({ notice: `Speech recognition unavailable (${String(err)}); using server STT.` });
        }
      } else {
        this.patch({ notice: "This browser has no speech recognition; using server STT." });
      }
    }

    try {
      await this.ensureMic();
    } catch (err) {
      if (gen !== this.listenGen) return;
      this.stt?.abort();
      this.stt = null;
      const msg = err instanceof MicError ? err.message : `Microphone error: ${String(err)}`;
      this.patch({ error: msg });
      this.backToBrief(false);
      return;
    }
    if (gen !== this.listenGen) return;

    if (!this.stt && UtteranceRecorder.supported() && this.stream) {
      this.recorder = new UtteranceRecorder();
      try {
        this.recorder.start(this.stream);
        debugLog.add("stt", "recording for server speech-to-text");
      } catch (err) {
        this.recorder = null;
        this.patch({ error: `Can't record audio: ${String(err)}` });
      }
    }

    const ep = new Endpointer({
      silenceMs: st.silence_ms,
      maxUtteranceMs: st.max_utterance_ms,
      noSpeechTimeoutMs: st.no_speech_timeout_ms,
      onsetMs: 90,
      // Mid-thought ("um", "curious on"): wait longer. Needs words, so browser STT only.
      holdSilenceMs: st.hold_silence_ms,
      holdIf: () => (this.stt ? trailsOff(this.stt.text()) : false),
    });
    if (source === "voice") ep.feed(true, ep.opts.onsetMs); // barge-in already heard the onset
    this.frameHandler = (isSpeech, frameMs) => {
      for (const e of ep.feed(isSpeech, frameMs)) this.onEndpoint(gen, e);
    };
  }

  private onEndpoint(gen: number, e: EndpointEvent) {
    if (gen !== this.listenGen) return;
    if (e.type === "speech_start") {
      this.patch({ speechDetected: true });
      debugLog.add("stt", `voice detected (${this.s.vadEngine ?? "vad"})`);
    } else {
      debugLog.add("stt", `end of speech (${e.reason})`);
      void this.finishListening(gen, e.reason);
    }
  }

  /** Manual end of utterance (second tap / AirPods while listening). */
  finishListeningNow(): void {
    if (this.s.phase !== "listening") return;
    void this.finishListening(this.listenGen, "manual");
  }

  private async finishListening(gen: number, reason: string) {
    if (gen !== this.listenGen || this.s.phase !== "listening") return;
    this.listenGen++;
    this.frameHandler = null;
    this.endOfSpeechAt = performance.now();
    const endTs = Date.now() / 1000;
    const heardSpeech = this.s.speechDetected || reason === "manual";
    this.patch({ phase: "thinking" });

    const stt = this.stt;
    const recorder = this.recorder;
    this.stt = null;
    this.recorder = null;
    const textP = stt ? stt.finish() : Promise.resolve("");
    const blobP = recorder ? recorder.stop() : Promise.resolve(null);
    const [text, blob] = await Promise.all([textP, blobP]);
    if (!this.deps.settings().headphones_mode) this.releaseMic();

    if (stt) {
      debugLog.add("stt", text ? `final: ${text}` : `no text${stt.error ? ` (${stt.error})` : ""}`);
      if (!text) return this.nothingHeard(stt.error);
      if (isStopCommand(text)) {
        // "Stop" / "pause" is a command, not a question: handled here, never sent as an utterance.
        this.endOfSpeechAt = null;
        debugLog.add("stt", `"${text}" taken as stop`);
        this.hold("voice stop");
        return;
      }
      // Everything else, "go on" and "skip this one" included, goes to the server: its router decides
      // (one list for voice and typed input) and answers with `resume_brief{immediate}` for a command.
      this.sendUserText(text, endTs);
      return;
    }
    if (!blob || !heardSpeech) return this.nothingHeard(null);
    this.acceptingTts = true;
    this.armThinkingTimer();
    this.socket?.send({
      type: "utterance_audio",
      format: protocolFormat(blob.type || "audio/webm"),
      data_b64: await blobToB64(blob),
      end_of_speech_ts: endTs,
    });
    this.addLine({ role: "user", text: "…", citations: [], sources: [], pending: true });
  }

  private sendUserText(text: string, endTs: number) {
    this.acceptingTts = true;
    this.armThinkingTimer();
    this.patch({ interim: "" });
    this.addLine({ role: "user", text, citations: [], sources: [], pending: true });
    this.socket?.send({ type: "utterance", text, stt: "browser", end_of_speech_ts: endTs });
  }

  /** Typed question (accessibility / no-mic fallback): same path as a spoken one. */
  sendText(text: string): void {
    const t = text.trim();
    if (!t || !this.socket) return;
    if (this.s.phase === "playing" || this.s.phase === "answering") this.interruptSilently();
    this.endOfSpeechAt = performance.now();
    this.patch({ phase: "thinking" });
    this.sendUserText(t, Date.now() / 1000);
  }

  private interruptSilently() {
    if (this.s.phase === "playing") {
      const pos = this.player?.pause() ?? null;
      this.patch({ interruptedAt: pos });
      this.socket?.send({ type: "interrupt", segment_id: pos?.segment_id ?? null, offset_ms: pos?.offset_ms ?? 0 });
    } else {
      this.answers.clear();
      this.socket?.send({ type: "interrupt", segment_id: null, offset_ms: 0 });
    }
  }

  private nothingHeard(sttError: string | null) {
    this.endOfSpeechAt = null;
    this.patch({
      interim: "",
      notice: sttError ? `Didn't catch that (speech recognition: ${sttError}).` : "Didn't catch that.",
    });
    this.backToBrief(true);
  }

  /** Return to whatever was happening before the interrupt. */
  private backToBrief(tellServer: boolean) {
    const at = this.s.interruptedAt;
    if (at && this.s.awaitingReply) {
      // A question from the agent is still open: don't resume on a misheard or empty reply (VO-11).
      this.patch({ phase: "paused", pendingResume: null });
      this.maybeArmBargeIn();
    } else if (at && this.deps.settings().auto_resume) {
      if (tellServer) this.socket?.send({ type: "control", action: "resume" });
      this.resumeBrief(at.segment_id, false);
    } else if (at) {
      this.patch({ phase: "paused", pendingResume: at.segment_id });
    } else {
      this.patch({ phase: this.player && this.s.segmentIndex >= this.player.segments.length - 1 ? "open_floor" : "paused" });
    }
  }

  // ---- mic -------------------------------------------------------------------------------------

  private async ensureMic(): Promise<void> {
    if (this.stream && this.stream.getAudioTracks().some((t) => t.readyState === "live")) return;
    this.stream = await openMic();
    const handler = (isSpeech: boolean, ms: number) => this.frameHandler?.(isSpeech, ms);
    const want = this.deps.settings().vad_engine;
    if (want === "silero") {
      try {
        const d = this.sileroDetector();
        await d.start(this.stream, handler);
        this.detector = d;
        this.patch({ vadEngine: "silero" });
        return;
      } catch (err) {
        console.warn("Silero VAD failed; falling back to energy VAD", err);
        this.patch({ notice: "Using the simple voice detector (Silero VAD failed to load)." });
      }
    }
    this.energy ??= new EnergyDetector(() => this.audioContext());
    await this.energy.start(this.stream, handler);
    this.detector = this.energy;
    this.patch({ vadEngine: "energy" });
  }

  private releaseMic() {
    void this.detector?.stop();
    this.detector = null;
    this.frameHandler = null;
    closeMic(this.stream);
    this.stream = null;
  }

  /** Stage 2 (headphones mode): keep the mic open during playback; voice onset interrupts. */
  /** Phases where talking interrupts (headphones mode): the brief, an answer, and a paused brief
   * while the conversation is still going (VO-11), but not after a stop or hold. */
  private bargeInPhase(): boolean {
    const s = this.s;
    if (s.phase === "playing" || s.phase === "answering") return true;
    return s.phase === "paused" && !s.held && (s.pendingResume !== null || !!s.interruptedAt);
  }

  private maybeArmBargeIn() {
    const st = this.deps.settings();
    if (!st.headphones_mode) return;
    if (!this.bargeInPhase()) return;
    const gen = this.listenGen;
    void this.ensureMic()
      .then(() => {
        if (gen !== this.listenGen) return;
        const ep = new Endpointer({
          silenceMs: 1e9,
          maxUtteranceMs: 1e9,
          noSpeechTimeoutMs: 1e9,
          onsetMs: st.barge_in_onset_ms,
        });
        this.frameHandler = (isSpeech, ms) => {
          if (!this.bargeInPhase()) return;
          if (ep.feed(isSpeech, ms).some((e) => e.type === "speech_start")) this.interrupt("voice");
        };
      })
      .catch((err) => this.patch({ notice: `Headphones mode: mic unavailable (${String(err)})` }));
  }

  // ---- server messages -------------------------------------------------------------------------

  private onServer(m: ServerMessage) {
    switch (m.type) {
      case "state":
        this.patch({ serverState: m.state, awaitingReply: !!m.awaiting_reply });
        if (m.state === "ENDED" && this.s.phase !== "ended") {
          this.stopEverything();
          this.patch({ phase: "ended" });
        }
        break;
      case "transcript":
        this.onTranscript(m.role, m.text, m.turn_id, m.citations ?? [], m.sources ?? []);
        break;
      case "tts_chunk":
        if (!this.acceptingTts) return; // stale audio from an interrupted answer
        this.answers.push(m);
        break;
      case "resume_brief":
        this.onResumeBrief(m.segment_id, !!m.immediate);
        break;
      case "bookmark_created":
        this.patch({ openQuestions: this.s.openQuestions + 1 });
        break;
      case "error":
        this.clearThinkingTimer();
        this.patch({ error: `${m.code}: ${m.message}` });
        if (this.s.phase === "thinking") this.backToBrief(false);
        break;
    }
  }

  private onTranscript(
    role: "user" | "agent",
    text: string,
    turnId: string,
    citations: string[],
    sources: CitationSource[],
  ) {
    const lines = [...this.s.transcript];
    if (role === "user") {
      const i = lines.findIndex((l) => l.role === "user" && l.pending);
      const line = { id: turnId || `u${++this.localTurn}`, role, text, citations, sources };
      if (i >= 0) lines[i] = line;
      else lines.push(line);
    } else {
      const last = lines[lines.length - 1];
      if (last && last.role === "agent" && turnId && last.id === turnId) {
        lines[lines.length - 1] = {
          ...last,
          text: text.startsWith(last.text) ? text : `${last.text} ${text}`,
          citations: [...new Set([...last.citations, ...citations])],
          sources: mergeSources(last.sources, sources),
        };
      } else lines.push({ id: turnId || `a${++this.localTurn}`, role, text, citations, sources });
    }
    this.patch({ transcript: lines });
  }

  private onResumeBrief(segmentId: string, immediate = false) {
    if (this.s.phase === "playing") return; // already back in the brief
    this.patch({ pendingResume: segmentId });
    if (immediate && !this.s.held) {
      // The server's router took the listener's words as a command ("go on", "skip this one"): play now.
      this.clearThinkingTimer();
      this.endOfSpeechAt = null;
      debugLog.add("info", `server: back to the brief at ${segmentId} (asked for)`);
      this.resumeBrief(segmentId, false);
      return;
    }
    if (!this.answers.busy && this.s.phase !== "thinking" && this.s.phase !== "listening") this.afterAnswer();
  }

  private afterAnswer() {
    setPlaybackState("paused");
    if (this.s.held) return; // the feedback sheet is open (or was): the listener resumes
    const seg = this.s.pendingResume;
    if (seg && this.deps.settings().auto_resume && !this.s.awaitingReply) {
      // The exchange may not be over (VO-11): wait a few quiet seconds, listening, then go back to the
      // start of the interrupted sentence (TDD §12.1). Talking or tapping in the meantime cancels it.
      this.clearResumeTimer();
      this.patch({ phase: "paused" });
      this.maybeArmBargeIn();
      this.resumeTimer = setTimeout(() => {
        if (this.s.phase === "paused" && this.s.pendingResume === seg && !this.s.awaitingReply) {
          this.resumeBrief(seg, false);
        }
      }, this.deps.settings().resume_quiet_ms);
      debugLog.add("info", `back to the brief in ${this.deps.settings().resume_quiet_ms} ms unless you talk`);
      return;
    }
    if (this.s.phase === "answering" || this.s.phase === "thinking") {
      this.patch({ phase: this.s.interruptedAt ? "paused" : "open_floor" });
      if (this.s.awaitingReply) debugLog.add("info", "brief held: the answer asked you something");
      this.maybeArmBargeIn();
    }
  }

  /** Resume the brief at the start of `segmentId`. */
  resumeBrief(segmentId: string, userInitiated: boolean): void {
    if (userInitiated) {
      this.unlock();
      this.socket?.send({ type: "control", action: "resume" });
    }
    // A story recording covers several sentences: start at the interrupted sentence inside it.
    const loc = this.player?.locate(segmentId) ?? null;
    const at = loc ? loc.index : this.s.segmentIndex;
    this.clearResumeTimer();
    this.acceptingTts = false;
    this.answers.clear();
    this.patch({ phase: "playing", pendingResume: null, interruptedAt: null, awaitingReply: false });
    setPlaybackState("playing");
    this.player?.playFrom(at, loc?.offsetMs ?? 0);
    this.maybeArmBargeIn();
  }

  /** Hold everything (the feedback sheet, the stop control, opening the menu, headphones pause):
   * the brief pauses at its position, answer audio stops and any listening is dropped, locally and at
   * once. The server is told (`control: stop`) so a turn in flight ends there too and nothing resumes
   * by itself; the listener resumes ("Resume the brief", or play on the headphones). */
  hold(why = "feedback"): void {
    const phase = this.s.phase;
    if (phase === "idle" || phase === "ready" || phase === "ended" || phase === "open_floor") return;
    this.socket?.send({ type: "control", action: "stop" });
    this.clearResumeTimer();
    this.clearThinkingTimer();
    if (phase === "playing") {
      const pos = this.player?.pause() ?? null;
      const seg = pos?.segment_id ?? this.player?.segments[this.s.segmentIndex]?.sid ?? null;
      setPlaybackState("paused");
      this.patch({ phase: "paused", interruptedAt: null, pendingResume: seg, held: true });
      debugLog.add("info", `held (${why}) at ${seg ?? "-"}`);
      return;
    }
    if (phase === "listening") {
      this.listenGen++;
      this.stt?.abort();
      this.stt = null;
      this.recorder?.cancel();
      this.recorder = null;
      if (!this.deps.settings().headphones_mode) this.releaseMic();
    }
    this.acceptingTts = false;
    this.answers.clear();
    this.out.stop();
    setPlaybackState("paused");
    const seg = this.s.pendingResume ?? this.s.interruptedAt?.segment_id ?? null;
    const atEnd = !!this.player && this.s.segmentIndex >= this.player.segments.length - 1 && !seg;
    this.patch({
      phase: atEnd ? "open_floor" : "paused",
      interim: "",
      speechDetected: false,
      interruptedAt: null,
      pendingResume: seg,
      held: !atEnd,
    });
    debugLog.add("info", `held (${why}), was ${phase}`);
  }

  /** The stop control: pause the brief / stop the answer, like `hold`. */
  stop(why = "stop control"): void {
    this.hold(why);
  }

  /** Resume after a stop or hold: the brief from the start of the paused sentence. */
  resume(): void {
    const s = this.s;
    if (s.phase !== "paused") return;
    const seg = s.pendingResume ?? s.interruptedAt?.segment_id ?? null;
    if (seg) this.resumeBrief(seg, true);
  }

  /** Headphones / lock-screen pause: the same as the stop control. */
  mediaPause(): void {
    this.stop("media pause");
  }

  /** Headphones / lock-screen play: resume after a stop; while listening, "I'm done talking";
   * otherwise (parked without anything to resume) open the mic to ask a question. */
  mediaPlay(): void {
    const s = this.s;
    if (s.phase === "listening") this.finishListeningNow();
    else if (s.phase === "paused" && (s.pendingResume !== null || s.interruptedAt)) this.resume();
    else this.interrupt("media");
  }

  // ---- navigation ------------------------------------------------------------------------------

  skip(): void {
    if (!this.player) return;
    this.unlock();
    this.socket?.send({ type: "control", action: "skip" });
    this.jumpTo(this.player.nextStoryIndex());
  }

  next(): void {
    if (!this.player) return;
    this.unlock();
    this.socket?.send({ type: "control", action: "next" });
    this.jumpTo(this.player.index + 1);
  }

  private jumpTo(index: number) {
    if (this.s.phase === "listening") {
      this.listenGen++;
      this.stt?.abort();
      this.recorder?.cancel();
      if (!this.deps.settings().headphones_mode) this.releaseMic();
    }
    this.answers.clear();
    this.acceptingTts = false;
    this.clearResumeTimer();
    this.clearThinkingTimer();
    this.patch({ phase: "playing", interruptedAt: null, pendingResume: null });
    this.player?.playFrom(index, 0);
    this.maybeArmBargeIn();
  }

  // ---- helpers ---------------------------------------------------------------------------------

  private addLine(l: Omit<TranscriptLine, "id">) {
    this.patch({ transcript: [...this.s.transcript, { ...l, id: `local-${++this.localTurn}` }] });
  }

  private armThinkingTimer() {
    this.clearThinkingTimer();
    this.thinkingTimer = setTimeout(() => {
      if (this.s.phase === "thinking") {
        this.patch({ error: "No answer from the server." });
        this.backToBrief(false);
      }
    }, 20_000);
  }

  private clearThinkingTimer() {
    if (this.thinkingTimer) clearTimeout(this.thinkingTimer);
    this.thinkingTimer = null;
  }

  private clearResumeTimer() {
    if (this.resumeTimer) clearTimeout(this.resumeTimer);
    this.resumeTimer = null;
  }

  private stopEverything() {
    this.listenGen++;
    this.clearResumeTimer();
    this.clearThinkingTimer();
    this.stt?.abort();
    this.stt = null;
    this.recorder?.cancel();
    this.recorder = null;
    this.player?.pause();
    this.answers.clear();
    this.out.stop();
    this.releaseMic();
  }
}

/** Union of citation sources, one per article (url), in first-seen order. */
export function mergeSources(a: CitationSource[], b: CitationSource[]): CitationSource[] {
  const out: CitationSource[] = [];
  const seen = new Set<string>();
  for (const c of [...a, ...b]) {
    const key = c.url || `id:${c.passage_id}`;
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(c);
  }
  return out;
}
