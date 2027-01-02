
import { serve } from "https://deno.land/std@0.224.0/http/server.ts";

const corsHeaders = {
  "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Headers": "authorization, x-client-info, apikey, content-type",
      "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
      };

      const json = (data: unknown, status = 200) =>
        new Response(JSON.stringify(data), {
            status,
                headers: { ...corsHeaders, "Content-Type": "application/json" },
                  });

                  const required = (name: string) => {
                    const value = Deno.env.get(name);
                      if (!value) throw new Error(`Missing server secret: ${name}`);
                        return value;
                        };

                        async function hmacSign(value: string, secret: string) {
                          const key = await crypto.subtle.importKey(
                              "raw",
                                  new TextEncoder().encode(secret),
                                      { name: "HMAC", hash: "SHA-256" },
                                          false,
                                              ["sign"],
                                                );
                                                  const signature = await crypto.subtle.sign(
                                                      "HMAC",
                                                          key,
                                                              new TextEncoder().encode(value),
                                                                );
                                                                  return btoa(String.fromCharCode(...new Uint8Array(signature)))
                                                                      .replaceAll("+", "-").replaceAll("/", "_").replaceAll("=", "");
                                                                      }

                                                                      async function encryptTokens(tokens: unknown, secret: string) {
                                                                        const rawKey = new TextEncoder().encode(secret);
                                                                          const digest = await crypto.subtle.digest("SHA-256", rawKey);
                                                                            const key = await crypto.subtle.importKey(
                                                                                "raw", digest, { name: "AES-GCM" }, false, ["encrypt"],
                                                                                  );
                                                                                    const iv = crypto.getRandomValues(new Uint8Array(12));
                                                                                      const encrypted = await crypto.subtle.encrypt(
                                                                                          { name: "AES-GCM", iv },
                                                                                              key,
                                                                                                  new TextEncoder().encode(JSON.stringify(tokens)),
                                                                                                    );
                                                                                                      const combined = new Uint8Array(iv.length + encrypted.byteLength);
                                                                                                        combined.set(iv);
                                                                                                          combined.set(new Uint8Array(encrypted), iv.length);
                                                                                                            return btoa(String.fromCharCode(...combined));
                                                                                                            }

                                                                                                            serve(async (req) => {
                                                                                                              if (req.method === "OPTIONS") {
                                                                                                                  return new Response("ok", { headers: corsHeaders });
                                                                                                                    }

                                                                                                                      try {
                                                                                                                          const supabaseUrl = required("SUPABASE_URL");
                                                                                                                              const serviceKey = required("SUPABASE_SERVICE_ROLE_KEY");
                                                                                                                                  const clientId = required("GOOGLE_CLIENT_ID");
                                                                                                                                      const clientSecret = required("GOOGLE_CLIENT_SECRET");
                                                                                                                                          const encryptionSecret = required("TOKEN_ENCRYPTION_KEY");
                                                                                                                                              const redirectUri = `${supabaseUrl}/functions/v1/gmail-oauth`;

                                                                                                                                                  const url = new URL(req.url);

                      // Temporary, non-secret diagnostic: compare this fingerprint
                      // with the sender worker's derived-key fingerprint.
                      if (url.searchParams.get("diagnostic") === "key-fingerprint") {
                        const derivedKey = await crypto.subtle.digest(
                          "SHA-256",
                          new TextEncoder().encode(encryptionSecret),
                        );
                        const fingerprintBytes = new Uint8Array(
                          await crypto.subtle.digest("SHA-256", derivedKey),
                        );
                        const fingerprint = Array.from(fingerprintBytes)
                          .map((byte) => byte.toString(16).padStart(2, "0"))
                          .join("")
                          .slice(0, 12);
                        return json({ key_fingerprint: fingerprint });
                      }

                                                                                                                                                      // Google redirects here after account authorisation.
                                                                                                                                                          if (req.method === "GET" && url.searchParams.has("code")) {
                                                                                                                                                                const code = url.searchParams.get("code")!;
                                                                                                                                                                      const state = url.searchParams.get("state") || "";
                                                                                                                                                                            const [payload, signature] = state.split(".");

                                                                                                                                                                                  if (!payload || !signature) {
                                                                                                                                                                                          return new Response("Invalid OAuth state.", { status: 400 });
                                                                                                                                                                                                }

                                                                                                                                                                                                      const expected = await hmacSign(payload, encryptionSecret);
                                                                                                                                                                                                            if (signature !== expected) {
                                                                                                                                                                                                                    return new Response("OAuth state verification failed.", { status: 400 });
                                                                                                                                                                                                                          }

                                                                                                                                                                                                                                const stateData = JSON.parse(atob(payload));
                                                                                                                                                                                                                                      if (Date.now() - stateData.createdAt > 10 * 60 * 1000) {
                                                                                                                                                                                                                                              return new Response("OAuth session expired. Please try again.", {
                                                                                                                                                                                                                                                        status: 400,
                                                                                                                                                                                                                                                                });
                                                                                                                                                                                                                                                                      }

                                                                                                                                                                                                                                                                            const tokenResponse = await fetch("https://oauth2.googleapis.com/token", {
                                                                                                                                                                                                                                                                                    method: "POST",
                                                                                                                                                                                                                                                                                            headers: { "Content-Type": "application/x-www-form-urlencoded" },
                                                                                                                                                                                                                                                                                                    body: new URLSearchParams({
                                                                                                                                                                                                                                                                                                              code,
                                                                                                                                                                                                                                                                                                                        client_id: clientId,
                                                                                                                                                                                                                                                                                                                                  client_secret: clientSecret,
                                                                                                                                                                                                                                                                                                                                            redirect_uri: redirectUri,
                                                                                                                                                                                                                                                                                                                                                      grant_type: "authorization_code",
                                                                                                                                                                                                                                                                                                                                                              }),
                                                                                                                                                                                                                                                                                                                                                                    });

                                                                                                                                                                                                                                                                                                                                                                          const tokens = await tokenResponse.json();
                                                                                                                                                                                                                                                                                                                                                                                if (!tokenResponse.ok || !tokens.access_token) {
                                                                                                                                                                                                                                                                                                                                                                                        return new Response("Google token exchange failed. Please reconnect.", {
                                                                                                                                                                                                                                                                                                                                                                                                  status: 400,
                                                                                                                                                                                                                                                                                                                                                                                                          });
                                                                                                                                                                                                                                                                                                                                                                                                                }

                                                                                                                                                                                                                                                                                                                                                                                                                      if (!tokens.refresh_token) {
                                                                                                                                                                                                                                                                                                                                                                                                                              return new Response(
                                                                                                                                                                                                                                                                                                                                                                                                                                        "Google did not return a refresh token. Revoke this app's access in your Google Account and connect again.",
                                                                                                                                                                                                                                                                                                                                                                                                                                                  { status: 400 },
                                                                                                                                                                                                                                                                                                                                                                                                                                                          );
                                                
