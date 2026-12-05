import React from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import "@fontsource-variable/inter";
import "./styles.css";

class ErrorBoundary extends React.Component<React.PropsWithChildren, { error: Error | null }> {
  state: { error: Error | null } = { error: null };

  static getDerivedStateFromError(error: Error) {
    return { error };
  }

  componentDidCatch(error: Error, info: React.ErrorInfo) {
    console.error("Pharos workbench error", error, info);
  }

  render() {
    if (this.state.error) {
      return (
        <main
          style={{
            maxWidth: "42rem",
            margin: "4rem auto",
            padding: "0 1.5rem",
            fontFamily: "system-ui, sans-serif",
            lineHeight: 1.55,
          }}
        >
          <h1 style={{ fontSize: "1.6rem", marginBottom: "0.75rem" }}>Pharos could not start</h1>
          <p style={{ marginBottom: "1rem" }}>
            The workbench hit an error while loading. Reload the page to try again.
          </p>
          <pre
            style={{
              whiteSpace: "pre-wrap",
              overflowWrap: "anywhere",
              background: "#f4f4f5",
              padding: "1rem",
              borderRadius: "0.5rem",
              fontSize: "0.85rem",
            }}
          >
            {this.state.error.message}
          </pre>
          <button
            type="button"
            onClick={() => window.location.reload()}
            style={{
              marginTop: "1rem",
              padding: "0.6rem 1rem",
              borderRadius: "0.5rem",
              border: "1px solid #d4d4d8",
              background: "#18181b",
              color: "#fff",
              cursor: "pointer",
            }}
          >
            Reload
          </button>
        </main>
      );
    }
    return this.props.children;
  }
}

createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <ErrorBoundary>
      <App />
    </ErrorBoundary>
  </React.StrictMode>,
);
