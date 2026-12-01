// WebAuthn (passkey) helpers: how a web app uses Face ID / Touch ID / Windows Hello.
// The server sends options as JSON with base64url strings; the browser API needs ArrayBuffers.

import { api } from "@/lib/api";

function fromB64url(s: string): ArrayBuffer {
  const pad = "=".repeat((4 - (s.length % 4)) % 4);
  const bin = atob((s + pad).replace(/-/g, "+").replace(/_/g, "/"));
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out.buffer;
}

function toB64url(buf: ArrayBuffer | null): string | null {
  if (!buf) return null;
  const bytes = new Uint8Array(buf);
  let bin = "";
  for (const b of bytes) bin += String.fromCharCode(b);
  return btoa(bin).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

/** Friendly name for this device's built-in biometric sign-in. */
export function biometricName(): string {
  if (typeof navigator === "undefined") return "Face ID / Touch ID";
  const ua = navigator.userAgent;
  if (/iPhone|iPad|iPod/.test(ua)) return "Face ID";
  if (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1) return "Face ID"; // iPadOS reports as Mac
  if (/Macintosh/.test(ua)) return "Touch ID";
  if (/Windows/.test(ua)) return "Windows Hello";
  if (/Android/.test(ua)) return "fingerprint or face unlock";
  return "your device's biometric sign-in";
}

export function deviceLabel(): string {
  if (typeof navigator === "undefined") return "This device";
  const ua = navigator.userAgent;
  if (/iPhone/.test(ua)) return "iPhone";
  if (/iPad/.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1)) return "iPad";
  if (/Macintosh/.test(ua)) return "Mac";
  if (/Windows/.test(ua)) return "Windows PC";
  if (/Android/.test(ua)) return "Android phone";
  return "This device";
}

/** True if this browser + device can do Face ID / Touch ID style sign-in. */
export async function platformAuthAvailable(): Promise<boolean> {
  if (typeof window === "undefined" || !window.PublicKeyCredential) return false;
  try {
    return await PublicKeyCredential.isUserVerifyingPlatformAuthenticatorAvailable();
  } catch {
    return false;
  }
}

type CreationJSON = {
  challenge: string;
  user: { id: string; name: string; displayName: string };
  excludeCredentials?: { id: string; type: string; transports?: string[] }[];
} & Record<string, unknown>;

type RequestJSON = {
  challenge: string;
  allowCredentials?: { id: string; type: string }[];
} & Record<string, unknown>;

function friendlyError(e: unknown): Error {
  const name = (e as { name?: string })?.name;
  if (name === "NotAllowedError") return new Error("Cancelled or timed out. Nothing was changed.");
  if (name === "InvalidStateError") return new Error("This device is already set up for sign-in.");
  if (name === "SecurityError") return new Error("Open SpendWise at http://localhost:3000 (not 127.0.0.1) to use this.");
  return e instanceof Error ? e : new Error("Something went wrong.");
}

export async function enrollPasskey(): Promise<void> {
  const { challenge_id, options } = await api<{ challenge_id: string; options: CreationJSON }>(
    "/api/passkeys/register/options",
    { method: "POST" },
  );
  const publicKey = {
    ...options,
    challenge: fromB64url(options.challenge),
    user: { ...options.user, id: fromB64url(options.user.id) },
    excludeCredentials: (options.excludeCredentials ?? []).map((c) => ({ ...c, id: fromB64url(c.id) })),
  } as unknown as PublicKeyCredentialCreationOptions;
  let cred: PublicKeyCredential;
  try {
    cred = (await navigator.credentials.create({ publicKey })) as PublicKeyCredential;
  } catch (e) {
    throw friendlyError(e);
  }
  const r = cred.response as AuthenticatorAttestationResponse;
  await api("/api/passkeys/register/verify", {
    method: "POST",
    body: {
      challenge_id,
      label: deviceLabel(),
      credential: {
        id: cred.id,
        rawId: toB64url(cred.rawId),
        type: cred.type,
        response: {
          clientDataJSON: toB64url(r.clientDataJSON),
          attestationObject: toB64url(r.attestationObject),
          transports: typeof r.getTransports === "function" ? r.getTransports() : undefined,
        },
        clientExtensionResults: cred.getClientExtensionResults?.() ?? {},
      },
    },
  });
}

export async function signInWithPasskey(): Promise<void> {
  const { challenge_id, options } = await api<{ challenge_id: string; options: RequestJSON }>(
    "/api/auth/passkey/options",
    { method: "POST", redirectOn401: false },
  );
  const publicKey = {
    ...options,
    challenge: fromB64url(options.challenge),
    allowCredentials: (options.allowCredentials ?? []).map((c) => ({ ...c, id: fromB64url(c.id) })),
  } as unknown as PublicKeyCredentialRequestOptions;
  let cred: PublicKeyCredential;
  try {
    cred = (await navigator.credentials.get({ publicKey })) as PublicKeyCredential;
  } catch (e) {
    throw friendlyError(e);
  }
  const r = cred.response as AuthenticatorAssertionResponse;
  await api("/api/auth/passkey/verify", {
    method: "POST",
    redirectOn401: false,
    body: {
      challenge_id,
      credential: {
        id: cred.id,
        rawId: toB64url(cred.rawId),
        type: cred.type,
        response: {
          clientDataJSON: toB64url(r.clientDataJSON),
          authenticatorData: toB64url(r.authenticatorData),
          signature: toB64url(r.signature),
          userHandle: toB64url(r.userHandle),
        },
        clientExtensionResults: cred.getClientExtensionResults?.() ?? {},
      },
    },
  });
}
