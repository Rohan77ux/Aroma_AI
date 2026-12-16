"use client";

import {
  useState,
  useRef,
  useEffect,
  useCallback,
  useEffectEvent,
} from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { api, API, errorText, streamChat, uploadFiles } from "./client";
import MCPSettingsModal from "./integrations";
import AuthScreen from "./auth";
import { Prism as SyntaxHighlighter } from "react-syntax-highlighter";
import { oneLight } from "react-syntax-highlighter/dist/esm/styles/prism";

type Message = {
  role: "user" | "ai";
  content: string;
  audio?: string;
  id: string;
  thinking?: boolean;
  attachedFiles?: Array<{
    name: string;
    size: number;
    type: string;
    url?: string;
  }>;
  status?: string;
};

type Session = {
  id: string;
  title: string;
  created_at: string;
};

// Derive the WS origin from the HTTP API origin (http -> ws, https -> wss)
const WS_API = API.replace(/^http/, "ws");

function generateId() {
  return Math.random().toString(36).slice(2, 10);
}

// ── Voice pipeline: mic capture (AudioWorklet -> PCM16 @16kHz) ─
// Inlined as a string + Blob URL so we don't need a separate worklet
// file on disk. Runs on the audio rendering thread; downsamples
// whatever the browser's native sample rate is down to 16kHz and
// posts raw Int16 PCM frames back to the main thread.
const PCM_WORKLET_CODE = `
class PCMProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.targetSampleRate = 16000;
    this.ratio = sampleRate / this.targetSampleRate;
    this.buffer = [];
  }
  process(inputs) {
    const input = inputs[0];
    if (input && input.length > 0 && input[0] && input[0].length > 0) {
      const channelData = input[0];
      for (let i = 0; i < channelData.length; i++) {
        this.buffer.push(channelData[i]);
      }
      const outLength = Math.floor(this.buffer.length / this.ratio);
      if (outLength >= 800) {
        const pcm16 = new Int16Array(outLength);
        for (let i = 0; i < outLength; i++) {
          const srcIndex = Math.floor(i * this.ratio);
          let s = this.buffer[srcIndex];
          s = Math.max(-1, Math.min(1, s));
          pcm16[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
        }
        this.port.postMessage(pcm16.buffer, [pcm16.buffer]);
        this.buffer = this.buffer.slice(Math.floor(outLength * this.ratio));
      }
    }
    return true;
  }
}
registerProcessor("pcm-processor", PCMProcessor);
`;

// ── Gapless PCM16 @16kHz playback queue for incoming TTS audio ──
class PCMPlayer {
  private audioContext: AudioContext;
  private sampleRate: number;
  private nextStartTime: number;
  private activeSources: AudioBufferSourceNode[] = [];

  constructor(audioContext: AudioContext, sampleRate = 16000) {
    this.audioContext = audioContext;
    this.sampleRate = sampleRate;
    this.nextStartTime = 0;
  }

  playChunk(int16Buffer: ArrayBuffer) {
    if (this.audioContext.state === "suspended") {
      this.audioContext.resume().catch(() => {});
    }
    const usableBytes = int16Buffer.byteLength - (int16Buffer.byteLength % 2);
    if (usableBytes < 2) return;
    const int16 = new Int16Array(int16Buffer, 0, usableBytes / 2);

    const float32 = new Float32Array(int16.length);
    for (let i = 0; i < int16.length; i++) {
      float32[i] = int16[i] / 0x8000;
    }

    const audioBuffer = this.audioContext.createBuffer(
      1,
      float32.length,
      this.sampleRate,
    );
    audioBuffer.copyToChannel(float32, 0);

    const source = this.audioContext.createBufferSource();
    source.buffer = audioBuffer;
    source.connect(this.audioContext.destination);

    source.onended = () => {
      const idx = this.activeSources.indexOf(source);
      if (idx !== -1) {
        this.activeSources.splice(idx, 1);
      }
    };
    this.activeSources.push(source);

    const now = this.audioContext.currentTime;
    const startTime = Math.max(now, this.nextStartTime);
    source.start(startTime);
    this.nextStartTime = startTime + audioBuffer.duration;
  }

  reset() {
    this.nextStartTime = 0;
    for (const src of this.activeSources) {
      try {
        src.stop();
      } catch {}
    }
    this.activeSources = [];
  }
}

// ── Copy-to-clipboard button (used on code blocks) ─────────────
function CopyButton({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      document.body.removeChild(ta);
    }
    setCopied(true);
    setTimeout(() => setCopied(false), 1600);
  };

  return (
    <button
      onClick={handleCopy}
      className="flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-[12px] font-medium
        text-[#676152] hover:text-[#3d3929] transition-colors duration-150"
    >
      {copied ? (
        <>
          <svg
            className="w-3.5 h-3.5 text-[#6a8f6b]"
            fill="none"
            stroke="currentColor"
            viewBox="0 0 24 24"
          >
            <path
              strokeLinecap="round"
              strokeLinejoin="round"
              strokeWidth={2}
              d="M5 13l4 4L19 7"
            />
          </svg>
          Copied
        </>
      ) : (
        <>
          <svg
            className="w-3.5 h-3.5"
            fill="none"
            stroke="currentColor"
            viewBox="0 0 24 24"
          >
            <path
              strokeLinecap="round"
              strokeLinejoin="round"
              strokeWidth={2}
              d="M8 16H6a2 2 0 01-2-2V6a2 2 0 012-2h8a2 2 0 012 2v2m-6 12h8a2 2 0 002-2v-8a2 2 0 00-2-2h-8a2 2 0 00-2 2v8a2 2 0 002 2z"
            />
          </svg>
          Copy code
        </>
      )}
    </button>
  );
}

// ── Code block renderer with tab-style header + copy button ────
function CodeBlock({
  children,
  className,
}: {
  children?: React.ReactNode;
  className?: string;
}) {
  const codeText = String(children ?? "").replace(/\n$/, "");
  const language = /language-(\w+)/.exec(className || "")?.[1] || "text";
  const languageLabel = language.toUpperCase();

  return (
    <div className="my-3 rounded-2xl overflow-hidden border border-[#e8e4d9] bg-[#faf9f5]">
      <div className="flex items-center justify-between px-3 py-2 bg-white border-b border-[#e8e4d9]">
        <span className="text-[11px] font-semibold text-[#676152] px-2.5 py-1 rounded-lg bg-[#f0eee5]">
          {languageLabel}
        </span>
        <CopyButton text={codeText} />
      </div>
      <SyntaxHighlighter
        language={language}
        style={oneLight}
        showLineNumbers
        customStyle={{
          margin: 0,
          padding: "14px 16px",
          background: "transparent",
          fontSize: "12.5px",
          lineHeight: 1.65,
        }}
        lineNumberStyle={{
          color: "#d3cfc2",
          minWidth: "2em",
          paddingRight: "1em",
          userSelect: "none",
        }}
        codeTagProps={{ style: { fontFamily: "'Geist Mono', monospace" } }}
      >
        {codeText}
      </SyntaxHighlighter>
    </div>
  );
}

// ── Share button (Web Share API with clipboard fallback) ───────
function ShareButton({ getShareText }: { getShareText: () => string }) {
  const [status, setStatus] = useState<"idle" | "copied">("idle");

  const handleShare = async () => {
    const text = getShareText();
    if (!text.trim()) return;

    if (typeof navigator !== "undefined" && navigator.share) {
      try {
        await navigator.share({
          title: "Aroma AI conversation",
          text,
        });
        return;
      } catch {
        // cancelled or unsupported — fall through to clipboard
      }
    }

    try {
      await navigator.clipboard.writeText(text);
    } catch {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      document.body.removeChild(ta);
    }
    setStatus("copied");
    setTimeout(() => setStatus("idle"), 1800);
  };

  return (
    <button
      onClick={handleShare}
      title="Share conversation"
      className="w-9 h-9 flex items-center justify-center rounded-xl text-[#696458] hover:text-[#3d3929] hover:bg-[#f0eee5] transition-colors duration-150"
    >
      {status === "copied" ? (
        <svg
          className="w-4 h-4 text-[#6a8f6b]"
          fill="none"
          stroke="currentColor"
          viewBox="0 0 24 24"
        >
          <path
            strokeLinecap="round"
            strokeLinejoin="round"
            strokeWidth={2}
            d="M5 13l4 4L19 7"
          />
        </svg>
      ) : (
        <svg
          className="w-4 h-4"
          fill="none"
          stroke="currentColor"
          viewBox="0 0 24 24"
        >
          <path
            strokeLinecap="round"
            strokeLinejoin="round"
            strokeWidth={2}
            d="M8.684 13.342C8.886 12.938 9 12.482 9 12c0-.482-.114-.938-.316-1.342m0 2.684a3 3 0 110-2.684m0 2.684l6.632 3.316m-6.632-6l6.632-3.316m0 0a3 3 0 105.367-2.684 3 3 0 00-5.367 2.684zm0 9.316a3 3 0 105.368 2.684 3 3 0 00-5.368-2.684z"
          />
        </svg>
      )}
    </button>
  );
}

