import { useEffect, useRef, useState } from "react";
import { streamQuery } from "../services/api";

const SourcesAccordion = ({ sources }) => {
  const [open, setOpen] = useState(false);
  if (!sources || sources.length === 0) return null;
  return (
    <div className="sources-accordion">
      <button
        className="sources-toggle"
        onClick={() => setOpen((v) => !v)}
        type="button"
      >
        {open ? "▾" : "▸"} Sources ({sources.length})
      </button>
      {open && (
        <ul className="sources-list">
          {sources.map((src, i) => (
            <li key={i}>
              <span className="source-file">{src.filename || "unknown"}</span>
              {typeof src.chunk_index === "number" && (
                <span className="source-meta"> · chunk {src.chunk_index + 1}</span>
              )}
              {src.preview && (
                <p className="source-preview">{src.preview}</p>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
};

const Message = ({ msg }) => (
  <div className={`bubble-wrap ${msg.role}`}>
    <div className={`bubble ${msg.role}`}>
      <p className="bubble-text">{msg.content}{msg.streaming && <span className="cursor" />}</p>
      {msg.role === "assistant" && !msg.streaming && (
        <SourcesAccordion sources={msg.sources} />
      )}
    </div>
  </div>
);

const ChatInterface = () => {
  const [messages, setMessages] = useState([]);
  const [input, setInput] = useState("");
  const [streaming, setStreaming] = useState(false);
  const [error, setError] = useState("");
  const bottomRef = useRef(null);
  const inputRef = useRef(null);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  const handleSubmit = async (e) => {
    e.preventDefault();
    const query = input.trim();
    if (!query || streaming) return;

    setInput("");
    setError("");
    setStreaming(true);

    setMessages((prev) => [
      ...prev,
      { role: "user", content: query },
      { role: "assistant", content: "", sources: [], streaming: true },
    ]);

    await streamQuery(query, {
      onSources: (sources, traceId) => {
        setMessages((prev) => {
          const next = [...prev];
          const last = next[next.length - 1];
          if (last?.role === "assistant") {
            next[next.length - 1] = { ...last, sources, traceId };
          }
          return next;
        });
      },
      onToken: (token) => {
        setMessages((prev) => {
          const next = [...prev];
          const last = next[next.length - 1];
          if (last?.role === "assistant") {
            next[next.length - 1] = { ...last, content: last.content + token };
          }
          return next;
        });
      },
      onDone: () => {
        setMessages((prev) => {
          const next = [...prev];
          const last = next[next.length - 1];
          if (last?.role === "assistant") {
            next[next.length - 1] = { ...last, streaming: false };
          }
          return next;
        });
        setStreaming(false);
        inputRef.current?.focus();
      },
      onError: (msg) => {
        setError(msg);
        setMessages((prev) => {
          const next = [...prev];
          const last = next[next.length - 1];
          if (last?.role === "assistant") {
            next[next.length - 1] = { ...last, content: "Something went wrong. Please try again.", streaming: false };
          }
          return next;
        });
        setStreaming(false);
      },
    });
  };

  return (
    <div className="chat-shell">
      <header className="chat-header">
        <h1>Ask Anish Anything</h1>
        <p>Powered by Anish's personal knowledge base</p>
      </header>

      <div className="chat-log">
        {messages.length === 0 && (
          <div className="chat-empty">
            <p>Ask anything about Anish — his experience, skills, background, or interests.</p>
          </div>
        )}
        {messages.map((msg, i) => (
          <Message key={i} msg={msg} />
        ))}
        <div ref={bottomRef} />
      </div>

      <form className="chat-input-bar" onSubmit={handleSubmit}>
        <input
          ref={inputRef}
          type="text"
          placeholder="Ask a question…"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          disabled={streaming}
          autoFocus
        />
        <button type="submit" disabled={streaming || !input.trim()}>
          {streaming ? "…" : "Send"}
        </button>
      </form>
      {error && <p className="status error">{error}</p>}
    </div>
  );
};

export default ChatInterface;
