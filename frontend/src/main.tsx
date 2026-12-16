import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import App from "./App";
import { AuthProvider } from "./auth";
import { brandConfig } from "./branding/brandConfig";
import { applyBrandDocumentMetadata } from "./branding/documentMetadata";
import { bindRuntimeServingIdentity } from "./runtimeIdentity";
import { ThemeProvider } from "./theme/ThemeProvider";
import "./index.css";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 10_000,
      retry: 2,
      refetchOnWindowFocus: true,
    },
  },
});

const rootElement = document.getElementById("root");

if (!rootElement) {
  throw new Error("Root application element was not found.");
}

async function bootstrap(): Promise<void> {
  // The marker comes only from the same-origin backend runtime. Browser
  // qualification compares it with the governed candidate SHA; build-time
  // client environment variables are intentionally not trusted here.
  await bindRuntimeServingIdentity().catch(() => null);
  applyBrandDocumentMetadata(brandConfig);

  createRoot(rootElement).render(
    <StrictMode>
      <ThemeProvider preference={brandConfig.defaultTheme}>
        <QueryClientProvider client={queryClient}>
          <AuthProvider>
            <App />
          </AuthProvider>
        </QueryClientProvider>
      </ThemeProvider>
    </StrictMode>,
  );
}

void bootstrap();
