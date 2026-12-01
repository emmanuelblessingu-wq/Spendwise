// Plaid Link loader. Link is Plaid's hosted window where the user picks their bank and signs in;
// SpendWise only receives a one-time public_token, never bank credentials.

type PlaidMetadata = { institution?: { name?: string; institution_id?: string } | null };
type PlaidError = { error_code?: string; display_message?: string | null; error_message?: string } | null;
type PlaidHandler = { open: () => void; exit: (opts?: { force?: boolean }) => void; destroy: () => void };
type PlaidGlobal = {
  create: (cfg: {
    token: string;
    receivedRedirectUri?: string;
    onSuccess: (publicToken: string, metadata: PlaidMetadata) => void;
    onExit: (err: PlaidError, metadata: PlaidMetadata) => void;
  }) => PlaidHandler;
};

declare global {
  interface Window {
    Plaid?: PlaidGlobal;
  }
}

const SRC = "https://cdn.plaid.com/link/v2/stable/link-initialize.js";
let loading: Promise<PlaidGlobal> | null = null;

function loadPlaid(): Promise<PlaidGlobal> {
  if (window.Plaid) return Promise.resolve(window.Plaid);
  if (loading) return loading;
  loading = new Promise((resolve, reject) => {
    const s = document.createElement("script");
    s.src = SRC;
    s.async = true;
    s.onload = () => (window.Plaid ? resolve(window.Plaid) : reject(new Error("Plaid didn't load.")));
    s.onerror = () => {
      loading = null;
      reject(new Error("Couldn't load Plaid. Check your internet connection or ad blocker, then try again."));
    };
    document.head.appendChild(s);
  });
  return loading;
}

export type LinkOutcome = { publicToken: string; institution: string | null } | null;

/** Opens Plaid Link. Resolves with the public token, or null if the user closed it. Rejects on a Plaid error. */
export async function openPlaidLink(token: string, receivedRedirectUri?: string): Promise<LinkOutcome> {
  const Plaid = await loadPlaid();
  // Remembered so a bank that uses OAuth can send the user back to /plaid-oauth and resume.
  sessionStorage.setItem("plaid_link_token", token);
  return new Promise((resolve, reject) => {
    const handler = Plaid.create({
      token,
      receivedRedirectUri,
      onSuccess: (publicToken, metadata) => {
        handler.destroy();
        resolve({ publicToken, institution: metadata.institution?.name ?? null });
      },
      onExit: (err) => {
        handler.destroy();
        if (err) reject(new Error(err.display_message || err.error_message || "The bank connection didn't finish."));
        else resolve(null);
      },
    });
    handler.open();
  });
}
