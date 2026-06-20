const BASE_URL = import.meta.env.VITE_API_BASE_URL || "http://localhost:8000/api";

export async function streamQuery(query, { onSources, onToken, onDone, onError } = {}) {
  try {
    const response = await fetch(`${BASE_URL}/query/stream`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ query }),
    });
    if (!response.ok) {
      throw new Error(`Server error: ${response.status}`);
    }
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split("\n");
      buffer = lines.pop();
      for (const line of lines) {
        if (!line.startsWith("data: ")) continue;
        const data = line.slice(6).trim();
        if (data === "[DONE]") {
          onDone?.();
          return;
        }
        try {
          const parsed = JSON.parse(data);
          if (parsed.sources !== undefined) onSources?.(parsed.sources, parsed.trace_id);
          if (parsed.token !== undefined) onToken?.(parsed.token);
        } catch {}
      }
    }
    onDone?.();
  } catch (err) {
    onError?.(err.message || "Stream failed.");
  }
}
