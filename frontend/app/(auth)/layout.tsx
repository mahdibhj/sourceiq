import { DocumentTitle } from "@/components/document-title";
import { Providers } from "@/components/providers";

// The auth pages need their own QueryClientProvider: DocumentTitle
// (rendered here) calls useOrganization/useProject (React Query hooks), and
// unlike the (app) group — which wraps its own children in <Providers> —
// (auth) had none, so a static prerender of /register or /login threw
// "No QueryClient set". A separate client for the logged-out flow is fine:
// auth and app are distinct navigation contexts with no shared cache.
export default function AuthLayout({ children }: { children: React.ReactNode }) {
  return (
    <Providers>
      <div className="flex min-h-screen items-center justify-center bg-muted px-4">
        <DocumentTitle />
        <div className="w-full max-w-sm rounded-lg border border-border bg-background p-8 shadow-sm">
          {children}
        </div>
      </div>
    </Providers>
  );
}
