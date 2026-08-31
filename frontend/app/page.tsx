"use client";

import { useState, useRef, useEffect, useCallback } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import axios from "axios";
import AuthScreen from "./auth";
import { Prism as SyntaxHighlighter } from "react-syntax-highlighter";
import { oneLight } from "react-syntax-highlighter/dist/esm/styles/prism";

type Message = {
  role: "user" | "ai";
  content: string;
  audio?: string;
  id: string;
  thinking?: boolean;
  attachedFiles?: Array<{ name: string; size: number; type: string; url?: string }>;
  status?: string;
};

type Session = {
  id: string;
  title: string;
  created_at: string;
};

const API = "http://127.0.0.1:8000";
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
    if (input && input.length > 0) {
      const channelData = input[0];
      for (let i = 0; i < channelData.length; i++) {
        this.buffer.push(channelData[i]);
      }
      const outLength = Math.floor(this.buffer.length / this.ratio);
      if (outLength > 0) {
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
// class PCMPlayer {
//   private audioContext: AudioContext;
//   private sampleRate: number;
//   private nextStartTime: number;

//   constructor(audioContext: AudioContext, sampleRate = 16000) {
//     this.audioContext = audioContext;
//     this.sampleRate = sampleRate;
//     this.nextStartTime = 0;
//   }

//   playChunk(int16Buffer: ArrayBuffer) {
//     const int16 = new Int16Array(int16Buffer);
//     if (int16.length === 0) return;

//     const float32 = new Float32Array(int16.length);
//     for (let i = 0; i < int16.length; i++) {
//       float32[i] = int16[i] / 0x8000;
//     }

//     const audioBuffer = this.audioContext.createBuffer(
//       1,
//       float32.length,
//       this.sampleRate,
//     );
//     audioBuffer.copyToChannel(float32, 0);

//     const source = this.audioContext.createBufferSource();
//     source.buffer = audioBuffer;
//     source.connect(this.audioContext.destination);

//     const now = this.audioContext.currentTime;
//     const startTime = Math.max(now, this.nextStartTime);
//     source.start(startTime);
//     this.nextStartTime = startTime + audioBuffer.duration;
//   }

//   reset() {
//     this.nextStartTime = 0;
//   }
// }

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
        text-[#8a8579] hover:text-[#3d3929] transition-colors duration-150"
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
        <span className="text-[11px] font-semibold text-[#8a8579] px-2.5 py-1 rounded-lg bg-[#f0eee5]">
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

    if (typeof navigator !== "undefined" && (navigator as any).share) {
      try {
        await (navigator as any).share({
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
      className="w-9 h-9 flex items-center justify-center rounded-xl text-[#a8a294] hover:text-[#3d3929] hover:bg-[#f0eee5] transition-colors duration-150"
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
      <div className="flex-shrink-0 w-8 h-8 rounded-full bg-[#cc785c] flex items-center justify-center shadow-sm">
        <span className="text-xs font-bold text-white">A</span>
      </div>
      <div className="bg-white border border-[#e8e4d9] rounded-2xl rounded-tl-sm px-5 py-3.5 shadow-sm">
        <div className="flex items-center gap-1.5">
          <span className="text-[10.5px] text-[#a8a294] font-medium tracking-[0.18em] uppercase mr-2">
            {status || "Thinking"}
          </span>
          {[0, 1, 2].map((i) => (
            <span
              key={i}
              className="w-1.5 h-1.5 rounded-full bg-[#cc785c]"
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
        ${active ? "bg-white text-[#3d3929] shadow-sm border border-[#e8e4d9]" : "text-[#8a8579] hover:text-[#3d3929] hover:bg-white/60"}`}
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
          active ? "bg-[#cc785c] border-[#cc785c]" : "border-[#d3cfc2]"
        }`}
      />
      <span className="min-w-0">
        <p className="text-[12.5px] font-semibold text-[#5a5648] truncate">
          {session.title || "New conversation"}
        </p>
        <p className="text-[11px] text-[#a8a294] truncate mt-0.5">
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

  const isImage = attachedFile.type.startsWith("image/");
  const isPDF = attachedFile.type === "application/pdf";
  const sizeKB = (attachedFile.size / 1024).toFixed(0);

  const handleOpen = () => {
    if (attachedFile.url) window.open(attachedFile.url, "_blank");
  };

  if (isImage && attachedFile.url) {
    return (
      <div className="flex justify-end mb-1">
        <div
          className="max-w-[72%] rounded-2xl rounded-tr-sm overflow-hidden cursor-pointer border border-[#e8e4d9] hover:border-[#cc785c] transition-all duration-300 group relative shadow-sm"
          onClick={handleOpen}
        >
          <img
            src={attachedFile.url}
            alt={attachedFile.name}
            className="w-full max-h-64 object-cover transition-transform duration-500 group-hover:scale-[1.03]"
          />
          <p className="text-white/90 text-[11px] px-3 py-1.5 bg-black/45 truncate backdrop-blur-sm">
            {attachedFile.name}
          </p>
        </div>
      </div>
    );
  }

  return (
    <div className="flex justify-end mb-1">
      <button
        onClick={handleOpen}
        className="flex items-center gap-3 bg-[#f5ecdf] hover:bg-[#f0e3cf] border border-[#e8d4b8] px-4 py-3 rounded-2xl rounded-tr-sm transition-all duration-200 group max-w-[72%]"
      >
        <div className="flex-shrink-0 w-9 h-9 rounded-xl bg-[#ecdcc2] group-hover:bg-[#e4cfae] transition flex items-center justify-center">
          {isPDF ? (
            <svg
              className="w-5 h-5 text-[#b35f3f]"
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
              className="w-5 h-5 text-[#b35f3f]"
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
          <p className="text-[#a8a294] text-[11px] mt-0.5 flex items-center gap-1">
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
        onClick={() => setFeedback(feedback === "up" ? null : "up")}
        className={`w-7 h-7 flex items-center justify-center rounded-lg transition-colors ${
          feedback === "up"
            ? "text-[#6a8f6b] bg-[#eaf2ea]"
            : "text-[#a8a294] hover:text-[#3d3929] hover:bg-[#f0eee5]"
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
        onClick={() => setFeedback(feedback === "down" ? null : "down")}
        className={`w-7 h-7 flex items-center justify-center rounded-lg transition-colors ${
          feedback === "down"
            ? "text-[#c2554a] bg-[#fbeae8]"
            : "text-[#a8a294] hover:text-[#3d3929] hover:bg-[#f0eee5]"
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
        className="w-7 h-7 flex items-center justify-center rounded-lg text-[#a8a294] hover:text-[#3d3929] hover:bg-[#f0eee5] transition-colors"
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
          className="flex items-center gap-1.5 ml-2 px-2.5 py-1 rounded-lg text-[12px] font-medium text-[#a8a294] hover:text-[#3d3929] hover:bg-[#f0eee5] transition-colors"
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
            <div className="max-w-[72%] bg-[#3d3929] text-white px-4 py-3 rounded-2xl rounded-tr-sm text-sm leading-relaxed">
              {msg.content}
            </div>
          </div>
        )}
      </div>
    );
  }

  return (
    <div className="flex items-start gap-3">
      <div className="flex-shrink-0 w-8 h-8 rounded-full bg-[#cc785c] flex items-center justify-center shadow-sm mt-0.5">
        <span className="text-xs font-bold text-white">A</span>
      </div>
      <div className="flex-1 min-w-0">
        <div className="bg-white border border-[#e8e4d9] rounded-2xl rounded-tl-sm px-5 py-4 shadow-sm">
          {msg.content ? (
            <div
              className="prose prose-sm max-w-none leading-relaxed
                prose-p:text-[#3d3929] prose-p:leading-relaxed
                prose-headings:text-[#262420] prose-headings:font-semibold
                prose-code:bg-[#f5ecdf] prose-code:text-[#b35f3f] prose-code:px-1.5 prose-code:py-0.5 prose-code:rounded prose-code:text-xs prose-code:before:content-[''] prose-code:after:content-['']
                prose-a:text-[#b35f3f] prose-a:no-underline hover:prose-a:underline
                prose-strong:text-[#262420] prose-li:text-[#3d3929]
                prose-ul:space-y-1 prose-ol:space-y-1
                prose-blockquote:border-l-[#cc785c] prose-blockquote:text-[#8a8579]"
            >
              <ReactMarkdown
                remarkPlugins={[remarkGfm]}
                components={{
                  code({ className, children, ...props }: any) {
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
                  pre({ children }: any) {
                    return <>{children}</>;
                  },
                }}
              >
                {msg.content}
              </ReactMarkdown>
            </div>
          ) : (
            <div className="flex items-center gap-1.5 py-1">
              <span className="text-[10.5px] text-[#a8a294] font-medium tracking-[0.18em] uppercase mr-2 animate-pulse">
                {msg.status || "Thinking"}
              </span>
              {[0, 1, 2].map((i) => (
                <span
                  key={i}
                  className="w-1.5 h-1.5 rounded-full bg-[#cc785c]"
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
  const isImage = file.type.startsWith("image/");
  const isPDF = file.type === "application/pdf";
  const [preview, setPreview] = useState<string | null>(null);

  useEffect(() => {
    if (isImage) {
      const url = URL.createObjectURL(file);
      setPreview(url);
      return () => URL.revokeObjectURL(url);
    }
  }, [file, isImage]);

  return (
    <div className="flex items-center gap-2 bg-white border border-[#e8e4d9] px-2.5 py-1.5 rounded-xl max-w-[220px] group shadow-sm">
      {isImage && preview ? (
        <img
          src={preview}
          alt=""
          className="w-7 h-7 rounded-lg object-cover flex-shrink-0"
        />
      ) : (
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
              className="w-3.5 h-3.5 text-[#b35f3f]"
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
      )}
      <div className="flex-1 min-w-0">
        <p className="text-[11px] text-[#5a5648] truncate leading-tight">
          {file.name}
        </p>
        <p className="text-[10px] text-[#a8a294]">
          {(file.size / 1024).toFixed(0)} KB
        </p>
      </div>
      <button
        onClick={onRemove}
        className="ml-1 text-[#c9c4b5] hover:text-[#5a5648] transition flex-shrink-0 opacity-0 group-hover:opacity-100"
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
          className="w-8 h-8 text-[#cc785c]"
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
      <p className="text-[#a8a294] text-sm mt-1">PDF or image</p>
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
      <div className="relative w-14 h-14 rounded-2xl bg-[#cc785c] flex items-center justify-center shadow-md mb-5">
        <span className="text-xl font-black text-white">A</span>
      </div>
      <h2 className="text-[22px] font-semibold text-[#262420] mb-2 tracking-tight">
        How can I help you today?
      </h2>
      <p className="text-[#a8a294] text-[13px] mb-8 max-w-xs leading-relaxed">
        Ask anything, upload a PDF or image, or speak your question.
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
function MCPSettingsModal({ onClose }: { onClose: () => void }) {
  const [servers, setServers] = useState<any[]>([]);
  const [isAdding, setIsAdding] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [testResults, setTestResults] = useState<Record<string, { reachable: boolean; error?: string }>>({});

  // Add Server Form State
  const [name, setName] = useState("");
  const [transport, setTransport] = useState<"http" | "stdio" | "sse">("stdio");
  const [url, setUrl] = useState("");
  const [headersJson, setHeadersJson] = useState("");
  const [command, setCommand] = useState("");
  const [args, setArgs] = useState("");
  const [addingError, setAddingError] = useState("");
  const [isSubmitting, setIsSubmitting] = useState(false);

  const fetchServers = async () => {
    setLoading(true);
    try {
      const res = await axios.get(`${API}/mcp/servers`);
      setServers(res.data);
    } catch (err: any) {
      setError(err.response?.data?.detail || err.message || "Failed to fetch servers");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    fetchServers();
  }, []);

  const handleToggle = async (id: string, currentlyEnabled: boolean) => {
    try {
      const endpoint = currentlyEnabled ? "disable" : "enable";
      await axios.post(`${API}/mcp/servers/${id}/${endpoint}`);
      fetchServers();
    } catch (err: any) {
      alert("Failed to toggle server: " + (err.response?.data?.detail || err.message));
    }
  };

  const handleDelete = async (id: string) => {
    if (!confirm("Are you sure you want to delete this server?")) return;
    try {
      await axios.delete(`${API}/mcp/servers/${id}`);
      fetchServers();
    } catch (err: any) {
      alert("Failed to delete server: " + (err.response?.data?.detail || err.message));
    }
  };

  const handleTest = async (id: string) => {
    setTestResults((prev) => ({ ...prev, [id]: { reachable: false, error: "Testing..." } }));
    try {
      const res = await axios.post(`${API}/mcp/servers/${id}/test`);
      setTestResults((prev) => ({ ...prev, [id]: res.data }));
    } catch (err: any) {
      setTestResults((prev) => ({
        ...prev,
        [id]: { reachable: false, error: err.response?.data?.detail || err.message },
      }));
    }
  };

  const handleAddServer = async (e: React.FormEvent) => {
    e.preventDefault();
    setAddingError("");
    setIsSubmitting(true);
    try {
      const payload: any = { name, transport };
      if (transport === "http" || transport === "sse") {
        if (!url) throw new Error(`URL is required for ${transport.toUpperCase()} transport`);
        payload.url = url;
        if (headersJson.trim()) {
          try {
            payload.headers = JSON.parse(headersJson);
          } catch (e) {
            throw new Error("Headers must be valid JSON");
          }
        }
      } else {
        if (!command) throw new Error("Command is required for STDIO transport");
        payload.command = command;
        payload.args = args.split(",").map((a) => a.trim()).filter((a) => a);
      }
      await axios.post(`${API}/mcp/servers`, payload);
      setIsAdding(false);
      setName("");
      setUrl("");
      setHeadersJson("");
      setCommand("");
      setArgs("");
      fetchServers();
    } catch (err: any) {
      setAddingError(err.response?.data?.detail || err.message || "Failed to add server");
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <div className="fixed inset-0 bg-black/40 z-[100] flex items-center justify-center p-4">
      <div className="bg-white rounded-2xl w-full max-w-2xl max-h-[85vh] overflow-hidden flex flex-col shadow-2xl animate-fade-in-up">
        <div className="flex items-center justify-between px-6 py-4 border-b border-[#e8e4d9]">
          <h2 className="text-[17px] font-semibold text-[#262420]">MCP Servers</h2>
          <button onClick={onClose} className="p-1.5 text-[#a8a294] hover:bg-[#f0eee5] rounded-lg transition-colors">
            <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M6 18L18 6M6 6l12 12" /></svg>
          </button>
        </div>

        <div className="flex-1 overflow-y-auto p-6 bg-[#faf9f5]">
          {isAdding ? (
            <form onSubmit={handleAddServer} className="bg-white p-5 rounded-xl border border-[#e8e4d9] shadow-sm">
              <h3 className="text-[15px] font-semibold mb-4 text-[#262420]">Add New Server</h3>
              {addingError && <div className="mb-4 p-3 bg-red-50 text-red-600 text-sm rounded-lg border border-red-100">{addingError}</div>}
              
              <div className="space-y-4">
                <div>
                  <label className="block text-[13px] font-medium text-[#5a5648] mb-1.5">Server Name</label>
                  <input type="text" value={name} onChange={e => setName(e.target.value)} required placeholder="e.g. github-mcp" className="w-full bg-[#f8f7f3] border border-[#e3dfd1] rounded-lg px-3 py-2 text-[14px] text-[#262420] outline-none focus:border-[#c5b599] transition-colors" />
                </div>
                
                <div>
                  <label className="block text-[13px] font-medium text-[#5a5648] mb-1.5">Transport Type</label>
                  <div className="flex gap-4">
                    <label className="flex items-center gap-2 cursor-pointer">
                      <input type="radio" checked={transport === 'stdio'} onChange={() => setTransport('stdio')} className="text-[#cc785c] focus:ring-[#cc785c]" />
                      <span className="text-[14px] text-[#3d3929]">STDIO</span>
                    </label>
                    <label className="flex items-center gap-2 cursor-pointer">
                      <input type="radio" checked={transport === 'http'} onChange={() => setTransport('http')} className="text-[#cc785c] focus:ring-[#cc785c]" />
                      <span className="text-[14px] text-[#3d3929]">HTTP</span>
                    </label>
                    <label className="flex items-center gap-2 cursor-pointer">
                      <input type="radio" checked={transport === 'sse'} onChange={() => setTransport('sse')} className="text-[#cc785c] focus:ring-[#cc785c]" />
                      <span className="text-[14px] text-[#3d3929]">SSE</span>
                    </label>
                  </div>
                </div>

                {transport === 'http' || transport === 'sse' ? (
                  <div className="space-y-4">
                    <div>
                      <label className="block text-[13px] font-medium text-[#5a5648] mb-1.5">Server URL</label>
                      <input type="url" value={url} onChange={e => setUrl(e.target.value)} required placeholder="http://localhost:8000/mcp" className="w-full bg-[#f8f7f3] border border-[#e3dfd1] rounded-lg px-3 py-2 text-[14px] text-[#262420] outline-none focus:border-[#c5b599] transition-colors" />
                    </div>
                    <div>
                      <label className="block text-[13px] font-medium text-[#5a5648] mb-1.5">Headers (JSON)</label>
                      <textarea value={headersJson} onChange={e => setHeadersJson(e.target.value)} placeholder='{"Authorization": "Bearer YOUR_TOKEN"}' rows={2} className="w-full bg-[#f8f7f3] border border-[#e3dfd1] rounded-lg px-3 py-2 text-[14px] text-[#262420] outline-none focus:border-[#c5b599] transition-colors font-mono" />
                    </div>
                  </div>
                ) : (
                  <>
                    <div>
                      <label className="block text-[13px] font-medium text-[#5a5648] mb-1.5">Command</label>
                      <input type="text" value={command} onChange={e => setCommand(e.target.value)} required placeholder="e.g. npx, python, node" className="w-full bg-[#f8f7f3] border border-[#e3dfd1] rounded-lg px-3 py-2 text-[14px] text-[#262420] outline-none focus:border-[#c5b599] transition-colors" />
                    </div>
                    <div>
                      <label className="block text-[13px] font-medium text-[#5a5648] mb-1.5">Arguments (comma-separated)</label>
                      <input type="text" value={args} onChange={e => setArgs(e.target.value)} placeholder="e.g. -y, @modelcontextprotocol/server-github" className="w-full bg-[#f8f7f3] border border-[#e3dfd1] rounded-lg px-3 py-2 text-[14px] text-[#262420] outline-none focus:border-[#c5b599] transition-colors" />
                    </div>
                  </>
                )}
              </div>

              <div className="mt-6 flex justify-end gap-3">
                <button type="button" onClick={() => setIsAdding(false)} className="px-4 py-2 text-[13px] font-medium text-[#5a5648] hover:text-[#262420] hover:bg-[#f0eee5] rounded-xl transition-colors">Cancel</button>
                <button type="submit" disabled={isSubmitting} className="px-4 py-2 bg-[#262420] hover:bg-[#3d3929] text-white text-[13px] font-medium rounded-xl transition-colors disabled:opacity-50">
                  {isSubmitting ? "Adding..." : "Add Server"}
                </button>
              </div>
            </form>
          ) : (
            <>
              {error && <div className="mb-4 p-4 bg-red-50 text-red-600 text-sm rounded-xl border border-red-100">{error}</div>}
              
              {loading ? (
                <div className="flex justify-center items-center py-12"><div className="w-6 h-6 border-2 border-[#e3dfd1] border-t-[#cc785c] rounded-full animate-spin" /></div>
              ) : servers.length === 0 ? (
                <div className="text-center py-12">
                  <div className="w-12 h-12 mx-auto bg-[#f0eee5] rounded-full flex items-center justify-center mb-4"><svg className="w-6 h-6 text-[#8a8579]" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M5 12h14M12 5l7 7-7 7"/></svg></div>
                  <h3 className="text-[15px] font-medium text-[#262420] mb-1">No MCP servers</h3>
                  <p className="text-[13px] text-[#8a8579] mb-5">Connect external tools and APIs using the Model Context Protocol.</p>
                  <button onClick={() => setIsAdding(true)} className="inline-flex items-center gap-2 px-4 py-2 bg-[#262420] hover:bg-[#3d3929] text-white text-[13px] font-medium rounded-xl transition-colors"><svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 4v16m8-8H4"/></svg>Add Server</button>
                </div>
              ) : (
                <div className="space-y-3">
                  <div className="flex justify-between items-center mb-4">
                    <span className="text-[13px] font-medium text-[#8a8579]">{servers.length} Connected {servers.length === 1 ? 'Server' : 'Servers'}</span>
                    <button onClick={() => setIsAdding(true)} className="flex items-center gap-1.5 text-[13px] font-medium text-[#262420] hover:text-[#cc785c] transition-colors"><svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 4v16m8-8H4"/></svg>Add New</button>
                  </div>
                  
                  {servers.map(server => (
                    <div key={server.id} className="bg-white border border-[#e8e4d9] rounded-xl p-4 shadow-sm flex flex-col gap-3 transition-shadow hover:shadow-md">
                      <div className="flex items-start justify-between gap-4">
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center gap-2.5 mb-1">
                            <h4 className="text-[15px] font-semibold text-[#262420] truncate">{server.name}</h4>
                            <span className="px-2 py-0.5 text-[10px] font-bold tracking-wide uppercase bg-[#f0eee5] text-[#5a5648] rounded-md">{server.transport}</span>
                            <div className={`w-2 h-2 rounded-full ${server.enabled ? 'bg-green-500' : 'bg-gray-300'}`} title={server.enabled ? 'Enabled' : 'Disabled'} />
                          </div>
                          <div className="text-[12.5px] text-[#8a8579] truncate font-mono">
                            {server.transport === 'http' ? server.url : `${server.command} ${(server.args || []).join(' ')}`}
                          </div>
                        </div>
                        <div className="flex items-center gap-2 flex-shrink-0">
                          <button onClick={() => handleTest(server.id)} className="px-3 py-1.5 text-[12px] font-medium text-[#5a5648] bg-[#f8f7f3] hover:bg-[#f0eee5] rounded-lg transition-colors border border-[#e3dfd1]">Test</button>
                          <button onClick={() => handleToggle(server.id, server.enabled)} className={`px-3 py-1.5 text-[12px] font-medium rounded-lg transition-colors border ${server.enabled ? 'text-amber-700 bg-amber-50 hover:bg-amber-100 border-amber-200' : 'text-green-700 bg-green-50 hover:bg-green-100 border-green-200'}`}>
                            {server.enabled ? 'Disable' : 'Enable'}
                          </button>
                          <button onClick={() => handleDelete(server.id)} className="p-1.5 text-red-400 hover:text-red-600 hover:bg-red-50 rounded-lg transition-colors" title="Delete Server">
                            <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6m1-10V4a1 1 0 00-1-1h-4a1 1 0 00-1 1v3M4 7h16" /></svg>
                          </button>
                        </div>
                      </div>
                      
                      {testResults[server.id] && (
                        <div className={`mt-2 p-3 text-[12px] rounded-lg border flex items-start gap-2 ${testResults[server.id].error === "Testing..." ? 'bg-blue-50 border-blue-100 text-blue-700' : testResults[server.id].reachable ? 'bg-green-50 border-green-100 text-green-700' : 'bg-red-50 border-red-100 text-red-700'}`}>
                          {testResults[server.id].error === "Testing..." ? (
                            <svg className="w-4 h-4 animate-spin flex-shrink-0" fill="none" viewBox="0 0 24 24"><circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4"></circle><path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"></path></svg>
                          ) : testResults[server.id].reachable ? (
                            <svg className="w-4 h-4 flex-shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M5 13l4 4L19 7" /></svg>
                          ) : (
                            <svg className="w-4 h-4 flex-shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 8v4m0 4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z" /></svg>
                          )}
                          <span className="break-all font-mono">
                            {testResults[server.id].error === "Testing..." ? "Testing connection..." : testResults[server.id].reachable ? "Connection successful! Tools loaded." : testResults[server.id].error || "Failed to connect"}
                          </span>
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
}

// ── Main component ─────────────────────────────────────────────
export default function Home() {
  const [input, setInput] = useState("");
  const [messages, setMessages] = useState<Message[]>([]);
  const [sessions, setSessions] = useState<Session[]>([]);
  const [sessionId, setSessionId] = useState(() => crypto.randomUUID());
  const [files, setFiles] = useState<File[]>([]);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [showMCPSettings, setShowMCPSettings] = useState(false);
  const [loading, setLoading] = useState(false);
  const [processingStatus, setProcessingStatus] = useState<string | null>(null);
  const [token, setToken] = useState<string | null>(null);
  const [email, setEmail] = useState<string | null>(null);

  useEffect(() => {
    const savedToken = localStorage.getItem("aroma_token");
    const savedEmail = localStorage.getItem("aroma_email");
    if (savedToken && savedEmail) {
      setToken(savedToken);
      setEmail(savedEmail);
      axios.defaults.headers.common["Authorization"] = `Bearer ${savedToken}`;
    }
  }, []);

  const handleAuthSuccess = (newToken: string, newEmail: string) => {
    localStorage.setItem("aroma_token", newToken);
    localStorage.setItem("aroma_email", newEmail);
    axios.defaults.headers.common["Authorization"] = `Bearer ${newToken}`;
    setToken(newToken);
    setEmail(newEmail);
  };

  const handleLogout = () => {
    localStorage.removeItem("aroma_token");
    localStorage.removeItem("aroma_email");
    delete axios.defaults.headers.common["Authorization"];
    setToken(null);
    setEmail(null);
    setMessages([]);
    setSessions([]);
  };
  const [recording, setRecording] = useState(false);
  const [voiceConnecting, setVoiceConnecting] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");
  const [isDragging, setIsDragging] = useState(false);
  const dragCounter = useRef(0);

  // ── Realtime voice pipeline refs (WS + AudioWorklet + PCM playback) ──
  const voiceWsRef = useRef<WebSocket | null>(null);
  const voiceAudioContextRef = useRef<AudioContext | null>(null);
  const voiceWorkletNodeRef = useRef<AudioWorkletNode | null>(null);
  const voiceMicStreamRef = useRef<MediaStream | null>(null);
  // const voicePlayerRef = useRef<PCMPlayer | null>(null);
  const voiceAiMessageIdRef = useRef<string | null>(null);

  const bottomRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const mainAreaRef = useRef<HTMLDivElement | null>(null);

  const objectURLsRef = useRef<string[]>([]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, loading]);

  useEffect(() => {
    if (!token) return;
    axios.get(`${API}/sessions`).then((res) => {
      if (Array.isArray(res.data)) {
        const sorted = res.data.sort(
          (a: any, b: any) =>
            new Date(b.created_at).getTime() - new Date(a.created_at).getTime(),
        );
        setSessions(sorted);
      }
    });
  }, [token]);

  useEffect(() => {
    return () => {
      objectURLsRef.current.forEach((url) => URL.revokeObjectURL(url));
    };
  }, []);

  // Clean up any live voice session if the component unmounts mid-call
  useEffect(() => {
    return () => {
      stopVoiceSession();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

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

  const handleDrop = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    setIsDragging(false);
    dragCounter.current = 0;

    const dropped = Array.from(e.dataTransfer.files);
    if (dropped.length === 0) return;

    const allowed = [
      "application/pdf",
      "image/png",
      "image/jpeg",
      "image/gif",
      "image/webp",
    ];
    
    const validFiles = dropped.filter((f) => allowed.includes(f.type));
    if (validFiles.length > 0) {
      setFiles((prev) => [...prev, ...validFiles]);
      inputRef.current?.focus();
    } else {
      alert("Only PDF and image files are supported.");
    }
  }, []);

  const loadSession = async (id: string) => {
    const res = await axios.get(`${API}/messages/${id}`);
    setMessages(
      res.data.map((m: any) => ({
        role: m.role,
        content: m.content,
        id: generateId(),
      })),
    );
    setSessionId(id);
    setSidebarOpen(false);
  };

  const newChat = () => {
    stopVoiceSession();
    objectURLsRef.current.forEach((url) => URL.revokeObjectURL(url));
    objectURLsRef.current = [];
    setSessionId(crypto.randomUUID());
    setMessages([]);
    setFiles([]);
    setSidebarOpen(false);
    setTimeout(() => inputRef.current?.focus(), 100);
  };

  // ── Handle a single JSON event coming from /ws/voice ──────────
  const handleVoiceServerMessage = useCallback((msg: any) => {
    switch (msg.type) {
      case "user_transcript": {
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
        setMessages((prev) => [
          ...prev,
          {
            role: "ai",
            content: `⚠️ ${msg.message || "Voice pipeline error."}`,
            id: generateId(),
          },
        ]);
        voiceAiMessageIdRef.current = null;
        break;
      default:
        break;
    }
  }, []);

  const restartMicrophone = async () => {
    const ws = voiceWsRef.current;
    if (!ws) return;

    const stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        channelCount: 1,
        echoCancellation: true,
        noiseSuppression: true,
      },
    });

    voiceMicStreamRef.current = stream;

    const audioContext = voiceAudioContextRef.current!;
    await audioContext.resume();

    const source = audioContext.createMediaStreamSource(stream);

    const workletNode = new AudioWorkletNode(audioContext, "pcm-processor");

    voiceWorkletNodeRef.current = workletNode;

    workletNode.port.onmessage = (e: MessageEvent<ArrayBuffer>) => {
      if (ws.readyState === WebSocket.OPEN) {
        ws.send(e.data);
      }
    };

    source.connect(workletNode);

    setRecording(true);
  };
  // ── Start a realtime voice session over /ws/voice ─────────────
  const startVoiceSession = async () => {
    if (voiceConnecting) return;

    // WebSocket already exists -> just restart the microphone
    if (
      voiceWsRef.current &&
      voiceWsRef.current.readyState === WebSocket.OPEN
    ) {
      await restartMicrophone();
      return;
    }

    setVoiceConnecting(true);

    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          channelCount: 1,
          echoCancellation: true,
          noiseSuppression: true,
        },
      });
      voiceMicStreamRef.current = stream;

      const AudioContextCtor =
        window.AudioContext || (window as any).webkitAudioContext;
      const audioContext: AudioContext = new AudioContextCtor();
      voiceAudioContextRef.current = audioContext;

      const workletBlob = new Blob([PCM_WORKLET_CODE], {
        type: "application/javascript",
      });
      const workletURL = URL.createObjectURL(workletBlob);
      await audioContext.audioWorklet.addModule(workletURL);
      URL.revokeObjectURL(workletURL);

      // voicePlayerRef.current = new PCMPlayer(audioContext, 16000);

      const params = new URLSearchParams({
        session_id: sessionId,
        thread_id: "default",
        ...(token && { token }),
      });
      // if (file) {
      //   // no-op placeholder: file_id is only known after /upload finishes,
      //   // so voice calls made right after attaching a file won't include
      //   // it unless you've already uploaded it in this session.
      // }
      const ws = new WebSocket(`${WS_API}/ws/voice?${params.toString()}`);
      ws.binaryType = "arraybuffer";
      voiceWsRef.current = ws;

      ws.onopen = () => {
        console.log("WS OPEN");
        const source = audioContext.createMediaStreamSource(stream);
        const workletNode = new AudioWorkletNode(audioContext, "pcm-processor");
        voiceWorkletNodeRef.current = workletNode;

        workletNode.port.onmessage = (e: MessageEvent<ArrayBuffer>) => {
          console.log("Sending PCM", e.data.byteLength);

          if (ws.readyState === WebSocket.OPEN) {
            ws.send(e.data);
          }
        };

        source.connect(workletNode);
        setVoiceConnecting(false);
        setRecording(true);
      };

      ws.onmessage = (event) => {
        if (typeof event.data === "string") {
          try {
            const msg = JSON.parse(event.data);
            handleVoiceServerMessage(msg);
          } catch {
            // ignore malformed control frames
          }
        }
        //  else if (event.data instanceof ArrayBuffer) {
        //   // voicePlayerRef.current?.playChunk(event.data);
        // }
      };

      ws.onerror = () => {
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
        console.log("WS CLOSED", e.code, e.reason);

        destroyVoiceSession();
      };
    } catch (err) {
      console.error("Voice session failed to start:", err);
      alert("Microphone access is required for voice input.");
      cleanupVoiceResources();
      setVoiceConnecting(false);
    }
  };

  // Release mic/audio resources without necessarily closing the socket
  // (used both from stopVoiceSession and from ws.onclose).
  const cleanupVoiceResources = () => {
    voiceWorkletNodeRef.current?.port.close();
    voiceWorkletNodeRef.current?.disconnect();
    voiceWorkletNodeRef.current = null;

    voiceMicStreamRef.current?.getTracks().forEach((t) => t.stop());
    voiceMicStreamRef.current = null;

    // voicePlayerRef.current = null;

    if (voiceAudioContextRef.current) {
      voiceAudioContextRef.current.close().catch(() => {});
      voiceAudioContextRef.current = null;
    }

    voiceWsRef.current = null;
  };

  const destroyVoiceSession = () => {
    const ws = voiceWsRef.current;

    cleanupVoiceResources();

    if (ws && ws.readyState !== WebSocket.CLOSED) {
      ws.close();
    }

    setRecording(false);
    setVoiceConnecting(false);
  };
  // ── Stop the realtime voice session ────────────────────────────
  const stopVoiceSession = () => {
    // Stop microphone only
    voiceWorkletNodeRef.current?.disconnect();
    voiceWorkletNodeRef.current?.port.close();
    voiceWorkletNodeRef.current = null;

    voiceMicStreamRef.current?.getTracks().forEach((track) => track.stop());
    voiceMicStreamRef.current = null;

    setRecording(false);
  };

  const sendMessage = useCallback(
    async (overrideInput?: string) => {
      const text = overrideInput ?? input;
      if (!text.trim() && files.length === 0) return;

      const currentFiles = [...files];

      let fileObjectURLs: string[] = [];
      if (currentFiles.length > 0) {
        fileObjectURLs = currentFiles.map((f) => URL.createObjectURL(f));
        objectURLsRef.current.push(...fileObjectURLs);
      }

      const newMessages: Message[] = [];

      if (currentFiles.length > 0 || text.trim()) {
        newMessages.push({
          role: "user",
          content: text.trim(),
          id: generateId(),
          attachedFiles: currentFiles.length > 0
            ? currentFiles.map((f, i) => ({
                name: f.name,
                size: f.size,
                type: f.type,
                url: fileObjectURLs[i],
              }))
            : undefined,
        });
      }

      setMessages((prev) => [...prev, ...newMessages]);
      setInput("");
      setFiles([]);
      if (fileInputRef.current) fileInputRef.current.value = "";
      setLoading(true);

      let uploadRes: any = null;

      try {
        if (currentFiles.length > 0) {
          setProcessingStatus("Uploading PDF...");
          const fd = new FormData();
          currentFiles.forEach((f) => fd.append("files", f));
          fd.append("session_id", sessionId);
          uploadRes = await axios.post(`${API}/upload`, fd);
          
          setProcessingStatus("Queued for processing...");
          // Poll for completion since the backend now processes PDFs asynchronously via RabbitMQ
          const uploadedFileIds = uploadRes.data.files
            .filter((f: any) => !f.duplicate)
            .map((f: any) => f.file_id);

          if (uploadedFileIds.length > 0) {
            let allProcessed = false;
            let pollAttempts = 0;
            const MAX_POLL_ATTEMPTS = 60; // ~90 seconds max wait
            while (!allProcessed && pollAttempts < MAX_POLL_ATTEMPTS) {
              pollAttempts++;
              await new Promise((resolve) => setTimeout(resolve, 1500));
              try {
                const statusRes = await axios.get(`${API}/upload/status/session/${sessionId}`);
                const docs = statusRes.data.documents || [];
                const relevantDocs = docs.filter((d: any) => uploadedFileIds.includes(d.file_id));
                
                // Show dynamic status from DB
                const activeDoc = relevantDocs.find((d: any) => d.status !== "COMPLETED" && d.status !== "FAILED");
                if (activeDoc) {
                  if (activeDoc.status === "QUEUED") {
                    setProcessingStatus("Queued in RabbitMQ...");
                  } else if (activeDoc.status === "PROCESSING") {
                    setProcessingStatus("Extracting & Chunking PDF...");
                  } else {
                    setProcessingStatus(`Status: ${activeDoc.status.toLowerCase()}...`);
                  }
                } else if (relevantDocs.length > 0) {
                  const lastDoc = relevantDocs[relevantDocs.length - 1];
                  if (lastDoc.status === "COMPLETED") {
                    setProcessingStatus("Embedding & Indexing complete!");
                  } else {
                    setProcessingStatus(`Status: ${lastDoc.status.toLowerCase()}...`);
                  }
                }

                // Only consider processed if we got data back and all relevant docs are in a terminal state
                if (relevantDocs.length === uploadedFileIds.length) {
                  allProcessed = relevantDocs.every((d: any) => 
                    d.status === "COMPLETED" || d.status === "FAILED"
                  );
                }
              } catch (e) {
                console.error("Failed to poll status:", e);
                // Keep trying
              }
            }
            if (!allProcessed) {
              console.warn("Document processing timed out after", MAX_POLL_ATTEMPTS, "attempts");
            }
          }
        }
        setProcessingStatus("Thinking");

        // Add an empty AI message bubble that we fill in as chunks arrive
        const aiMessageId = generateId();
        setMessages((prev) => [
          ...prev,
          { role: "ai", content: "", id: aiMessageId, status: "Thinking" },
        ]);
        setLoading(false); // swap "thinking" bubble for the live-typing one

        // Use the first uploaded file_id for targeted RAG retrieval
        const activeFileId = currentFiles.length > 0
          ? (uploadRes?.data?.files?.find((f: any) => !f.duplicate)?.file_id || null)
          : null;

        const res = await fetch(`${API}/chat/stream`, {
          method: "POST",
          headers: { 
            "Content-Type": "application/json",
            ...(token && { "Authorization": `Bearer ${token}` }),
          },
          body: JSON.stringify({
            message: text || "Summarize document",
            session_id: sessionId,
            ...(activeFileId && { file_id: activeFileId }),
          }),
        });

        if (!res.body) throw new Error("No response body");

        const reader = res.body.getReader();
        const decoder = new TextDecoder();

        while (true) {
          const { done, value } = await reader.read();
          if (done) break;

          const chunkText = decoder.decode(value, { stream: true });

          // Extract status updates: [STATUS: message]
          let cleanChunk = chunkText;
          const statusRegex = /\[STATUS:\s*([^\]]+)\]/g;
          let match;
          let newStatus = "";
          while ((match = statusRegex.exec(chunkText)) !== null) {
            newStatus = match[1];
            cleanChunk = cleanChunk.replace(match[0], "");
          }

          setMessages((prev) =>
            prev.map((m) =>
              m.id === aiMessageId
                ? {
                    ...m,
                    content: m.content + cleanChunk,
                    status: newStatus ? newStatus : m.status,
                  }
                : m,
            ),
          );
        }
      } catch {
        setMessages((prev) => [
          ...prev,
          {
            role: "ai",
            content: "⚠️ Something went wrong. Please try again.",
            id: generateId(),
          },
        ]);
      } finally {
        setLoading(false);
      }
    },
    [input, files, sessionId],
  );

  const regenerateLast = useCallback(() => {
    const lastUser = [...messages].reverse().find((m) => m.role === "user");
    if (!lastUser) return;
    setMessages((prev) => {
      const idx = prev.map((m) => m.role).lastIndexOf("ai");
      return idx >= 0 ? prev.slice(0, idx) : prev;
    });
    sendMessage(lastUser.content);
  }, [messages, sendMessage]);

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

  if (!token) {
    return <AuthScreen onAuthSuccess={handleAuthSuccess} />;
  }

  return (
    <>
      <style>{`
        @import url('https://fonts.googleapis.com/css2?family=Geist:wght@300;400;500;600;700&family=Geist+Mono:wght@400;500&display=swap');
        * { font-family: 'Geist', system-ui, sans-serif; }
        code, pre { font-family: 'Geist Mono', monospace; }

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
        className="relative flex h-screen bg-[#f5f4ee] text-[#3d3929] overflow-hidden"
        onDragEnter={handleDragEnter}
        onDragLeave={handleDragLeave}
        onDragOver={handleDragOver}
        onDrop={handleDrop}
      >
        {showMCPSettings && <MCPSettingsModal onClose={() => setShowMCPSettings(false)} />}
        {isDragging && <DragOverlay />}

        {sidebarOpen && (
          <div
            className="fixed inset-0 bg-black/30 z-30 lg:hidden sidebar-fade"
            onClick={() => setSidebarOpen(false)}
          />
        )}

        {/* ── Left nav ── */}
        <aside
          className={`fixed lg:static inset-y-0 left-0 z-40 w-[230px] bg-[#efece1] border-r border-[#e3dfd1]
            flex flex-col transition-transform duration-300 ease-in-out
            ${sidebarOpen ? "translate-x-0" : "-translate-x-full lg:translate-x-0"}`}
        >
          <div className="flex items-center gap-2.5 px-4 pt-5 pb-4">
            <div className="w-8 h-8 rounded-xl bg-[#cc785c] flex items-center justify-center shadow-sm">
              <span className="text-[13px] font-black text-white">A</span>
            </div>
            <span className="font-semibold text-[#262420] text-[15px] tracking-tight">
              Aroma AI
            </span>
          </div>

          <nav className="flex-1 overflow-y-auto px-3 space-y-1">
            <NavItem
              active
              label="AI Chat Helper"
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
                    d="M8 12h.01M12 12h.01M16 12h.01M21 12c0 4.418-4.03 8-9 8a9.863 9.863 0 01-4.255-.949L3 20l1.395-3.72C3.512 15.042 3 13.574 3 12c0-4.418 4.03-8 9-8s9 3.582 9 8z"
                  />
                </svg>
              }
            />
            <NavItem
              label="Templates"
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
                    d="M9 17V7m0 10a2 2 0 01-2 2H5a2 2 0 01-2-2V7a2 2 0 012-2h2a2 2 0 012 2m0 10a2 2 0 002 2h2a2 2 0 002-2M9 7a2 2 0 012-2h2a2 2 0 012 2m0 10V7m0 10a2 2 0 002 2h2a2 2 0 002-2V7a2 2 0 00-2-2h-2a2 2 0 00-2 2"
                  />
                </svg>
              }
            />
            <NavItem
              label="My Projects"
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
                    d="M3 7v10a2 2 0 002 2h14a2 2 0 002-2V9a2 2 0 00-2-2h-6l-2-2H5a2 2 0 00-2 2z"
                  />
                </svg>
              }
            />
            <NavItem
              label="Statistics"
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
                    d="M9 19v-6a2 2 0 00-2-2H5a2 2 0 00-2 2v6a2 2 0 002 2h2a2 2 0 002-2zm0 0V9a2 2 0 012-2h2a2 2 0 012 2v10m0 0V5a2 2 0 012-2h2a2 2 0 012 2v14a2 2 0 01-2 2h-2a2 2 0 01-2-2z"
                  />
                </svg>
              }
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
            <NavItem
              label="Settings"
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
                    d="M10.325 4.317c.426-1.756 2.924-1.756 3.35 0a1.724 1.724 0 002.573 1.066c1.543-.94 3.31.826 2.37 2.37a1.724 1.724 0 001.065 2.572c1.756.426 1.756 2.924 0 3.35a1.724 1.724 0 00-1.066 2.573c.94 1.543-.826 3.31-2.37 2.37a1.724 1.724 0 00-2.572 1.065c-.426 1.756-2.924 1.756-3.35 0a1.724 1.724 0 00-2.573-1.066c-1.543.94-3.31-.826-2.37-2.37a1.724 1.724 0 00-1.065-2.572c-1.756-.426-1.756-2.924 0-3.35a1.724 1.724 0 001.066-2.573c-.94-1.543.826-3.31 2.37-2.37.996.608 2.296.07 2.572-1.065z"
                  />
                  <path
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    strokeWidth={1.8}
                    d="M15 12a3 3 0 11-6 0 3 3 0 016 0z"
                  />
                </svg>
              }
            />
            <NavItem
              label="Updates & FAQ"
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
                    d="M8.228 9c.549-1.165 2.03-2 3.772-2 2.21 0 4 1.343 4 3 0 1.4-1.278 2.575-3.006 2.907-.542.104-.994.54-.994 1.093m0 3h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z"
                  />
                </svg>
              }
            />
          </nav>

          <div className="px-4 py-3 border-t border-[#e3dfd1]">
            <button 
              onClick={handleLogout}
              className="flex items-center gap-2 text-[12.5px] text-[#a8a294] hover:text-[#3d3929] transition-colors cursor-pointer"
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
              Log out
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
                className="lg:hidden p-1.5 rounded-lg hover:bg-[#f0eee5] text-[#a8a294] hover:text-[#3d3929] transition-colors"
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
              <div className="search-input relative flex-1 hidden sm:flex items-center bg-[#f0eee5] border border-transparent rounded-xl px-3 py-2">
                <svg
                  className="w-3.5 h-3.5 text-[#a8a294] flex-shrink-0"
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
                  placeholder="Search…"
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  className="search-field w-full bg-transparent outline-none text-[12.5px] text-[#3d3929] placeholder:text-[#a8a294] ml-2"
                />
              </div>
            </div>

            <div className="flex items-center gap-1">
              <button
                onClick={() => fileInputRef.current?.click()}
                title="Upload file"
                className="w-9 h-9 flex items-center justify-center rounded-xl text-[#a8a294] hover:text-[#3d3929] hover:bg-[#f0eee5] transition-colors duration-150"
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
              <button className="w-9 h-9 flex items-center justify-center rounded-xl text-[#a8a294] hover:text-[#3d3929] hover:bg-[#f0eee5] transition-colors duration-150">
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
                    d="M15 17h5l-1.405-1.405A2.032 2.032 0 0118 14.158V11a6.002 6.002 0 00-4-5.659V5a2 2 0 10-4 0v.341C7.67 6.165 6 8.388 6 11v3.159c0 .538-.214 1.055-.595 1.436L4 17h5m6 0v1a3 3 0 11-6 0v-1m6 0H9"
                  />
                </svg>
              </button>
              <button
                onClick={newChat}
                className="hidden md:flex items-center gap-1.5 ml-1 px-3 py-2 rounded-xl bg-[#cc785c] hover:bg-[#b86a4f] text-white text-[12.5px] font-medium transition-colors duration-150"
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

          <div className="flex-1 flex min-h-0">
            {/* Messages column */}
            <div className="flex-1 flex flex-col min-w-0">
              <div className="flex-1 overflow-y-auto">
                {messages.length === 0 && !loading ? (
                  <EmptyState onSuggestion={(s) => sendMessage(s)} />
                ) : (
                  <div className="max-w-[680px] mx-auto px-4 py-6 space-y-5">
                    {messages.map((msg) => (
                      <div key={msg.id} className="msg-animate">
                        <ChatMessage
                          msg={msg}
                          isLastAi={msg.id === lastAiId}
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
                            setFiles((prev) => prev.filter((_, i) => i !== idx));
                            if (fileInputRef.current && files.length === 1) {
                              fileInputRef.current.value = "";
                            }
                          }}
                        />
                      ))}
                    </div>
                  )}

                  <div
                    className={`flex items-center gap-1.5 bg-[#f5f4ee] border rounded-2xl px-2.5 py-2
                      transition-colors duration-150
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
                      accept="application/pdf,image/*"
                      className="hidden"
                      onChange={(e) => {
                        if (e.target.files) {
                          const newFiles = Array.from(e.target.files);
                          setFiles((prev) => [...prev, ...newFiles]);
                        }
                      }}
                    />
                    <button
                      onClick={() => fileInputRef.current?.click()}
                      title="Attach file"
                      className="flex-shrink-0 p-1.5 rounded-lg text-[#a8a294] hover:text-[#3d3929] hover:bg-[#e8e4d9]/60 transition-colors"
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
                          <span className="text-[12px] text-[#a8a294] ml-1">
                            Connecting…
                          </span>
                        </div>
                      ) : (
                        <input
                          ref={inputRef}
                          className="chat-input-field w-full bg-transparent outline-none text-[13.5px] text-[#3d3929]
                            placeholder:text-[#a8a294] py-1.5 leading-relaxed"
                          value={input}
                          onChange={(e) => setInput(e.target.value)}
                          placeholder="Start typing"
                          onKeyDown={(e) => {
                            if (e.key === "Enter" && !e.shiftKey) {
                              e.preventDefault();
                              sendMessage();
                            }
                          }}
                          disabled={loading}
                        />
                      )}
                    </div>

                    <button
                      onClick={recording ? stopVoiceSession : startVoiceSession}
                      disabled={voiceConnecting}
                      title={recording ? "Stop voice session" : "Voice input"}
                      className={`flex-shrink-0 p-1.5 rounded-lg transition-colors duration-150
                        ${recording ? "text-[#c2554a] bg-[#fbeae8]" : "text-[#a8a294] hover:text-[#3d3929] hover:bg-[#e8e4d9]/60"}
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
                          d="M19 11a7 7 0 01-7 7m0 0a7 7 0 01-7-7m7 7v4m0 0H8m4 0h4m-4-8a3 3 0 01-3-3V5a3 3 0 116 0v6a3 3 0 01-3 3z"
                        />
                      </svg>
                    </button>

                    <button
                      onClick={() => sendMessage()}
                      disabled={loading || (!input.trim() && files.length === 0)}
                      className={`flex-shrink-0 p-2 rounded-xl transition-colors duration-150
                        ${
                          (!input.trim() && files.length === 0) || loading
                            ? "bg-[#e8e4d9] text-[#c9c4b5] cursor-not-allowed"
                            : "bg-[#cc785c] hover:bg-[#b86a4f] text-white"
                        }`}
                    >
                      {loading ? (
                        <svg
                          className="w-4 h-4 animate-spin"
                          fill="none"
                          viewBox="0 0 24 24"
                        >
                          <circle
                            className="opacity-25"
                            cx="12"
                            cy="12"
                            r="10"
                            stroke="currentColor"
                            strokeWidth="4"
                          />
                          <path
                            className="opacity-75"
                            fill="currentColor"
                            d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"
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
                            d="M5 10l7-7m0 0l7 7m-7-7v18"
                          />
                        </svg>
                      )}
                    </button>
                  </div>

                  <p className="text-center text-[10px] text-[#a8a294] mt-2">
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
                <span className="text-[11px] text-[#a8a294]">
                  {filteredSessions.length}/50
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
                  <div className="text-center py-10 text-[#a8a294] text-[12px]">
                    {searchQuery
                      ? "No matching conversations"
                      : "No conversations yet"}
                  </div>
                )}
              </div>
              <div className="p-3 border-t border-[#e3dfd1]">
                <button
                  onClick={newChat}
                  className="w-full flex items-center justify-center gap-1.5 text-[12.5px] font-medium text-[#8a8579] hover:text-[#3d3929] px-3 py-2 rounded-xl hover:bg-[#f0eee5] transition-colors"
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
