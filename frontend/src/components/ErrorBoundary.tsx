import { Component, ReactNode } from "react";
import { reportError } from "../api";

/** Without this, one fault while drawing a page leaves a blank white screen. */
export class ErrorBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  componentDidCatch(e: Error) {
    reportError(e);
  }
  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <div className="auth-form" style={{ minHeight: "100vh" }}>
        <div className="card card-pad stack" role="alert">
          <h2 style={{ margin: 0 }}>This page stopped working</h2>
          <p className="muted" style={{ margin: 0 }}>We have been told about it. Anything you had already saved is safe, including work waiting to sync.</p>
          <div className="row">
            <button className="btn primary" onClick={() => location.reload()}>Try again</button>
            <a className="btn" href="/">Go to the start page</a>
          </div>
        </div>
      </div>
    );
  }
}