// ── Animated thinking bubble ───────────────────────────────────
function ThinkingBubble({ status }: { status?: string | null }) {
  return (
    <div className="flex items-start gap-3">
      <div className="flex-shrink-0 w-8 h-8 rounded-full bg-[#9e4a31] flex items-center justify-center shadow-sm">
        <span className="text-xs font-bold text-white">A</span>
      </div>
      <div className="bg-white border border-[#e8e4d9] rounded-2xl rounded-tl-sm px-5 py-3.5 shadow-sm">
        <div className="flex items-center gap-1.5">
          <span className="text-[10.5px] text-[#696458] font-medium tracking-[0.18em] uppercase mr-2">
            {status || "Thinking"}
          </span>
          {[0, 1, 2].map((i) => (
            <span
              key={i}
              className="w-1.5 h-1.5 rounded-full bg-[#9e4a31]"
              style={{
                animation: `dot-pulse 1.4s ease-in-out ${i * 0.2}s infinite`,
              }}
            />
          ))}
        </div>
      </div>
    </div>
  );
}

// ── Recording waveform ─────────────────────────────────────────
function RecordingIndicator() {
  return (
    <div className="flex items-center gap-1 px-2">
      {Array.from({ length: 5 }).map((_, i) => (
        <span
          key={i}
          className="w-[3px] bg-[#c25c4a] rounded-full"
          style={{
            height: `${10 + (i % 3) * 6}px`,
            animation: `wave 0.7s ease-in-out ${i * 0.1}s infinite alternate`,
          }}
        />
      ))}
    </div>
  );
}

// ── Left nav item ────────────────────────────────────────────
function NavItem({
  icon,
  label,
  active,
  onClick,
}: {
  icon: React.ReactNode;
  label: string;
  active?: boolean;
  onClick?: () => void;
}) {
  return (
    <button
      onClick={onClick}
      className={`w-full flex items-center justify-between px-3 py-2.5 rounded-xl text-[13px] font-medium transition-colors duration-150
        ${active ? "bg-white text-[#3d3929] shadow-sm border border-[#e8e4d9]" : "text-[#676152] hover:text-[#3d3929] hover:bg-white/60"}`}
    >
      <span className="flex items-center gap-2.5">
        {icon}
        {label}
      </span>
    </button>
  );
}

// ── History panel item ──────────────────────────────────────
function HistoryItem({
  session,
  active,
  onClick,
}: {
  session: Session;
  active: boolean;
  onClick: () => void;
}) {
  return (
    <button
      onClick={onClick}
      className={`w-full flex items-start gap-2.5 text-left px-3 py-2.5 rounded-xl transition-colors duration-150
        ${active ? "bg-[#f5ecdf] border border-[#e8d4b8]" : "hover:bg-[#faf9f5] border border-transparent"}`}
    >
      <span
        className={`mt-0.5 w-3.5 h-3.5 rounded-[5px] border flex-shrink-0 ${
          active ? "bg-[#9e4a31] border-[#9e4a31]" : "border-[#d3cfc2]"
        }`}
      />
      <span className="min-w-0">
        <p className="text-[12.5px] font-semibold text-[#5a5648] truncate">
          {session.title || "New conversation"}
        </p>
        <p className="text-[11px] text-[#696458] truncate mt-0.5">
          {new Date(session.created_at).toLocaleDateString("en-US", {
            month: "short",
            day: "numeric",
          })}
        </p>
      </span>
    </button>
  );
}

// ── File attachment preview in chat ────────────────────────────
function FileAttachmentBubble({
  attachedFile,
}: {
  attachedFile: NonNullable<Message["attachedFiles"]>[number];
}) {
  if (!attachedFile) return null;

  const isPDF = attachedFile.type === "application/pdf";
  const sizeKB = (attachedFile.size / 1024).toFixed(0);

  const handleOpen = () => {
    if (attachedFile.url)
      window.open(attachedFile.url, "_blank", "noopener,noreferrer");
  };

  return (
    <div className="flex justify-end mb-1">
      <button
        onClick={handleOpen}
        className="flex items-center gap-3 bg-[#f5ecdf] hover:bg-[#f0e3cf] border border-[#e8d4b8] px-4 py-3 rounded-2xl rounded-tr-sm transition-all duration-200 group max-w-[72%]"
      >
        <div className="flex-shrink-0 w-9 h-9 rounded-xl bg-[#ecdcc2] group-hover:bg-[#e4cfae] transition flex items-center justify-center">
          {isPDF ? (
            <svg
              className="w-5 h-5 text-[#92452a]"
              fill="none"
              stroke="currentColor"
              viewBox="0 0 24 24"
            >
              <path
                strokeLinecap="round"
                strokeLinejoin="round"
                strokeWidth={1.5}
                d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z"
              />
            </svg>
          ) : (
            <svg
              className="w-5 h-5 text-[#92452a]"
              fill="none"
              stroke="currentColor"
              viewBox="0 0 24 24"
            >
              <path
                strokeLinecap="round"
                strokeLinejoin="round"
                strokeWidth={1.5}
                d="M15.172 7l-6.586 6.586a2 2 0 102.828 2.828l6.414-6.586a4 4 0 00-5.656-5.656l-6.415 6.585a6 6 0 108.486 8.486L20.5 13"
              />
            </svg>
          )}
        </div>
        <div className="flex-1 min-w-0 text-left">
          <p className="text-[#3d3929] text-[13px] font-medium truncate">
            {attachedFile.name}
          </p>
          <p className="text-[#696458] text-[11px] mt-0.5 flex items-center gap-1">
            <span>
              {isPDF ? "PDF" : attachedFile.type.split("/")[1]?.toUpperCase()}
            </span>
            <span>·</span>
            <span>{sizeKB} KB</span>
          </p>
        </div>
      </button>
    </div>
  );
}

// ── Message action bar (thumbs up/down, copy, regenerate) ──────
function MessageActions({
  content,
  onRegenerate,
}: {
  content: string;
  onRegenerate?: () => void;
}) {
  const [feedback, setFeedback] = useState<"up" | "down" | null>(null);
  const [copied, setCopied] = useState(false);

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(content);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {}
  };

  return (
    <div className="flex items-center gap-1 mt-2 ml-1">
      <button
        aria-label="Helpful"
        aria-pressed={feedback === "up"}
        onClick={() => setFeedback(feedback === "up" ? null : "up")}
        className={`w-7 h-7 flex items-center justify-center rounded-lg transition-colors ${
          feedback === "up"
            ? "text-[#6a8f6b] bg-[#eaf2ea]"
            : "text-[#696458] hover:text-[#3d3929] hover:bg-[#f0eee5]"
        }`}
      >
        <svg
          className="w-3.5 h-3.5"
          fill="none"
          stroke="currentColor"
          viewBox="0 0 24 24"
        >
          <path
            strokeLinecap="round"
            strokeLinejoin="round"
            strokeWidth={1.8}
            d="M14 10h4.764a2 2 0 011.789 2.894l-3.5 7A2 2 0 0115.263 21h-4.017c-.163 0-.326-.02-.485-.06L7 20m7-10V5a2 2 0 00-2-2h-.095c-.5 0-.905.405-.905.905 0 .714-.211 1.412-.608 2.006L7 11v9m7-10h-2M7 20H5a2 2 0 01-2-2v-6a2 2 0 012-2h2"
          />
        </svg>
      </button>
      <button
        aria-label="Unhelpful"
        aria-pressed={feedback === "down"}
        onClick={() => setFeedback(feedback === "down" ? null : "down")}
        className={`w-7 h-7 flex items-center justify-center rounded-lg transition-colors ${
          feedback === "down"
            ? "text-[#c2554a] bg-[#fbeae8]"
            : "text-[#696458] hover:text-[#3d3929] hover:bg-[#f0eee5]"
        }`}
      >
        <svg
          className="w-3.5 h-3.5"
          fill="none"
          stroke="currentColor"
          viewBox="0 0 24 24"
        >
          <path
            strokeLinecap="round"
            strokeLinejoin="round"
            strokeWidth={1.8}
            d="M10 14H5.236a2 2 0 01-1.789-2.894l3.5-7A2 2 0 018.737 3h4.017c.163 0 .326.02.485.06L17 4m-7 10v5a2 2 0 002 2h.095c.5 0 .905-.405.905-.905 0-.714.211-1.412.608-2.006L17 13V4m-7 10h2m5-10h2a2 2 0 012 2v6a2 2 0 01-2 2h-2"
          />
        </svg>
      </button>
      <button
        onClick={handleCopy}
        className="w-7 h-7 flex items-center justify-center rounded-lg text-[#696458] hover:text-[#3d3929] hover:bg-[#f0eee5] transition-colors"
        title="Copy response"
      >
        {copied ? (
          <svg
            className="w-3.5 h-3.5 text-[#6a8f6b]"
            fill="none"
            stroke="currentColor"
            viewBox="0 0 24 24"
          >
            <path
              strokeLinecap="round"
              strokeLinejoin="round"
              strokeWidth={2}
              d="M5 13l4 4L19 7"
            />
          </svg>
        ) : (
          <svg
            className="w-3.5 h-3.5"
            fill="none"
            stroke="currentColor"
            viewBox="0 0 24 24"
          >
            <path
              strokeLinecap="round"
              strokeLinejoin="round"
              strokeWidth={1.8}
              d="M8 16H6a2 2 0 01-2-2V6a2 2 0 012-2h8a2 2 0 012 2v2m-6 12h8a2 2 0 002-2v-8a2 2 0 00-2-2h-8a2 2 0 00-2 2v8a2 2 0 002 2z"
            />
          </svg>
        )}
      </button>
      {onRegenerate && (
        <button
          onClick={onRegenerate}
          className="flex items-center gap-1.5 ml-2 px-2.5 py-1 rounded-lg text-[12px] font-medium text-[#696458] hover:text-[#3d3929] hover:bg-[#f0eee5] transition-colors"
        >
          <svg
            className="w-3.5 h-3.5"
            fill="none"
            stroke="currentColor"
            viewBox="0 0 24 24"
          >
            <path
              strokeLinecap="round"
              strokeLinejoin="round"
              strokeWidth={1.8}
              d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15"
            />
          </svg>
          Regenerate response
        </button>
      )}
    </div>
  );
}

