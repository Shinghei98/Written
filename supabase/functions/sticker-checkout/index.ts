import { signedInOwner } from "../_shared/providerReplay.ts";

// Paid orders use a sandbox PaymentIntent. Complimentary orders use the share
// cart in Postgres and never create or confirm an intent.
const amount = 349;
const currency = "usd";
const endpoint = "https://api.stripe.com/v1/payment_intents";
const returnURL = "https://written-stl.com/en-us/stickers/return/";
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const payable = ["requires_payment_method", "requires_confirmation", "requires_action"];
const finished = ["succeeded", "requires_capture", "processing"];
const isMethod = (value: unknown) => value === "pickup" || value === "mail";
const reply = (data: object, status = 200) =>
  Response.json(data, { status, headers: { "Cache-Control": "no-store" } });

class StripeFailure extends Error {
  readonly requestID: string | null;
  constructor(code: string, requestID: string | null) {
    super(code);
    this.requestID = requestID;
  }
}

async function checkoutState(req: Request, pack: string): Promise<"disabled" | "discounted" | "payable"> {
  const response = await fetch(Deno.env.get("SUPABASE_URL") + "/rest/v1/rpc/sticker_share_checkout", {
    method: "POST",
    headers: {
      apikey: Deno.env.get("SUPABASE_ANON_KEY")!, Authorization: req.headers.get("Authorization")!,
      "Content-Type": "application/json", "Content-Profile": "api", "Accept-Profile": "api",
    },
    body: JSON.stringify({ p_pack: pack }),
  });
  if (!response.ok) throw new Error("share_cart_unavailable");
  const rows = await response.json();
  if (!Array.isArray(rows) || rows.length !== 1) throw new Error("invalid_share_cart");
  const [cart] = rows;
  if (cart?.status === "disabled") return "disabled";
  if (cart?.status === "full_price" && cart.total_cents === amount) return "payable";
  if (["discounted", "ordered"].includes(cart?.status) && cart?.total_cents === 0) return "discounted";
  throw new Error("invalid_share_cart");
}

function shippingFields(shipping: unknown): Record<string, string> | null {
  if (!shipping || typeof shipping !== "object" || Array.isArray(shipping)) return null;
  const data = shipping as Record<string, unknown>;
  const result: Record<string, string> = {};
  for (const field of ["name", "line1", "line2", "city", "state", "postal_code", "country"]) {
    const value = data[field];
    if (value == null) continue;
    if (typeof value !== "string" || value.length > 500) return null;
    if (value.trim()) result[field] = value.trim();
  }
  if (!result.name || !result.line1 || !/^[A-Za-z]{2}$/.test(result.country ?? "")) return null;
  result.country = result.country.toUpperCase();
  if (["US", "CA"].includes(result.country) && (!result.city || !result.state || !result.postal_code)) return null;
  const fields: Record<string, string> = { "shipping[name]": result.name };
  for (const [field, value] of Object.entries(result)) {
    if (field !== "name") fields["shipping[address][" + field + "]"] = value;
  }
  return fields;
}

