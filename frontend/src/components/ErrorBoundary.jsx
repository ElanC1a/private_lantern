import { Component } from "react";
import { translate as t } from "../i18n";

// A part of the page that crashes (a 3D view without a working graphics card, a piece of the app
// that could not be downloaded on a bad connection, a browser missing something) shows a message
// in its place instead of taking the whole page down to a blank screen. React can only catch
// these with a class component (getDerivedStateFromError).
//
//   fallback  what to show instead: an element, or a function (error, retry) => element.
//             Without it: a short message with "Try again" and "Reload".
// Give it a `key` that changes with the page (the URL), so moving on starts afresh.
export default class ErrorBoundary extends Component {
  state = { error: null };

  static getDerivedStateFromError(error) {
    return { error };
  }

  componentDidCatch(error) {
    console.error(error);
  }

  retry = () => this.setState({ error: null });

  render() {
    const { error } = this.state;
    if (!error) return this.props.children;
    const { fallback } = this.props;
    if (typeof fallback === "function") return fallback(error, this.retry);
    if (fallback !== undefined) return fallback;
    // A lazily loaded part of the app that did not arrive (offline, or a new version was deployed).
    const download = /dynamically imported module|Importing a module script failed|error loading dynamically imported|Failed to fetch/i.test(error.message ?? "");
    return (
      <div className="crash" role="alert">
        <h1>{download ? t("crash.downloadTitle") : t("crash.title")}</h1>
        <p className="muted">
          {download
            ? t("crash.downloadText")
            : t("crash.text")}
        </p>
        <div className="crash-actions">
          <button type="button" className="button" onClick={() => window.location.reload()}>
            {t("crash.reload")}
          </button>
          {!download && (
            <button type="button" className="button secondary" onClick={this.retry}>
              {t("crash.retry")}
            </button>
          )}
        </div>
      </div>
    );
  }
}