// ── Chat message ───────────────────────────────────────────────
function ChatMessage({
  msg,
  isLastAi,
  onRegenerate,
}: {
  msg: Message;
  isLastAi?: boolean;
  onRegenerate?: () => void;
}) {
  const isUser = msg.role === "user";

  if (isUser) {
    return (
      <div>
        {msg.attachedFiles &&
          msg.attachedFiles.map((f, i) => (
            <FileAttachmentBubble key={i} attachedFile={f} />
          ))}
        {msg.content && (
          <div className="flex justify-end">
            <div className="max-w-[72%] whitespace-pre-wrap break-words bg-[#3d3929] text-white px-4 py-3 rounded-2xl rounded-tr-sm text-sm leading-relaxed">
              {msg.content}
            </div>
          </div>
        )}
      </div>
    );
  }

  return (
    <div className="flex items-start gap-3">
      <div className="flex-shrink-0 w-8 h-8 rounded-full bg-[#9e4a31] flex items-center justify-center shadow-sm mt-0.5">
        <span className="text-xs font-bold text-white">A</span>
      </div>
      <div className="flex-1 min-w-0">
        <div className="bg-white border border-[#e8e4d9] rounded-2xl rounded-tl-sm px-5 py-4 shadow-sm">
          {msg.content ? (
            <div
              className="prose prose-sm max-w-none leading-relaxed
                prose-p:text-[#3d3929] prose-p:leading-relaxed
                prose-headings:text-[#262420] prose-headings:font-semibold
                prose-code:bg-[#f5ecdf] prose-code:text-[#92452a] prose-code:px-1.5 prose-code:py-0.5 prose-code:rounded prose-code:text-xs prose-code:before:content-[''] prose-code:after:content-['']
                prose-a:text-[#92452a] prose-a:no-underline hover:prose-a:underline
                prose-strong:text-[#262420] prose-li:text-[#3d3929]
                prose-ul:space-y-1 prose-ol:space-y-1
                prose-blockquote:border-l-[#9e4a31] prose-blockquote:text-[#676152]"
            >
              <ReactMarkdown
                remarkPlugins={[remarkGfm]}
                components={{
                  img: ({ alt }) => <span>{alt}</span>,
                  code({ className, children, ...props }) {
                    const isBlock =
                      /language-(\w+)/.test(className || "") ||
                      String(children).includes("\n");
                    if (isBlock)
                      return (
                        <CodeBlock className={className}>{children}</CodeBlock>
                      );
                    return (
                      <code className={className} {...props}>
                        {children}
                      </code>
                    );
                  },
                  pre({ children }) {
                    return <>{children}</>;
                  },
                }}
              >
                {msg.content}
              </ReactMarkdown>
            </div>
          ) : (
            <div role="status" className="flex items-center gap-1.5 py-1">
              <span className="text-[10.5px] text-[#696458] font-medium tracking-[0.18em] uppercase mr-2 animate-pulse">
                {msg.status || "Thinking"}
              </span>
              {[0, 1, 2].map((i) => (
                <span
                  key={i}
                  className="w-1.5 h-1.5 rounded-full bg-[#9e4a31]"
                  style={{
                    animation: `dot-pulse 1.4s ease-in-out ${i * 0.2}s infinite`,
                  }}
                />
              ))}
            </div>
          )}
        </div>
        {msg.audio && (
          <div className="mt-2 ml-1">
            <audio controls className="h-8 w-full max-w-xs rounded-full">
              <source src={`${API}${msg.audio}`} />
            </audio>
          </div>
        )}
        <MessageActions
          content={msg.content}
          onRegenerate={isLastAi ? onRegenerate : undefined}
        />
      </div>
    </div>
  );
}

// ── File preview chip (input area) ────────────────────────────
function FileChip({ file, onRemove }: { file: File; onRemove: () => void }) {
  const isPDF = file.name.toLowerCase().endsWith(".pdf");
  return (
    <div className="flex items-center gap-2 bg-white border border-[#e8e4d9] px-2.5 py-1.5 rounded-xl max-w-[220px] group shadow-sm">
      <div
        className={`w-7 h-7 rounded-lg flex items-center justify-center flex-shrink-0 ${isPDF ? "bg-[#fbeae8]" : "bg-[#f5ecdf]"}`}
      >
        {isPDF ? (
          <svg
            className="w-3.5 h-3.5 text-[#c2554a]"
            fill="none"
            stroke="currentColor"
            viewBox="0 0 24 24"
          >
            <path
              strokeLinecap="round"
              strokeLinejoin="round"
              strokeWidth={2}
              d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z"
            />
          </svg>
        ) : (
          <svg
            className="w-3.5 h-3.5 text-[#92452a]"
            fill="none"
            stroke="currentColor"
            viewBox="0 0 24 24"
          >
            <path
              strokeLinecap="round"
              strokeLinejoin="round"
              strokeWidth={2}
              d="M15.172 7l-6.586 6.586a2 2 0 102.828 2.828l6.414-6.586a4 4 0 00-5.656-5.656l-6.415 6.585a6 6 0 108.486 8.486L20.5 13"
            />
          </svg>
        )}
      </div>
      <div className="flex-1 min-w-0">
        <p className="text-[11px] text-[#5a5648] truncate leading-tight">
          {file.name}
        </p>
        <p className="text-[10px] text-[#696458]">
          {(file.size / 1024).toFixed(0)} KB
        </p>
      </div>
      <button
        aria-label={`Remove ${file.name}`}
        onClick={onRemove}
        className="ml-1 text-[#696458] hover:text-[#5a5648] transition flex-shrink-0"
      >
        <svg
          className="w-3.5 h-3.5"
          fill="none"
          stroke="currentColor"
          viewBox="0 0 24 24"
        >
          <path
            strokeLinecap="round"
            strokeLinejoin="round"
            strokeWidth={2}
            d="M6 18L18 6M6 6l12 12"
          />
        </svg>
      </button>
    </div>
  );
}

// ── Drag overlay ───────────────────────────────────────────────
function DragOverlay() {
  return (
    <div className="absolute inset-0 z-50 flex flex-col items-center justify-center bg-[#faf9f5]/92 backdrop-blur-md border-2 border-dashed border-[#e0c5a3] pointer-events-none">
      <div className="w-16 h-16 rounded-2xl bg-[#f5ecdf] border border-[#e8d4b8] flex items-center justify-center mb-4 animate-[float_2.4s_ease-in-out_infinite]">
        <svg
          className="w-8 h-8 text-[#9e4a31]"
          fill="none"
          stroke="currentColor"
          viewBox="0 0 24 24"
        >
          <path
            strokeLinecap="round"
            strokeLinejoin="round"
            strokeWidth={1.5}
            d="M7 16a4 4 0 01-.88-7.903A5 5 0 1115.9 6L16 6a5 5 0 011 9.9M15 13l-3-3m0 0l-3 3m3-3v12"
          />
        </svg>
      </div>
      <p className="text-[#262420] font-semibold text-base tracking-tight">
        Drop your file here
      </p>
      <p className="text-[#696458] text-sm mt-1">PDF, TXT or DOCX</p>
    </div>
  );
}

// ── Empty state ────────────────────────────────────────────────
function EmptyState({ onSuggestion }: { onSuggestion: (s: string) => void }) {
  const suggestions = [
    { icon: "📄", text: "Summarize a document for me" },
    { icon: "💡", text: "Help me brainstorm ideas" },
    { icon: "🔍", text: "Explain a complex topic simply" },
    { icon: "💻", text: "Write and review my code" },
  ];

  return (
    <div className="relative flex flex-col items-center justify-center h-full px-6 text-center select-none">
      <div className="relative w-14 h-14 rounded-2xl bg-[#9e4a31] flex items-center justify-center shadow-md mb-5">
        <span className="text-xl font-black text-white">A</span>
      </div>
      <h2 className="text-[22px] font-semibold text-[#262420] mb-2 tracking-tight">
        How can I help you today?
      </h2>
      <p className="text-[#696458] text-[13px] mb-8 max-w-xs leading-relaxed">
        Ask anything, upload a PDF, TXT or DOCX, or speak your question.
      </p>
      <div className="grid grid-cols-2 gap-2.5 w-full max-w-sm">
        {suggestions.map((s) => (
          <button
            key={s.text}
            onClick={() => onSuggestion(s.text)}
            className="bg-white border border-[#e8e4d9] hover:border-[#e0c5a3]
              text-[#5a5648] hover:text-[#262420] text-[12px] text-left px-3.5 py-3 rounded-xl
              transition-colors duration-150 leading-snug flex items-start gap-2.5 shadow-sm"
          >
            <span className="text-base leading-none mt-0.5">{s.icon}</span>
            <span>{s.text}</span>
          </button>
        ))}
      </div>
    </div>
  );
}

// ── MCP Settings Modal ─────────────────────────────────────────
type VoiceEvent = { type: string; text: string; message?: string };
type StoredMessage = { id: number; content: string; role: "user" | "ai" };

export default function Home() {
  const [email, setEmail] = useState<string | null>(null);
  const [checking, setChecking] = useState(true);
  useEffect(() => {
    let live = true;
    const signout = () => setEmail(null);
    window.addEventListener("aroma-signout", signout);
    api
      .get("/auth/me")
      .then(({ data }) => {
        if (live && data.authenticated) setEmail(data.email);
      })
      .catch(() => {})
      .finally(() => {
        if (live) setChecking(false);
      });
    return () => {
      live = false;
      window.removeEventListener("aroma-signout", signout);
    };
  }, []);
  if (checking)
    return (
      <main
        className="grid min-h-dvh place-items-center bg-stone-50 text-stone-800"
        role="status"
      >
        Verifying session…
      </main>
    );
  if (!email) return <AuthScreen onAuthSuccess={setEmail} />;
  return <Workspace key={email} email={email} signOut={() => setEmail(null)} />;
}

function Workspace({ email, signOut }: { email: string; signOut: () => void }) {
  const [notice, setNotice] = useState("");
  const [older, setOlder] = useState<number | null>(null);
  const epoch = useRef(0);
  const historyVersion = useRef(0);
  const [input, setInput] = useState("");
  const [messages, setMessages] = useState<Message[]>([]);
  const [sessions, setSessions] = useState<Session[]>([]);
  const [sessionId, setSessionId] = useState<string>(() => crypto.randomUUID());
  const [files, setFiles] = useState<File[]>([]);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [showMCPSettings, setShowMCPSettings] = useState(false);
  const [loading, setLoading] = useState(false);
  const [isStreaming, setIsStreaming] = useState(false);
  const abortControllerRef = useRef<AbortController | null>(null);
  const [processingStatus, setProcessingStatus] = useState<string | null>(null);
  async function handleLogout() {
    newChat();
    try {
      await api.post("/auth/logout");
    } catch {
      alert(
        "Server logout could not be confirmed. Clear site cookies before sharing this device.",
      );
    } finally {
      signOut();
    }
  }
  const [recording, setRecording] = useState(false);
  const [voiceConnecting, setVoiceConnecting] = useState(false);
  const [voiceMode, setVoiceMode] = useState<"chat" | "voice">("chat");
  const voiceModeRef = useRef<"chat" | "voice">("chat");
  const [searchQuery, setSearchQuery] = useState("");
  const [isDragging, setIsDragging] = useState(false);
  const dragCounter = useRef(0);

  // ── Realtime voice pipeline refs (WS + AudioWorklet + PCM playback) ──
  const voiceWsRef = useRef<WebSocket | null>(null);
  const voiceAudioContextRef = useRef<AudioContext | null>(null);
  const voiceMicSourceRef = useRef<MediaStreamAudioSourceNode | null>(null);
  const voiceWorkletNodeRef = useRef<AudioWorkletNode | null>(null);
  const voiceSilentGainRef = useRef<GainNode | null>(null);
  const voiceMicStreamRef = useRef<MediaStream | null>(null);
  const voicePlayerRef = useRef<PCMPlayer | null>(null);
  const voiceAiMessageIdRef = useRef<string | null>(null);
  const voiceCaptureRef = useRef<(() => void) | null>(null);

  const paging = useRef(false);
  const bottomRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLTextAreaElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const mainAreaRef = useRef<HTMLDivElement | null>(null);

  const objectURLsRef = useRef<string[]>([]);

  useEffect(() => {
    if (paging.current) {
      paging.current = false;
      return;
    }
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, loading]);

  const refreshHistory = useCallback(async () => {
    const version = ++historyVersion.current;
    try {
      const res = await api.get<Session[]>("/sessions");
      if (historyVersion.current === version) setSessions(res.data);
    } catch {
      setNotice("Could not refresh conversations.");
    }
  }, []);
  function addFiles(next: File[]) {
    const all = [...files, ...next];
    if (
      all.length > 5 ||
      all.reduce((n, f) => n + f.size, 0) > 30 * 1024 ** 2 ||
      all.some(
        (f) =>
          !/[.](pdf|txt|docx)$/i.test(f.name) ||
          !f.size ||
          f.size > (/\.txt$/i.test(f.name) ? 1000000 : 10 * 1024 ** 2),
      )
    ) {
      setNotice(
        "Choose up to 5 PDF, TXT or DOCX files. Limit 10 MB each, 1 MB for TXT and 30 MB total.",
      );
      return;
    }
    setNotice("");
    setFiles(all);
  }

  const handleDragEnter = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    dragCounter.current++;
    if (e.dataTransfer.items && e.dataTransfer.items.length > 0)
      setIsDragging(true);
  }, []);

  const handleDragLeave = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    dragCounter.current--;
    if (dragCounter.current === 0) setIsDragging(false);
  }, []);

  const handleDragOver = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
  }, []);

  function handleDrop(e: React.DragEvent) {
    e.preventDefault();
    setIsDragging(false);
    dragCounter.current = 0;
    addFiles(Array.from(e.dataTransfer.files));
  }

  async function loadSession(id: string, before?: number) {
    if (!before) newChat();
    const current = epoch.current;
    try {
      const { data } = await api.get<StoredMessage[]>(
        "/messages/" + encodeURIComponent(id),
        { params: { before } },
      );
      if (epoch.current !== current) return;
      const items = data.map((m) => ({ ...m, id: String(m.id) }));
      paging.current = Boolean(before);
      setMessages((prev) => (before ? [...items, ...prev] : items));
      setOlder(data.length === 50 ? data[0].id : null);
      setSessionId(id);
      setSidebarOpen(false);
    } catch (error) {
      if (epoch.current === current) setNotice(errorText(error));
    }
  }

  async function clearHistory() {
    if (
      !confirm(
        "Permanently delete all your conversations and uploaded documents? Saved memory is separate.",
      )
    )
      return;
    newChat();
    try {
      await api.delete("/sessions");
      historyVersion.current++;
      setSessions([]);
    } catch (error) {
      setNotice(errorText(error));
    }
  }

  async function manageMemory() {
    try {
      const { data } = await api.get<{ memories: string[] }>("/memory");
      if (!data.memories.length) {
        setNotice("No saved memories.");
        return;
      }
      if (
        confirm(
          data.memories.join("\n") +
            "\n\nClear these saved memories? Chat history is separate.",
        )
      ) {
        await api.delete("/memory");
        setNotice("Saved memory cleared.");
      }
    } catch (error) {
      setNotice(errorText(error));
    }
  }

  const stopGeneration = useCallback(() => {
    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
      abortControllerRef.current = null;
    }
    setMessages((prev) => prev.filter((m) => m.content || m.role === "user"));
    setIsStreaming(false);
    setLoading(false);

    if (
      voiceWsRef.current &&
      voiceWsRef.current.readyState === WebSocket.OPEN
    ) {
      try {
        voiceWsRef.current.send(JSON.stringify({ type: "cancel_turn" }));
      } catch {}
    }
    voicePlayerRef.current?.reset();
  }, []);

  const newChat = () => {
    epoch.current++;
    stopGeneration();
    destroyVoiceSession();
    setNotice("");
    setInput("");
    setOlder(null);
    setProcessingStatus(null);
    objectURLsRef.current.forEach((url) => URL.revokeObjectURL(url));
    objectURLsRef.current = [];
    setSessionId(crypto.randomUUID());
    setMessages([]);
    setFiles([]);
    setSidebarOpen(false);
    setTimeout(() => inputRef.current?.focus(), 100);
  };

  // ── Handle a single JSON event coming from /ws/voice ──────────
  const handleVoiceServerMessage = useCallback((msg: VoiceEvent) => {
    switch (msg.type) {
      case "turn_cancelled": {
        setMessages((prev) =>
          prev.filter((m) => m.role === "user" || m.content),
        );
        voicePlayerRef.current?.reset();
        voiceAiMessageIdRef.current = null;
        break;
      }
      case "user_transcript": {
        // Stop any old speech playback immediately when user speaks (barge-in)
        voicePlayerRef.current?.reset();
        // Live transcript for what the user just said, plus a fresh
        // empty AI bubble that llm_token events will stream into.
        const aiId = generateId();
        voiceAiMessageIdRef.current = aiId;
        setMessages((prev) => [
          ...prev,
          { role: "user", content: `🎤 ${msg.text}`, id: generateId() },
          { role: "ai", content: "", id: aiId, status: "Thinking" },
        ]);
        break;
      }
      case "llm_token": {
        const targetId = voiceAiMessageIdRef.current;
        if (!targetId) break;

        let cleanText = msg.text;
        const statusRegex = /\[STATUS:\s*([^\]]+)\]/g;
        let match;
        let newStatus = "";
        while ((match = statusRegex.exec(msg.text)) !== null) {
          newStatus = match[1];
          cleanText = cleanText.replace(match[0], "");
        }

        setMessages((prev) =>
          prev.map((m) =>
            m.id === targetId
              ? {
                  ...m,
                  content: m.content + cleanText,
                  status: newStatus ? newStatus : m.status,
                }
              : m,
          ),
        );
        break;
      }
      case "tts_chunk_end":
        // Marks a sentence's audio as fully sent — nothing to render.
        break;
      case "agent_done":
        voiceAiMessageIdRef.current = null;
        break;
      case "error":
        setNotice(msg.message || "Voice interrupted. Try again.");
        setMessages((prev) =>
          prev.filter((m) => m.role === "user" || m.content),
        );
        voiceAiMessageIdRef.current = null;
        break;
      default:
        break;
    }
  }, []);

  const startVoiceSession = async () => {
    if (voiceConnecting) return;
    const current = epoch.current;
    setVoiceConnecting(true);
    try {
      // Create and resume AudioContext synchronously inside the click gesture
      // so Safari/strict browsers keep capture and playback unlocked.
      const AudioContextCtor = window.AudioContext;
      const audioContext: AudioContext = new AudioContextCtor();
      voiceAudioContextRef.current = audioContext;
      if (audioContext.state === "suspended") {
        audioContext.resume().catch(() => {});
      }

      await api.get("/auth/me");
      if (current !== epoch.current) {
        cleanupVoiceResources();
        return;
      }
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          channelCount: 1,
          echoCancellation: true,
          noiseSuppression: true,
        },
      });
      if (current !== epoch.current) {
        stream.getTracks().forEach((t) => t.stop());
        cleanupVoiceResources();
        return;
      }
      voiceMicStreamRef.current = stream;

      if (audioContext.state === "suspended") {
        await audioContext.resume().catch(() => {});
      }

      const workletBlob = new Blob([PCM_WORKLET_CODE], {
        type: "application/javascript",
      });
      const workletURL = URL.createObjectURL(workletBlob);
      await audioContext.audioWorklet.addModule(workletURL);
      URL.revokeObjectURL(workletURL);

      if (current !== epoch.current) {
        cleanupVoiceResources();
        return;
      }
      voicePlayerRef.current = new PCMPlayer(audioContext, 16000);

      const params = new URLSearchParams({
        session_id: sessionId,
        thread_id: "default",
        response_mode: voiceMode,
      });
      // if (file) {
      //   // no-op placeholder: file_id is only known after /upload finishes,
      //   // so voice calls made right after attaching a file won't include
      //   // it unless you've already uploaded it in this session.
      // }
      const ws = new WebSocket(`${WS_API}/ws/voice?${params.toString()}`);
      ws.binaryType = "arraybuffer";
      voiceWsRef.current = ws;

      const startCapture = () => {
        if (voiceWsRef.current !== ws) return;
        stream.getAudioTracks().forEach((track) => (track.enabled = true));

        if (audioContext.state === "suspended") {
          audioContext.resume().catch(() => {});
        }
        if (voiceMicSourceRef.current) {
          setRecording(true);
          return;
        }
        const source = audioContext.createMediaStreamSource(stream);
        const workletNode = new AudioWorkletNode(audioContext, "pcm-processor");
        // Route through a muted GainNode to destination so WebKit/Safari pulls process()
        // and retains the graph without playing mic input through speakers.
        const silentGain = audioContext.createGain();
        silentGain.gain.value = 0;

        voiceMicSourceRef.current = source;
        voiceWorkletNodeRef.current = workletNode;
        voiceSilentGainRef.current = silentGain;

        workletNode.port.onmessage = (e: MessageEvent<ArrayBuffer>) => {
          if (ws.readyState === WebSocket.OPEN) {
            ws.send(e.data);
          }
        };

        source.connect(workletNode);
        workletNode.connect(silentGain);
        silentGain.connect(audioContext.destination);
        setVoiceConnecting(false);
        setRecording(true);
      };
      voiceCaptureRef.current = startCapture;

      ws.onmessage = (event) => {
        if (voiceWsRef.current !== ws) return;
        if (typeof event.data === "string") {
          try {
            const msg = JSON.parse(event.data);
            if (msg.type === "ready") startCapture();
            else handleVoiceServerMessage(msg);
          } catch {
            // ignore malformed control frames
          }
        } else if (event.data instanceof ArrayBuffer && voiceModeRef.current === "voice") {
          voicePlayerRef.current?.playChunk(event.data);
        }
      };

      ws.onerror = () => {
        if (voiceWsRef.current !== ws) return;
        console.error("WebSocket Error");
        setMessages((prev) => [
          ...prev,
          {
            role: "ai",
            content: "⚠️ Voice connection error. Please try again.",
            id: generateId(),
          },
        ]);
        stopVoiceSession();
      };

      ws.onclose = (e) => {
        if (voiceWsRef.current !== ws) return;
        if (e.code !== 1000)
          setNotice("Voice ended. Start voice again to reconnect.");
        void refreshHistory();

        destroyVoiceSession();
      };
    } catch (err) {
      if (current !== epoch.current) return;
      setNotice(
        err instanceof DOMException
          ? "Check microphone permission and try again."
          : errorText(err),
      );
      cleanupVoiceResources();
      setVoiceConnecting(false);
    }
  };

  // Release mic/audio resources without necessarily closing the socket
  // (used both from stopVoiceSession and from ws.onclose).
  const cleanupVoiceResources = () => {
    voiceMicSourceRef.current?.disconnect();
    voiceMicSourceRef.current = null;

    voiceWorkletNodeRef.current?.port.close();
    voiceWorkletNodeRef.current?.disconnect();
    voiceWorkletNodeRef.current = null;

    voiceSilentGainRef.current?.disconnect();
    voiceSilentGainRef.current = null;

    voiceMicStreamRef.current?.getTracks().forEach((t) => t.stop());
    voiceMicStreamRef.current = null;

    voicePlayerRef.current?.reset();
    voicePlayerRef.current = null;

    if (voiceAudioContextRef.current) {
      voiceAudioContextRef.current.close().catch(() => {});
      voiceAudioContextRef.current = null;
    }

    voiceWsRef.current = null;
    voiceAiMessageIdRef.current = null;
    setMessages((prev) => prev.filter((m) => m.role === "user" || m.content));
  };

  const destroyVoiceSession = () => {
    const ws = voiceWsRef.current;

    cleanupVoiceResources();

    if (ws && ws.readyState !== WebSocket.CLOSED) {
      ws.close();
    }

    setRecording(false);
    setVoiceConnecting(false);
    voiceCaptureRef.current = null;
  };

  const pauseVoiceCapture = () => {
    voiceMicStreamRef.current?.getAudioTracks().forEach((track) => (track.enabled = false));
    voiceMicSourceRef.current?.disconnect();
    voiceMicSourceRef.current = null;
    voiceWorkletNodeRef.current?.disconnect();
    voiceWorkletNodeRef.current = null;
    voiceSilentGainRef.current?.disconnect();
    voiceSilentGainRef.current = null;
    setRecording(false);
    if (voiceWsRef.current?.readyState === WebSocket.OPEN) {
      voiceWsRef.current.send(JSON.stringify({ type: "end_of_audio" }));
    }
  };
  const release = useEffectEvent(() => {
    epoch.current++;
    abortControllerRef.current?.abort();
    objectURLsRef.current.forEach((url) => URL.revokeObjectURL(url));
    destroyVoiceSession();
  });
  useEffect(() => {
    const controller = new AbortController();
    const version = ++historyVersion.current;
    api
      .get<Session[]>("/sessions", { signal: controller.signal })
      .then(({ data }) => {
        if (version === historyVersion.current) setSessions(data);
      })
      .catch(() => {
        if (!controller.signal.aborted)
          setNotice("Could not load conversations.");
      });
    return () => {
      controller.abort();
      release();
    };
  }, []);
  const stopVoiceSession = () => {
    destroyVoiceSession();
    void refreshHistory();
  };

  async function sendMessage(override?: string, regenerate = false) {
    const text = (override ?? input).trim();
    const selected = regenerate ? [] : files;
    if (
      (!text && !selected.length) ||
      loading ||
      isStreaming ||
      recording ||
      voiceConnecting
    )
      return;
    epoch.current++;
    const controller = new AbortController();
    const { signal } = controller;
    abortControllerRef.current?.abort();
    abortControllerRef.current = controller;
    const previous = messages;
    const prompt = text || "Summarize document";
    const id = generateId();
    setLoading(true);
    setNotice("");
    setProcessingStatus("Preparing your question");
    try {
      const file_id = selected.length
        ? await uploadFiles(selected, sessionId, signal, setProcessingStatus)
        : undefined;
      signal.throwIfAborted();
      const user: Message = {
        role: "user",
        content: prompt,
        id: generateId(),
        attachedFiles: selected.map((file) => {
          const mime = file.name.toLowerCase().endsWith(".txt")
            ? "text/plain"
            : file.name.toLowerCase().endsWith(".pdf")
              ? "application/pdf"
              : "application/octet-stream";
          const url = URL.createObjectURL(file.slice(0, file.size, mime));
          objectURLsRef.current.push(url);
          return { url, name: file.name, type: file.type, size: file.size };
        }),
      };
      setMessages([
        ...(regenerate ? previous.slice(0, -1) : [...previous, user]),
        { role: "ai", content: "", id },
      ]);
      if (!regenerate) {
        setInput("");
        setFiles([]);
      }
      setLoading(false);
      setIsStreaming(true);
      await streamChat(
        { message: prompt, session_id: sessionId, file_id, regenerate },
        signal,
        (event) => {
          if (signal.aborted) return;
          setMessages((prev) =>
            prev.map((m) =>
              m.id !== id
                ? m
                : event.type === "text"
                  ? { ...m, content: m.content + event.text }
                  : { ...m, status: event.text },
            ),
          );
        },
      );
    } catch (error) {
      if (!signal.aborted) {
        setNotice(errorText(error));
        setMessages(previous);
        if (!regenerate) {
          setInput((current) => current || text);
          setFiles(selected);
        }
      }
    } finally {
      if (abortControllerRef.current === controller) {
        abortControllerRef.current = null;
        setLoading(false);
        setIsStreaming(false);
        void refreshHistory();
      }
    }
  }

  function regenerateLast() {
    const last = messages.at(-2);
    if (last?.role === "user")
      void sendMessage(last.content.replace(/^🎤 /, ""), true);
  }

  const filteredSessions = sessions.filter((s) =>
    (s.title || "").toLowerCase().includes(searchQuery.toLowerCase()),
  );

  const lastAiId = [...messages].reverse().find((m) => m.role === "ai")?.id;

  const buildShareText = () => {
    if (messages.length === 0) return "";
    return messages
      .map((m) => `${m.role === "user" ? "You" : "Aroma AI"}: ${m.content}`)
      .join("\n\n");
  };

  return (
    <>
      <style>{`

        * { font-family: var(--font-geist-sans), system-ui, sans-serif; }
        code, pre { font-family: var(--font-geist-mono), monospace; }

        @keyframes dot-pulse {
          0%, 100% { opacity: 0.25; transform: scale(0.75); }
          50% { opacity: 1; transform: scale(1); }
        }
        @keyframes wave {
          0% { transform: scaleY(0.4); }
          100% { transform: scaleY(1.6); }
        }
        @keyframes msg-in {
          from { opacity: 0; transform: translateY(8px); }
          to { opacity: 1; transform: translateY(0); }
        }
        @keyframes fade-in {
          from { opacity: 0; }
          to { opacity: 1; }
        }
        @keyframes float {
          0%, 100% { transform: translateY(0); }
          50% { transform: translateY(-6px); }
        }
        .msg-animate { animation: msg-in 0.22s ease forwards; }
        .sidebar-fade { animation: fade-in 0.18s ease forwards; }

        @media (prefers-reduced-motion: reduce) {
          *, *::before, *::after {
            animation-duration: 0.001ms !important;
            animation-iteration-count: 1 !important;
            transition-duration: 0.001ms !important;
          }
        }

        ::-webkit-scrollbar { width: 5px; }
        ::-webkit-scrollbar-track { background: transparent; }
        ::-webkit-scrollbar-thumb { background: rgba(168,162,148,0.35); border-radius: 99px; }
        ::-webkit-scrollbar-thumb:hover { background: rgba(168,162,148,0.55); }

        :focus-visible {
          outline: 2px solid rgba(204,120,92,0.5);
          outline-offset: 2px;
          border-radius: 6px;
        }
        .chat-input-field:focus,
        .chat-input-field:focus-visible {
          outline: none;
        }
        .search-field:focus,
        .search-field:focus-visible {
          outline: none;
        }

        .search-input {
          transition: background-color 150ms ease, border-color 150ms ease;
        }
        .search-input:hover {
          background-color: #ffffff;
        }
        .search-input:focus-within {
          background-color: #ffffff;
          border-color: #e0c5a3;
        }
      `}</style>

      <div
        className="relative flex h-dvh bg-[#f5f4ee] text-[#3d3929] overflow-hidden"
        onDragEnter={handleDragEnter}
        onDragLeave={handleDragLeave}
        onDragOver={handleDragOver}
        onDrop={handleDrop}
      >
        {showMCPSettings && (
          <MCPSettingsModal onClose={() => setShowMCPSettings(false)} />
        )}
        {isDragging && <DragOverlay />}

        {sidebarOpen && (
          <div
            className="fixed inset-0 bg-black/30 z-30 lg:hidden sidebar-fade"
            onClick={() => setSidebarOpen(false)}
          />
        )}

        {/* ── Left nav ── */}
        <aside
          onKeyDown={(event) => {
            if (event.key === "Escape") setSidebarOpen(false);
          }}
          className={`fixed lg:static inset-y-0 left-0 z-40 w-[230px] bg-[#efece1] border-r border-[#e3dfd1]
            flex flex-col transition-transform duration-300 ease-in-out
            ${sidebarOpen ? "translate-x-0" : "invisible lg:visible -translate-x-full lg:translate-x-0"}`}
        >
          <div className="flex items-center gap-2.5 px-4 pt-5 pb-4">
            <div className="w-8 h-8 rounded-xl bg-[#9e4a31] flex items-center justify-center shadow-sm">
              <span className="text-[13px] font-black text-white">A</span>
            </div>
            <button
              className="lg:hidden"
              onClick={() => setSidebarOpen(false)}
              aria-label="Close navigation"
            >
              ×
            </button>
            <span className="font-semibold text-[#262420] text-[15px] tracking-tight">
              Aroma AI
            </span>
          </div>

          <nav className="flex-1 overflow-y-auto px-3 space-y-1">
            <NavItem label="New chat" icon={<span>+</span>} onClick={newChat} />
            <NavItem
              label="Saved memory"
              icon={<span>◎</span>}
              onClick={manageMemory}
            />
            <NavItem
              label="MCP Servers"
              onClick={() => setShowMCPSettings(true)}
              icon={
                <svg
                  className="w-4 h-4"
                  fill="none"
                  stroke="currentColor"
                  viewBox="0 0 24 24"
                >
                  <path
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    strokeWidth={1.8}
                    d="M5 12h14M12 5l7 7-7 7"
                  />
                </svg>
              }
            />
            <div className="xl:hidden pt-4">
              <h2 className="font-semibold text-sm mb-2">History</h2>
              <input
                aria-label="Search history"
                placeholder="Search history"
                className="w-full p-2 mb-2 bg-white rounded text-sm"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
              />
              {filteredSessions.map((item) => (
                <HistoryItem
                  key={item.id}
                  session={item}
                  active={item.id === sessionId}
                  onClick={() => loadSession(item.id)}
                />
              ))}
              {!filteredSessions.length && (
                <p className="text-sm">No conversations found</p>
              )}
              <button className="p-2 text-sm" onClick={clearHistory}>
                Clear history
              </button>
            </div>
          </nav>

          <div className="px-4 py-3 border-t border-[#e3dfd1] flex items-center justify-between">
            <div className="truncate max-w-[140px]">
              <p className="text-[10px] font-bold text-[#676152] uppercase tracking-wider">
                Account
              </p>
              <p
                className="text-[12px] text-[#3d3929] truncate font-medium"
                title={email || ""}
              >
                {email || "Signed In"}
              </p>
            </div>
            <button
              onClick={handleLogout}
              title="Log out"
              className="flex items-center gap-1.5 text-[12px] text-[#696458] hover:text-[#de3b3b] transition-colors cursor-pointer px-2 py-1 rounded-lg hover:bg-[#f3eee0]"
            >
              <svg
                className="w-4 h-4"
                fill="none"
                stroke="currentColor"
                viewBox="0 0 24 24"
              >
                <path
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  strokeWidth={1.8}
                  d="M17 16l4-4m0 0l-4-4m4 4H7m6 4v1a3 3 0 01-3 3H6a3 3 0 01-3-3V7a3 3 0 013-3h4a3 3 0 013 3v1"
                />
              </svg>
              <span>Log out</span>
            </button>
          </div>
        </aside>

        {/* ── Main area ── */}
        <div
          ref={mainAreaRef}
          className="relative z-10 flex-1 flex flex-col min-w-0"
        >
          {/* Header */}
          <header className="flex items-center justify-between gap-3 px-5 py-3.5 border-b border-[#e3dfd1] bg-white flex-shrink-0">
            <div className="flex items-center gap-3 min-w-0">
              <button
                className="lg:hidden p-1.5 rounded-lg hover:bg-[#f0eee5] text-[#696458] hover:text-[#3d3929] transition-colors"
                aria-label="Open navigation"
                onClick={() => setSidebarOpen(true)}
              >
                <svg
                  className="w-5 h-5"
                  fill="none"
                  stroke="currentColor"
                  viewBox="0 0 24 24"
                >
                  <path
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    strokeWidth={1.5}
                    d="M4 6h16M4 12h16M4 18h16"
                  />
                </svg>
              </button>
              <h1 className="text-[15px] font-semibold text-[#262420] truncate">
                {sessions.find((s) => s.id === sessionId)?.title ||
                  "AI Chat Helper"}
              </h1>
            </div>

            <div className="flex items-center gap-2.5 flex-1 max-w-md">
              <div className="search-input relative flex-1 hidden xl:flex items-center bg-[#f0eee5] border border-transparent rounded-xl px-3 py-2">
                <svg
                  className="w-3.5 h-3.5 text-[#696458] flex-shrink-0"
                  fill="none"
                  stroke="currentColor"
                  viewBox="0 0 24 24"
                >
                  <path
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    strokeWidth={2}
                    d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0"
                  />
                </svg>
                <input
                  type="text"
                  aria-label="Search history"
                  placeholder="Search…"
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  className="search-field w-full bg-transparent outline-none text-[12.5px] text-[#3d3929] placeholder:text-[#696458] ml-2"
                />
              </div>
            </div>

            <div className="flex items-center gap-1">
              <button
                onClick={() => fileInputRef.current?.click()}
                title="Upload file"
                className="w-9 h-9 flex items-center justify-center rounded-xl text-[#696458] hover:text-[#3d3929] hover:bg-[#f0eee5] transition-colors duration-150"
              >
                <svg
                  className="w-4 h-4"
                  fill="none"
                  stroke="currentColor"
                  viewBox="0 0 24 24"
                >
                  <path
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    strokeWidth={2}
                    d="M7 16a4 4 0 01-.88-7.903A5 5 0 1115.9 6L16 6a5 5 0 011 9.9M15 13l-3-3m0 0l-3 3m3-3v12"
                  />
                </svg>
              </button>
              <ShareButton getShareText={buildShareText} />
              <button
                onClick={newChat}
                className="flex items-center gap-1.5 ml-1 px-3 py-2 rounded-xl bg-[#9e4a31] hover:bg-[#873b24] text-white text-[12.5px] font-medium transition-colors duration-150"
              >
                <svg
                  className="w-3.5 h-3.5"
                  fill="none"
                  stroke="currentColor"
                  viewBox="0 0 24 24"
                >
                  <path
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    strokeWidth={2.5}
                    d="M12 4v16m8-8H4"
                  />
                </svg>
                New
              </button>
            </div>
          </header>

          {notice && (
            <div
              role="alert"
              className="flex justify-between bg-amber-50 text-stone-900 px-4 py-2 text-sm"
            >
              {notice}
              <button aria-label="Dismiss" onClick={() => setNotice("")}>
                ×
              </button>
            </div>
          )}
          <div className="flex-1 flex min-h-0">
            {/* Messages column */}
            <div className="flex-1 flex flex-col min-w-0">
              <div className="flex-1 overflow-y-auto">
                {messages.length === 0 && !loading ? (
                  <EmptyState onSuggestion={(s) => sendMessage(s)} />
                ) : (
                  <div className="max-w-[680px] mx-auto px-4 py-6 space-y-5">
                    {older && (
                      <button onClick={() => loadSession(sessionId, older)}>
                        Load earlier messages
                      </button>
                    )}
                    {messages.map((msg) => (
                      <div key={msg.id} className="msg-animate">
                        <ChatMessage
                          msg={msg}
                          isLastAi={
                            !loading &&
                            !isStreaming &&
                            msg.id === lastAiId &&
                            msg === messages.at(-1)
                          }
                          onRegenerate={regenerateLast}
                        />
                      </div>
                    ))}
                    {loading && <ThinkingBubble status={processingStatus} />}
                    <div ref={bottomRef} />
                  </div>
                )}
              </div>

              {/* ── Input area ── */}
              <div className="px-4 pb-4 pt-2.5 bg-white border-t border-[#e3dfd1] flex-shrink-0">
                <div className="max-w-[680px] mx-auto">
                  {files.length > 0 && (
                    <div className="mb-2 flex flex-wrap gap-2">
                      {files.map((f, idx) => (
                        <FileChip
                          key={idx}
                          file={f}
                          onRemove={() => {
                            setFiles((prev) =>
                              prev.filter((_, i) => i !== idx),
                            );
                            if (fileInputRef.current && files.length === 1) {
                              fileInputRef.current.value = "";
                            }
                          }}
                        />
                      ))}
                    </div>
                  )}

                  <div
                    className={`flex flex-col gap-2.5 bg-white border rounded-2xl px-3 py-3 shadow-[0_2px_10px_rgba(47,41,27,0.05)]
                      transition-all duration-150
                      ${
                        recording
                          ? "border-[#e0a99c]"
                          : isDragging
                            ? "border-[#e0c5a3]"
                            : "border-[#e3dfd1] focus-within:border-[#e0c5a3]"
                      }`}
                  >
                    <input
                      ref={fileInputRef}
                      type="file"
                      multiple
                      accept=".pdf,.txt,.docx"
                      className="hidden"
                      onChange={(e) => {
                        if (e.target.files) {
                          const newFiles = Array.from(e.target.files);
                          addFiles(newFiles);
                          e.target.value = "";
                        }
                      }}
                    />
                    <button
                      onClick={() => fileInputRef.current?.click()}
                      title="Attach file"
                      className="flex-shrink-0 p-2 rounded-xl text-[#696458] hover:text-[#3d3929] hover:bg-[#f2f0e9] transition-colors"
                    >
                      <svg
                        className="w-4 h-4"
                        fill="none"
                        stroke="currentColor"
                        viewBox="0 0 24 24"
                      >
                        <path
                          strokeLinecap="round"
                          strokeLinejoin="round"
                          strokeWidth={2}
                          d="M15.172 7l-6.586 6.586a2 2 0 102.828 2.828l6.414-6.586a4 4 0 00-5.656-5.656l-6.415 6.585a6 6 0 108.486 8.486L20.5 13"
                        />
                      </svg>
                    </button>

                    <div className="flex items-start gap-2 min-w-0 w-full">
                    <div className="flex-1 min-w-0">
                      {recording ? (
                        <div className="flex items-center h-9">
                          <RecordingIndicator />
                          <span className="text-[12px] text-[#c2554a] ml-1">
                            Listening…
                          </span>
                        </div>
                      ) : voiceConnecting ? (
                        <div className="flex items-center h-9">
                          <span className="text-[12px] text-[#696458] ml-1">
                            Connecting…
                          </span>
                        </div>
                      ) : (
                        <textarea
                          rows={2}
                          maxLength={12000}
                          aria-label="Message"
                          ref={inputRef}
                          className="chat-input-field w-full min-h-12 max-h-40 resize-y bg-transparent outline-none text-[14px] text-[#302e27]
                            placeholder:text-[#898579] py-2 leading-relaxed"
                          value={input}
                          onChange={(e) => setInput(e.target.value)}
                          placeholder="Message Aroma…"
                          onKeyDown={(e) => {
                            if (
                              e.key === "Enter" &&
                              !e.shiftKey &&
                              !e.nativeEvent.isComposing
                            ) {
                              e.preventDefault();
                              sendMessage();
                            }
                          }}
                          disabled={loading}
                        />
                      )}
                    </div>
                    </div>

                    <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[#eeece5] pt-2.5">
                    <span className="hidden sm:inline text-[11px] text-[#969285]">Enter to send · Shift + Enter for a new line</span>
                    <div className="flex items-center gap-2">
                    <div aria-label="Voice reply mode" className="flex items-center rounded-xl bg-[#f4f3ef] p-1 gap-0.5">
                      {(["chat", "voice"] as const).map((mode) => (
                        <button
                          key={mode}
                          type="button"
                          aria-pressed={voiceMode === mode}
                          onClick={() => {
                            setVoiceMode(mode);
                            voiceModeRef.current = mode;
                            if (voiceWsRef.current?.readyState === WebSocket.OPEN) {
                              voiceWsRef.current.send(JSON.stringify({ type: "set_response_mode", mode }));
                            }
                            if (mode === "chat") voicePlayerRef.current?.reset();
                          }}
                          className={`rounded-lg px-3 py-2 text-xs font-medium transition-all ${voiceMode === mode ? "bg-white text-[#343229] shadow-sm ring-1 ring-black/[0.04]" : "text-[#777264] hover:text-[#3d3929]"}`}
                        >
                          {mode === "chat" ? "Text reply" : "Voice reply"}
                        </button>
                      ))}
                    </div>
                    <button
                      onClick={() => {
                        if (recording) pauseVoiceCapture();
                        else if (voiceWsRef.current?.readyState === WebSocket.OPEN) voiceCaptureRef.current?.();
                        else void startVoiceSession();
                      }}
                      disabled={
                        voiceConnecting ||
                        loading ||
                        isStreaming ||
                        files.length > 0
                      }
                      title={recording ? "Pause microphone and send question" : voiceWsRef.current ? "Resume microphone" : "Start voice conversation"}
                      aria-label={recording ? "Pause voice input" : voiceWsRef.current ? "Resume voice input" : "Start voice input"}
                      className={`flex-shrink-0 flex items-center gap-2 px-3.5 py-2.5 rounded-xl font-semibold text-xs transition-all shadow-sm
                        ${recording ? "text-white bg-[#bd5648] hover:bg-[#a9473b]" : "text-white bg-[#4d725e] hover:bg-[#3d604e]"}
                        ${voiceConnecting ? "opacity-60 cursor-wait" : ""}`}
                    >
                      <svg
                        className="w-4 h-4"
                        fill="none"
                        stroke="currentColor"
                        viewBox="0 0 24 24"
                      >
                        <path
                          strokeLinecap="round"
                          strokeLinejoin="round"
                          strokeWidth={2}
                          d={recording ? "M10 9v6m4-6v6M12 3a9 9 0 100 18 9 9 0 000-18z" : "M12 3a3 3 0 00-3 3v5a3 3 0 006 0V6a3 3 0 00-3-3zm-7 8a7 7 0 0014 0m-7 7v3m-4 0h8"}
                        />
                      </svg>
                      <span>{recording ? "Pause" : voiceWsRef.current ? "Resume" : "Talk"}</span>
                    </button>

                    {isStreaming || loading ? (
                      <button
                        type="button"
                        onClick={stopGeneration}
                        title="Stop response and ask new question"
                        className="flex-shrink-0 p-2 rounded-xl transition-all duration-150 bg-[#3d3929] hover:bg-[#201d14] text-white shadow-sm flex items-center justify-center group"
                      >
                        <div className="w-3.5 h-3.5 bg-white rounded-sm group-hover:scale-90 transition-transform" />
                      </button>
                    ) : (
                      <button
                        aria-label="Send message"
                        onClick={() => sendMessage()}
                        disabled={!input.trim() && files.length === 0}
                        className={`flex-shrink-0 p-2 rounded-xl transition-colors duration-150
                          ${
                            !input.trim() && files.length === 0
                              ? "bg-[#e8e4d9] text-[#696458] cursor-not-allowed"
                              : "bg-[#9e4a31] hover:bg-[#873b24] text-white"
                          }`}
                      >
                        <svg
                          className="w-4 h-4"
                          fill="none"
                          stroke="currentColor"
                          viewBox="0 0 24 24"
                        >
                          <path
                            strokeLinecap="round"
                            strokeLinejoin="round"
                            strokeWidth={2}
                            d="M5 12h14M12 5l7 7-7 7"
                          />
                        </svg>
                      </button>
                    )}
                    </div>
                    </div>
                  </div>

                  <p className="text-center text-[10px] text-[#696458] mt-2">
                    Aroma AI can make mistakes. Verify important information.
                  </p>
                </div>
              </div>
            </div>

            {/* ── History panel ── */}
            <aside className="hidden xl:flex w-[270px] border-l border-[#e3dfd1] bg-white flex-col flex-shrink-0">
              <div className="flex items-center justify-between px-4 pt-4 pb-3">
                <h3 className="text-[13px] font-semibold text-[#262420]">
                  History
                </h3>
                <span className="text-[11px] text-[#696458]">
                  {filteredSessions.length}
                </span>
              </div>
              <div className="flex-1 overflow-y-auto px-3 space-y-1">
                {filteredSessions.map((s) => (
                  <HistoryItem
                    key={s.id}
                    session={s}
                    active={s.id === sessionId}
                    onClick={() => loadSession(s.id)}
                  />
                ))}
                {filteredSessions.length === 0 && (
                  <div className="text-center py-10 text-[#696458] text-[12px]">
                    {searchQuery
                      ? "No matching conversations"
                      : "No conversations yet"}
                  </div>
                )}
              </div>
              <div className="p-3 border-t border-[#e3dfd1]">
                <button
                  onClick={clearHistory}
                  className="w-full flex items-center justify-center gap-1.5 text-[12.5px] font-medium text-[#676152] hover:text-[#3d3929] px-3 py-2 rounded-xl hover:bg-[#f0eee5] transition-colors"
                >
                  <svg
                    className="w-3.5 h-3.5"
                    fill="none"
                    stroke="currentColor"
                    viewBox="0 0 24 24"
                  >
                    <path
                      strokeLinecap="round"
                      strokeLinejoin="round"
                      strokeWidth={1.8}
                      d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6m1-10V4a1 1 0 00-1-1h-4a1 1 0 00-1 1v3M4 7h16"
                    />
                  </svg>
                  Clear history
                </button>
              </div>
            </aside>
          </div>
        </div>
      </div>
    </>
  );
}
