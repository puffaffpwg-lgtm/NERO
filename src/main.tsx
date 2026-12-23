import React from "react";
import ReactDOM from "react-dom/client";
import Startup, { StartupErrorBoundary } from "./Startup";

ReactDOM.createRoot(document.getElementById("root") as HTMLElement).render(
  <React.StrictMode>
    <StartupErrorBoundary><Startup /></StartupErrorBoundary>
  </React.StrictMode>,
);
