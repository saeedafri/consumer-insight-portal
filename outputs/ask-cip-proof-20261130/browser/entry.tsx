import React, { Component, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router";
import { QueryClientProvider } from "@tanstack/react-query";
import Ask from "/Users/mohdsaeedafri/All-Code-Base/cip-test/frontend/src/screens/Ask";
import { queries } from "/Users/mohdsaeedafri/All-Code-Base/cip-test/frontend/src/api";

class ErrorBoundary extends Component<{children: ReactNode}, {failure: string}> {
  state = {failure: ""};
  static getDerivedStateFromError(error: Error) { return {failure: String(error)}; }
  render() { return this.state.failure ? <p id="render-error">{this.state.failure}</p> : this.props.children; }
}
createRoot(document.getElementById("root")!).render(
  <ErrorBoundary><BrowserRouter><QueryClientProvider client={queries}><Ask /></QueryClientProvider></BrowserRouter></ErrorBoundary>
);