Deno.serve(async (req) => {
  if (req.method !== "POST") return reply({ error: "method_not_allowed" }, 405);
  try {
    const owner = await signedInOwner(req);
    if (!owner) return reply({ error: "sign_in_required" }, 401);
    const body = await req.json().catch(() => null);
    if (!body || typeof body.order !== "string" || !uuid.test(body.order) ||
        typeof body.pack !== "string" || !uuid.test(body.pack) || !isMethod(body.fulfillment) ||
        (body.initialFulfillment !== undefined && !isMethod(body.initialFulfillment)) ||
        (body.intent !== undefined && (typeof body.intent !== "string" || !/^pi_[a-zA-Z0-9]+$/.test(body.intent)))) {
      return reply({ error: "invalid_checkout" }, 400);
    }
    const paying = body.action === "authorize";
    if (!paying && body.action !== "prepare") return reply({ error: "invalid_action" }, 400);
    if (paying && (!body.intent || typeof body.paymentMethod !== "string" ||
        !/^pm_[A-Za-z0-9_]+$/.test(body.paymentMethod))) return reply({ error: "invalid_payment_method" }, 400);
    if (body.shipping !== undefined && (!paying || body.fulfillment !== "mail")) {
      return reply({ error: "unexpected_shipping" }, 400);
    }
    const shipping = paying && body.fulfillment === "mail" ? shippingFields(body.shipping) : null;
    if (paying && body.fulfillment === "mail" && !shipping) return reply({ error: "shipping_required" }, 422);

    const secret = Deno.env.get("STRIPE_STICKER_TEST_SECRET_KEY") ?? "";
    const publishableKey = Deno.env.get("STRIPE_STICKER_TEST_PUBLISHABLE_KEY") ?? "";
    if (!/^(rk|sk)_test_/.test(secret) || !publishableKey.startsWith("pk_test_")) {
      return reply({ error: "sandbox_unavailable" }, 503);
    }
    const order = body.order.toLowerCase();
    const pack = body.pack.toLowerCase();
    // The authenticated RPC uses the server-owned campus route. Older clients
    // and existing PaymentIntents cannot opt into physical orders.
    const state = await checkoutState(req, pack);
    if (state === "disabled") return reply({ error: "orders_disabled" }, 403);
    if (!body.intent && state === "discounted") return reply({ error: "share_discount_available" }, 409);

    async function stripe(path: string, form?: Record<string, string>, idempotencyKey?: string) {
      const headers = new Headers({ Authorization: "Bearer " + secret });
      if (form) headers.set("Content-Type", "application/x-www-form-urlencoded");
      if (idempotencyKey) headers.set("Idempotency-Key", idempotencyKey);
      const response = await fetch(endpoint + path, {
        method: form ? "POST" : "GET", headers, body: form ? new URLSearchParams(form) : undefined,
      });
      if (!response.ok) {
        const { error } = await response.json().catch(() => ({}));
        const code = String(error?.code ?? error?.type ?? "stripe_request_failed");
        const requestID = response.headers.get("request-id");
        console.error("Sticker checkout", response.status, code, error?.param, requestID);
        throw new StripeFailure(code, requestID);
      }
      return await response.json();
    }

    const intent = body.intent ? await stripe("/" + body.intent) : await stripe("", {
      amount: String(amount), currency,
      "automatic_payment_methods[enabled]": "true", "automatic_payment_methods[allow_redirects]": "never",
      description: "Written personalized sticker pack (sandbox)",
      "metadata[written_order]": order, "metadata[written_pack]": pack, "metadata[written_owner]": owner,
      "metadata[fulfillment]": body.initialFulfillment ?? body.fulfillment,
    }, "sticker-pack:v3:" + owner + ":" + order);
    if (intent.livemode !== false || intent.metadata?.written_owner !== owner ||
        intent.metadata?.written_order !== order || intent.metadata?.written_pack !== pack ||
        intent.currency !== currency) return reply({ error: "checkout_mismatch" }, 409);

    const result = { id: intent.id, status: intent.status, amount: intent.amount, currency, publishableKey,
      fulfillment: intent.metadata.fulfillment ?? null };
    if (finished.includes(intent.status)) {
      // A completed order, including an earlier $1 purchase, must never be replaced.
      if (paying && (intent.metadata.fulfillment !== body.fulfillment || intent.payment_method !== body.paymentMethod)) {
        return reply({ error: "already_authorized" }, 409);
      }
      return reply({ ...result, clientSecret: paying ? intent.client_secret : null });
    }
    if (intent.status === "canceled") return reply(result);
    if (!payable.includes(intent.status)) return reply({ error: "checkout_unavailable" }, 409);
    if (body.intent) {
      // The account may have joined the digital cohort during Stripe's read.
      const current = await checkoutState(req, pack);
      if (current === "disabled") return reply({ error: "orders_disabled" }, 403);
      if (current === "discounted") return reply({ error: "share_discount_available" }, 409);
    }
    if (intent.amount !== amount || intent.metadata.fulfillment !== body.fulfillment) {
      if (paying) return reply({ error: "checkout_changed" }, 409);
      // A canceled delivery intent cannot retain an address on a pickup order.
      // If authorization won the race, cancellation fails; the next read recovers it.
      const canceled = await stripe("/" + intent.id + "/cancel", {}, "sticker-cancel:" + intent.id);
      return reply({ ...result, status: canceled.status });
    }
    if (!paying) return reply(result);
    const paid = await stripe("/" + intent.id + "/confirm", {
      payment_method: body.paymentMethod, return_url: returnURL, ...(shipping ?? {}),
    }, "sticker-pay:v2:" + intent.id + ":" + body.paymentMethod);
    if (paid.status !== "succeeded" && paid.status !== "requires_capture") {
      return reply({ error: "payment_incomplete" }, 409);
    }
    return reply({ ...result, status: paid.status, clientSecret: paid.client_secret });
  } catch (error) {
    if (error instanceof StripeFailure) return reply({ error: error.message, requestID: error.requestID }, 502);
    return reply({ error: "checkout_unavailable" }, 503);
  }
});
